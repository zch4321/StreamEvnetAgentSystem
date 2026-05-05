import asyncio
import unittest

from infrstructure.event_bus import EventBus
from domain import events
from domain.domain import LLMRequest, LLMResponse, ToolCall, ToolCallFunction, ToolCallResult


class EventBusTests(unittest.IsolatedAsyncioTestCase):
    async def test_publish_routes_to_global_and_typed_listeners_without_duplicates(self):
        bus = EventBus()
        shared_queue = asyncio.Queue()
        typed_queue = asyncio.Queue()

        bus.subscribe(shared_queue)
        bus.subscribe(shared_queue, events.EventType.user_prompt)
        bus.subscribe(typed_queue, events.EventType.user_prompt)

        published = await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))

        self.assertEqual(shared_queue.qsize(), 1)
        self.assertEqual(typed_queue.qsize(), 1)
        self.assertIs(shared_queue.get_nowait(), published)
        self.assertIs(typed_queue.get_nowait(), published)

    async def test_hooks_support_priority_and_async_handlers(self):
        bus = EventBus()
        queue = asyncio.Queue()
        bus.subscribe(queue, events.EventType.user_prompt)

        def add_suffix_c(event: events.Event) -> events.Event:
            self.assertIsInstance(event, events.UserPromptEvent)
            prompt_event = event
            return prompt_event.model_copy(update={'user_prompt': prompt_event.user_prompt + 'C'})

        def add_suffix_a(event: events.Event) -> events.Event:
            self.assertIsInstance(event, events.UserPromptEvent)
            prompt_event = event
            return prompt_event.model_copy(update={'user_prompt': prompt_event.user_prompt + 'A'})

        async def add_suffix_b(event: events.Event) -> events.Event:
            self.assertIsInstance(event, events.UserPromptEvent)
            prompt_event = event
            await asyncio.sleep(0)
            return prompt_event.model_copy(update={'user_prompt': prompt_event.user_prompt + 'B'})

        bus.hook(events.EventType.user_prompt, add_suffix_c, priority=30)
        bus.hook(None, add_suffix_a, priority=20)
        bus.hook(events.EventType.user_prompt, add_suffix_b, priority=10)

        published = await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='start'))

        self.assertEqual(published.user_prompt, 'startBAC')
        self.assertIs(queue.get_nowait(), published)

    async def test_before_and_after_tool_events_route_by_their_own_event_types(self):
        bus = EventBus()
        before_queue = asyncio.Queue()
        after_queue = asyncio.Queue()
        tool_queue = asyncio.Queue()

        bus.subscribe(before_queue, events.EventType.before_tool_call)
        bus.subscribe(after_queue, events.EventType.after_tool_call)

        llm_request = LLMRequest()
        llm_response = LLMResponse()
        tool_call = ToolCall(id='tool-1', function=ToolCallFunction(name='lookup', arguments='{}'))
        tool_result = ToolCallResult(tool_id='tool-1', content='done')

        before_event = events.BeforeToolCallEvent(
            session_id='s1',
            llm_request=llm_request,
            llm_response=llm_response,
            tool_call=tool_call,
        )
        after_event = events.AfterToolCallEvent(
            session_id='s1',
            llm_request=llm_request,
            llm_response=llm_response,
            tool_call=tool_call,
            tool_call_result=tool_result,
        )

        await bus.publish(before_event)
        self.assertIs(before_queue.get_nowait(), before_event)
        self.assertTrue(after_queue.empty())
        self.assertTrue(tool_queue.empty())

        await bus.publish(after_event)
        self.assertIs(after_queue.get_nowait(), after_event)
        self.assertTrue(tool_queue.empty())

    async def test_unsubscribe_and_unhook_stop_future_delivery(self):
        bus = EventBus()
        queue = asyncio.Queue()
        bus.subscribe(queue, events.EventType.user_prompt)

        def add_suffix(event: events.Event) -> events.Event:
            self.assertIsInstance(event, events.UserPromptEvent)
            prompt_event = event
            return prompt_event.model_copy(update={'user_prompt': prompt_event.user_prompt + '!'})

        bus.hook(events.EventType.user_prompt, add_suffix, priority=10)
        bus.unsubscribe(queue, events.EventType.user_prompt)
        bus.unhook(events.EventType.user_prompt, add_suffix)

        published = await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))

        self.assertEqual(published.user_prompt, 'hello')
        self.assertTrue(queue.empty())

    async def test_invalid_priority_and_invalid_hook_return_raise(self):
        bus = EventBus()

        with self.assertRaises(ValueError):
            bus.hook(events.EventType.user_prompt, lambda event: event, priority=101)

        def invalid_handler(event: events.Event) -> events.Event:
            return None  # type: ignore[return-value]

        bus.hook(events.EventType.user_prompt, invalid_handler, priority=10)
        with self.assertRaises(TypeError):
            await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))


if __name__ == '__main__':
    unittest.main()


