from __future__ import annotations

import datetime
import json
import sqlite3
from contextlib import closing
from typing import Protocol

from infrstructure.config import MemoryConfig
from memory.domain import MemoryEntry, TopTag, SubTag, utc_now


class MemoryBackend(Protocol):
    def save(self, memory_entry: MemoryEntry) -> MemoryEntry:
        """Save a memory entry."""
        ...

    def get(self, id: str) -> MemoryEntry | None:
        """Get memory entries based on the context."""
        ...

    def get_by_dedupe_key(self, dedupe_key: str) -> MemoryEntry | None:
        ...

    def list_top_tags(self) -> list[TopTag]:
        ...

    def list_sub_tags(self, top_tag: str | TopTag) -> list[SubTag]:
        ...

    def add_top_tag(self, name: str, description: str) -> TopTag:
        ...

    def add_sub_tag(self, name: str, top_tag: str | TopTag, description: str) -> SubTag:
        ...

    def add_memory(self, memory_entry: MemoryEntry) -> MemoryEntry:
        ...

    def list_memory(
            self,
            top_tag: TopTag | str | None = None,
            sub_tags: SubTag | str | list[SubTag | str] | None = None,
            limit: int = 20,
            offset: int = 0,
            status: str = "active") -> list[MemoryEntry]:
        ...


