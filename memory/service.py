"""Memory subsystem facade.

``MemoryService`` remains the public entry point for callers while the actual
implementation is split across tag governance, write pipeline, recall service,
worker, and prompting helpers.
"""

from __future__ import annotations

import queue

from domain.domain import Message
from domain.session import Session
from infrstructure.config import MemoryConfig
from memory.models import (
    MemoryWriteDecision,
    MemoryWriteResult,
    MemoryWriteTask,
    RecallDecision,
    RecallResult,
    SubTagProposal,
)
from memory.policy import MemoryPolicy
from memory.prompting import build_weak_system_message, extract_turn_excerpt
from memory.recall_service import MemoryRecallService
from memory.repository import MemoryRepository
from memory.tag_service import MemoryTagService
from memory.worker import MemoryWriteWorker
from memory.write_pipeline import MemoryWritePipeline


class MemoryService:
    """Public facade over the memory subsystem."""

    def __init__(
        self,
        backend: MemoryRepository,
        config: MemoryConfig,
        *,
        agent: MemoryPolicy | None = None,
    ):
        self.backend = backend
        self.config = config
        self.agent = agent
        self.write_queue: queue.Queue[MemoryWriteTask] = queue.Queue(maxsize=config.memory_write_queue_size)

        self.tag_service = MemoryTagService(self.backend, self.config)
        self.write_pipeline = MemoryWritePipeline(
            self.backend,
            self.config,
            self.tag_service,
            self.write_queue,
            self._get_agent,
        )
        self.recall_service = MemoryRecallService(
            self.backend,
            self.config,
            self._get_agent,
        )
        self.worker = MemoryWriteWorker(
            self.write_pipeline,
            self.write_queue,
            self.config,
        )

    # --------------------------------------------------------------- setup

    def _get_agent(self) -> MemoryPolicy | None:
        return self.agent

    def set_agent(self, agent: MemoryPolicy | None) -> None:
        self.agent = agent

    # -------------------------------------------------------- compatibility attributes

    @property
    def dead_letters(self):
        return self.worker.dead_letters

    @property
    def processed_results(self):
        return self.worker.processed_results

    @property
    def _worker_task(self):
        return self.worker._worker_task

    @property
    def _worker_stop(self):
        return self.worker._worker_stop

    # -------------------------------------------------------- tag helpers

    def list_top_tags(self):
        return self.tag_service.list_top_tags()

    def list_sub_tags(self, top_tag: str):
        return self.tag_service.list_sub_tags(top_tag)

    def _top_tag_names(self) -> set[str]:
        return self.tag_service.top_tag_names()

    def _validate_top_tag(self, top_tag: str) -> str:
        return self.tag_service.validate_top_tag(top_tag)

    def _ensure_sub_tags(self, top_tag: str, sub_tags: list[str | SubTagProposal]) -> list[str]:
        return self.tag_service.ensure_sub_tags(top_tag, sub_tags)

    def _default_top_tag(self) -> str:
        return self.tag_service.default_top_tag()

    # ------------------------------------------------------------ listing

    def list_memory(self, top_tag: str | None = None, limit: int = 20):
        return self.backend.list_memory(top_tag=top_tag, limit=limit)

    def list_memories(self, top_tag: str | None = None, limit: int = 20):
        return self.list_memory(top_tag=top_tag, limit=limit)

    # ------------------------------------------------------------ enqueue/write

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
        return self.write_pipeline.enqueue_write(
            content=content,
            summary=summary,
            top_tag=top_tag,
            sub_tags=sub_tags,
            source_session_id=source_session_id,
            source_turn_range=source_turn_range,
            source_summary=source_summary,
            dedupe_key=dedupe_key,
            metadata=metadata,
        )

    def process_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        return self.write_pipeline.process_write_task(task)

    async def aprocess_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        return await self.write_pipeline.aprocess_write_task(task)

    def _apply_write_decision(
        self, task: MemoryWriteTask, decision: MemoryWriteDecision,
    ) -> MemoryWriteResult:
        return self.write_pipeline.apply_write_decision(task, decision)

    def _truncate_summary(self, summary: str) -> str:
        return self.write_pipeline.truncate_summary(summary)

    @staticmethod
    def _hash_dedupe_key(task: MemoryWriteTask, top_tag: str, summary: str) -> str:
        return MemoryWritePipeline.hash_dedupe_key(task, top_tag, summary)

    # --------------------------------------------------------------- worker

    def flush(self, limit: int | None = None) -> list[MemoryWriteResult]:
        return self.worker.flush(limit=limit)

    async def aflush(self, limit: int | None = None) -> list[MemoryWriteResult]:
        return await self.worker.aflush(limit=limit)

    async def _safe_aprocess(self, task: MemoryWriteTask) -> MemoryWriteResult:
        return await self.worker.safe_aprocess(task)

    async def start_worker(self, *, poll_interval: float = 0.05) -> None:
        await self.worker.start_worker(poll_interval=poll_interval)

    async def stop_worker(self) -> None:
        await self.worker.stop_worker()

    async def wait_until_idle(self, *, timeout: float = 5.0) -> bool:
        return await self.worker.wait_until_idle(timeout=timeout)

    # ------------------------------------------------------------- recall

    @staticmethod
    def _query_terms(query: str) -> list[str]:
        return MemoryRecallService.query_terms(query)

    @staticmethod
    def _score_memory(memory, terms: list[str]) -> float:
        return MemoryRecallService.score_memory(memory, terms)

    def recall_for_prompt(
        self,
        user_prompt: str,
        top_tags: list[str] | None = None,
        sub_tags: list[str] | None = None,
        decision: RecallDecision | None = None,
    ) -> RecallResult:
        return self.recall_service.recall_for_prompt(
            user_prompt,
            top_tags=top_tags,
            sub_tags=sub_tags,
            decision=decision,
        )

    async def arecall_for_prompt(
        self,
        user_prompt: str,
        *,
        always_context: str = "",
        session_id: str = "",
    ) -> RecallResult:
        return await self.recall_service.arecall_for_prompt(
            user_prompt,
            always_context=always_context,
            session_id=session_id,
        )

    @staticmethod
    def build_weak_system_message(recall_result: RecallResult) -> Message | None:
        return build_weak_system_message(recall_result)

    # --------------------------------------------------- excerpt utilities

    @staticmethod
    def extract_turn_excerpt(session: Session, *, max_messages: int = 8) -> str:
        return extract_turn_excerpt(session, max_messages=max_messages)


# Backward-compatible alias for older imports. New code should use MemoryService.
LLMManagedMemory = MemoryService
