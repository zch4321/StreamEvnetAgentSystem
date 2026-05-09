from __future__ import annotations

from contextlib import closing

from domain.session import Session
from persistence.dao import SessionDao, session_dao_from_row, session_to_dao
from persistence.sqlite import SqliteDatabase, format_datetime, utc_now


SESSION_SCHEMA = [
	"""
	CREATE TABLE IF NOT EXISTS sessions (
		id TEXT PRIMARY KEY,
		agent_name TEXT NOT NULL,
		messages_json TEXT NOT NULL,
		run_token INTEGER NOT NULL DEFAULT 0,
		create_time REAL NOT NULL,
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
		self._ensure_current_schema()

	def _ensure_current_schema(self) -> None:
		expected_columns = {
			"id",
			"agent_name",
			"messages_json",
			"run_token",
			"create_time",
			"status",
			"created_at",
			"updated_at",
		}
		with closing(self._connect()) as conn:
			columns = {row["name"] for row in conn.execute("PRAGMA table_info(sessions)").fetchall()}
			legacy_columns = {"workspace", "env_json"}
			if expected_columns.issubset(columns) and columns.isdisjoint(legacy_columns):
				return

			now = format_datetime(utc_now())
			agent_name_expr = "agent_name" if "agent_name" in columns else "'default_agent'"
			messages_expr = "messages_json" if "messages_json" in columns else "'[]'"
			run_token_expr = "run_token" if "run_token" in columns else "0"
			create_time_expr = "create_time" if "create_time" in columns else "strftime('%s', 'now')"
			status_expr = "status" if "status" in columns else "'active'"
			created_at_expr = "created_at" if "created_at" in columns else f"'{now}'"
			updated_at_expr = "updated_at" if "updated_at" in columns else f"'{now}'"

			conn.execute("BEGIN")
			try:
				conn.execute("ALTER TABLE sessions RENAME TO sessions_legacy")
				conn.execute(SESSION_SCHEMA[0])
				conn.execute(f"""
					INSERT INTO sessions(
						id, agent_name, messages_json, run_token, create_time, status, created_at, updated_at
					)
					SELECT
						id,
						COALESCE(NULLIF({agent_name_expr}, ''), 'default_agent'),
						COALESCE({messages_expr}, '[]'),
						COALESCE({run_token_expr}, 0),
						COALESCE({create_time_expr}, strftime('%s', 'now')),
						COALESCE({status_expr}, 'active'),
						COALESCE({created_at_expr}, '{now}'),
						COALESCE({updated_at_expr}, '{now}')
					FROM sessions_legacy
				""")
				conn.execute("DROP TABLE sessions_legacy")
				for statement in SESSION_SCHEMA[1:]:
					conn.execute(statement)
				conn.execute("COMMIT")
			except Exception:
				conn.execute("ROLLBACK")
				raise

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
					id, agent_name, messages_json, run_token, create_time, status, created_at, updated_at
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
				ON CONFLICT(id) DO UPDATE SET
					agent_name = excluded.agent_name,
					messages_json = excluded.messages_json,
					run_token = excluded.run_token,
					create_time = excluded.create_time,
					status = excluded.status,
					updated_at = excluded.updated_at
			""", (
				dao.id,
				dao.agent_name,
				dao.messages_json,
				dao.run_token,
				dao.create_time,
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

