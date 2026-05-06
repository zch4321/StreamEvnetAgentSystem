from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Optional, TypeAlias

from domain import events
from infrstructure.event_bus import EventBus

logger = logging.getLogger(__name__)

EventSinkResult: TypeAlias = None | Awaitable[None]
EventSink: TypeAlias = Callable[[events.Event], EventSinkResult]


def _default_sink(event: events.Event) -> None:
    logger.info(
        "event=%s session_id=%s payload=%s",
        event.event_type.value,
        event.session_id,
        event.model_dump(exclude_none=True),
    )


async def _listen_for_events(queue: asyncio.Queue[events.Event], sink: EventSink) -> None:
    while True:
        event = await queue.get()
        if event.event_type == events.EventType.llm_chunk:
            continue
        result = sink(event)
        if inspect.isawaitable(result):
            await result


@dataclass
class EventLoggerHandle:
    event_bus: EventBus
    queue: asyncio.Queue[events.Event]
    task: asyncio.Task[None]
    event_type: Optional[events.EventType] = None

    async def stop(self) -> None:
        self.event_bus.unsubscribe(self.queue, self.event_type)
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task


def log_all_event(
    event_bus: EventBus,
    *,
    sink: Optional[EventSink] = None,
    event_type: Optional[events.EventType] = None,
    queue_maxsize: int = 100,
) -> EventLoggerHandle:
    """Subscribe to events and log them from a background task.

    Args:
        event_bus: Event bus to subscribe to.
        sink: Optional callback invoked for every received event. Defaults to the module logger.
        event_type: Optional event type filter. If omitted, all events are logged.
        queue_maxsize: Maximum buffered events before publishers start waiting.
    """
    queue: asyncio.Queue[events.Event] = asyncio.Queue(maxsize=queue_maxsize)
    event_bus.subscribe(queue, event_type)

    loop = asyncio.get_running_loop()
    task = loop.create_task(
        _listen_for_events(queue, sink or _default_sink),
        name=f"event-logger:{event_type.value if event_type else 'all'}",
    )
    return EventLoggerHandle(event_bus=event_bus, queue=queue, task=task, event_type=event_type)
