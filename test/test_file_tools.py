import tempfile
import unittest
from pathlib import Path

from domain.domain import ToolCallContext
from tools.file_tools import PatchHunk, delete_file, insert_file, list_files, patch_file, read_file


def _write_raw(path: Path, content: str) -> None:
    with open(path, 'w', encoding='utf-8', newline='') as file:
        file.write(content)


def _read_raw(path: Path) -> str:
    with open(path, 'r', encoding='utf-8', newline='') as file:
        return file.read()


class FileToolsTests(unittest.TestCase):
    def test_read_file_returns_numbered_lines_without_line_endings(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'sample.txt'
            _write_raw(path, 'alpha\nbeta\n\ngamma')

            result = read_file(str(path), start_line=2, end_line=4)

            self.assertEqual(result, [(2, 'beta'), (3, ''), (4, 'gamma')])

    def test_read_file_resolves_relative_path_against_workspace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'sample.txt'
            _write_raw(path, 'alpha\nbeta\n')
            context = ToolCallContext(session_id='s1', workspace=temp_dir)

            result = read_file('sample.txt', _tool_call_context=context)

            self.assertEqual(result, [(1, 'alpha'), (2, 'beta')])

    def test_patch_file_applies_hunks_sequentially_and_preserves_existing_newline_style(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'sample.txt'
            _write_raw(path, 'a\r\nb\r\nc\r\n')

            applied = patch_file(
                str(path),
                [
                    PatchHunk(start_line=2, end_line=2, new_text='B1\nB2\n', old_text='b'),
                    PatchHunk(start_line=4, end_line=4, new_text='C2\n', old_text='c'),
                ],
            )

            self.assertEqual(applied, 2)
            self.assertEqual(_read_raw(path), 'a\r\nB1\r\nB2\r\nC2\r\n')

    def test_patch_file_rejects_old_text_mismatch(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'sample.txt'
            _write_raw(path, 'hello\nworld\n')

            with self.assertRaises(ValueError):
                patch_file(
                    str(path),
                    [PatchHunk(start_line=2, end_line=2, new_text='planet\n', old_text='WORLD')],
                )

    def test_insert_file_inserts_before_target_line_and_supports_append(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'sample.txt'
            _write_raw(path, 'a\nb\n')

            insert_file(str(path), 2, 'between\n')
            insert_file(str(path), 4, 'tail')

            self.assertEqual(_read_raw(path), 'a\nbetween\nb\ntail')

    def test_delete_file_removes_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'sample.txt'
            _write_raw(path, 'content')

            returned = delete_file(str(path))

            self.assertEqual(returned, str(path))
            self.assertFalse(path.exists())

    def test_list_files_returns_sorted_entries_and_marks_directories(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / 'b_dir').mkdir()
            (root / 'a.txt').write_text('alpha', encoding='utf-8', newline='')
            (root / 'b_dir' / 'child.txt').write_text('beta', encoding='utf-8', newline='')
            (root / 'z_dir').mkdir()

            result = list_files(str(root))

            self.assertEqual(result, ['a.txt', 'b_dir/', 'z_dir/'])

    def test_list_files_can_recurse_with_relative_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / 'nested').mkdir()
            (root / 'nested' / 'deeper').mkdir()
            (root / 'nested' / 'deeper' / 'file.txt').write_text('x', encoding='utf-8', newline='')

            result = list_files(str(root), recursive=True)

            self.assertEqual(result, ['nested/', 'nested/deeper/', 'nested/deeper/file.txt'])

    def test_list_files_resolves_relative_path_against_workspace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / 'nested').mkdir()
            (root / 'nested' / 'file.txt').write_text('x', encoding='utf-8', newline='')
            context = ToolCallContext(session_id='s1', workspace=temp_dir)

            result = list_files('nested', _tool_call_context=context)

            self.assertEqual(result, ['file.txt'])


if __name__ == '__main__':
    unittest.main()



