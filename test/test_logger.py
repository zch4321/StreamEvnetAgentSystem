import io
import logging
import tempfile
import unittest
from pathlib import Path

from domain.events import EventType
from infrstructure.config import EventLoggingConfig, LoggingConfig
from infrstructure.logger import configure_logging, get_logger


class LoggerConfigTests(unittest.TestCase):
    def test_default_logging_config_writes_under_log_directory(self):
        logging_config = LoggingConfig()
        event_config = EventLoggingConfig()

        self.assertTrue(logging_config.app_file.is_enabled())
        self.assertEqual(logging_config.app_file.path, ".log/app.log")
        self.assertTrue(event_config.json_file.is_enabled())
        self.assertEqual(event_config.json_file.path, ".log/events.jsonl")
        self.assertEqual(event_config.event_enabled, {"llm_chunk": False})
        self.assertFalse(event_config.should_log(EventType.llm_chunk))
        self.assertFalse(event_config.should_persist(EventType.llm_chunk))
        self.assertTrue(event_config.should_log(EventType.user_prompt))
        self.assertTrue(event_config.should_persist(EventType.user_prompt))

    def test_event_logging_config_normalizes_event_keys_and_levels(self):
        config = EventLoggingConfig(
            default_enabled=False,
            event_enabled={EventType.user_prompt: True, "llm_chunk": False},
            event_levels={"before_tool_call": "debug", EventType.after_tool_call: logging.WARNING},
        )

        self.assertTrue(config.should_log(EventType.user_prompt))
        self.assertFalse(config.should_log(EventType.llm_request))
        self.assertEqual(config.get_level(EventType.before_tool_call), "DEBUG")
        self.assertEqual(config.get_level(EventType.after_tool_call), "WARNING")

    def test_event_logging_config_json_file_can_persist_all_events(self):
        config = EventLoggingConfig(
            default_enabled=False,
            event_enabled={EventType.user_prompt: True},
            json_file={
                "enabled": True,
                "path": "logs/events.jsonl",
                "capture_all_events": True,
            },
        )

        self.assertTrue(config.json_file.is_enabled())
        self.assertTrue(config.should_persist(EventType.llm_request))
        self.assertTrue(config.should_persist(EventType.user_prompt))

    def test_event_logging_config_never_persists_explicitly_disabled_events(self):
        config = EventLoggingConfig(
            event_enabled={EventType.llm_chunk: False},
            json_file={
                "enabled": True,
                "path": "logs/events.jsonl",
                "capture_all_events": True,
            },
        )

        self.assertFalse(config.should_log(EventType.llm_chunk))
        self.assertFalse(config.should_persist(EventType.llm_chunk))

    def test_configure_logging_writes_info_messages_to_stream(self):
        stream = io.StringIO()

        root_logger = configure_logging(stream=stream, level="INFO")
        logger = get_logger("test.logger")
        logger.info("hello logger")

        output = stream.getvalue()
        self.assertIs(root_logger, logging.getLogger())
        self.assertIn("INFO", output)
        self.assertIn("test.logger", output)
        self.assertIn("hello logger", output)

    def test_configure_logging_replaces_existing_handlers_when_forced(self):
        stream = io.StringIO()
        logger = get_logger("test.logger")

        configure_logging(stream=stream, level="INFO", force=True)
        logger.info("first message")

        configure_logging(stream=stream, level="INFO", force=True)
        logger.info("second message")

        lines = [line for line in stream.getvalue().splitlines() if "message" in line]
        self.assertEqual(len(lines), 2)
        self.assertIn("first message", lines[0])
        self.assertIn("second message", lines[1])

    def test_configure_logging_accepts_logging_config_model(self):
        stream = io.StringIO()
        config = LoggingConfig(
            level="INFO",
            format="%(levelname)s:%(message)s",
            app_file={"enabled": False},
        )

        configure_logging(config, stream=stream)
        get_logger("test.logger").info("configured from model")

        self.assertIn("INFO:configured from model", stream.getvalue())

    def test_configure_logging_can_write_application_log_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            log_path = Path(temp_dir) / "app.log"
            configure_logging(
                LoggingConfig(
                    level="INFO",
                    app_file={
                        "enabled": True,
                        "path": str(log_path),
                    },
                ),
                stream=io.StringIO(),
            )
            get_logger("test.logger").warning("warning persisted")

            output = log_path.read_text(encoding="utf-8")
            self.assertIn("WARNING", output)
            self.assertIn("test.logger", output)
            self.assertIn("warning persisted", output)
            configure_logging(stream=io.StringIO(), level="INFO", force=True)


if __name__ == '__main__':
    unittest.main()

