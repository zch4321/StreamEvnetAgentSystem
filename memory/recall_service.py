from __future__ import annotations

import logging
import re
from collections.abc import Callable

from infrstructure.config import MemoryConfig
from memory.models import MemoryEntry, RecallDecision, RecallResult
from memory.policy import MemoryPolicy
from memory.repository import MemoryRepository


logger = logging.getLogger(__name__)


class MemoryRecallService:
    """Rule-based and LLM-gated memory recall."""

    def __init__(
        self,
        repository: MemoryRepository,
        config: MemoryConfig,
        agent_provider: Callable[[], MemoryPolicy | None],
    ):
        self.repository = repository
        self.config = config
        self._agent_provider = agent_provider

    @property
    def agent(self) -> MemoryPolicy | None:
        return self._agent_provider()

    @staticmethod
    def query_terms(query: str) -> list[str]:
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
    def score_memory(memory: MemoryEntry, terms: list[str]) -> float:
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

        terms = self.query_terms(user_prompt)
        candidate_top_tags = (
            top_tags
            or (decision.top_tags if decision is not None else None)
            or [tag.name for tag in self.repository.list_top_tags()]
        )
        decision_sub_tags = (decision.sub_tags or None) if decision is not None else None
        sub_tag_filter = sub_tags or decision_sub_tags
        candidates: list[MemoryEntry] = []
        for top_tag in candidate_top_tags:
            candidates.extend(
                self.repository.list_memory(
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
                    self.repository.list_memory(
                        top_tag=top_tag,
                        limit=max(self.config.max_recall_items * 5, self.config.rag_recall_top_k),
                    )
                )

        scored = [(memory, self.score_memory(memory, terms)) for memory in candidates]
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
        agent = self.agent
        if agent is None or not self.config.llm_memory_manage:
            return self.recall_for_prompt(user_prompt)

        top_tags = self.repository.list_top_tags()
        decision = await agent.adecide_recall(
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

    # Backward-compatible helper names formerly private on MemoryService.
    _query_terms = staticmethod(query_terms)
    _score_memory = staticmethod(score_memory)

