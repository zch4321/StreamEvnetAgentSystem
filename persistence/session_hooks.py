from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from domain import events
from infrstructure.event_bus import EventBus
from persistence.session_repository import SqliteSessionRepository

SessionPersistenceHook = Callable[[events.Event], events.Event]


@dataclass(frozen=True)
class SessionPersistenceHooksHandle:
    bus: EventBus
    repository: SqliteSessionRepository
    on_session_start: SessionPersistenceHook
    on_turn_end: SessionPersistenceHook
    on_session_close: SessionPersistenceHook

    def unregister(self) -> None:
        self.bus.unhook(events.EventType.session_start, self.on_session_start)
        self.bus.unhook(events.EventType.turn_end, self.on_turn_end)
        self.bus.unhook(events.EventType.session_close, self.on_session_close)


def register_session_persistence_hooks(
    bus: EventBus,
    repository: SqliteSessionRepository,
    *,
    priority: int = 90,
) -> SessionPersistenceHooksHandle:
    """Persist session snapshots through the existing event bus lifecycle."""

    def on_session_start(event: events.Event) -> events.Event:
        if isinstance(event, events.SessionStartEvent):
            repository.save(event.session, status="active")
        return event

    def on_turn_end(event: events.Event) -> events.Event:
        if isinstance(event, events.TurnEndEvent):
            repository.save(event.session, status="active")
        return event

    def on_session_close(event: events.Event) -> events.Event:
        if isinstance(event, events.SessionCloseEvent):
            repository.save(event.session, status="closed")
        return event

    bus.hook(events.EventType.session_start, on_session_start, priority=priority)
    bus.hook(events.EventType.turn_end, on_turn_end, priority=priority)
    bus.hook(events.EventType.session_close, on_session_close, priority=priority)
    return SessionPersistenceHooksHandle(
        bus=bus,
        repository=repository,
        on_session_start=on_session_start,
        on_turn_end=on_turn_end,
        on_session_close=on_session_close,
    )


