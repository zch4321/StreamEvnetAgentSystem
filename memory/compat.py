"""Backward-compatible aliases for pre-refactor memory APIs."""

from __future__ import annotations

from infrstructure.event_bus import EventBus
from memory.bootstrap import active_memory_runtime, attach_memory_to_bus, build_memory_service
from memory.policy import LLMClientLike, MemoryAgent, MemoryPolicy
from memory.repository import MemoryBackend, MemoryRepository
from memory.service import LLMManagedMemory, MemoryService
from memory.sqlite_repository import SqliteBackend, SqliteMemoryRepository
from memory.tools import MemoryFunctions, MemoryTools


async def register_memory_interceptor(main_bus: EventBus):
    """Backward-compatible no-op kept for older callers; prefer attach_memory_to_bus."""
    return main_bus


__all__ = [
    "MemoryService",
    "LLMManagedMemory",
    "MemoryPolicy",
    "MemoryAgent",
    "LLMClientLike",
    "MemoryRepository",
    "MemoryBackend",
    "SqliteMemoryRepository",
    "SqliteBackend",
    "MemoryTools",
    "MemoryFunctions",
    "build_memory_service",
    "attach_memory_to_bus",
    "active_memory_runtime",
    "register_memory_interceptor",
]

