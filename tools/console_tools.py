from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from pydantic import BaseModel

from domain.domain import ToolCallContext

default_shell = "powershell.exe" if os.name == "nt" else "/bin/bash"


_PROMPT_PATTERNS = [
    re.compile(r"[^\r\n]*\[[Yy]/[Nn]]\s*$"),
    re.compile(r"[^\r\n]*\[[Nn]/[Yy]]\s*$"),
    re.compile(r"[^\r\n]*\([Yy]/[Nn]\)\s*$"),
    re.compile(r"[^\r\n]*(?:password|passphrase|token|otp)\s*:\s*$", re.IGNORECASE),
    re.compile(r"[^\r\n]*(?:continue|proceed|overwrite|confirm)[^\r\n]*\?\s*$", re.IGNORECASE),
    re.compile(r"[^\r\n]*press any key[^\r\n]*$", re.IGNORECASE),
]


@dataclass
class _ManagedProcess:
    process: subprocess.Popen[str]
    command: str
    shell: str
    cwd: str
    reason: Optional[str]
    stdout_buffer: str = ""
    stderr_buffer: str = ""
    stdout_offset: int = 0
    stderr_offset: int = 0
    started_at: float = field(default_factory=time.monotonic)
    last_activity_at: float = field(default_factory=time.monotonic)
    stdout_closed: bool = False
    stderr_closed: bool = False
    lock: threading.RLock = field(default_factory=threading.RLock)
    condition: threading.Condition = field(init=False)

    def __post_init__(self) -> None:
        self.condition = threading.Condition(self.lock)


_PROCESS_REGISTRY: dict[int, _ManagedProcess] = {}
_REGISTRY_LOCK = threading.RLock()


class ExecuteCommandResult(BaseModel):
    ok: bool
    process_id: Optional[int] = None
    command: str
    shell: str
    cwd: str
    running: bool = False
    reason: Optional[str] = None
    error: Optional[str] = None


class ReadProcessOutputResult(BaseModel):
    ok: bool
    process_id: int
    stdout: str = ""
    stderr: str = ""
    running: bool = False
    exit_code: Optional[int] = None
    awaiting_input: bool = False
    prompt: Optional[str] = None
    idle_seconds: float = 0.0
    error: Optional[str] = None


class SendInputResult(BaseModel):
    ok: bool
    process_id: int
    bytes_written: int = 0
    error: Optional[str] = None


class TerminateProcessResult(BaseModel):
    ok: bool
    process_id: int
    terminated: bool = False
    exit_code: Optional[int] = None
    error: Optional[str] = None


def _normalize_cwd(cwd: Optional[str], workspace: Optional[str] = None) -> str:
    if cwd is None:
        resolved = os.getcwd() if workspace is None else os.path.abspath(os.path.expanduser(workspace))
    else:
        expanded = os.path.expanduser(cwd)
        if workspace is not None and not os.path.isabs(expanded):
            resolved = os.path.abspath(os.path.join(os.path.expanduser(workspace), expanded))
        else:
            resolved = os.path.abspath(expanded)
    if not os.path.isdir(resolved):
        raise NotADirectoryError(f"cwd does not exist or is not a directory: {resolved}")
    return resolved


def _workspace_from_context(tool_call_context: Optional[ToolCallContext]) -> Optional[str]:
    if tool_call_context is None:
        return None
    return tool_call_context.workspace


def _build_shell_command(shell: str, command: str) -> list[str]:
    shell_name = os.path.basename(shell).lower()
    if os.name == "nt":
        if shell_name in {"powershell", "powershell.exe", "pwsh", "pwsh.exe"}:
            return [shell, "-NoLogo", "-NoProfile", "-Command", command]
        if shell_name in {"cmd", "cmd.exe"}:
            return [shell, "/d", "/c", command]
        return [shell, "-c", command]

    return [shell, "-lc", command]


def _lookup_process(process_id: int) -> Optional[_ManagedProcess]:
    with _REGISTRY_LOCK:
        return _PROCESS_REGISTRY.get(process_id)


def _register_process(state: _ManagedProcess) -> None:
    with _REGISTRY_LOCK:
        _PROCESS_REGISTRY[state.process.pid] = state


