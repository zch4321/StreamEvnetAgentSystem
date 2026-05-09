import asyncio
import io
import json
import tempfile
import unittest
from pathlib import Path

from domain import events
from domain.domain import LLMRequest, LLMResponse, LLMStreamChunk, ToolCall, ToolCallFunction, ToolCallResult
from infrstructure.config import EventLoggingConfig, LoggingConfig
from infrstructure.event_bus import EventBus
from infrstructure.logger import configure_logging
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
            config=EventLoggingConfig(json_file={"enabled": False}),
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
            config=EventLoggingConfig(json_file={"enabled": False}),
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

    async def test_log_all_event_uses_event_logging_config_to_skip_disabled_events(self):
        bus = EventBus()
        received: list[str] = []

        handle = log_all_event(
            bus,
            sink=lambda event: received.append(event.event_type.value),
            config=EventLoggingConfig(
                default_enabled=False,
                event_enabled={events.EventType.user_prompt: True},
                json_file={"enabled": False},
            ),
        )
        try:
            await bus.publish(events.LLMRequestEvent(session_id='s1', llm_request=LLMRequest()))
            await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))
            await asyncio.sleep(0)

            self.assertEqual(received, ['user_prompt'])
        finally:
            await handle.stop()

    async def test_log_all_event_default_sink_formats_human_readable_summaries(self):
        bus = EventBus()
        stream = io.StringIO()
        configure_logging(stream=stream, level="DEBUG")

        handle = log_all_event(
            bus,
            config=EventLoggingConfig(
                event_levels={events.EventType.before_tool_call: "DEBUG"},
                json_file={"enabled": False},
            ),
        )
        try:
            await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello world'))
            await bus.publish(
                events.BeforeToolCallEvent(
                    session_id='s1',
                    llm_request=LLMRequest(),
                    llm_response=LLMResponse(),
                    tool_call=ToolCall(
                        id='call-1',
                        function=ToolCallFunction(name='read_file', arguments='{"path": "README.md"}'),
                    ),
                )
            )
            await bus.publish(
                events.AfterToolCallEvent(
                    session_id='s1',
                    llm_request=LLMRequest(),
                    llm_response=LLMResponse(),
                    tool_call=ToolCall(
                        id='call-1',
                        function=ToolCallFunction(name='read_file', arguments='{"path": "README.md"}'),
                    ),
                    tool_call_result=ToolCallResult(tool_id='call-1', content='file content'),
                )
            )
            await asyncio.sleep(0)

            output = stream.getvalue()
            self.assertIn('event=user_prompt session_id=s1 prompt=hello world', output)
            self.assertIn('event=before_tool_call session_id=s1 tool=read_file tool_id=call-1', output)
            self.assertIn('args={"path": "README.md"}', output)
            self.assertIn('event=after_tool_call session_id=s1 tool=read_file tool_id=call-1', output)
            self.assertIn('result_len=12 result=file content', output)
            self.assertNotIn('payload=', output)
        finally:
            await handle.stop()

    async def test_log_all_event_persists_json_records_to_file(self):
        bus = EventBus()
        received: list[str] = []

        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / 'events.jsonl'
            handle = log_all_event(
                bus,
                sink=lambda event: received.append(event.event_type.value),
                config=EventLoggingConfig(
                    default_enabled=False,
                    event_enabled={events.EventType.user_prompt: True},
                    json_file={
                        'enabled': True,
                        'path': str(log_path),
                        'capture_all_events': True,
                    },
                ),
            )
            try:
                await bus.publish(events.LLMRequestEvent(session_id='s1', llm_request=LLMRequest()))
                await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))
                await asyncio.sleep(0)
            finally:
                await handle.stop()

            self.assertEqual(received, ['user_prompt'])
            self.assertTrue(log_path.exists())

            records = [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines() if line.strip()]
            self.assertEqual([record['event_type'] for record in records], ['llm_request', 'user_prompt'])
            self.assertEqual(records[0]['session_id'], 's1')
            self.assertIn('llm_request', records[0]['payload'])
            self.assertEqual(records[1]['payload']['user_prompt'], 'hello')

    async def test_default_event_logger_skips_llm_chunk_records(self):
        bus = EventBus()

        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / 'events.jsonl'
            handle = log_all_event(
                bus,
                sink=lambda event: None,
                config=EventLoggingConfig(json_file={'path': str(log_path)}),
            )
            try:
                await bus.publish(events.LLMChunkEvent(
                    session_id='s1',
                    llm_request=LLMRequest(),
                    stream_chunks=[LLMStreamChunk(id='chunk-1', content='hello', raw={})],
                ))
                await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello'))
                await asyncio.sleep(0)
            finally:
                await handle.stop()

            records = [json.loads(line) for line in log_path.read_text(encoding='utf-8').splitlines() if line.strip()]
            self.assertEqual([record['event_type'] for record in records], ['user_prompt'])

    async def test_log_all_event_writes_only_event_names_to_application_log_file(self):
        bus = EventBus()

        with tempfile.TemporaryDirectory() as temp_dir:
            app_log_path = Path(temp_dir) / 'app.log'
            configure_logging(
                LoggingConfig(
                    level='INFO',
                    app_file={
                        'enabled': True,
                        'path': str(app_log_path),
                    },
                ),
                stream=io.StringIO(),
            )

            handle = log_all_event(bus, config=EventLoggingConfig(json_file={"enabled": False}))
            try:
                await bus.publish(events.UserPromptEvent(session_id='s1', user_prompt='hello secret prompt'))
                await asyncio.sleep(0)
            finally:
                await handle.stop()

            output = app_log_path.read_text(encoding='utf-8')
            self.assertIn('event=user_prompt', output)
            self.assertNotIn('hello secret prompt', output)
            self.assertNotIn('prompt=', output)
            configure_logging(stream=io.StringIO(), level='INFO', force=True)


if __name__ == '__main__':
    unittest.main()
