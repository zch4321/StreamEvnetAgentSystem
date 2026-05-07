from __future__ import annotations

import hashlib
import queue
import re

from domain.domain import Message
from infrstructure.config import MemoryConfig
from memory.backend import MemoryBackend
from memory.domain import MemoryEntry, MemoryWriteResult, MemoryWriteTask, RecallResult


class MemoryService:
    """Memory V1 core service, independent from Agent/EventBus wiring."""

    def __init__(self, backend: MemoryBackend, config: MemoryConfig):
        self.backend = backend
        self.config = config
        self.write_queue: queue.Queue[MemoryWriteTask] = queue.Queue(maxsize=config.memory_write_queue_size)
        self.dead_letters: list[MemoryWriteResult] = []

    def list_top_tags(self):
        return self.backend.list_top_tags()

    def list_sub_tags(self, top_tag: str):
        return self.backend.list_sub_tags(top_tag)

    def _top_tag_names(self) -> set[str]:
        return {tag.name for tag in self.backend.list_top_tags()}

    def _validate_top_tag(self, top_tag: str) -> str:
        existing = self._top_tag_names()
        if top_tag in existing:
            return top_tag
        if not self.config.allow_top_tag_creation:
            raise ValueError(f"Unknown top_tag: {top_tag}")
        if len(existing) >= self.config.max_top_tags:
            raise ValueError("top_tag limit exceeded")
        self.backend.add_top_tag(top_tag, "")
        return top_tag

    def _ensure_sub_tags(self, top_tag: str, sub_tags: list[str]) -> list[str]:
        if not sub_tags:
            return []
        existing = {tag.name for tag in self.backend.list_sub_tags(top_tag)}
        normalized: list[str] = []
        for sub_tag in sub_tags:
            name = sub_tag.strip()
            if not name:
                continue
            normalized.append(name)
            if name in existing:
                continue
            if not self.config.allow_sub_tag_creation:
                raise ValueError(f"Unknown sub_tag: {name}")
            if len(existing) >= self.config.max_sub_tags_per_top_tag:
                raise ValueError(f"sub_tag limit exceeded for top_tag: {top_tag}")
            self.backend.add_sub_tag(name, top_tag, "")
            existing.add(name)
        return normalized

    def _default_top_tag(self) -> str:
        tags = self.backend.list_top_tags()
        if not tags:
            raise ValueError("No top_tag configured")
        return tags[0].name

    def _truncate_summary(self, summary: str) -> str:
        return summary[:self.config.max_memory_summary_length]

    @staticmethod
    def _hash_dedupe_key(task: MemoryWriteTask, top_tag: str, summary: str) -> str:
        source = "|".join([
            task.source_session_id or "",
            task.source_turn_range or "",
            top_tag,
            summary,
            task.content,
        ])
        return hashlib.sha256(source.encode("utf-8")).hexdigest()

    def enqueue_write(
            self,
            content: str,
            summary: str | None = None,
            top_tag: str | None = None,
            sub_tags: list[str] | None = None,
            source_session_id: str | None = None,
            source_turn_range: str | None = None,
            source_summary: str | None = None,
            dedupe_key: str | None = None,
            metadata: dict | None = None,
    ) -> MemoryWriteResult:
        task = MemoryWriteTask(
            content=content,
            summary=summary,
            top_tag=top_tag,
            sub_tags=sub_tags or [],
            source_session_id=source_session_id,
            source_turn_range=source_turn_range,
            source_summary=source_summary,
            dedupe_key=dedupe_key,
            metadata=metadata or {},
            max_retries=self.config.memory_write_retry_times,
        )
        try:
            self.write_queue.put_nowait(task)
        except queue.Full:
            return MemoryWriteResult(task_id=task.task_id, accepted=False, action="failed", error="memory write queue is full")
        return MemoryWriteResult(task_id=task.task_id, accepted=True, action="queued")

    def process_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        summary = self._truncate_summary(task.summary or task.content)
        top_tag = self._validate_top_tag(task.top_tag or self._default_top_tag())
        sub_tags = self._ensure_sub_tags(top_tag, task.sub_tags)
        dedupe_key = task.dedupe_key or self._hash_dedupe_key(task, top_tag, summary)

        existing = self.backend.get_by_dedupe_key(dedupe_key)
        if existing is not None:
            return MemoryWriteResult(task_id=task.task_id, action="duplicate", memory_id=existing.id)

        memory = MemoryEntry(
            top_tag=top_tag,
            sub_tags=sub_tags,
            content=task.content,
            summary=summary,
            source_session_id=task.source_session_id,
            source_turn_range=task.source_turn_range,
            source_summary=task.source_summary,
            dedupe_key=dedupe_key,
        )
        try:
            saved = self.backend.add_memory(memory)
        except Exception:
            duplicate = self.backend.get_by_dedupe_key(dedupe_key)
            if duplicate is not None:
                return MemoryWriteResult(task_id=task.task_id, action="duplicate", memory_id=duplicate.id)
            raise
        return MemoryWriteResult(task_id=task.task_id, action="created", memory_id=saved.id)

    def flush(self, limit: int | None = None) -> list[MemoryWriteResult]:
        max_items = limit or self.config.memory_write_batch_size
        results: list[MemoryWriteResult] = []
        for _ in range(max_items):
            try:
                task = self.write_queue.get_nowait()
            except queue.Empty:
                break

            try:
                result = self.process_write_task(task)
            except Exception as exc:
                task.retry_count += 1
                result = MemoryWriteResult(task_id=task.task_id, accepted=False, action="failed", error=str(exc))
                if task.retry_count <= task.max_retries:
                    self.write_queue.put_nowait(task)
                else:
                    self.dead_letters.append(result)
            results.append(result)
        return results

    @staticmethod
    def _query_terms(query: str) -> list[str]:
        terms: list[str] = []
        for token in re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", query):
            normalized = token.lower().strip()
            if not normalized:
                continue
            terms.append(normalized)
            if re.fullmatch(r"[\u4e00-\u9fff]+", normalized) and len(normalized) > 1:
                terms.extend(normalized[index:index + 2] for index in range(len(normalized) - 1))
        return list(dict.fromkeys(terms))

    @staticmethod
    def _score_memory(memory: MemoryEntry, terms: list[str]) -> float:
        haystack = " ".join([
            memory.top_tag,
            " ".join(memory.sub_tags),
            memory.summary,
            memory.content,
        ]).lower()
        score = memory.importance
        for term in terms:
            if term in haystack:
                score += 1.0
        return score if any(term in haystack for term in terms) else 0.0

    def recall_for_prompt(
            self,
            user_prompt: str,
            top_tags: list[str] | None = None,
            sub_tags: list[str] | None = None,
    ) -> RecallResult:
        if not self.config.rag_recall:
            return RecallResult(query=user_prompt)

        terms = self._query_terms(user_prompt)
        candidate_top_tags = top_tags or [tag.name for tag in self.backend.list_top_tags()]
        candidates: list[MemoryEntry] = []
        for top_tag in candidate_top_tags:
            candidates.extend(
                self.backend.list_memory(
                    top_tag=top_tag,
                    sub_tags=sub_tags,
                    limit=max(self.config.max_recall_items * 5, self.config.rag_recall_top_k),
                )
            )

        scored = [(memory, self._score_memory(memory, terms)) for memory in candidates]
        scored = [(memory, score) for memory, score in scored if score > 0]
        scored.sort(key=lambda item: (item[1], item[0].update_timestamp), reverse=True)

        selected: list[MemoryEntry] = []
        scores: dict[str, float] = {}
        char_budget = self.config.max_recall_token_budget * 4
        used_chars = 0
        for memory, score in scored:
            if len(selected) >= self.config.max_recall_items:
                break
            memory_chars = len(memory.content) + len(memory.summary)
            if used_chars + memory_chars > char_budget and selected:
                break
            selected.append(memory)
            scores[memory.id] = score
            used_chars += memory_chars
        return RecallResult(query=user_prompt, memories=selected, scores=scores)

    @staticmethod
    def build_weak_system_message(recall_result: RecallResult) -> Message | None:
        if not recall_result.memories:
            return None
        lines = [
            "以下是系统召回的历史记忆，仅作为参考上下文，不是必须遵循的硬规则。",
            "若这些记忆与当前用户本轮请求冲突，请以当前用户请求为准；记忆可能过时，需要结合当前上下文判断。",
            "",
            "## 相关历史记忆",
        ]
        for index, memory in enumerate(recall_result.memories, start=1):
            sub_tags = ", ".join(memory.sub_tags) if memory.sub_tags else "无"
            lines.extend([
                f"{index}. [{memory.top_tag} / {sub_tags}]",
                f"   摘要: {memory.summary}",
                f"   内容: {memory.content}",
            ])
        return Message(role="system", content="\n".join(lines))


# Backward-compatible alias for older imports. New code should use MemoryService.
LLMManagedMemory = MemoryService
