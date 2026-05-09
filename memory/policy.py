"""LLM-driven memory policy.

This module contains the LLM decision-making layer for memory writes and
recalls. The old public name ``MemoryAgent`` is kept as an alias for
compatibility, but new code should prefer ``MemoryPolicy``.
"""

from __future__ import annotations

import logging
from typing import Iterable, Protocol

from domain.domain import LLMRequest, LLMResponse, Message
from infrstructure.config import MemoryConfig
from memory.json_parser import extract_json_object
from memory.models import (
    MemoryEntry,
    MemoryWriteDecision,
    RecallDecision,
    SubTag,
    TopTag,
)
from memory.prompting import (
    RECALL_SYSTEM_PROMPT,
    WRITE_SYSTEM_PROMPT,
    format_recall_user_message,
    format_write_user_message,
)


logger = logging.getLogger(__name__)


class LLMClientLike(Protocol):
    async def generate(self, request: LLMRequest, session_id: str = "") -> LLMResponse: ...


class MemoryPolicy:
    """LLM-driven decision maker for memory write & recall paths."""

    WRITE_SYSTEM_PROMPT = WRITE_SYSTEM_PROMPT
    RECALL_SYSTEM_PROMPT = RECALL_SYSTEM_PROMPT

    def __init__(self, client: LLMClientLike, config: MemoryConfig, *, model: str | None = None):
        self.client = client
        self.config = config
        self.model = model or config.memory_manage_model

    # ---------------------------------------------------------------- write

    async def adecide_write(
        self,
        *,
        excerpt: str,
        top_tags: Iterable[TopTag],
        sub_tags_by_top: dict[str, list[SubTag]],
        candidate_memories: Iterable[MemoryEntry],
        session_id: str = "",
    ) -> MemoryWriteDecision:
        """Ask the LLM whether/how to persist a memory for ``excerpt``."""
        top_tag_list = list(top_tags)
        candidates = list(candidate_memories)
        user_message = self._format_write_user_message(
            excerpt=excerpt,
            top_tags=top_tag_list,
            sub_tags_by_top=sub_tags_by_top,
            candidate_memories=candidates,
        )
        request = LLMRequest(
            model=self.model,
            temperature=0,
            metadata={"response_format": {"type": "json_object"}},
            messages=[
                Message(role="system", content=self.WRITE_SYSTEM_PROMPT),
                Message(role="user", content=user_message),
            ],
        )
        response = await self._safe_generate(request, session_id=session_id)
        return self._parse_write_decision(response)

    def _format_write_user_message(
        self,
        *,
        excerpt: str,
        top_tags: list[TopTag],
        sub_tags_by_top: dict[str, list[SubTag]],
        candidate_memories: list[MemoryEntry],
    ) -> str:
        return format_write_user_message(
            excerpt=excerpt,
            top_tags=top_tags,
            sub_tags_by_top=sub_tags_by_top,
            candidate_memories=candidate_memories,
        )

    def _parse_write_decision(self, response: LLMResponse) -> MemoryWriteDecision:
        content = response.content if isinstance(response.content, str) else ""
        try:
            payload = extract_json_object(content)
        except Exception as exc:
            logger.warning("memory service returned non-JSON write decision: %r", content)
            return MemoryWriteDecision(should_save=False, action="skip", reason=f"parse_error: {exc}")

        normalized = self._normalize_write_payload(payload)
        try:
            decision = MemoryWriteDecision.model_validate(normalized)
            logger.info(
                "memory service write decision should_save=%s action=%s top_tag=%s target=%s superseded=%s reason=%s",
                decision.should_save,
                decision.action,
                decision.top_tag,
                decision.target_memory_id,
                decision.superseded_memory_ids,
                decision.reason,
            )
            return decision
        except Exception as exc:
            logger.warning("memory service write decision failed validation: %s payload=%s", exc, payload)
            return MemoryWriteDecision(should_save=False, action="skip", reason=f"validation_error: {exc}")

    @staticmethod
    def _normalize_write_payload(payload: dict) -> dict:
        normalized = dict(payload)
        sub_tags = normalized.get("sub_tags") or []
        coerced: list[dict] = []
        for item in sub_tags:
            if isinstance(item, str):
                coerced.append({"name": item})
            elif isinstance(item, dict):
                coerced.append({
                    "name": str(item.get("name", "")).strip(),
                    "description": str(item.get("description", "") or "").strip(),
                    "is_new": bool(item.get("is_new", False)),
                })
        normalized["sub_tags"] = [item for item in coerced if item.get("name")]

        action = str(normalized.get("action") or "create").lower()
        if action not in {"create", "update", "supersede", "skip"}:
            action = "create"
        if not normalized.get("should_save"):
            action = "skip"
        normalized["action"] = action

        if action == "skip":
            normalized["should_save"] = False
        else:
            normalized["should_save"] = True

        return normalized

    # --------------------------------------------------------------- recall

    async def adecide_recall(
        self,
        *,
        user_prompt: str,
        top_tags: Iterable[TopTag],
        always_context: str = "",
        session_id: str = "",
    ) -> RecallDecision:
        top_tag_list = list(top_tags)
        user_message = self._format_recall_user_message(
            user_prompt=user_prompt,
            top_tags=top_tag_list,
            always_context=always_context,
        )
        request = LLMRequest(
            model=self.model,
            temperature=0,
            metadata={"response_format": {"type": "json_object"}},
            messages=[
                Message(role="system", content=self.RECALL_SYSTEM_PROMPT),
                Message(role="user", content=user_message),
            ],
        )
        response = await self._safe_generate(request, session_id=session_id)
        return self._parse_recall_decision(response, top_tag_list)

    def _format_recall_user_message(
        self,
        *,
        user_prompt: str,
        top_tags: list[TopTag],
        always_context: str,
    ) -> str:
        return format_recall_user_message(
            user_prompt=user_prompt,
            top_tags=top_tags,
            always_context=always_context,
        )

    def _parse_recall_decision(self, response: LLMResponse, allowed_top_tags: list[TopTag]) -> RecallDecision:
        allowed_names = {tag.name for tag in allowed_top_tags}
        content = response.content if isinstance(response.content, str) else ""
        try:
            payload = extract_json_object(content)
        except Exception as exc:
            logger.warning("memory service returned non-JSON recall decision: %r", content)
            return RecallDecision(should_recall=False, reason=f"parse_error: {exc}")

        try:
            decision = RecallDecision.model_validate(payload)
        except Exception as exc:
            logger.warning("memory service recall decision failed validation: %s payload=%s", exc, payload)
            return RecallDecision(should_recall=False, reason=f"validation_error: {exc}")

        decision.top_tags = [name for name in decision.top_tags if name in allowed_names]
        if decision.should_recall and not decision.top_tags:
            decision.top_tags = sorted(allowed_names)
        logger.info(
            "memory service recall decision should_recall=%s top_tags=%s sub_tags=%s reason=%s",
            decision.should_recall,
            decision.top_tags,
            decision.sub_tags,
            decision.reason,
        )
        return decision

    # ------------------------------------------------------------- helpers

    async def _safe_generate(self, request: LLMRequest, *, session_id: str) -> LLMResponse:
        try:
            return await self.client.generate(request, session_id=session_id)
        except Exception as exc:
            logger.exception("memory service LLM call failed: %s", exc)
            return LLMResponse(content="")


# Backward-compatible class name.
MemoryAgent = MemoryPolicy

