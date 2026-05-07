class MemoryFunctions:
    """内存功能类"""

    def __init__(self, service):
        self.service = service

    def add_memory(
            self,
            content: str,
            summary: str | None = None,
            top_tag: str | None = None,
            sub_tags: list[str] | None = None,
            _tool_call_context=None,
    ) -> dict:
        """将一条候选记忆放入后台写入队列，立即返回接收状态。"""
        result = self.service.enqueue_write(
            content=content,
            summary=summary,
            top_tag=top_tag,
            sub_tags=sub_tags or [],
            source_session_id=getattr(_tool_call_context, "session_id", None),
        )
        return result.model_dump()

    def list_tags(self) -> list[str]:
        """列出所有标签"""
        return [tag.name for tag in self.service.list_top_tags()]

    def list_memory(self, top_tag: str | None = None, limit: int = 20) -> list[dict]:
        """列出记忆条目，主要用于调试或显式查询。"""
        memories = self.service.backend.list_memory(top_tag=top_tag, limit=limit)
        return [memory.model_dump(mode="json") for memory in memories]
