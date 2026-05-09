import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from api import cli
from infrstructure.config_file import save_config


class FakeEventLogger:
    async def stop(self):
        return None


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
            save_config({}, config_path)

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
            save_config({}, config_path)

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
            save_config({}, config_path)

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


if __name__ == "__main__":
    unittest.main()