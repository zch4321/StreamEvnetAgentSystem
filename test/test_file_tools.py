import tempfile
import unittest
from pathlib import Path

from tools.file_tools import PatchHunk, delete_file, insert_file, patch_file, read_file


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


if __name__ == '__main__':
    unittest.main()



