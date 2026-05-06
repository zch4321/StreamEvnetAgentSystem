import asyncio
import unittest

from agent.agent import Agent
from domain import events
from domain.domain import LLMResponse, Session, Tool, ToolCall, ToolCallFunction, ToolCallResult
from infrstructure.config import AgentConfig, ProviderConfig, ToolConfig
from infrstructure.event_bus import EventBus
from tools.tool_manager import ToolManager


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    async def generate(self, request, session_id=""):
        self.requests.append((request.model_copy(deep=True), session_id))
        return self.responses.pop(0)


class AgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_prompt_emits_tool_call_flow_and_preserves_tool_result_string(self):
        bus = EventBus()
        queue = asyncio.Queue()
        bus.subscribe(queue)

        def rewrite_tool_result(event: events.Event) -> events.Event:
            self.assertIsInstance(event, events.AfterToolCallEvent)
            after_event = event
            return after_event.model_copy(
                update={
                    'tool_call_result': ToolCallResult(
                        tool_id=after_event.tool_call.id,
                        content='hooked-result',
                    )
                }
            )

        bus.hook(events.EventType.after_tool_call, rewrite_tool_result)

        tool_manager = ToolManager(ToolConfig(enabled_tools=['ping']))
        tool_manager.add_function_tool(
            lambda: 'pong',
            Tool(name='ping', description='returns pong')
        )

        client = FakeClient(
            responses=[
                LLMResponse(
                    content='',
                    tool_calls=[
                        ToolCall(
                            id='tool-1',
                            function=ToolCallFunction(name='ping', arguments='{}')
                        )
                    ],
                ),
                LLMResponse(content='done'),
            ]
        )

        config = AgentConfig(
            default_provider=ProviderConfig(base_url='', api_key='', models=[]),
            default_model='test-model',
            provider=[],
            max_step=3,
        )
        agent = Agent(
            session_id='session-1',
            event_bus=bus,
            session=Session(id="test_session", workspace="test_workspace"),
            client=client,
            enabled_tools_name=['ping'],
            agent_config=config,
            tool_manager=tool_manager,
        )

        await agent.prompt('hello')

        self.assertFalse(agent.running)
        self.assertEqual(len(client.requests), 2)
        self.assertEqual([session_id for _, session_id in client.requests], ['session-1', 'session-1'])

        self.assertEqual([message.role for message in agent.session.messages], ['user', 'assistant', 'tool', 'assistant'])
        self.assertEqual(agent.session.messages[0].content, 'hello')
        self.assertEqual(agent.session.messages[2].content, 'hooked-result')
        self.assertEqual(agent.session.messages[3].content, 'done')

        published_event_types = []
        while not queue.empty():
            published_event_types.append(queue.get_nowait().event_type)

        self.assertEqual(
            published_event_types,
            [
                events.EventType.user_prompt,
                events.EventType.turn_start,
                events.EventType.before_tool_call,
                events.EventType.after_tool_call,
                events.EventType.turn_end,
            ]
        )


if __name__ == '__main__':
    unittest.main()

