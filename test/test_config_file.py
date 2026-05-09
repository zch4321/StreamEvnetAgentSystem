import tempfile
import unittest
from pathlib import Path

from domain.events import EventType
from infrstructure.config import AgentConfig, Config, EventLoggingConfig, LoggingConfig, PersistenceConfig, ProviderConfig, ToolConfig
from infrstructure.config_file import config_from_dict, config_to_dict, load_config, save_config
from tools.tool_manager import available_internal_tool_names


class ConfigFileTests(unittest.TestCase):
    def test_default_config_can_be_created_and_serialized(self):
        config = Config()

        payload = config_to_dict(config)

        self.assertIn("tool_config", payload)
        self.assertIn("persistence_config", payload)
        self.assertEqual(payload["tool_config"]["enabled_tools"], available_internal_tool_names())
        self.assertEqual(list(payload["agents_config"]), ["default_agent"])
        self.assertEqual(payload["agents_config"]["default_agent"]["enabled_tools"], available_internal_tool_names())
        self.assertEqual(payload["agents_config"]["default_agent"]["workspace"], ".")
        self.assertEqual(payload["persistence_config"]["session_db_path"], "service.sqlite3")
        self.assertTrue(payload["event_logging_config"]["json_file"]["enabled"])
        self.assertEqual(payload["event_logging_config"]["json_file"]["path"], ".log/events.jsonl")
        self.assertEqual(payload["event_logging_config"]["event_enabled"], {"llm_chunk": False})
        self.assertTrue(payload["logging_config"]["app_file"]["enabled"])
        self.assertEqual(payload["logging_config"]["app_file"]["path"], ".log/app.log")

    def test_save_and_load_config_round_trips_json(self):
        config = Config(
            logging_config=LoggingConfig(
                level="debug",
                event=EventLoggingConfig(
                    event_enabled={EventType.user_prompt: True},
                    event_levels={EventType.before_tool_call: "warning"},
                ),
            ),
            tool_config=ToolConfig(enabled_tools=["read_file", "patch_file"]),
            persistence_config=PersistenceConfig(session_db_path="data/sessions.sqlite3"),
            agents_config={
                "main": AgentConfig(
                    provider=ProviderConfig(
                        base_url="https://example.test/v1",
                        api_key="secret",
                        models=["demo-model"],
                    ),
                    model="demo-model",
                    max_step=7,
                    workspace="D:/workspace/demo",
                    enabled_tools=["read_file"],
                )
            },
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.json"
            save_config(config, path)

            loaded = load_config(path)

        self.assertEqual(loaded.logging_config.level, "DEBUG")
        self.assertTrue(loaded.logging_config.event.should_log(EventType.user_prompt))
        self.assertEqual(loaded.logging_config.event.get_level(EventType.before_tool_call), "WARNING")
        self.assertEqual(loaded.tool_config.enabled_tools, ["read_file", "patch_file"])
        self.assertEqual(loaded.persistence_config.session_db_path, "data/sessions.sqlite3")
        self.assertEqual(loaded.agents_config["main"].model, "demo-model")
        self.assertEqual(loaded.agents_config["main"].workspace, "D:/workspace/demo")
        self.assertEqual(loaded.agents_config["main"].provider.base_url, "https://example.test/v1")

    def test_save_config_creates_parent_directories(self):
        config = Config(tool_config=ToolConfig(enabled_tools=["read_file"]))

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "nested" / "config.json"

            saved_path = save_config(config, path)

            self.assertEqual(saved_path, path)
            self.assertTrue(path.exists())

    def test_config_from_dict_validates_payload(self):
        config = config_from_dict(
            {
                "tool_config": {"enabled_tools": ["read_file"]},
                "agents_config": {
                    "main": {
                        "model": "demo-model",
                        "enabled_tools": ["read_file"],
                    }
                },
            }
        )

        self.assertEqual(config.tool_config.enabled_tools, ["read_file"])
        self.assertEqual(config.agents_config["main"].max_step, 100)
        self.assertIsNone(config.agents_config["main"].provider)

    def test_config_from_dict_adds_default_agent_when_missing(self):
        config = config_from_dict({"system_config": {"default_agent": "main", "default_model": "demo-model"}})

        self.assertEqual(list(config.agents_config), ["main"])
        self.assertEqual(config.agents_config["main"].model, "demo-model")
        self.assertEqual(config.agents_config["main"].enabled_tools, available_internal_tool_names())
        self.assertEqual(config.tool_config.enabled_tools, available_internal_tool_names())

    def test_json_is_the_only_supported_config_format(self):
        config = Config()

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "config.yaml"

            with self.assertRaises(ValueError):
                save_config(config, path)

            path.write_text("{}", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)


if __name__ == "__main__":
    unittest.main()