def _append_output(state: _ManagedProcess, stream_name: str, chunk: str) -> None:
    with state.condition:
        if stream_name == "stdout":
            state.stdout_buffer += chunk
        else:
            state.stderr_buffer += chunk
        state.last_activity_at = time.monotonic()
        state.condition.notify_all()


def _mark_stream_closed(state: _ManagedProcess, stream_name: str) -> None:
    with state.condition:
        if stream_name == "stdout":
            state.stdout_closed = True
        else:
            state.stderr_closed = True
        state.condition.notify_all()


def _stream_reader(state: _ManagedProcess, stream_name: str, stream) -> None:
    try:
        while True:
            chunk = stream.read(1)
            if chunk == "":
                break
            _append_output(state, stream_name, chunk)
    finally:
        _mark_stream_closed(state, stream_name)
        try:
            stream.close()
        except Exception:
            pass


def _start_reader_threads(state: _ManagedProcess) -> None:
    assert state.process.stdout is not None
    assert state.process.stderr is not None
    threading.Thread(
        target=_stream_reader,
        args=(state, "stdout", state.process.stdout),
        daemon=True,
    ).start()
    threading.Thread(
        target=_stream_reader,
        args=(state, "stderr", state.process.stderr),
        daemon=True,
    ).start()


def _extract_prompt_text(text: str) -> Optional[str]:
    tail = text[-256:]
    for pattern in _PROMPT_PATTERNS:
        match = pattern.search(tail)
        if match:
            return match.group(0).strip()
    return None


def _has_new_output(state: _ManagedProcess) -> bool:
    return len(state.stdout_buffer) > state.stdout_offset or len(state.stderr_buffer) > state.stderr_offset


