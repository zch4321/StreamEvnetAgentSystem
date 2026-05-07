"""LLM-driven memory agent.

Encapsulates the structured decisions described in ``memory/README.md``:

- ``adecide_write(...)``: given a conversation excerpt, currently configured
  ``top_tag`` taxonomy, the candidate ``sub_tag`` lists and a small set of
  potentially-related existing memories, choose whether to save and whether to
  create / update / supersede memories.
- ``adecide_recall(...)``: gate function that decides whether the current user
  prompt warrants a memory recall and which ``top_tag`` slices to consider.

The agent is decoupled from networking: it requires only an object exposing
``async generate(LLMRequest, session_id="") -> LLMResponse``. The real
``LiteLLMClient`` and the test ``StubLLMClient`` both satisfy that contract.
"""

from __future__ import annotations

import json
import logging
from typing import Awaitable, Iterable, Protocol

from domain.domain import LLMRequest, LLMResponse, Message
from infrstructure.config import MemoryConfig
from memory.domain import (
    MemoryEntry,
    MemoryWriteDecision,
    RecallDecision,
    SubTag,
    SubTagProposal,
    TopTag,
)


logger = logging.getLogger(__name__)


class LLMClientLike(Protocol):
    async def generate(self, request: LLMRequest, session_id: str = "") -> LLMResponse: ...


