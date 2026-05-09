import asyncio
import os
import tempfile
import unittest

from domain import events
from domain.domain import Message
from domain.session import Session
from infrstructure.event_bus import EventBus
from persistence.session_hooks import register_session_persistence_hooks
from persistence.session_repository import SqliteSessionRepository


def _run(coro):
    return asyncio.run(coro)


class SessionPersistenceHooksTests(unittest.TestCase):
    def make_repository(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        return SqliteSessionRepository(os.path.join(temp_dir.name, "service.sqlite3"))

    def test_session_lifecycle_events_persist_snapshot(self):
        repository = self.make_repository()
        bus = EventBus()
        register_session_persistence_hooks(bus, repository)

        async def scenario():
            session = Session(id="s1", agent_name="main")
            await bus.publish(events.SessionStartEvent(session_id="s1", session=session))
            session.messages.append(Message(role="user", content="hello"))
            await bus.publish(events.TurnEndEvent(session_id="s1", session=session))
            await bus.publish(events.SessionCloseEvent(session_id="s1", session=session))

        _run(scenario())

        loaded = repository.get("s1")
        self.assertEqual(loaded.messages[-1].content, "hello")
        self.assertEqual(repository.get_dao("s1").status, "closed")

    def test_unregister_stops_persistence(self):
        repository = self.make_repository()
        bus = EventBus()
        handle = register_session_persistence_hooks(bus, repository)
        handle.unregister()

        async def scenario():
            await bus.publish(events.SessionStartEvent(
                session_id="s1",
                session=Session(id="s1", agent_name="main"),
            ))

        _run(scenario())
        self.assertFalse(repository.exists("s1"))


if __name__ == "__main__":
    unittest.main()