class SqliteBackend:
    def __init__(self, db_path, memory_config: MemoryConfig):
        self.db_path = db_path
        self.config = memory_config
        self.init_db()

    def _connect(self):
        conn = sqlite3.connect(self.db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        return conn

    def init_db(self):
        """Initialize the SQLite database with the necessary tables."""
        with closing(self._connect()) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS top_tags (
                    name TEXT PRIMARY KEY,
                    description TEXT NOT NULL DEFAULT ''
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sub_tags (
                    name TEXT NOT NULL,
                    top_tag TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (name, top_tag),
                    FOREIGN KEY (top_tag) REFERENCES top_tags(name) ON DELETE CASCADE
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS memory_entries (
                    id TEXT PRIMARY KEY,
                    top_tag TEXT NOT NULL,
                    sub_tags TEXT NOT NULL,
                    content TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    update_timestamp TEXT NOT NULL,
                    source_session_id TEXT,
                    source_turn_range TEXT,
                    source_summary TEXT,
                    status TEXT NOT NULL DEFAULT 'active',
                    confidence REAL NOT NULL DEFAULT 1.0,
                    importance REAL NOT NULL DEFAULT 0.5,
                    dedupe_key TEXT UNIQUE,
                    FOREIGN KEY (top_tag) REFERENCES top_tags(name)
                )
            """)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_top_status ON memory_entries(top_tag, status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_memory_updated ON memory_entries(update_timestamp)")
            conn.executemany(
                "INSERT OR IGNORE INTO top_tags(name, description) VALUES (?, ?)",
                list(self.config.default_top_tags.items()),
            )

    @staticmethod
    def _normalize_top_tag(top_tag: str | TopTag) -> str:
        return top_tag.name if isinstance(top_tag, TopTag) else top_tag

    @staticmethod
    def _normalize_sub_tag(sub_tag: SubTag | str) -> str:
        return sub_tag.name if isinstance(sub_tag, SubTag) else sub_tag

    @staticmethod
    def _parse_datetime(value: str) -> datetime.datetime:
        return datetime.datetime.fromisoformat(value)

    def _row_to_memory(self, row: sqlite3.Row) -> MemoryEntry:
        payload = dict(row)
        payload["sub_tags"] = json.loads(payload["sub_tags"])
        payload["timestamp"] = self._parse_datetime(payload["timestamp"])
        payload["update_timestamp"] = self._parse_datetime(payload["update_timestamp"])
        return MemoryEntry.model_validate(payload)

    def save(self, memory_entry: MemoryEntry) -> MemoryEntry:
        """Save a memory entry to the SQLite database."""
        with closing(self._connect()) as conn:
            conn.execute("""
                INSERT INTO memory_entries(
                    id, top_tag, sub_tags, content, summary, timestamp, update_timestamp,
                    source_session_id, source_turn_range, source_summary, status,
                    confidence, importance, dedupe_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                memory_entry.id,
                memory_entry.top_tag,
                json.dumps(memory_entry.sub_tags, ensure_ascii=False),
                memory_entry.content,
                memory_entry.summary,
                memory_entry.timestamp.isoformat(),
                memory_entry.update_timestamp.isoformat(),
                memory_entry.source_session_id,
                memory_entry.source_turn_range,
                memory_entry.source_summary,
                memory_entry.status,
                memory_entry.confidence,
                memory_entry.importance,
                memory_entry.dedupe_key,
            ))
        return memory_entry

    def get(self, id: str) -> MemoryEntry | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (id,)).fetchone()
        return self._row_to_memory(row) if row else None

    def get_by_dedupe_key(self, dedupe_key: str) -> MemoryEntry | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM memory_entries WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
        return self._row_to_memory(row) if row else None

    def list_top_tags(self) -> list[TopTag]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT name, description FROM top_tags ORDER BY name").fetchall()
        return [TopTag(name=row["name"], description=row["description"]) for row in rows]

    def list_sub_tags(self, top_tag: str | TopTag) -> list[SubTag]:
        top_tag_name = self._normalize_top_tag(top_tag)
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT name, top_tag, description FROM sub_tags WHERE top_tag = ? ORDER BY name",
                (top_tag_name,),
            ).fetchall()
        return [SubTag(name=row["name"], top_tag=row["top_tag"], description=row["description"]) for row in rows]

    def add_top_tag(self, name: str, description: str) -> TopTag:
        tag = TopTag(name=name, description=description)
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO top_tags(name, description) VALUES (?, ?)",
                (tag.name, tag.description),
            )
        return tag

    def add_sub_tag(self, name: str, top_tag: str | TopTag, description: str) -> SubTag:
        tag = SubTag(name=name, top_tag=self._normalize_top_tag(top_tag), description=description)
        with closing(self._connect()) as conn:
            conn.execute(
                "INSERT INTO sub_tags(name, top_tag, description) VALUES (?, ?, ?)",
                (tag.name, tag.top_tag, tag.description),
            )
        return tag

    def update_top_tag(self, name: str, description: str) -> TopTag:
        with closing(self._connect()) as conn:
            conn.execute("UPDATE top_tags SET description = ? WHERE name = ?", (description, name))
        return TopTag(name=name, description=description)

    def update_sub_tag(self, name: str, top_tag: str | TopTag, description: str) -> SubTag:
        top_tag_name = self._normalize_top_tag(top_tag)
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE sub_tags SET description = ? WHERE name = ? AND top_tag = ?",
                (description, name, top_tag_name),
            )
        return SubTag(name=name, top_tag=top_tag_name, description=description)

    def delete_top_tag(self, name: str):
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM top_tags WHERE name = ?", (name,))

    def delete_sub_tag(self, name: str, top_tag: str | TopTag):
        top_tag_name = self._normalize_top_tag(top_tag)
        with closing(self._connect()) as conn:
            conn.execute("DELETE FROM sub_tags WHERE name = ? AND top_tag = ?", (name, top_tag_name))

    def add_memory(self, memory_entry: MemoryEntry) -> MemoryEntry:
        return self.save(memory_entry)

    def update_memory(self, memory_entry: MemoryEntry) -> MemoryEntry:
        memory_entry.update_timestamp = utc_now()
        with closing(self._connect()) as conn:
            conn.execute("""
                UPDATE memory_entries SET
                    top_tag = ?, sub_tags = ?, content = ?, summary = ?, update_timestamp = ?,
                    source_session_id = ?, source_turn_range = ?, source_summary = ?, status = ?,
                    confidence = ?, importance = ?, dedupe_key = ?
                WHERE id = ?
            """, (
                memory_entry.top_tag,
                json.dumps(memory_entry.sub_tags, ensure_ascii=False),
                memory_entry.content,
                memory_entry.summary,
                memory_entry.update_timestamp.isoformat(),
                memory_entry.source_session_id,
                memory_entry.source_turn_range,
                memory_entry.source_summary,
                memory_entry.status,
                memory_entry.confidence,
                memory_entry.importance,
                memory_entry.dedupe_key,
                memory_entry.id,
            ))
        return memory_entry

    def list_memory(
            self, top_tag: TopTag | str | None = None,
            sub_tags: SubTag | str | list[SubTag | str] | None = None,
            limit: int=20,
            offset: int=0,
            status: str = "active") -> list[MemoryEntry]:
        """按时间降序列出符合条件的记忆条目，默认返回最新的20条。"""
        clauses = ["status = ?"]
        params: list[object] = [status]
        if top_tag is not None:
            clauses.append("top_tag = ?")
            params.append(self._normalize_top_tag(top_tag))
        query = f"SELECT * FROM memory_entries WHERE {' AND '.join(clauses)} ORDER BY update_timestamp DESC LIMIT ? OFFSET ?"
        params.extend([limit, offset])
        with closing(self._connect()) as conn:
            rows = conn.execute(query, params).fetchall()

        memories = [self._row_to_memory(row) for row in rows]
        if sub_tags is None:
            return memories
        requested = sub_tags if isinstance(sub_tags, list) else [sub_tags]
        requested_names = {self._normalize_sub_tag(item) for item in requested}
        return [memory for memory in memories if requested_names.intersection(memory.sub_tags)]

