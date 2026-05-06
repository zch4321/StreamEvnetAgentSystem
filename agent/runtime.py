import datetime

from domain.events import SessionStartEvent
from domain.domain import Session
from infrstructure.event_bus import EventBus


async def create_session(workspace, bus:EventBus, session_id=f"session-{datetime.datetime.now().isoformat()}"):
    messages = []
    session = Session(
        id=session_id,
        messages=messages,
        workspace=workspace,
    )

    event = SessionStartEvent(
        session_id= session.id,
        session=session,
    )

    event = await bus.publish(event)
    session = event.session
    return session


