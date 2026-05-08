from __future__ import annotations

import datetime
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from pydantic import BaseModel


def _json_default(value: Any):
	if isinstance(value, BaseModel):
		return value.model_dump(mode="json", exclude_none=True)
	if isinstance(value, datetime.datetime):
		return value.isoformat()
	if isinstance(value, datetime.date):
		return value.isoformat()
	raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def dumps_json(value: Any) -> str:
	return json.dumps(value, ensure_ascii=False, default=_json_default)


def loads_json(value: str | bytes | bytearray | None, default: Any = None) -> Any:
	if value is None:
		return default
	return json.loads(value)


def format_datetime(value: datetime.datetime) -> str:
	return value.isoformat()


def parse_datetime(value: str) -> datetime.datetime:
	return datetime.datetime.fromisoformat(value)


def utc_now() -> datetime.datetime:
	return datetime.datetime.now(datetime.UTC)


def row_to_dict(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
	return dict(row)


class SqliteDatabase:
	"""Small shared SQLite helper for repository implementations."""

	def __init__(self, db_path: str):
		self.db_path = str(db_path)
		self._ensure_parent_dir()

	def _ensure_parent_dir(self) -> None:
		if self.db_path == ":memory:":
			return
		parent = Path(self.db_path).expanduser().parent
		if str(parent) and str(parent) != ".":
			parent.mkdir(parents=True, exist_ok=True)

	def connect(self) -> sqlite3.Connection:
		conn = sqlite3.connect(self.db_path, isolation_level=None)
		conn.row_factory = sqlite3.Row
		conn.execute("PRAGMA foreign_keys = ON")
		return conn

	def init_schema(self, statements: Iterable[str]) -> None:
		with closing(self.connect()) as conn:
			for statement in statements:
				conn.execute(statement)

	def execute(self, statement: str, parameters: Sequence[Any] = ()) -> None:
		with closing(self.connect()) as conn:
			conn.execute(statement, parameters)

	def executemany(self, statement: str, parameters: Iterable[Sequence[Any]]) -> None:
		with closing(self.connect()) as conn:
			conn.executemany(statement, parameters)

	def fetchone(self, statement: str, parameters: Sequence[Any] = ()) -> sqlite3.Row | None:
		with closing(self.connect()) as conn:
			return conn.execute(statement, parameters).fetchone()

	def fetchall(self, statement: str, parameters: Sequence[Any] = ()) -> list[sqlite3.Row]:
		with closing(self.connect()) as conn:
			return conn.execute(statement, parameters).fetchall()


