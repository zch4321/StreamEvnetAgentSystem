"""Memory V1 service layer.

The service is the orchestration core that sits between:

- ``memory/backend.py`` (persistence)
- ``memory/agent.py`` (optional LLM-driven decision maker)
- ``memory/integration.py`` (event bus wiring)

It supports both:

- A **sync, no-LLM path** (``process_write_task`` / ``flush``) used by simple
  unit tests and pure rule-based deployments.
- An **async, LLM-driven path** (``aprocess_write_task`` / ``aflush`` / the
  background worker) that consults a ``MemoryAgent`` to decide
  create / update / supersede / skip.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import queue
import re
from typing import Optional

from domain.domain import Message, Session
from infrstructure.config import MemoryConfig
from memory.agent import MemoryAgent
from memory.backend import MemoryBackend
from memory.domain import (
    MemoryEntry,
    MemoryWriteDecision,
    MemoryWriteResult,
    MemoryWriteTask,
    RecallDecision,
    RecallResult,
    SubTagProposal,
    utc_now,
)


logger = logging.getLogger(__name__)


class MemoryService:
    """Core memory orchestration service.

    The service is intentionally independent from ``EventBus`` wiring; the
    ``memory/integration.py`` module is responsible for hooking it into the
    main agent's event lifecycle.
    """

    def __init__(
        self,
        backend: MemoryBackend,
        config: MemoryConfig,
        *,
        agent: MemoryAgent | None = None,
    ):
        self.backend = backend
        self.config = config
        self.agent = agent
        self.write_queue: queue.Queue[MemoryWriteTask] = queue.Queue(maxsize=config.memory_write_queue_size)
        self.dead_letters: list[MemoryWriteResult] = []
        self.processed_results: list[MemoryWriteResult] = []
        self._worker_task: asyncio.Task | None = None
        self._worker_stop: asyncio.Event | None = None

    # --------------------------------------------------------------- setup

    def set_agent(self, agent: MemoryAgent | None) -> None:
        self.agent = agent

    # -------------------------------------------------------- tag helpers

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

    def _ensure_sub_tags(self, top_tag: str, sub_tags: list[str | SubTagProposal]) -> list[str]:
        if not sub_tags:
            return []
        existing = {tag.name for tag in self.backend.list_sub_tags(top_tag)}
        normalized: list[str] = []
        for sub_tag in sub_tags:
            if isinstance(sub_tag, SubTagProposal):
                name = sub_tag.name.strip()
                description = sub_tag.description
                wants_new = sub_tag.is_new
            else:
                name = str(sub_tag).strip()
                description = ""
                wants_new = name not in existing
            if not name:
                continue
            normalized.append(name)
            if name in existing:
                continue
            if not self.config.allow_sub_tag_creation:
                raise ValueError(f"Unknown sub_tag: {name}")
            if not wants_new:
                # LLM did not flag as new; treat as fuzzy match failure.
                raise ValueError(f"Unknown sub_tag (not flagged as new): {name}")
            if len(existing) >= self.config.max_sub_tags_per_top_tag:
                raise ValueError(f"sub_tag limit exceeded for top_tag: {top_tag}")
            description = (description or "")[: self.config.max_tag_description_length]
            self.backend.add_sub_tag(name, top_tag, description)
            existing.add(name)
        return normalized

    def _default_top_tag(self) -> str:
        tags = self.backend.list_top_tags()
        if not tags:
            raise ValueError("No top_tag configured")
        return tags[0].name

    def _truncate_summary(self, summary: str) -> str:
        return summary[: self.config.max_memory_summary_length]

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

    # ------------------------------------------------------------ enqueue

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

    # ---------------------------------------------------- sync processing

    def process_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        """Sync, no-LLM path (kept for tests and simple deployments)."""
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
        """Sync flush; processes up to ``limit`` queued tasks via the no-LLM path."""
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
                result = MemoryWriteResult(
                    task_id=task.task_id, accepted=False, action="failed", error=str(exc),
                )
                if task.retry_count <= task.max_retries:
                    self.write_queue.put_nowait(task)
                else:
                    self.dead_letters.append(result)
            results.append(result)
        return results

    # --------------------------------------------------- async processing

    async def aprocess_write_task(self, task: MemoryWriteTask) -> MemoryWriteResult:
        """Async path: uses the LLM memory agent if available, else the sync path."""
        if self.agent is None or not self.config.llm_memory_manage:
            return self.process_write_task(task)

        top_tags = self.backend.list_top_tags()
        sub_tags_by_top = {tag.name: self.backend.list_sub_tags(tag.name) for tag in top_tags}
        candidate_memories: list[MemoryEntry] = []
        per_tag_limit = max(1, self.config.max_recall_items)
        for tag in top_tags:
            candidate_memories.extend(self.backend.list_memory(top_tag=tag.name, limit=per_tag_limit))

        decision = await self.agent.adecide_write(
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
        return self._apply_write_decision(task, decision)

    def _apply_write_decision(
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
            top_tag = self._validate_top_tag(decision.top_tag or self._default_top_tag())
        except ValueError as exc:
            logger.warning("write decision rejected (top_tag): %s decision=%s", exc, decision)
            return MemoryWriteResult(
                task_id=task.task_id, accepted=False, action="failed",
                error=str(exc), decision=decision,
            )

        try:
            sub_tags = self._ensure_sub_tags(top_tag, list(decision.sub_tags))
        except ValueError as exc:
            logger.warning("write decision rejected (sub_tags): %s decision=%s", exc, decision)
            return MemoryWriteResult(
                task_id=task.task_id, accepted=False, action="failed",
                error=str(exc), decision=decision,
            )

        summary = self._truncate_summary(decision.summary or task.summary or task.content)
        content = decision.content or task.content

        if decision.action == "update" and decision.target_memory_id:
            target = self.backend.get(decision.target_memory_id)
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
                self.backend.update_memory(target)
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
                old = self.backend.get(old_id)
                if old is None:
                    continue
                old.status = "superseded"
                old.update_timestamp = utc_now()
                self.backend.update_memory(old)
                superseded_ids.append(old.id)

        # Default: create.
        dedupe_key = task.dedupe_key or self._hash_dedupe_key(task, top_tag, summary)
        existing = self.backend.get_by_dedupe_key(dedupe_key)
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
            saved = self.backend.add_memory(memory)
        except Exception:
            duplicate = self.backend.get_by_dedupe_key(dedupe_key)
            if duplicate is not None:
                return MemoryWriteResult(
                    task_id=task.task_id, action="duplicate",
                    memory_id=duplicate.id, decision=decision,
                )
            raise
        action = "superseded" if superseded_ids else "created"
        result = MemoryWriteResult(
            task_id=task.task_id, action=action, memory_id=saved.id,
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

    async def aflush(self, limit: int | None = None) -> list[MemoryWriteResult]:
        """Async flush; processes queued tasks via the LLM-aware path."""
        max_items = limit or self.config.memory_write_batch_size
        results: list[MemoryWriteResult] = []
        for _ in range(max_items):
            try:
                task = self.write_queue.get_nowait()
            except queue.Empty:
                break

            result = await self._safe_aprocess(task)
            results.append(result)
        return results

    async def _safe_aprocess(self, task: MemoryWriteTask) -> MemoryWriteResult:
        try:
            result = await self.aprocess_write_task(task)
        except Exception as exc:
            logger.exception("memory write task crashed: %s", exc)
            task.retry_count += 1
            failure = MemoryWriteResult(
                task_id=task.task_id, accepted=False, action="failed", error=str(exc),
            )
            if task.retry_count <= task.max_retries:
                try:
                    self.write_queue.put_nowait(task)
                except queue.Full:
                    self.dead_letters.append(failure)
            else:
                self.dead_letters.append(failure)
            return failure
        self.processed_results.append(result)
        return result

    # ----------------------------------------------------- background worker

    async def start_worker(self, *, poll_interval: float = 0.05) -> None:
        if self._worker_task is not None and not self._worker_task.done():
            return
        self._worker_stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        self._worker_task = loop.create_task(
            self._worker_loop(poll_interval), name="memory-write-worker",
        )

    async def stop_worker(self) -> None:
        if self._worker_stop is not None:
            self._worker_stop.set()
        if self._worker_task is not None:
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._worker_task = None
        self._worker_stop = None

    async def _worker_loop(self, poll_interval: float) -> None:
        assert self._worker_stop is not None
        while not self._worker_stop.is_set():
            try:
                task = self.write_queue.get_nowait()
            except queue.Empty:
                try:
                    await asyncio.wait_for(self._worker_stop.wait(), timeout=poll_interval)
                except asyncio.TimeoutError:
                    pass
                continue
            await self._safe_aprocess(task)

    async def wait_until_idle(self, *, timeout: float = 5.0) -> bool:
        """Wait until the queue is empty (best-effort, used by tests)."""
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            if self.write_queue.empty():
                return True
            await asyncio.sleep(0.02)
        return self.write_queue.empty()

    # ------------------------------------------------------------- recall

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
        decision: RecallDecision | None = None,
    ) -> RecallResult:
        if not self.config.rag_recall:
            return RecallResult(query=user_prompt, decision=decision)
        if decision is not None and not decision.should_recall:
            return RecallResult(query=user_prompt, decision=decision)

        terms = self._query_terms(user_prompt)
        candidate_top_tags = (
            top_tags
            or (decision.top_tags if decision is not None else None)
            or [tag.name for tag in self.backend.list_top_tags()]
        )
        decision_sub_tags = (decision.sub_tags or None) if decision is not None else None
        sub_tag_filter = sub_tags or decision_sub_tags
        candidates: list[MemoryEntry] = []
        for top_tag in candidate_top_tags:
            candidates.extend(
                self.backend.list_memory(
                    top_tag=top_tag,
                    sub_tags=sub_tag_filter,
                    limit=max(self.config.max_recall_items * 5, self.config.rag_recall_top_k),
                )
            )

        if not candidates and sub_tag_filter:
            logger.info(
                "memory service recall fallback_without_sub_tags query=%s top_tags=%s sub_tags=%s",
                user_prompt,
                candidate_top_tags,
                sub_tag_filter,
            )
            for top_tag in candidate_top_tags:
                candidates.extend(
                    self.backend.list_memory(
                        top_tag=top_tag,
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
        return RecallResult(query=user_prompt, memories=selected, scores=scores, decision=decision)

    async def arecall_for_prompt(
        self,
        user_prompt: str,
        *,
        always_context: str = "",
        session_id: str = "",
    ) -> RecallResult:
        """Async recall path: gates the rule-based recall with an LLM decision."""
        if not self.config.rag_recall:
            return RecallResult(query=user_prompt)
        if self.agent is None or not self.config.llm_memory_manage:
            return self.recall_for_prompt(user_prompt)

        top_tags = self.backend.list_top_tags()
        decision = await self.agent.adecide_recall(
            user_prompt=user_prompt,
            top_tags=top_tags,
            always_context=always_context,
            session_id=session_id,
        )
        if not decision.should_recall:
            logger.info(
                "memory service recall_result session_id=%s should_recall=%s recalled=%s reason=%s",
                session_id,
                False,
                0,
                decision.reason,
            )
            return RecallResult(query=user_prompt, decision=decision)
        result = self.recall_for_prompt(user_prompt, top_tags=decision.top_tags, decision=decision)
        logger.info(
            "memory service recall_result session_id=%s should_recall=%s recalled=%s top_tags=%s reason=%s",
            session_id,
            True,
            len(result.memories),
            decision.top_tags,
            decision.reason,
        )
        return result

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

    # --------------------------------------------------- excerpt utilities

    @staticmethod
    def extract_turn_excerpt(session: Session, *, max_messages: int = 8) -> str:
        """Extract a textual excerpt of the most recent turn from a session.

        Includes the latest user message and any subsequent assistant/tool
        messages, capped to ``max_messages`` total.
        """
        messages = session.messages
        # Find the last user message; include everything from there onward.
        last_user_index: Optional[int] = None
        for index in range(len(messages) - 1, -1, -1):
            if messages[index].role == "user":
                last_user_index = index
                break
        if last_user_index is None:
            tail = messages[-max_messages:]
        else:
            tail = messages[last_user_index : last_user_index + max_messages]
        formatted_lines: list[str] = []
        for message in tail:
            content = message.content if isinstance(message.content, str) else str(message.content)
            content = content.strip()
            if not content:
                continue
            formatted_lines.append(f"[{message.role}] {content}")
        return "\n".join(formatted_lines)


# Backward-compatible alias for older imports. New code should use MemoryService.
LLMManagedMemory = MemoryService
