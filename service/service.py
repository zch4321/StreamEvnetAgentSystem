import asyncio
import json
from typing import Optional, Dict

from client.litellm_client import LiteLLMClient
from domain import events, domain
from domain.agent import Agent
from domain.domain import LLMRequest, ToolCall, LLMResponse, ToolCallContext
from domain.llmmodel import LLMModel
from domain.session import Session
from infrstructure.config import Config, AgentConfig
from infrstructure.event_bus import EventBus
from persistence.session_repository import SessionRepository
from tools.tool_manager import ToolManager


def _init_agent(agent_config: AgentConfig) -> Agent:
    agent = Agent(
        name=agent_config.name,
        workspace=agent_config.workspace,
        env={},
        enabled_tools=agent_config.enabled_tools,
        max_step=agent_config.max_step
    )
    return agent


class Service:
    def __init__(
            self,
            config: Config,
            event_bus: EventBus,
            session_repository: SessionRepository,
            tool_manager: ToolManager
    ):
        self.config = config
        self.event_bus = event_bus
        self.session_repository = session_repository
        self.tool_manager = tool_manager
        self.agents: Dict[str, Agent] = {}
        self.client: LiteLLMClient = LiteLLMClient(event_bus=event_bus)
        # agent name -> session id 用于存储某个agent正在运行哪个session
        # 如果没有正在运行的session，则存储None
        # 一个agent同时只能运行一个session(避免同一workspace下不同任务冲突)
        self.agents_session: Dict[str, Optional[Session]] = {}
        for agent_name in self.config.agents_config:
            agent_config = self.config.agents_config[agent_name]
            agent = _init_agent(agent_config)
            self.agents[agent_name] = agent
            self.agents_session[agent_name] = None

    def _resolve_agent_name(self, agent_name: Optional[str] = None) -> str:
        resolved_agent_name = agent_name or self.config.system_config.default_agent
        if resolved_agent_name not in self.agents:
            raise ValueError(f"Agent {resolved_agent_name} not found")
        return resolved_agent_name

    async def create_session(self, session_id: str, agent_name: Optional[str] = None) -> Session:
        existing = self.session_repository.get(session_id)
        if existing is not None:
            return existing

        resolved_agent_name = self._resolve_agent_name(agent_name)
        session = Session(id=session_id, agent_name=resolved_agent_name)
        event = events.SessionStartEvent(session_id=session.id, session=session)
        event = await self.event_bus.publish(event)
        session = event.session
        self.session_repository.save(session)
        return session

    async def close_session(self, session_id: str) -> Session:
        session = self.session_repository.get(session_id)
        if session is None:
            raise ValueError(f"Session {session_id} not found")

        event = events.SessionCloseEvent(session_id=session.id, session=session.model_copy(deep=True))
        event = await self.event_bus.publish(event)
        session = event.session
        self.session_repository.save(session, status="closed")

        if session.agent_name in self.agents_session:
            self.agents_session[session.agent_name] = None
        return session

    def list_sessions(self, *, status: Optional[str] = None, limit: int = 20, offset: int = 0):
        return self.session_repository.list_sessions(status=status, limit=limit, offset=offset)

    def stop_running(self, agent_name: str):
        resolved_agent_name = self._resolve_agent_name(agent_name)
        session = self.agents_session[resolved_agent_name]
        if session:
            session.run_token += 1
            self.session_repository.save(session)
            self.agents_session[resolved_agent_name] = None

    @staticmethod
    def _serialize_tool_result(result):
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False)

    async def _send_before_tool_call_event(self, llm_request, tool_call, llm_response, session_id):
        event = events.BeforeToolCallEvent(
            session_id=session_id,
            llm_request=llm_request,
            tool_call=tool_call,
            llm_response=llm_response
        )
        return await self.event_bus.publish(event)

    async def _send_after_tool_call_event(self, llm_request, tool_call, tool_result, llm_response, session_id):
        event = events.AfterToolCallEvent(
            session_id=session_id,
            llm_request=llm_request,
            llm_response=llm_response,
            tool_call=tool_call,
            tool_call_result=tool_result
        )
        return await self.event_bus.publish(event)

    async def call_tool(self, agent:Agent, session:Session, tool_call:ToolCall, request:LLMRequest, response:LLMResponse):
        event = await self._send_before_tool_call_event(request, tool_call, response, session.id)
        tool_call = event.tool_call

        tool_call_name = tool_call.function.name
        arguments = json.loads(tool_call.function.arguments)
        tool_call_context = ToolCallContext(
            session_id=session.id,
            workspace=agent.workspace,
            env=agent.env,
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

        event = await self._send_after_tool_call_event(request, tool_call, tool_result, response, session.id)
        tool_result_content = event.tool_call_result.content

        tool_result_msg = domain.Message(
            role="tool",
            content=tool_result_content,
            name=tool_call.function.name,
            tool_call_id=tool_call.id
        )
        session.messages.append(tool_result_msg)


    async def prompt(
            self,
            user_input,
            session_id,
            model: LLMModel,
            agent_name = None,
    ):
        provider = self.config.providers_config.get(model.provider)
        if not provider:
            raise ValueError(f"Provider {model.provider} not found")

        session = self.session_repository.get(session_id)
        if not session:
            session = await self.create_session(session_id, agent_name)
        else:
            resolved_agent_name = self._resolve_agent_name(session.agent_name or agent_name)

        resolved_agent_name = self._resolve_agent_name(session.agent_name or agent_name)
        agent = self.agents[resolved_agent_name]

        session.run_token += 1
        run_token = session.run_token
        self.agents_session[resolved_agent_name] = session

        try:
            event = events.UserPromptEvent(session_id=session_id, user_prompt=user_input)
            event = await self.event_bus.publish(event)
            user_input = event.user_prompt

            event = events.TurnStartEvent(session_id=session_id, session=session.model_copy(deep=True))
            event = await self.event_bus.publish(event)
            session = event.session
            self.agents_session[resolved_agent_name] = session

            session.messages.append(domain.Message(role="user", content=user_input))
            self.session_repository.save(session)

            tools = self.tool_manager.list_tools(agent.enabled_tools)

            for step in range(agent.max_step):
                if session.run_token != run_token:
                    break

                request = LLMRequest(
                    messages=session.messages,
                    tools=tools,
                    model=model.name,
                    base_url=provider.base_url,
                    api_key=provider.api_key
                )
                response = await self.client.generate(
                    request,
                    session_id=session.id)
                if run_token != session.run_token:
                    break


                new_msg = domain.Message(
                    role="assistant",
                    content=response.content,
                    tool_calls=response.tool_calls or None,
                    reasoning_content=response.reasoning_content
                )
                session.messages.append(new_msg)
                if not response.tool_calls:
                    break
                self.session_repository.save(session)

                task = []
                for tool_call in response.tool_calls:
                    task.append(self.call_tool(agent, session, tool_call, request, response))
                await asyncio.gather(*task)

                self.session_repository.save(session)
            if run_token == session.run_token:
                event = events.TurnEndEvent(session_id=session.id, session=session.model_copy(deep=True))
                event = await self.event_bus.publish(event)
                session = event.session
                self.agents_session[resolved_agent_name] = session
                self.session_repository.save(session)
        finally:
            self.agents_session[resolved_agent_name] = None
        return session
