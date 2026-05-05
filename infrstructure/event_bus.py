from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from itertools import count
from typing import Awaitable, Callable, Dict, List, Optional, Set, TypeAlias, TypeVar, cast

from domain import events


EventT = TypeVar('EventT', bound=events.Event)
EventQueue: TypeAlias = asyncio.Queue[events.Event]
HookResult: TypeAlias = events.Event | Awaitable[events.Event]
HookHandler: TypeAlias = Callable[[events.Event], HookResult]


@dataclass(frozen=True)
class _HookRegistration:
    handler: HookHandler
    priority: int
    order: int


class EventBus:
    def __init__(self):
        self._all_listeners: Set[EventQueue] = set()
        self._listeners: Dict[events.EventType, Set[EventQueue]] = {
            event_type: set() for event_type in events.EventType
        }
        self._all_hooks: List[_HookRegistration] = []
        self._hooks: Dict[events.EventType, List[_HookRegistration]] = {
            event_type: [] for event_type in events.EventType
        }
        self._hook_order = count()

    def subscribe(self, queue: EventQueue, event_type: Optional[events.EventType] = None):
        if event_type is None:
            self._all_listeners.add(queue)
            return

        self._listeners[event_type].add(queue)

    def unsubscribe(self, queue: EventQueue, event_type: Optional[events.EventType] = None):
        if event_type is None:
            self._all_listeners.discard(queue)
            return

        self._listeners[event_type].discard(queue)

    def hook(
        self,
        event_type: Optional[events.EventType],
        handler: HookHandler,
        priority: int = 50
    ):
        if not 0 <= priority <= 100:
            raise ValueError('priority must be between 0 and 100')

        registration = _HookRegistration(
            handler=handler,
            priority=priority,
            order=next(self._hook_order),
        )

        if event_type is None:
            self._all_hooks.append(registration)
            self._all_hooks.sort(key=lambda item: (item.priority, item.order))
            return

        self._hooks[event_type].append(registration)
        self._hooks[event_type].sort(key=lambda item: (item.priority, item.order))

    def unhook(self, event_type: Optional[events.EventType], handler: HookHandler):
        if event_type is None:
            self._all_hooks = [item for item in self._all_hooks if item.handler != handler]
            return

        self._hooks[event_type] = [
            item for item in self._hooks[event_type]
            if item.handler != handler
        ]

    def _get_hooks(self, event_type: events.EventType) -> List[_HookRegistration]:
        hooks = [*self._all_hooks, *self._hooks[event_type]]
        hooks.sort(key=lambda item: (item.priority, item.order))
        return hooks

    async def _call_hook(self, handler: HookHandler, event: EventT) -> EventT:
        result = handler(event)
        if inspect.isawaitable(result):
            result = await result

        if not isinstance(result, events.Event):
            raise TypeError('hook handler must return an Event instance')

        if not isinstance(result, type(event)):
            raise TypeError('hook handler must return the same event type it received')

        return cast(EventT, result)

    async def _apply_hooks(self, event: EventT) -> EventT:
        current_event = event
        for item in self._get_hooks(event.event_type):
            current_event = await self._call_hook(item.handler, current_event)
        return current_event

    async def _publish_to_listeners(self, event: events.Event):
        targets = set(self._all_listeners)
        targets.update(self._listeners[event.event_type])
        if not targets:
            return

        await asyncio.gather(*(queue.put(event) for queue in targets))

    async def publish(self, event: EventT) -> EventT:
        event = await self._apply_hooks(event)
        await self._publish_to_listeners(event)
        return event