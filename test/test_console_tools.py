import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

from domain.domain import ToolCallContext
from tools.console_tools import (
    execute_command,
    read_process_output,
    send_input_to_process,
    terminate_process,
)


def _python_command(script_path: Path) -> str:
    if os.name == 'nt':
        return f'& "{sys.executable}" -u "{script_path}"'
    return f'"{sys.executable}" -u "{script_path}"'


class ConsoleToolsTests(unittest.TestCase):
    def _make_script(self, directory: str, name: str, content: str) -> Path:
        path = Path(directory) / name
        path.write_text(textwrap.dedent(content), encoding='utf-8', newline='')
        return path

    def _read_until(self, process_id: int, predicate, timeout: float = 3.0):
        deadline = time.monotonic() + timeout
        snapshots = []
        while time.monotonic() < deadline:
            result = read_process_output(process_id, wait_timeout=0.2)
            snapshots.append(result)
            if predicate(result, snapshots):
                return result, snapshots
            if not result.running and result.exit_code is not None:
                return result, snapshots
        self.fail(f'timed out waiting for process {process_id}')

    def _wait_for_exit(self, process_id: int, timeout: float = 3.0):
        result, _ = self._read_until(process_id, lambda current, _: not current.running, timeout=timeout)
        return result

    def test_execute_and_read_output_returns_incremental_stdout_and_stderr(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            script = self._make_script(
                temp_dir,
                'stream_script.py',
                '''
                import sys
                import time

                print('hello', flush=True)
                sys.stderr.write('warn\\n')
                sys.stderr.flush()
                time.sleep(0.4)
                print('world', flush=True)
                ''',
            )

            started = execute_command(_python_command(script), cwd=temp_dir, reason='test stream output')

            self.assertTrue(started.ok)
            self.assertIsNotNone(started.process_id)

            try:
                first, _ = self._read_until(
                    started.process_id,
                    lambda result, _: 'hello' in result.stdout and 'warn' in result.stderr,
                )
                second, _ = self._read_until(
                    started.process_id,
                    lambda result, _: 'world' in result.stdout,
                )
                finished = self._wait_for_exit(started.process_id)

                self.assertIn('hello', first.stdout)
                self.assertIn('warn', first.stderr)
                self.assertIn('world', second.stdout)
                self.assertFalse(finished.running)
                self.assertEqual(finished.exit_code, 0)
            finally:
                terminate_process(started.process_id)

    def test_interactive_prompt_can_be_detected_and_answered(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            script = self._make_script(
                temp_dir,
                'interactive_script.py',
                '''
                import sys

                sys.stdout.write('Proceed? [Y/n] ')
                sys.stdout.flush()
                answer = sys.stdin.readline().strip()
                print(f'received:{answer}', flush=True)
                ''',
            )

            started = execute_command(_python_command(script), cwd=temp_dir, reason='test prompt')
            self.assertTrue(started.ok)
            self.assertIsNotNone(started.process_id)

            try:
                prompt_result, _ = self._read_until(
                    started.process_id,
                    lambda result, _: result.awaiting_input or '[Y/n]' in result.stdout,
                )

                self.assertTrue(prompt_result.awaiting_input)
                self.assertIn('[Y/n]', prompt_result.prompt or prompt_result.stdout)

                sent = send_input_to_process(started.process_id, 'Y\n')
                self.assertTrue(sent.ok)
                self.assertEqual(sent.bytes_written, 2)

                final_result, _ = self._read_until(
                    started.process_id,
                    lambda result, _: 'received:Y' in result.stdout,
                )
                finished = self._wait_for_exit(started.process_id)

                self.assertIn('received:Y', final_result.stdout)
                self.assertFalse(finished.running)
                self.assertEqual(finished.exit_code, 0)
            finally:
                terminate_process(started.process_id)

    def test_terminate_process_stops_running_process(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            script = self._make_script(
                temp_dir,
                'sleep_script.py',
                '''
                import time

                time.sleep(30)
                ''',
            )

            started = execute_command(_python_command(script), cwd=temp_dir, reason='test termination')
            self.assertTrue(started.ok)
            self.assertIsNotNone(started.process_id)

            terminated = terminate_process(started.process_id)
            self.assertTrue(terminated.ok)
            self.assertTrue(terminated.terminated)
            self.assertIsNotNone(terminated.exit_code)

            result = read_process_output(started.process_id, wait_timeout=0.2)
            self.assertFalse(result.running)
            self.assertIsNotNone(result.exit_code)

    def test_unknown_process_id_returns_structured_error(self):
        result = read_process_output(999999, wait_timeout=0)

        self.assertFalse(result.ok)
        self.assertIn('unknown process_id', result.error or '')

    def test_execute_command_resolves_relative_cwd_against_workspace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / 'workspace'
            nested = workspace / 'nested'
            nested.mkdir(parents=True)
            script = self._make_script(
                nested,
                'cwd_script.py',
                '''
                import os

                print(os.getcwd(), flush=True)
                ''',
            )

            started = execute_command(
                _python_command(script),
                cwd='nested',
                _tool_call_context=ToolCallContext(session_id='s1', workspace=str(workspace)),
                reason='test workspace cwd',
            )

            self.assertTrue(started.ok)
            self.assertEqual(started.cwd, str(nested))

            try:
                result, snapshots = self._read_until(
                    started.process_id,
                    lambda current, seen: any(snapshot.stdout.strip() for snapshot in seen),
                )
                combined_stdout = ''.join(snapshot.stdout for snapshot in snapshots).strip()
                self.assertTrue(os.path.samefile(combined_stdout, str(nested)))
            finally:
                terminate_process(started.process_id)


if __name__ == '__main__':
    unittest.main()


