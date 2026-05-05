import os
from pathlib import Path
from typing import List, Optional

from pydantic import BaseModel


def _read_text(path: str, encoding: str) -> str:
    with open(path, "r", encoding=encoding, newline="") as file:
        return file.read()


def _write_text(path: str, content: str, encoding: str) -> None:
    with open(path, "w", encoding=encoding, newline="") as file:
        file.write(content)


def _physical_lines(text: str) -> list[str]:
    return text.splitlines(keepends=True)


def _strip_line_ending(line: str) -> str:
    return line.rstrip("\r\n")


def _detect_newline(text: str) -> str:
    if "\r\n" in text:
        return "\r\n"
    if "\n" in text:
        return "\n"
    if "\r" in text:
        return "\r"
    return os.linesep


def _normalize_newlines(text: str, newline: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", newline)


def _canonicalize_block(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.endswith("\n"):
        normalized = normalized[:-1]
    return normalized


def _validate_patch_range(start_line: int, end_line: int, total_lines: int) -> None:
    if start_line < 1:
        raise ValueError("start_line must be >= 1")
    if end_line < start_line - 1:
        raise ValueError("end_line must be >= start_line - 1")
    if start_line > total_lines + 1:
        raise ValueError("start_line is beyond the end of the file")
    if end_line > total_lines:
        raise ValueError("end_line is beyond the end of the file")


def read_file(
    path: str,
    start_line: int = 1,
    end_line: int | None = None,
    encoding: str = "utf-8",
) -> list[tuple[int, str]]:
    if start_line < 1:
        raise ValueError("start_line must be >= 1")
    if end_line is not None and end_line < start_line:
        raise ValueError("end_line must be >= start_line")

    file_text = _read_text(path, encoding)
    lines = _physical_lines(file_text)
    if end_line is None:
        end_line = len(lines)
    if start_line > len(lines):
        return []

    selected_lines = lines[start_line - 1:end_line]
    return [
        (line_number, _strip_line_ending(content))
        for line_number, content in enumerate(selected_lines, start=start_line)
    ]

class PatchHunk(BaseModel):
    start_line: int
    end_line: int
    new_text: str
    old_text: Optional[str] = None

def patch_file(
    path: str,
    hunks: List[PatchHunk],
    encoding: str = "utf-8",
) -> int:
    """
    按顺序将多个 patch hunk 应用到文件中。

    `start_line` / `end_line` 使用 1-based 且 `end_line` 为闭区间。
    当 `end_line == start_line - 1` 时表示插入到 `start_line` 之前。
    返回成功应用的 hunk 数量。
    """
    file_text = _read_text(path, encoding)
    preferred_newline = _detect_newline(file_text)
    lines = _physical_lines(file_text)

    for hunk in hunks:
        _validate_patch_range(hunk.start_line, hunk.end_line, len(lines))

        start_index = hunk.start_line - 1
        end_index = hunk.end_line
        original_block = "".join(lines[start_index:end_index])

        if hunk.old_text is not None and _canonicalize_block(original_block) != _canonicalize_block(hunk.old_text):
            raise ValueError(
                f"old_text does not match file content for lines {hunk.start_line}-{hunk.end_line}"
            )

        replacement_block = _normalize_newlines(hunk.new_text, preferred_newline)
        replacement_lines = _physical_lines(replacement_block)
        lines[start_index:end_index] = replacement_lines

    _write_text(path, "".join(lines), encoding)
    return len(hunks)

def insert_file(
        path: str,
        line: int,
        content: str,
        encoding: str = "utf-8",
) -> int:
    if line < 1:
        raise ValueError("line must be >= 1")
    return patch_file(
        path=path,
        hunks=[PatchHunk(start_line=line, end_line=line - 1, new_text=content)],
        encoding=encoding,
    )

def delete_file(path: str):
    Path(path).unlink()
    return path
