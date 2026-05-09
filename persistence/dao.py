from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping

from domain.domain import Message
from domain.session import Session
from persistence.sqlite import dumps_json, format_datetime, loads_json, parse_datetime, row_to_dict, utc_now

if TYPE_CHECKING:
	from memory.models import MemoryEntry, SubTag, TopTag


@dataclass(frozen=True)
class TopTagDao:
	name: str
	description: str = ""

	def to_domain(self) -> "TopTag":
		from memory.models import TopTag

		return TopTag(name=self.name, description=self.description)


@dataclass(frozen=True)
class SubTagDao:
	name: str
	top_tag: str
	description: str = ""

	def to_domain(self) -> "SubTag":
		from memory.models import SubTag

		return SubTag(name=self.name, top_tag=self.top_tag, description=self.description)


@dataclass(frozen=True)
class MemoryEntryDao:
	id: str
	top_tag: str
	sub_tags_json: str
	content: str
	summary: str
	timestamp: str
	update_timestamp: str
	source_session_id: str | None = None
	source_turn_range: str | None = None
	source_summary: str | None = None
	status: str = "active"
	confidence: float = 1.0
	importance: float = 0.5
	dedupe_key: str | None = None

	def to_domain(self) -> "MemoryEntry":
		from memory.models import MemoryEntry

		return MemoryEntry.model_validate({
			"id": self.id,
			"top_tag": self.top_tag,
			"sub_tags": loads_json(self.sub_tags_json, default=[]),
			"content": self.content,
			"summary": self.summary,
			"timestamp": parse_datetime(self.timestamp),
			"update_timestamp": parse_datetime(self.update_timestamp),
			"source_session_id": self.source_session_id,
			"source_turn_range": self.source_turn_range,
			"source_summary": self.source_summary,
			"status": self.status,
			"confidence": self.confidence,
			"importance": self.importance,
			"dedupe_key": self.dedupe_key,
		})


@dataclass(frozen=True)
class SessionDao:
	id: str
	agent_name: str
	messages_json: str
	run_token: int = 0
	create_time: float = 0.0
	status: str = "active"
	created_at: str = ""
	updated_at: str = ""

	def to_domain(self) -> Session:
		messages = [Message.model_validate(item) for item in loads_json(self.messages_json, default=[])]
		return Session(
			id=self.id,
			agent_name=self.agent_name,
			messages=messages,
			run_token=int(self.run_token),
			create_time=float(self.create_time),
		)


def top_tag_to_dao(tag: "TopTag") -> TopTagDao:
	return TopTagDao(name=tag.name, description=tag.description)


def top_tag_dao_from_row(row: Mapping[str, Any]) -> TopTagDao:
	payload = row_to_dict(row)
	return TopTagDao(name=payload["name"], description=payload.get("description") or "")


def sub_tag_to_dao(tag: "SubTag") -> SubTagDao:
	return SubTagDao(name=tag.name, top_tag=tag.top_tag, description=tag.description)


def sub_tag_dao_from_row(row: Mapping[str, Any]) -> SubTagDao:
	payload = row_to_dict(row)
	return SubTagDao(
		name=payload["name"],
		top_tag=payload["top_tag"],
		description=payload.get("description") or "",
	)


def memory_entry_to_dao(memory_entry: "MemoryEntry") -> MemoryEntryDao:
	return MemoryEntryDao(
		id=memory_entry.id,
		top_tag=memory_entry.top_tag,
		sub_tags_json=dumps_json(memory_entry.sub_tags),
		content=memory_entry.content,
		summary=memory_entry.summary,
		timestamp=format_datetime(memory_entry.timestamp),
		update_timestamp=format_datetime(memory_entry.update_timestamp),
		source_session_id=memory_entry.source_session_id,
		source_turn_range=memory_entry.source_turn_range,
		source_summary=memory_entry.source_summary,
		status=memory_entry.status,
		confidence=memory_entry.confidence,
		importance=memory_entry.importance,
		dedupe_key=memory_entry.dedupe_key,
	)


def memory_entry_dao_from_row(row: Mapping[str, Any]) -> MemoryEntryDao:
	payload = row_to_dict(row)
	return MemoryEntryDao(
		id=payload["id"],
		top_tag=payload["top_tag"],
		sub_tags_json=payload["sub_tags"],
		content=payload["content"],
		summary=payload["summary"],
		timestamp=payload["timestamp"],
		update_timestamp=payload["update_timestamp"],
		source_session_id=payload.get("source_session_id"),
		source_turn_range=payload.get("source_turn_range"),
		source_summary=payload.get("source_summary"),
		status=payload.get("status") or "active",
		confidence=payload.get("confidence", 1.0),
		importance=payload.get("importance", 0.5),
		dedupe_key=payload.get("dedupe_key"),
	)


def session_to_dao(
	session: Session,
	*,
	status: str = "active",
	created_at: datetime.datetime | str | None = None,
	updated_at: datetime.datetime | str | None = None,
) -> SessionDao:
	now = utc_now()
	created = created_at or now
	updated = updated_at or now
	created_text = created if isinstance(created, str) else format_datetime(created)
	updated_text = updated if isinstance(updated, str) else format_datetime(updated)
	return SessionDao(
		id=session.id,
		agent_name=session.agent_name,
		messages_json=dumps_json([message.to_message_block() for message in session.messages]),
		run_token=session.run_token,
		create_time=session.create_time,
		status=status,
		created_at=created_text,
		updated_at=updated_text,
	)


def session_dao_from_row(row: Mapping[str, Any]) -> SessionDao:
	payload = row_to_dict(row)
	return SessionDao(
		id=payload["id"],
		agent_name=payload.get("agent_name") or "default_agent",
		messages_json=payload["messages_json"],
		run_token=int(payload.get("run_token") or 0),
		create_time=float(payload.get("create_time") or 0),
		status=payload.get("status") or "active",
		created_at=payload.get("created_at") or "",
		updated_at=payload.get("updated_at") or "",
	)


