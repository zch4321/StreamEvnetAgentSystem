"""Tool-callable wrappers around ``MemoryService``."""

from __future__ import annotations

from typing import Any, cast

from memory.service import MemoryService


class MemoryTools:
    """Tool-facing facade over a ``MemoryService`` instance."""

    def __init__(self, service: MemoryService):
        self.service = service

    def add_memory(
        self,
        content: str,
        summary: str | None = None,
        top_tag: str | None = None,
        sub_tags: list[str] | None = None,
        _tool_call_context=None,
    ) -> dict:
        """Enqueue a candidate memory write task and return immediately."""
        result = self.service.enqueue_write(
            content=content,
            summary=summary,
            top_tag=top_tag,
            sub_tags=sub_tags or [],
            source_session_id=getattr(_tool_call_context, "session_id", None),
        )
        return result.model_dump()

    def list_top_tags(self) -> list[dict]:
        """List all configured top tags with their descriptions."""
        return [tag.model_dump() for tag in self.service.list_top_tags()]

    def list_tags(self) -> list[str]:
        """Backward-compatible flat list of top-tag names."""
        return [tag.name for tag in self.service.list_top_tags()]

    def list_memory(self, top_tag: str | None = None, limit: int = 20) -> list[dict]:
        """List memory entries, mainly for debugging or explicit queries."""
        memories = cast(Any, self.service).list_memory(top_tag=top_tag, limit=limit)
        return [memory.model_dump(mode="json") for memory in memories]

    def list_memories(self, top_tag: str | None = None, limit: int = 20) -> list[dict]:
        """Preferred plural alias for listing memory entries."""
        return self.list_memory(top_tag=top_tag, limit=limit)

    def recall_memory(self, query: str, top_tag: str | None = None) -> list[dict]:
        """Run the rule-based recall path against ``query`` and return matches."""
        recall = self.service.recall_for_prompt(
            query, top_tags=[top_tag] if top_tag else None,
        )
        return [memory.model_dump(mode="json") for memory in recall.memories]


# Backward-compatible class name.
MemoryFunctions = MemoryTools


