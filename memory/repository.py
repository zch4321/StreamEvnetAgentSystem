from __future__ import annotations

from typing import Protocol

from memory.models import MemoryEntry, SubTag, TopTag


class MemoryRepository(Protocol):
    def save(self, memory_entry: MemoryEntry) -> MemoryEntry:
        """Save a memory entry."""
        ...

    def get(self, id: str) -> MemoryEntry | None:
        """Get a memory entry by id."""
        ...

    def get_by_dedupe_key(self, dedupe_key: str) -> MemoryEntry | None:
        ...

    def list_top_tags(self) -> list[TopTag]:
        ...

    def list_sub_tags(self, top_tag: str | TopTag) -> list[SubTag]:
        ...

    def add_top_tag(self, name: str, description: str) -> TopTag:
        ...

    def add_sub_tag(self, name: str, top_tag: str | TopTag, description: str) -> SubTag:
        ...

    def update_top_tag(self, name: str, description: str) -> TopTag:
        ...

    def update_sub_tag(self, name: str, top_tag: str | TopTag, description: str) -> SubTag:
        ...

    def delete_top_tag(self, name: str):
        ...

    def delete_sub_tag(self, name: str, top_tag: str | TopTag):
        ...

    def add_memory(self, memory_entry: MemoryEntry) -> MemoryEntry:
        ...

    def update_memory(self, memory_entry: MemoryEntry) -> MemoryEntry:
        ...

    def list_memory(
        self,
        top_tag: TopTag | str | None = None,
        sub_tags: SubTag | str | list[SubTag | str] | None = None,
        limit: int = 20,
        offset: int = 0,
        status: str = "active",
    ) -> list[MemoryEntry]:
        ...

    def list_memories(
        self,
        top_tag: TopTag | str | None = None,
        sub_tags: SubTag | str | list[SubTag | str] | None = None,
        limit: int = 20,
        offset: int = 0,
        status: str = "active",
    ) -> list[MemoryEntry]:
        ...


# Backward-compatible protocol name.
MemoryBackend = MemoryRepository

