from __future__ import annotations

import asyncio
import contextlib
import inspect
import json
import logging
from datetime import datetime, UTC
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional, TextIO, TypeAlias, cast

from domain import events
from infrstructure.config import EventLoggingConfig
from infrstructure.event_bus import EventBus
from infrstructure.logger import coerce_log_level

logger = logging.getLogger(__name__)

EventSinkResult: TypeAlias = None | Awaitable[None]
EventSink: TypeAlias = Callable[[events.Event], EventSinkResult]


def _preview_text(value: str | None, *, limit: int = 120) -> str:
    text = (value or "").replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3]}..."


def _preview_content(content: object) -> str:
    if isinstance(content, str):
        return _preview_text(content)
    if isinstance(content, list):
        return f"content_blocks={len(content)}"
    return _preview_text(str(content))


def _tool_call_arguments_preview(tool_call: object) -> str:
    arguments = getattr(getattr(tool_call, "function", None), "arguments", "")
    return _preview_text(value=str(arguments))


def _tool_result_preview(result_content: str | None) -> tuple[int, str]:
    text = result_content or ""
    return len(text), _preview_text(value=text)


def _session_summary(session: object) -> str:
    agent_name = getattr(session, "agent_name", "<unknown>")
    messages = getattr(session, "messages", [])
    run_token = getattr(session, "run_token", 0)
    return f"agent={agent_name} messages={len(messages)} run_token={run_token}"


def _summarize_event(event: events.Event) -> str:
    if isinstance(event, events.SessionStartEvent):
        return _session_summary(event.session)
    if isinstance(event, events.SessionCloseEvent):
        return _session_summary(event.session)
    if isinstance(event, events.UserPromptEvent):
        return f"prompt={_preview_text(event.user_prompt)}"
    if isinstance(event, events.TurnStartEvent):
        return _session_summary(event.session)
    if isinstance(event, events.TurnEndEvent):
        return _session_summary(event.session)
    if isinstance(event, events.LLMRequestEvent):
        model_name = event.llm_request.model or "<default>"
        message_count = len(event.llm_request.messages)
        tool_count = len(event.llm_request.tools)
        return (
            f"model={model_name} "
            f"messages={message_count} tools={tool_count}"
        )
    if isinstance(event, events.LLMResponseEvent):
        model_name = event.llm_response.model or "<unknown>"
        tool_count = len(event.llm_response.tool_calls)
        response_content = event.llm_response.content
        if isinstance(response_content, str):
            content_preview = _preview_text(response_content)
        elif isinstance(response_content, list):
            content_preview = f"content_blocks={len(response_content)}"
        else:
            content_preview = _preview_text(str(response_content))
        return (
            f"model={model_name} "
            f"tool_calls={tool_count} "
            f"content={content_preview}"
        )
    if isinstance(event, events.LLMChunkEvent):
        return f"chunks={len(event.stream_chunks)}"
    if isinstance(event, events.BeforeToolCallEvent):
        return (
            f"tool={event.tool_call.function.name} "
            f"tool_id={event.tool_call.id} "
            f"args={_tool_call_arguments_preview(event.tool_call)}"
        )
    if isinstance(event, events.AfterToolCallEvent):
        result_len, result_preview = _tool_result_preview(event.tool_call_result.content)
        return (
            f"tool={event.tool_call.function.name} "
            f"tool_id={event.tool_call.id} "
            f"result_len={result_len} "
            f"result={result_preview}"
        )
    return f"payload={event.model_dump(exclude_none=True)}"


def _build_default_sink(config: EventLoggingConfig) -> EventSink:
    def sink(event: events.Event) -> None:
        summary = _summarize_event(event)
        logger.log(
            coerce_log_level(config.get_level(event.event_type)),
            "event=%s session_id=%s %s",
            event.event_type.value,
            event.session_id,
            summary,
            extra={
                "event_type_name": event.event_type.value,
                "event_session_id": event.session_id,
            },
        )

    return sink


def _open_json_event_log(config: EventLoggingConfig) -> TextIO | None:
    json_file_config = config.json_file
    if not json_file_config.is_enabled():
        return None

    path_text = json_file_config.path
    assert path_text is not None
    path = Path(path_text)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if json_file_config.append else "w"
    return cast(TextIO, path.open(mode, encoding="utf-8", newline="\n"))


def _write_json_event_record(file_handle: TextIO, event: events.Event, config: EventLoggingConfig) -> None:
    record = {
        "logged_at": datetime.now(UTC).isoformat(),
        "event_type": event.event_type.value,
        "session_id": event.session_id,
        "log_level": config.get_level(event.event_type),
        "payload": event.model_dump(exclude_none=True),
    }
    file_handle.write(json.dumps(record, ensure_ascii=False, default=str))
    file_handle.write("\n")
    if config.json_file.flush_each_write:
        file_handle.flush()


async def _listen_for_events(
    queue: asyncio.Queue[events.Event],
    sink: EventSink,
    config: EventLoggingConfig,
    json_file_handle: TextIO | None = None,
) -> None:
    while True:
        event = await queue.get()
        if config.should_persist(event.event_type) and json_file_handle is not None:
            _write_json_event_record(json_file_handle, event, config)
        if config.should_log(event.event_type):
            result = sink(event)
            if inspect.isawaitable(result):
                await result


@dataclass
class EventLoggerHandle:
    event_bus: EventBus
    queue: asyncio.Queue[events.Event]
    task: asyncio.Task[None]
    event_type: Optional[events.EventType] = None
    json_file_handle: TextIO | None = None

    async def stop(self) -> None:
        self.event_bus.unsubscribe(self.queue, self.event_type)
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        if self.json_file_handle is not None:
            self.json_file_handle.close()


def log_all_event(
    event_bus: EventBus,
    *,
    sink: Optional[EventSink] = None,
    event_type: Optional[events.EventType] = None,
    queue_maxsize: Optional[int] = None,
    config: Optional[EventLoggingConfig] = None,
) -> EventLoggerHandle:
    """Subscribe to events and log them from a background task.

    Args:
        event_bus: Event bus to subscribe to.
        sink: Optional callback invoked for every received event. Defaults to the module logger.
        event_type: Optional event type filter. If omitted, all events are logged.
        queue_maxsize: Maximum buffered events before publishers start waiting.
        config: Event logging policy used to filter events and choose log levels.
    """
    config = config or EventLoggingConfig()
    queue_size = queue_maxsize
    if queue_size is None:
        queue_size = config.queue_maxsize
    assert queue_size is not None
    queue: asyncio.Queue[events.Event] = asyncio.Queue(maxsize=queue_size)
    event_bus.subscribe(queue, event_type)
    json_file_handle = _open_json_event_log(config)

    loop = asyncio.get_running_loop()
    task = loop.create_task(
        _listen_for_events(queue, sink or _build_default_sink(config), config, json_file_handle),
        name=f"event-logger:{event_type.value if event_type else 'all'}",
    )
    return EventLoggerHandle(
        event_bus=event_bus,
        queue=queue,
        task=task,
        event_type=event_type,
        json_file_handle=json_file_handle,
    )
