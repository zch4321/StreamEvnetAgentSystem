"""Wire ``MemoryService`` and ``MemoryAgent`` into the main agent's ``EventBus``.

The integration deliberately follows the design captured in
``memory/README.md``:

- ``user_prompt`` -> remember the latest user prompt per session.
- ``turn_start`` -> ask the memory agent whether to recall, run the rule-based
  recall, and inject a *weak-semantic* ``system`` message before the upcoming
  user message is appended by ``Agent``.
- ``turn_end`` -> extract the just-finished turn excerpt and enqueue a memory
  write task; the background worker / ``aflush`` decides whether to persist.
- ``session_close`` -> flush the queue when configured.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Callable

from domain.events import (
    EventType,
    SessionCloseEvent,
    TurnEndEvent,
    TurnStartEvent,
    UserPromptEvent,
)
from infrstructure.event_bus import EventBus
from memory.service import MemoryService


logger = logging.getLogger(__name__)


def _preview_text(value: str, *, limit: int = 160) -> str:
    text = (value or "").replace("\r", " ").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3]}..."


@dataclass
class MemoryHooksHandle:
    bus: EventBus
    hooks: list[tuple[EventType, Callable]] = field(default_factory=list)
    pending_prompts: dict[str, str] = field(default_factory=dict)

    def unregister(self) -> None:
        for event_type, handler in self.hooks:
            self.bus.unhook(event_type, handler)
        self.hooks.clear()


def register_memory_hooks(
    bus: EventBus,
    service: MemoryService,
    *,
    priority: int = 80,
    excerpt_max_messages: int = 8,
) -> MemoryHooksHandle:
    """Register the V1 memory hooks on ``bus``.

    Args:
        bus: The agent's main event bus.
        service: A ``MemoryService`` (with or without an attached agent).
        priority: Hook priority forwarded to ``EventBus.hook``.
        excerpt_max_messages: How many trailing messages from the just-ended
            turn are forwarded to the memory write queue.
    """
    handle = MemoryHooksHandle(bus=bus)

    async def on_user_prompt(event: UserPromptEvent) -> UserPromptEvent:
        handle.pending_prompts[event.session_id] = event.user_prompt
        return event

    async def on_turn_start(event: TurnStartEvent) -> TurnStartEvent:
        user_prompt = handle.pending_prompts.pop(event.session_id, None)
        if not user_prompt:
            return event
        try:
            recall_result = await service.arecall_for_prompt(
                user_prompt, session_id=event.session_id,
            )
        except Exception as exc:
            logger.exception("memory recall failed: %s", exc)
            return event

        logger.info(
            "memory integration recall session_id=%s should_recall=%s recalled=%s top_tags=%s reason=%s",
            event.session_id,
            recall_result.decision.should_recall if recall_result.decision is not None else None,
            len(recall_result.memories),
            recall_result.decision.top_tags if recall_result.decision is not None else [],
            recall_result.decision.reason if recall_result.decision is not None else "",
        )

        weak_message = service.build_weak_system_message(recall_result)
        if weak_message is None:
            return event

        logger.info(
            "memory integration inject_weak_message session_id=%s preview=%s",
            event.session_id,
            _preview_text(weak_message.content),
        )

        new_session = event.session.model_copy(deep=True)
        new_session.messages = list(new_session.messages) + [weak_message]
        return event.model_copy(update={"session": new_session})

    async def on_turn_end(event: TurnEndEvent) -> TurnEndEvent:
        excerpt = MemoryService.extract_turn_excerpt(
            event.session, max_messages=excerpt_max_messages,
        )
        if excerpt.strip():
            logger.info(
                "memory integration enqueue_write session_id=%s excerpt_len=%s excerpt=%s",
                event.session_id,
                len(excerpt),
                _preview_text(excerpt),
            )
            service.enqueue_write(
                content=excerpt,
                source_session_id=event.session_id,
                source_turn_range=f"last_{excerpt_max_messages}_messages",
            )
        return event

    async def on_session_close(event: SessionCloseEvent) -> SessionCloseEvent:
        if not service.config.memory_flush_on_session_close:
            return event
        try:
            await service.aflush(limit=service.config.memory_write_queue_size)
        except Exception as exc:
            logger.exception("memory flush on session_close failed: %s", exc)
        return event

    bus.hook(EventType.user_prompt, on_user_prompt, priority=priority)
    bus.hook(EventType.turn_start, on_turn_start, priority=priority)
    bus.hook(EventType.turn_end, on_turn_end, priority=priority)
    bus.hook(EventType.session_close, on_session_close, priority=priority)
    handle.hooks.extend([
        (EventType.user_prompt, on_user_prompt),
        (EventType.turn_start, on_turn_start),
        (EventType.turn_end, on_turn_end),
        (EventType.session_close, on_session_close),
    ])

    return handle


