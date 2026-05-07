"""Bootstrap helpers for the memory subsystem."""

from __future__ import annotations

from infrstructure.config import MemoryConfig
from infrstructure.event_bus import EventBus
from memory.agent import LLMClientLike, MemoryAgent
from memory.backend import SqliteBackend
from memory.integration import MemoryHooksHandle, register_memory_hooks
from memory.service import MemoryService


def build_memory_service(
    memory_config: MemoryConfig,
    db_path: str = "memory_workspace/memory.sqlite3",
    *,
    llm_client: LLMClientLike | None = None,
) -> MemoryService:
    """Create a fully wired ``MemoryService`` with optional LLM agent."""
    backend = SqliteBackend(db_path, memory_config)
    agent = MemoryAgent(llm_client, memory_config) if llm_client is not None else None
    return MemoryService(backend, memory_config, agent=agent)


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


# ---------------------------------------------------------------- legacy

async def register_memory_interceptor(main_bus: EventBus):
    """Backward-compatible no-op kept for older callers; prefer
    :func:`attach_memory_to_bus`.
    """
    return main_bus


def active_memory_runtime(
    memory_config: MemoryConfig,
    db_path: str = "memory_workspace/memory.sqlite3",
) -> MemoryService:
    """Backward-compatible builder without LLM agent."""
    return build_memory_service(memory_config, db_path)
