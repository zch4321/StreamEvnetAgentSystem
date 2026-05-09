from __future__ import annotations

import datetime
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


class TopTag(BaseModel):
    name: str
    description: str = ""


class SubTag(BaseModel):
    name: str
    top_tag: str
    description: str = ""


class MemoryEntry(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    top_tag: str
    sub_tags: list[str] = Field(default_factory=list)
    content: str
    summary: str
    timestamp: datetime.datetime = Field(default_factory=utc_now)
    update_timestamp: datetime.datetime = Field(default_factory=utc_now)
    source_session_id: str | None = None
    source_turn_range: str | None = None
    source_summary: str | None = None
    status: Literal["active", "archived", "superseded", "deleted"] = "active"
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    dedupe_key: str | None = None


class MemoryWriteTask(BaseModel):
    task_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    content: str
    summary: str | None = None
    top_tag: str | None = None
    sub_tags: list[str] = Field(default_factory=list)
    source_session_id: str | None = None
    source_turn_range: str | None = None
    source_summary: str | None = None
    dedupe_key: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    retry_count: int = 0
    max_retries: int = 3
    created_at: datetime.datetime = Field(default_factory=utc_now)


class SubTagProposal(BaseModel):
    """Sub-tag a memory service wants to associate with a memory entry.

    ``is_new=True`` means the LLM intends to create a new sub_tag; the
    service layer is still responsible for governance checks before
    writing it.
    """

    name: str
    description: str = ""
    is_new: bool = False


class MemoryWriteDecision(BaseModel):
    """Structured decision returned by the LLM-driven memory policy."""

    should_save: bool = False
    action: Literal["create", "update", "supersede", "skip"] = "create"
    top_tag: str | None = None
    sub_tags: list[SubTagProposal] = Field(default_factory=list)
    summary: str = ""
    content: str = ""
    target_memory_id: str | None = None
    superseded_memory_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    importance: float = Field(default=0.5, ge=0.0, le=1.0)
    reason: str = ""


class RecallDecision(BaseModel):
    """Structured recall gate decision returned by the LLM-driven memory policy."""

    should_recall: bool = False
    top_tags: list[str] = Field(default_factory=list)
    sub_tags: list[str] = Field(default_factory=list)
    reason: str = ""


class MemoryWriteResult(BaseModel):
    task_id: str
    accepted: bool = True
    action: Literal[
        "queued",
        "created",
        "updated",
        "superseded",
        "duplicate",
        "skipped",
        "failed",
    ] = "queued"
    memory_id: str | None = None
    superseded_memory_ids: list[str] = Field(default_factory=list)
    error: str | None = None
    decision: MemoryWriteDecision | None = None


class RecallResult(BaseModel):
    query: str
    memories: list[MemoryEntry] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
    decision: RecallDecision | None = None

