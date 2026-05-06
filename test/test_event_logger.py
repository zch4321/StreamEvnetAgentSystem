import asyncio
import unittest

from domain import events
from domain.domain import LLMRequest
from infrstructure.event_bus import EventBus
from interceptor.event_logger import log_all_event


class EventLoggerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncTearDown(self):
        await asyncio.sleep(0)

    async def test_log_all_event_forwards_published_events_to_sink(self):
        bus = EventBus()
        received: list[tuple[str, str]] = []

        handle = log_all_event(
            bus,
            sink=lambda event: received.append((event.event_type.value, event.session_id)),
        )
        try:
            await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))
            await asyncio.sleep(0)

            self.assertEqual(received, [('user_prompt', 's1')])
            self.assertFalse(handle.task.done())
        finally:
            await handle.stop()

    async def test_log_all_event_can_filter_event_type_and_stop_cleanly(self):
        bus = EventBus()
        received: list[str] = []

        handle = log_all_event(
            bus,
            sink=lambda event: received.append(event.event_type.value),
            event_type=events.EventType.user_prompt,
        )
        await bus.publish(events.LLMRequestEvent(session_id='s1', llm_request=LLMRequest()))
        await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))
        await asyncio.sleep(0)

        self.assertEqual(received, ['user_prompt'])

        await handle.stop()
        await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='again'))
        await asyncio.sleep(0)

        self.assertEqual(received, ['user_prompt'])
        self.assertTrue(handle.task.cancelled())


if __name__ == '__main__':
    unittest.main()
