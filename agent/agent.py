import json
from typing import List

from client.litellm_client import LiteLLMClient
from infrstructure.config import AgentConfig
from domain import domain, events
from domain.domain import LLMRequest, ToolCallContext
from infrstructure.event_bus import EventBus
from tools.tool_manager import ToolManager


class Agent:
    session_id: str = None
    session: domain.Session

    def __init__(self, session_id: str,
                 event_bus: EventBus,
                 session: domain.Session,
                 client: LiteLLMClient,
                 enabled_tools_name: List[str],
                 agent_config: AgentConfig,
                 tool_manager: ToolManager,
                 ):
        self.session_id = session_id
        self.session = session
        self.config = agent_config
        self.running = False
        self.client = client
        self.enabled_tools_name = enabled_tools_name
        self.model = self.config.default_model
        self.event_bus = event_bus
        self.tool_manager = tool_manager
        self._run_token = 0

    def stop_running(self):
        self.running = False
        self._run_token += 1

    @staticmethod
    def _serialize_tool_result(result):
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False)

    async def _send_before_tool_call_event(self, llm_request, tool_call, llm_response):
        event = events.BeforeToolCallEvent(
            session_id=self.session_id,
            llm_request=llm_request,
            tool_call=tool_call,
            llm_response=llm_response
        )
        return await self.event_bus.publish(event)

    async def _send_tool_call_event(self, llm_request, tool_call, llm_response):
        event = events.ToolCallEvent(
            session_id=self.session_id,
            llm_request=llm_request,
            llm_response=llm_response,
            tool_call=tool_call,
        )
        return await self.event_bus.publish(event)

    async def _send_after_tool_call_event(self, llm_request, tool_call, tool_result, llm_response):
        event = events.AfterToolCallEvent(
            session_id=self.session_id,
            llm_request=llm_request,
            llm_response=llm_response,
            tool_call=tool_call,
            tool_call_result=tool_result
        )
        return await self.event_bus.publish(event)

    async def prompt(self, user_input):
        if self.running:
            self.stop_running()

        self.running = True
        self._run_token += 1
        run_token = self._run_token

        try:
            event = events.UserPromptEvent(session_id=self.session_id, user_prompt=user_input)
            event = await self.event_bus.publish(event)
            user_input = event.user_prompt

            event = events.TurnStartEvent(session_id=self.session_id, session=self.session.model_copy())
            event = await self.event_bus.publish(event)
            self.session = event.session

            self.session.messages.append(domain.Message(role="user", content=user_input))
            tools = self.tool_manager.list_tools(self.enabled_tools_name)

            for _ in range(self.config.max_step):
                if run_token != self._run_token:
                    break

                request = LLMRequest(messages=self.session.messages, tools=tools, model=self.model)
                response = await self.client.generate(request, session_id=self.session_id)
                if run_token != self._run_token:
                    break

                new_msg = domain.Message(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls or None,
                    reasoning_content=response.reasoning_content
                )
                self.session.messages.append(new_msg)
                if not response.tool_calls:
                    break

                for tool_call in response.tool_calls:
                    if run_token != self._run_token:
                        break

                    event = await self._send_before_tool_call_event(request, tool_call, response)
                    tool_call = event.tool_call

                    tool_call_name = tool_call.function.name
                    arguments = json.loads(tool_call.function.arguments)
                    tool_call_context = ToolCallContext(
                        session_id=self.session_id,
                        workspace=self.session.workspace,
                        env=self.session.env,
                    )
                    result = self.tool_manager.call_function_tool(
                        tool_call_name,
                        arguments,
                        tool_call_context=tool_call_context,
                    )
                    tool_result = domain.ToolCallResult(
                        tool_id=tool_call.id,
                        content=self._serialize_tool_result(result)
                    )

                    event = await self._send_after_tool_call_event(request, tool_call, tool_result, response)
                    tool_result_content = event.tool_call_result.content

                    tool_result_msg = domain.Message(
                        role="tool",
                        content=tool_result_content,
                        name=tool_call.function.name,
                        tool_call_id=tool_call.id
                    )
                    self.session.messages.append(tool_result_msg)

            if run_token == self._run_token:
                event = events.TurnEndEvent(session_id=self.session_id, session=self.session.model_copy())
                event = await self.event_bus.publish(event)
                self.session = event.session
        finally:
            if run_token == self._run_token:
                self.running = False
        return self.session
