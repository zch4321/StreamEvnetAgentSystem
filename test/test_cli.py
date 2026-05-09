import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import cli
from infrstructure.config import SystemConfig
from infrstructure.config_file import load_config, save_config
from tools.tool_manager import available_internal_tool_names


class FakeEventLogger:
    async def stop(self):
        return None


class FakeHttpResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class CliTests(unittest.TestCase):
    def run_in_directory(self, path: str, callback):
        cwd = os.getcwd()
        os.chdir(path)
        try:
            return callback()
        finally:
            os.chdir(cwd)

    def test_list_sessions_starts_event_logging_by_default(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            save_config({"system_config": {"system_workspace": str(Path(temp_dir) / "system")}}, config_path)

            with patch.object(cli, "log_all_event") as log_all_event:
                log_all_event.return_value = FakeEventLogger()
                exit_code = self.run_in_directory(
                    temp_dir,
                    lambda: cli.main(["--config", str(config_path), "--list-sessions"]),
                )

        self.assertEqual(exit_code, 0)
        self.assertEqual(log_all_event.call_count, 1)

    def test_no_events_disables_cli_event_logging(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            save_config({"system_config": {"system_workspace": str(Path(temp_dir) / "system")}}, config_path)

            with patch.object(cli, "log_all_event") as log_all_event:
                exit_code = self.run_in_directory(
                    temp_dir,
                    lambda: cli.main(["--config", str(config_path), "--list-sessions", "--no-events"]),
                )

        self.assertEqual(exit_code, 0)
        self.assertEqual(log_all_event.call_count, 0)

    def test_default_cli_logging_creates_log_files(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            save_config({"system_config": {"system_workspace": str(Path(temp_dir) / "system")}}, config_path)

            with patch("sys.stdout", new=io.StringIO()):
                exit_code = self.run_in_directory(
                    temp_dir,
                    lambda: cli.main(["--config", str(config_path), "--list-sessions"]),
                )

            app_log_path = Path(temp_dir) / ".log" / "app.log"
            event_log_path = Path(temp_dir) / ".log" / "events.jsonl"
            self.assertEqual(exit_code, 0)
            self.assertTrue(app_log_path.exists())
            self.assertTrue(event_log_path.exists())
            records = [
                json.loads(line)
                for line in event_log_path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
            self.assertEqual(records, [])

    def test_missing_config_starts_interactive_creation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            answers = iter([
                "default",
                "https://example.test/v1",
                "secret",
                "demo-model",
                "demo-model",
                str(Path(temp_dir) / "system"),
            ])

            with patch.object(cli, "discover_models_from_base_url", return_value=[]):
                with patch("sys.stdout", new=io.StringIO()):
                    config = cli.create_config_interactively(config_path, input_fn=lambda _prompt: next(answers))

            loaded = load_config(config_path)

            self.assertEqual(config.providers_config["default"].models, ["demo-model"])
            self.assertEqual(list(config.agents_config), ["default_agent"])
            self.assertTrue(config_path.exists())
            self.assertTrue((Path(temp_dir) / "system" / SystemConfig().system_prompt_file_name).exists())
            self.assertEqual(list(loaded.agents_config), ["default_agent"])
            self.assertEqual(loaded.agents_config["default_agent"].enabled_tools, available_internal_tool_names())

    def test_interactive_config_uses_detected_models_from_base_url(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            answers = iter([
                "default",
                "https://example.test/v1",
                "secret",
                "model-b",
                str(Path(temp_dir) / "system"),
            ])

            with patch.object(cli, "discover_models_from_base_url", return_value=["model-a", "model-b"]):
                with patch("sys.stdout", new=io.StringIO()) as output:
                    config = cli.create_config_interactively(config_path, input_fn=lambda _prompt: next(answers))

            self.assertEqual(config.providers_config["default"].models, ["model-a", "model-b"])
            self.assertEqual(config.system_config.default_model, "model-b")
            self.assertIn("Detected 2 models from provider endpoint.", output.getvalue())

    def test_discover_models_prefers_direct_models_endpoint(self):
        with patch.object(cli.httpx, "get", return_value=FakeHttpResponse(200, {"data": [{"id": "model-a"}, {"id": "model-b"}]})) as http_get:
            with patch.object(cli.litellm, "get_valid_models") as get_valid_models:
                models = cli.discover_models_from_base_url("https://example.test/v1", "secret")

        self.assertEqual(models, ["model-a", "model-b"])
        http_get.assert_called_once_with(
            "https://example.test/v1/models",
            headers={"Authorization": "Bearer secret"},
            timeout=10.0,
        )
        self.assertEqual(get_valid_models.call_count, 0)

    def test_discover_models_falls_back_to_litellm_when_models_endpoint_fails(self):
        with patch.object(cli.httpx, "get", side_effect=RuntimeError("boom")):
            with patch.object(cli.litellm, "get_valid_models", return_value=["model-a"]) as get_valid_models:
                models = cli.discover_models_from_base_url("https://example.test/v1", "secret")

        self.assertEqual(models, ["model-a"])
        get_valid_models.assert_called_once_with(
            check_provider_endpoint=True,
            custom_llm_provider="openai",
            api_base="https://example.test/v1",
            api_key="secret",
        )

    def test_existing_config_without_agents_is_rewritten_with_default_agent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.json"
            config_path.write_text(
                json.dumps({
                    "system_config": {
                        "default_agent": "main",
                        "default_model": "demo-model",
                        "system_workspace": str(Path(temp_dir) / "system"),
                    },
                    "providers_config": {
                        "default": {
                            "base_url": "https://example.test/v1",
                            "api_key": "secret",
                            "models": ["demo-model"],
                        }
                    },
                    "agents_config": {},
                }),
                encoding="utf-8",
            )

            config = cli.load_or_create_config(config_path)
            payload = json.loads(config_path.read_text(encoding="utf-8"))

        self.assertEqual(list(config.agents_config), ["main"])
        self.assertEqual(list(payload["agents_config"]), ["main"])
        self.assertEqual(payload["agents_config"]["main"]["enabled_tools"], available_internal_tool_names())


if __name__ == "__main__":
    unittest.main()