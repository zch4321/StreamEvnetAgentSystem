"""Tool-callable wrappers around ``MemoryService``.

These helpers are intended to be registered on a ``ToolManager`` so the main
agent can voluntarily add or query memories. They never block the main loop on
LLM analysis: ``add_memory`` only enqueues a write task; the background worker
or ``MemoryService.aflush`` performs the actual processing.
"""

from __future__ import annotations

from memory.service import MemoryService


class MemoryFunctions:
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
        """Enqueue a candidate memory write task and return immediately.

        The actual decision (create / update / supersede / skip), tag selection
        and persistence happen asynchronously in the background worker.
        """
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
        memories = self.service.backend.list_memory(top_tag=top_tag, limit=limit)
        return [memory.model_dump(mode="json") for memory in memories]

    def recall_memory(self, query: str, top_tag: str | None = None) -> list[dict]:
        """Run the rule-based recall path against ``query`` and return matches.

        This is the synchronous, agent-callable alternative to the automatic
        ``turn_start`` recall hook; it does **not** invoke the LLM gate.
        """
        recall = self.service.recall_for_prompt(
            query, top_tags=[top_tag] if top_tag else None,
        )
        return [memory.model_dump(mode="json") for memory in recall.memories]
