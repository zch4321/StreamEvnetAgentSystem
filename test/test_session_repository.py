import os
import tempfile
import unittest

from domain.domain import Message, ToolCall, ToolCallFunction
from domain.session import Session
from persistence.session_repository import SqliteSessionRepository


class SessionRepositoryTests(unittest.TestCase):
    def make_repository(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        return SqliteSessionRepository(os.path.join(temp_dir.name, "service.sqlite3"))

    def test_save_and_get_session_snapshot(self):
        repository = self.make_repository()
        session = Session(
            id="s1",
            agent_name="main",
            messages=[Message(role="user", content="你好")],
            run_token=2,
            create_time=123.5,
        )

        repository.save(session)
        loaded = repository.get("s1")

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.id, "s1")
        self.assertEqual(loaded.agent_name, "main")
        self.assertEqual(loaded.run_token, 2)
        self.assertEqual(loaded.create_time, 123.5)
        self.assertEqual(len(loaded.messages), 1)
        self.assertEqual(loaded.messages[0].content, "你好")

    def test_save_updates_existing_session_without_changing_created_at(self):
        repository = self.make_repository()
        session = Session(id="s1", agent_name="main")
        repository.save(session)
        first_dao = repository.get_dao("s1")

        session.messages.append(Message(role="assistant", content="updated"))
        repository.save(session)
        second_dao = repository.get_dao("s1")
        loaded = repository.get("s1")

        self.assertEqual(first_dao.created_at, second_dao.created_at)
        self.assertEqual(loaded.messages[-1].content, "updated")

    def test_tool_calls_round_trip_through_messages_json(self):
        repository = self.make_repository()
        session = Session(
            id="s-tool",
            agent_name="main",
            messages=[Message(
                role="assistant",
                content="",
                tool_calls=[ToolCall(
                    id="tc1",
                    function=ToolCallFunction(name="search", arguments="{}"),
                )],
            )],
        )

        repository.save(session)
        loaded = repository.get("s-tool")

        self.assertEqual(loaded.messages[0].tool_calls[0].id, "tc1")
        self.assertEqual(loaded.messages[0].tool_calls[0].function.name, "search")

    def test_status_and_list_sessions(self):
        repository = self.make_repository()
        repository.save(Session(id="active", agent_name="main"))
        repository.save(Session(id="closed", agent_name="main"), status="closed")

        active_sessions = repository.list_sessions(status="active")
        closed_sessions = repository.list_sessions(status="closed")

        self.assertEqual({item.id for item in active_sessions}, {"active"})
        self.assertEqual({item.id for item in closed_sessions}, {"closed"})
        self.assertTrue(repository.exists("active"))

    def test_mark_closed_and_delete(self):
        repository = self.make_repository()
        repository.save(Session(id="s1", agent_name="main"))

        repository.mark_closed("s1")
        self.assertEqual(repository.get_dao("s1").status, "closed")

        repository.delete("s1")
        self.assertFalse(repository.exists("s1"))


if __name__ == "__main__":
    unittest.main()