def _extract_json_object(raw_text: str) -> dict:
    """Best-effort JSON object parser tolerant of markdown fences and prose."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        return json.loads(text[start:end + 1])


class MemoryAgent:
    """LLM-driven decision maker for memory write & recall paths."""

    WRITE_SYSTEM_PROMPT = (
        "你是一个 Memory Agent，负责判断一段对话片段中是否存在值得长期保存的信息，"
        "并选择合适的分类标签与处理动作。\n"
        "请严格只返回一个 JSON 对象，不要输出任何解释、markdown 或多余文本。\n"
        "判断标准：只保存对后续对话持续有帮助、且相对稳定的用户事实/偏好/项目背景类信息；"
        "对一次性问答、临时上下文、纯模型回答内容等不保存。\n"
        "动作字段 action 取值规则：\n"
        "  - create: 新建一条记忆；\n"
        "  - update: 在 target_memory_id 指向的已有记忆上原地更新；\n"
        "  - supersede: 用本次记忆替换 superseded_memory_ids 列出的旧记忆（旧记忆会被标记为失效）；\n"
        "  - skip: 不保存任何内容（此时 should_save 必须为 false）。\n"
        "标签规则：\n"
        "  - top_tag 必须从给定列表中选择，不允许新建；\n"
        "  - sub_tags 应优先复用给定的候选；如确需新增，请将该项的 is_new 标记为 true。\n"
        "返回字段（缺失视为默认值）：\n"
        "  should_save (bool), action (string), top_tag (string),\n"
        "  sub_tags (array of {name, description, is_new}),\n"
        "  summary (string, 简短摘要), content (string, 真正写入的记忆内容),\n"
        "  target_memory_id (string|null), superseded_memory_ids (array of string),\n"
        "  confidence (0~1), importance (0~1), reason (string)."
    )

    RECALL_SYSTEM_PROMPT = (
        "你是一个 Memory Agent，负责判断当前用户输入是否需要从长期记忆中召回内容，"
        "并给出候选 top_tag 列表。\n"
        "请严格只返回一个 JSON 对象，不要输出任何解释、markdown 或多余文本。\n"
        "判断原则：只有当用户输入与历史记忆中可能存在的稳定信息（偏好、健康、项目背景等）相关时，"
        "才返回 should_recall=true；与历史无关的一次性问答返回 false。\n"
        "返回字段：should_recall (bool), top_tags (array of string, 必须来自给定列表), "
        "sub_tags (array of string, 可选), reason (string)."
    )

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
        lines: list[str] = []
        lines.append("可选 top_tag 列表（只能从中选一个）：")
        if top_tags:
            for tag in top_tags:
                description = tag.description or "(无描述)"
                lines.append(f"- {tag.name}: {description}")
        else:
            lines.append("- (无)")

        lines.append("")
        lines.append("已有候选 sub_tag（按 top_tag 分组，优先复用）：")
        if sub_tags_by_top:
            for top, sub_list in sub_tags_by_top.items():
                if not sub_list:
                    lines.append(f"- {top}: (无)")
                    continue
                names = ", ".join(f"{item.name}" for item in sub_list)
                lines.append(f"- {top}: {names}")
        else:
            lines.append("- (无)")

        lines.append("")
        lines.append("已有候选记忆（用于判断 update / supersede）：")
        if candidate_memories:
            for memory in candidate_memories:
                sub_tags_repr = ", ".join(memory.sub_tags) if memory.sub_tags else "无"
                lines.append(
                    f"- id={memory.id} top_tag={memory.top_tag} sub_tags=[{sub_tags_repr}] "
                    f"summary={memory.summary[:160]}"
                )
        else:
            lines.append("- (无)")

        lines.append("")
        lines.append("以下是需要评估的对话片段：")
        lines.append("===")
        lines.append(excerpt.strip() or "(空)")
        lines.append("===")
        lines.append(
            "请按系统提示返回 JSON 决策。如果这段对话不包含值得长期保存的稳定信息，"
            "请返回 should_save=false 且 action=skip。"
        )
        return "\n".join(lines)

    def _parse_write_decision(self, response: LLMResponse) -> MemoryWriteDecision:
        content = response.content if isinstance(response.content, str) else ""
        try:
            payload = _extract_json_object(content)
        except Exception as exc:
            logger.warning("memory agent returned non-JSON write decision: %r", content)
            return MemoryWriteDecision(should_save=False, action="skip", reason=f"parse_error: {exc}")

        normalized = self._normalize_write_payload(payload)
        try:
            decision = MemoryWriteDecision.model_validate(normalized)
            logger.info(
                "memory agent write decision should_save=%s action=%s top_tag=%s target=%s superseded=%s reason=%s",
                decision.should_save,
                decision.action,
                decision.top_tag,
                decision.target_memory_id,
                decision.superseded_memory_ids,
                decision.reason,
            )
            return decision
        except Exception as exc:
            logger.warning("memory agent write decision failed validation: %s payload=%s", exc, payload)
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
        lines = ["可选 top_tag 列表（only-from）："]
        if top_tags:
            for tag in top_tags:
                description = tag.description or "(无描述)"
                lines.append(f"- {tag.name}: {description}")
        else:
            lines.append("- (无)")
        lines.append("")
        if always_context:
            lines.append("已知 always 上下文：")
            lines.append(always_context)
            lines.append("")
        lines.append("当前用户输入：")
        lines.append(user_prompt or "(空)")
        lines.append("")
        lines.append(
            "如果当前输入与历史记忆无明显关联，请返回 should_recall=false。"
            "否则返回 should_recall=true 并给出最相关的 top_tag 子集。"
        )
        return "\n".join(lines)

    def _parse_recall_decision(self, response: LLMResponse, allowed_top_tags: list[TopTag]) -> RecallDecision:
        allowed_names = {tag.name for tag in allowed_top_tags}
        content = response.content if isinstance(response.content, str) else ""
        try:
            payload = _extract_json_object(content)
        except Exception as exc:
            logger.warning("memory agent returned non-JSON recall decision: %r", content)
            return RecallDecision(should_recall=False, reason=f"parse_error: {exc}")

        try:
            decision = RecallDecision.model_validate(payload)
        except Exception as exc:
            logger.warning("memory agent recall decision failed validation: %s payload=%s", exc, payload)
            return RecallDecision(should_recall=False, reason=f"validation_error: {exc}")

        # Filter top_tags to allowed set.
        decision.top_tags = [name for name in decision.top_tags if name in allowed_names]
        if decision.should_recall and not decision.top_tags:
            decision.top_tags = sorted(allowed_names)
        logger.info(
            "memory agent recall decision should_recall=%s top_tags=%s sub_tags=%s reason=%s",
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
            logger.exception("memory agent LLM call failed: %s", exc)
            return LLMResponse(content="")

