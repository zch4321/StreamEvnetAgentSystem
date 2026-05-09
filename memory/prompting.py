from __future__ import annotations

from domain.domain import Message
from domain.session import Session
from memory.models import MemoryEntry, RecallResult, SubTag, TopTag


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


def format_write_user_message(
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


def format_recall_user_message(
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


def extract_turn_excerpt(session: Session, *, max_messages: int = 8) -> str:
    """Extract a textual excerpt of the most recent turn from a session.

    Includes the latest user message and any subsequent assistant/tool
    messages, capped to ``max_messages`` total.
    """
    messages = session.messages
    last_user_index: int | None = None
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


# Backward-compatible helper names from the original MemoryAgent methods.
_format_write_user_message = format_write_user_message
_format_recall_user_message = format_recall_user_message