def execute_command(
        command:str,
        shell: str = default_shell,
        cwd: Optional[str] = None,
        reason: Optional[str] = None,
        *,
        _tool_call_context: Optional[ToolCallContext] = None,
) -> ExecuteCommandResult:
    """Start a command as a managed background process and return its metadata.

    Args:
        command: Shell command to execute.
        shell: Shell executable used to run the command.
        cwd: Working directory for the new process. Defaults to the current directory.
        reason: Optional human-readable reason for starting the command.

    命令的 stdout/stderr 会被后台线程持续收集；调用方通过
    `read_process_output` 增量读取输出，通过 `send_input_to_process`
    向 stdin 写入交互输入。
    """
    workspace = _workspace_from_context(_tool_call_context)
    try:
        resolved_cwd = _normalize_cwd(cwd, workspace=workspace)
        process = subprocess.Popen(
            _build_shell_command(shell, command),
            cwd=resolved_cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except Exception as exc:
        return ExecuteCommandResult(
            ok=False,
            process_id=None,
            command=command,
            shell=shell,
            cwd=_normalize_cwd(cwd, workspace=workspace) if cwd is not None or workspace is not None else os.getcwd(),
            running=False,
            reason=reason,
            error=str(exc),
        )

    state = _ManagedProcess(
        process=process,
        command=command,
        shell=shell,
        cwd=resolved_cwd,
        reason=reason,
    )
    _register_process(state)
    _start_reader_threads(state)
    return ExecuteCommandResult(
        ok=True,
        process_id=process.pid,
        command=command,
        shell=shell,
        cwd=resolved_cwd,
        running=process.poll() is None,
        reason=reason,
        error=None,
    )


def read_process_output(
        process_id: int,
        wait_timeout: Optional[float] = None,
) -> ReadProcessOutputResult:
    """Read incremental stdout and stderr from a managed process.

    Args:
        process_id: Identifier returned by `execute_command`.
        wait_timeout: Maximum seconds to wait for more output before returning.

    - 只返回自上一次调用以来新增的 stdout/stderr。
    - `wait_timeout` 表示最多等待多久以获得更多输出或等进程结束。
    - 当命中常见交互提示且进程仍存活时，会返回 `awaiting_input=True`。
    """
    state = _lookup_process(process_id)
    if state is None:
        return ReadProcessOutputResult(
            ok=False,
            process_id=process_id,
            running=False,
            error=f"unknown process_id: {process_id}",
        )

    deadline = None if wait_timeout is None else time.monotonic() + max(wait_timeout, 0.0)
    with state.condition:
        while not _has_new_output(state) and state.process.poll() is None:
            if deadline is None:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            state.condition.wait(timeout=remaining)

        if _has_new_output(state) and deadline is not None:
            last_size = (len(state.stdout_buffer), len(state.stderr_buffer))
            quiet_deadline = min(deadline, time.monotonic() + 0.03)
            while state.process.poll() is None:
                remaining = quiet_deadline - time.monotonic()
                if remaining <= 0:
                    break
                state.condition.wait(timeout=remaining)
                current_size = (len(state.stdout_buffer), len(state.stderr_buffer))
                if current_size != last_size:
                    last_size = current_size
                    quiet_deadline = min(deadline, time.monotonic() + 0.03)

        stdout = state.stdout_buffer[state.stdout_offset:]
        stderr = state.stderr_buffer[state.stderr_offset:]
        state.stdout_offset = len(state.stdout_buffer)
        state.stderr_offset = len(state.stderr_buffer)
        exit_code = state.process.poll()
        running = exit_code is None
        idle_seconds = max(0.0, time.monotonic() - state.last_activity_at)
        combined_text = state.stderr_buffer + "\n" + state.stdout_buffer
        prompt = _extract_prompt_text(combined_text.rstrip("\r\n"))
        awaiting_input = running and prompt is not None and (
            idle_seconds >= 0.05 or not combined_text.endswith(("\n", "\r"))
        )

    return ReadProcessOutputResult(
        ok=True,
        process_id=process_id,
        stdout=stdout,
        stderr=stderr,
        running=running,
        exit_code=exit_code,
        awaiting_input=awaiting_input,
        prompt=prompt if awaiting_input else None,
        idle_seconds=idle_seconds,
        error=None,
    )


def send_input_to_process(
        process_id: int,
        input_str: str,
) -> SendInputResult:
    """Send input text to the stdin of a managed process.

    Args:
        process_id: Identifier returned by `execute_command`.
        input_str: Text to write to the process stdin.

    调用方需要自行决定是否附带换行，例如对 `[Y/n]` 一般应传入 `"Y\n"`。
    """
    state = _lookup_process(process_id)
    if state is None:
        return SendInputResult(ok=False, process_id=process_id, error=f"unknown process_id: {process_id}")

    if state.process.poll() is not None:
        return SendInputResult(ok=False, process_id=process_id, error="process already exited")

    try:
        if state.process.stdin is None:
            raise BrokenPipeError("process stdin is not available")
        state.process.stdin.write(input_str)
        state.process.stdin.flush()
    except Exception as exc:
        return SendInputResult(ok=False, process_id=process_id, error=str(exc))

    with state.condition:
        state.last_activity_at = time.monotonic()
        state.condition.notify_all()

    return SendInputResult(ok=True, process_id=process_id, bytes_written=len(input_str), error=None)


def terminate_process(
        process_id: int,
) -> TerminateProcessResult:
    """Terminate a managed process, escalating to kill if needed.

    Args:
        process_id: Identifier returned by `execute_command`.

    先尝试温和终止；若短时间内未退出，则升级为 kill。
    """
    state = _lookup_process(process_id)
    if state is None:
        return TerminateProcessResult(ok=False, process_id=process_id, error=f"unknown process_id: {process_id}")

    exit_code = state.process.poll()
    if exit_code is not None:
        return TerminateProcessResult(
            ok=True,
            process_id=process_id,
            terminated=False,
            exit_code=exit_code,
            error=None,
        )

    try:
        state.process.terminate()
        try:
            exit_code = state.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            state.process.kill()
            exit_code = state.process.wait(timeout=2)
    except Exception as exc:
        return TerminateProcessResult(ok=False, process_id=process_id, error=str(exc))

    with state.condition:
        state.condition.notify_all()

    return TerminateProcessResult(
        ok=True,
        process_id=process_id,
        terminated=True,
        exit_code=exit_code,
        error=None,
    )
