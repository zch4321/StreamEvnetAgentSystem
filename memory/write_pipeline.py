from __future__ import annotations

import hashlib
import logging
import queue
from collections.abc import Callable

from infrstructure.config import MemoryConfig
from memory.models import (
    MemoryEntry,
    MemoryWriteDecision,
    MemoryWriteResult,
    MemoryWriteTask,
    utc_now,
)
from memory.policy import MemoryPolicy
from memory.repository import MemoryRepository
from memory.tag_service import MemoryTagService


logger = logging.getLogger(__name__)


class MemoryWritePipeline:
    """Queue-facing write orchestration and single-task write processing."""

    def __init__(
        self,
        repository: MemoryRepository,
        config: MemoryConfig,
        tag_service: MemoryTagService,
        write_queue: queue.Queue[MemoryWriteTask],
        agent_provider: Callable[[], MemoryPolicy | None],
    ):
        self.repository = repository
        self.config = config
        self.tag_service = tag_service
        self.write_queue = write_queue
        self._agent_provider = agent_provider

    @property
    def agent(self) -> MemoryPolicy | None:
        return self._agent_provider()

    def truncate_summary(self, summary: str) -> str:
        return summary[: self.config.max_memory_summary_length]

    @staticmethod
    def hash_dedupe_key(task: MemoryWriteTask, top_tag: str, summary: str) -> str:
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
            return MemoryWriteResult(
                task_id=task.task_id,
                accepted=False,
                action="failed",
                error="memory write queue is full",
            )
        return MemoryWriteResult(task_id=task.task_id, accepted=True, action="queued")

    def process_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        """Sync, no-LLM path (kept for tests and simple deployments)."""
        summary = self.truncate_summary(task.summary or task.content)
        top_tag = self.tag_service.validate_top_tag(task.top_tag or self.tag_service.default_top_tag())
        sub_tags = self.tag_service.ensure_sub_tags(top_tag, task.sub_tags)
        dedupe_key = task.dedupe_key or self.hash_dedupe_key(task, top_tag, summary)

        existing = self.repository.get_by_dedupe_key(dedupe_key)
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
            saved = self.repository.add_memory(memory)
        except Exception:
            duplicate = self.repository.get_by_dedupe_key(dedupe_key)
            if duplicate is not None:
                return MemoryWriteResult(task_id=task.task_id, action="duplicate", memory_id=duplicate.id)
            raise
        return MemoryWriteResult(task_id=task.task_id, action="created", memory_id=saved.id)

    async def aprocess_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        """Async path: uses the LLM memory policy if available, else the sync path."""
        agent = self.agent
        if agent is None or not self.config.llm_memory_manage:
            return self.process_write_task(task)

        top_tags = self.repository.list_top_tags()
        sub_tags_by_top = {tag.name: self.repository.list_sub_tags(tag.name) for tag in top_tags}
        candidate_memories: list[MemoryEntry] = []
        per_tag_limit = max(1, self.config.max_recall_items)
        for tag in top_tags:
            candidate_memories.extend(self.repository.list_memory(top_tag=tag.name, limit=per_tag_limit))

        decision = await agent.adecide_write(
            excerpt=task.content,
            top_tags=top_tags,
            sub_tags_by_top=sub_tags_by_top,
            candidate_memories=candidate_memories,
            session_id=task.source_session_id or "",
        )
        logger.info(
            "memory service apply_write_decision task_id=%s action=%s should_save=%s top_tag=%s reason=%s",
            task.task_id,
            decision.action,
            decision.should_save,
            decision.top_tag,
            decision.reason,
        )
        return self.apply_write_decision(task, decision)

    def apply_write_decision(
        self, task: MemoryWriteTask, decision: MemoryWriteDecision,
    ) -> MemoryWriteResult:
        if not decision.should_save or decision.action == "skip":
            result = MemoryWriteResult(
                task_id=task.task_id, action="skipped", decision=decision,
            )
            logger.info(
                "memory service write_result task_id=%s action=%s reason=%s",
                task.task_id,
                result.action,
                decision.reason,
            )
            return result

        try:
            top_tag = self.tag_service.validate_top_tag(decision.top_tag or self.tag_service.default_top_tag())
        except ValueError as exc:
            logger.warning("write decision rejected (top_tag): %s decision=%s", exc, decision)
            return MemoryWriteResult(
                task_id=task.task_id, accepted=False, action="failed",
                error=str(exc), decision=decision,
            )

        try:
            sub_tags = self.tag_service.ensure_sub_tags(top_tag, list(decision.sub_tags))
        except ValueError as exc:
            logger.warning("write decision rejected (sub_tags): %s decision=%s", exc, decision)
            return MemoryWriteResult(
                task_id=task.task_id, accepted=False, action="failed",
                error=str(exc), decision=decision,
            )

        summary = self.truncate_summary(decision.summary or task.summary or task.content)
        content = decision.content or task.content

        if decision.action == "update" and decision.target_memory_id:
            target = self.repository.get(decision.target_memory_id)
            if target is None:
                logger.warning("update target missing, falling back to create: %s", decision.target_memory_id)
            else:
                target.top_tag = top_tag
                target.sub_tags = sub_tags
                target.content = content
                target.summary = summary
                target.confidence = decision.confidence
                target.importance = decision.importance
                target.source_session_id = task.source_session_id or target.source_session_id
                target.source_turn_range = task.source_turn_range or target.source_turn_range
                target.source_summary = task.source_summary or target.source_summary
                target.update_timestamp = utc_now()
                self.repository.update_memory(target)
                result = MemoryWriteResult(
                    task_id=task.task_id, action="updated",
                    memory_id=target.id, decision=decision,
                )
                logger.info(
                    "memory service write_result task_id=%s action=%s memory_id=%s",
                    task.task_id,
                    result.action,
                    result.memory_id,
                )
                return result

        superseded_ids: list[str] = []
        if decision.action == "supersede" and decision.superseded_memory_ids:
            for old_id in decision.superseded_memory_ids:
                old = self.repository.get(old_id)
                if old is None:
                    continue
                old.status = "superseded"
                old.update_timestamp = utc_now()
                self.repository.update_memory(old)
                superseded_ids.append(old.id)

        dedupe_key = task.dedupe_key or self.hash_dedupe_key(task, top_tag, summary)
        existing = self.repository.get_by_dedupe_key(dedupe_key)
        if existing is not None:
            return MemoryWriteResult(
                task_id=task.task_id, action="duplicate",
                memory_id=existing.id, decision=decision,
            )

        memory = MemoryEntry(
            top_tag=top_tag,
            sub_tags=sub_tags,
            content=content,
            summary=summary,
            source_session_id=task.source_session_id,
            source_turn_range=task.source_turn_range,
            source_summary=task.source_summary or decision.reason or None,
            dedupe_key=dedupe_key,
            confidence=decision.confidence,
            importance=decision.importance,
        )
        try:
            saved = self.repository.add_memory(memory)
        except Exception:
            duplicate = self.repository.get_by_dedupe_key(dedupe_key)
            if duplicate is not None:
                return MemoryWriteResult(
                    task_id=task.task_id, action="duplicate",
                    memory_id=duplicate.id, decision=decision,
                )
            raise
        if superseded_ids:
            result = MemoryWriteResult(
                task_id=task.task_id, action="superseded", memory_id=saved.id,
                superseded_memory_ids=superseded_ids, decision=decision,
            )
        else:
            result = MemoryWriteResult(
                task_id=task.task_id, action="created", memory_id=saved.id,
                superseded_memory_ids=superseded_ids, decision=decision,
            )
        logger.info(
            "memory service write_result task_id=%s action=%s memory_id=%s superseded=%s",
            task.task_id,
            result.action,
            result.memory_id,
            result.superseded_memory_ids,
        )
        return result

    # Backward-compatible helper names formerly private on MemoryService.
    _truncate_summary = truncate_summary
    _hash_dedupe_key = staticmethod(hash_dedupe_key)
    _apply_write_decision = apply_write_decision


