"""Bootstrap helpers for the memory subsystem."""

from __future__ import annotations

from typing import Any, cast

from infrstructure.config import MemoryConfig
from infrstructure.event_bus import EventBus
from memory.hooks import MemoryHooksHandle, register_memory_hooks
from memory.policy import LLMClientLike, MemoryPolicy
from memory.service import MemoryService
from memory.sqlite_repository import SqliteMemoryRepository


def build_memory_service(
    memory_config: MemoryConfig,
    db_path: str = "memory_workspace/memory.sqlite3",
    *,
    llm_client: LLMClientLike | None = None,
) -> MemoryService:
    """Create a fully wired ``MemoryService`` with optional LLM policy."""
    repository = SqliteMemoryRepository(db_path, memory_config)
    agent = MemoryPolicy(llm_client, memory_config) if llm_client is not None else None
    return MemoryService(repository, memory_config, agent=cast(Any, agent))


def attach_memory_to_bus(
    bus: EventBus,
    service: MemoryService,
    *,
    excerpt_max_messages: int = 8,
    priority: int = 80,
) -> MemoryHooksHandle:
    """Register memory hooks on ``bus`` and return the handle for cleanup."""
    return register_memory_hooks(
        bus,
        service,
        excerpt_max_messages=excerpt_max_messages,
        priority=priority,
    )


def active_memory_runtime(
    memory_config: MemoryConfig,
    db_path: str = "memory_workspace/memory.sqlite3",
) -> MemoryService:
    """Backward-compatible builder without LLM policy."""
    return build_memory_service(memory_config, db_path)


