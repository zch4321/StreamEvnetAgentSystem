from __future__ import annotations

from contextlib import closing

from domain.domain import Session
from persistence.dao import SessionDao, session_dao_from_row, session_to_dao
from persistence.sqlite import SqliteDatabase, format_datetime, utc_now


SESSION_SCHEMA = [
	"""
	CREATE TABLE IF NOT EXISTS sessions (
		id TEXT PRIMARY KEY,
		workspace TEXT NOT NULL,
		env_json TEXT NOT NULL,
		messages_json TEXT NOT NULL,
		status TEXT NOT NULL DEFAULT 'active',
		created_at TEXT NOT NULL,
		updated_at TEXT NOT NULL
	)
	""",
	"CREATE INDEX IF NOT EXISTS idx_sessions_updated_at ON sessions(updated_at)",
	"CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status)",
]


class SqliteSessionRepository:
	def __init__(self, db_path: str):
		self.db_path = str(db_path)
		self.db = SqliteDatabase(self.db_path)
		self.init_db()

	def _connect(self):
		return self.db.connect()

	def init_db(self) -> None:
		self.db.init_schema(SESSION_SCHEMA)

	def get_dao(self, session_id: str) -> SessionDao | None:
		with closing(self._connect()) as conn:
			row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
		return session_dao_from_row(row) if row else None

	def get(self, session_id: str) -> Session | None:
		dao = self.get_dao(session_id)
		return dao.to_domain() if dao else None

	def exists(self, session_id: str) -> bool:
		with closing(self._connect()) as conn:
			row = conn.execute("SELECT 1 FROM sessions WHERE id = ? LIMIT 1", (session_id,)).fetchone()
		return row is not None

	def save(self, session: Session, *, status: str = "active") -> Session:
		existing = self.get_dao(session.id)
		now = format_datetime(utc_now())
		dao = session_to_dao(
			session,
			status=status,
			created_at=existing.created_at if existing else now,
			updated_at=now,
		)
		with closing(self._connect()) as conn:
			conn.execute("""
				INSERT INTO sessions(
					id, workspace, env_json, messages_json, status, created_at, updated_at
				) VALUES (?, ?, ?, ?, ?, ?, ?)
				ON CONFLICT(id) DO UPDATE SET
					workspace = excluded.workspace,
					env_json = excluded.env_json,
					messages_json = excluded.messages_json,
					status = excluded.status,
					updated_at = excluded.updated_at
			""", (
				dao.id,
				dao.workspace,
				dao.env_json,
				dao.messages_json,
				dao.status,
				dao.created_at,
				dao.updated_at,
			))
		return session

	def mark_closed(self, session_id: str) -> None:
		with closing(self._connect()) as conn:
			conn.execute(
				"UPDATE sessions SET status = ?, updated_at = ? WHERE id = ?",
				("closed", format_datetime(utc_now()), session_id),
			)

	def delete(self, session_id: str) -> None:
		with closing(self._connect()) as conn:
			conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

	def list_sessions(
		self,
		*,
		status: str | None = None,
		limit: int = 20,
		offset: int = 0,
	) -> list[Session]:
		clauses: list[str] = []
		params: list[object] = []
		if status is not None:
			clauses.append("status = ?")
			params.append(status)

		where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
		query = f"SELECT * FROM sessions {where} ORDER BY updated_at DESC LIMIT ? OFFSET ?"
		params.extend([limit, offset])
		with closing(self._connect()) as conn:
			rows = conn.execute(query, params).fetchall()
		return [session_dao_from_row(row).to_domain() for row in rows]


SessionRepository = SqliteSessionRepository

