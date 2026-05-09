from __future__ import annotations

import argparse
import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from domain import events
from domain.domain import Message
from domain.llmmodel import LLMModel
from domain.session import Session
from infrstructure.config import Config
from infrstructure.config_file import load_config
from infrstructure.logger import configure_logging
from interceptor.event_logger import EventLoggerHandle, log_all_event
from service.bootstrap import ServiceRuntime, build_service_runtime


class CreateSessionRequest(BaseModel):
    session_id: str | None = None
    agent_name: str | None = None


class PromptRequest(BaseModel):
    content: str
    agent_name: str | None = None
    provider: str | None = None
    model: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CancelRequest(BaseModel):
    agent_name: str | None = None


class SessionSummary(BaseModel):
    id: str
    agent_name: str
    message_count: int
    run_token: int
    create_time: float
    status: str = "active"


class PromptResponse(BaseModel):
    session: dict[str, Any]
    assistant_message: dict[str, Any] | None = None


def resolve_session_db_path(config: Config, config_path: Path, db_override: str | Path | None) -> Path:
    if db_override is not None:
        return Path(db_override).expanduser()

    db_path = Path(config.persistence_config.session_db_path).expanduser()
    if db_path.is_absolute():
        return db_path
    return config_path.parent / db_path


def _select_agent_name(config: Config, agent_name: str | None) -> str:
    resolved_agent_name = agent_name or config.system_config.default_agent
    if resolved_agent_name not in config.agents_config:
        raise ValueError(f"Agent {resolved_agent_name} not found in config.agents_config")
    return resolved_agent_name


def _select_provider_name(config: Config, provider_name: str | None) -> str:
    if provider_name is not None:
        if provider_name not in config.providers_config:
            raise ValueError(f"Provider {provider_name} not found in config.providers_config")
        return provider_name

    if len(config.providers_config) == 1:
        return next(iter(config.providers_config))
    if not config.providers_config:
        raise ValueError("No providers configured")
    raise ValueError("Multiple providers configured; specify provider")


def select_model(config: Config, request: PromptRequest) -> LLMModel:
    resolved_agent_name = _select_agent_name(config, request.agent_name)
    resolved_provider_name = _select_provider_name(config, request.provider)
    agent_config = config.agents_config[resolved_agent_name]
    return LLMModel(
        name=request.model or agent_config.model or config.system_config.default_model,
        provider=resolved_provider_name,
        meta=request.metadata,
    )


def _session_to_dict(session: Session) -> dict[str, Any]:
    return session.model_dump(mode="json")


def _message_to_dict(message: Message | None) -> dict[str, Any] | None:
    if message is None:
        return None
    return message.model_dump(mode="json", exclude_none=True)


def _last_assistant_message(session: Session) -> Message | None:
    for message in reversed(session.messages):
        if message.role == "assistant":
            return message
    return None


def _session_summary(runtime: ServiceRuntime, session: Session) -> SessionSummary:
    dao = runtime.session_repository.get_dao(session.id)
    return SessionSummary(
        id=session.id,
        agent_name=session.agent_name,
        message_count=len(session.messages),
        run_token=session.run_token,
        create_time=session.create_time,
        status=dao.status if dao is not None else "active",
    )


def _sse(event_name: str, payload: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False, default=str)}\n\n"


def _event_to_sse(event: events.Event) -> list[tuple[str, dict[str, Any]]]:
    if isinstance(event, events.LLMChunkEvent):
        items: list[tuple[str, dict[str, Any]]] = []
        for chunk in event.stream_chunks:
            if chunk.content or chunk.reasoning_content:
                items.append((
                    "token",
                    {
                        "content": chunk.content,
                        "reasoning_content": chunk.reasoning_content,
                    },
                ))
        return items

    if isinstance(event, events.BeforeToolCallEvent):
        return [("tool_call_start", {
            "tool_call_id": event.tool_call.id,
            "name": event.tool_call.function.name,
            "arguments": event.tool_call.function.arguments,
        })]

    if isinstance(event, events.AfterToolCallEvent):
        return [("tool_call_result", {
            "tool_call_id": event.tool_call.id,
            "name": event.tool_call.function.name,
            "content": event.tool_call_result.content,
        })]

    if isinstance(event, events.TurnEndEvent):
        return [("turn_end", {
            "session_id": event.session_id,
            "message_count": len(event.session.messages),
        })]

    return []


def _runtime(app: FastAPI) -> ServiceRuntime:
    return app.state.runtime


def _get_session(runtime: ServiceRuntime, session_id: str) -> Session:
    session = runtime.session_repository.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return session


def create_app(
    config_path: str | Path,
    *,
    db_path: str | Path | None = None,
    runtime: ServiceRuntime | None = None,
    enable_event_logger: bool = True,
) -> FastAPI:
    config_file = Path(config_path)
    if runtime is None:
        config = load_config(config_file)
        configure_logging(config.logging_config)
        runtime = build_service_runtime(
            config,
            db_path=resolve_session_db_path(config, config_file, db_path),
        )
    else:
        config = runtime.config

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.event_logger_handle = None
        if enable_event_logger:
            app.state.event_logger_handle = log_all_event(
                runtime.event_bus,
                config=config.event_logging_config,
            )
        try:
            yield
        finally:
            handle: EventLoggerHandle | None = app.state.event_logger_handle
            if handle is not None:
                await handle.stop()
                app.state.event_logger_handle = None
            logging.shutdown()

    app = FastAPI(title="StreamEventAgentSystem API", lifespan=lifespan)
    app.state.runtime = runtime
    app.state.event_logger_handle = None

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/sessions")
    async def create_session(request: CreateSessionRequest) -> dict[str, Any]:
        session_id = request.session_id or f"session-{uuid.uuid4().hex[:12]}"
        try:
            session = await _runtime(app).service.create_session(session_id, request.agent_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return _session_to_dict(session)

    @app.get("/sessions")
    async def list_sessions(
        status: str | None = None,
        limit: int = Query(default=20, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict[str, Any]]:
        runtime = _runtime(app)
        return [
            item.model_dump(mode="json")
            for item in (
                _session_summary(runtime, session)
                for session in runtime.service.list_sessions(status=status, limit=limit, offset=offset)
            )
        ]

    @app.get("/sessions/{session_id}")
    async def get_session(session_id: str) -> dict[str, Any]:
        return _session_to_dict(_get_session(_runtime(app), session_id))

    @app.post("/sessions/{session_id}/close")
    async def close_session(session_id: str) -> dict[str, Any]:
        try:
            session = await _runtime(app).service.close_session(session_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return _session_to_dict(session)

    @app.post("/sessions/{session_id}/cancel")
    async def cancel_session(session_id: str, request: CancelRequest | None = None) -> dict[str, Any]:
        runtime = _runtime(app)
        session = _get_session(runtime, session_id)
        agent_name = (request.agent_name if request is not None else None) or session.agent_name
        try:
            runtime.service.stop_running(agent_name)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "session_id": session_id, "agent_name": agent_name}

    @app.post("/sessions/{session_id}/messages")
    async def prompt(session_id: str, request: PromptRequest) -> PromptResponse:
        runtime = _runtime(app)
        try:
            model = select_model(runtime.config, request)
            session = await runtime.service.prompt(
                request.content,
                session_id,
                model,
                agent_name=request.agent_name,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        return PromptResponse(
            session=_session_to_dict(session),
            assistant_message=_message_to_dict(_last_assistant_message(session)),
        )

    async def stream_events(session_id: str, request: PromptRequest) -> AsyncIterator[str]:
        runtime = _runtime(app)
        queue: asyncio.Queue[events.Event] = asyncio.Queue()
        runtime.event_bus.subscribe(queue)
        turn_end_sent = False
        prompt_task: asyncio.Task[Session] | None = None
        try:
            model = select_model(runtime.config, request)
            prompt_task = asyncio.create_task(
                runtime.service.prompt(
                    request.content,
                    session_id,
                    model,
                    agent_name=request.agent_name,
                )
            )

            while True:
                if prompt_task.done() and queue.empty():
                    break

                get_task = asyncio.create_task(queue.get())
                done, pending = await asyncio.wait(
                    {get_task, prompt_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for pending_task in pending:
                    if pending_task is get_task:
                        pending_task.cancel()

                if get_task in done:
                    event = get_task.result()
                    if event.session_id != session_id:
                        continue
                    for event_name, payload in _event_to_sse(event):
                        if event_name == "turn_end":
                            turn_end_sent = True
                        yield _sse(event_name, payload)

            session = await prompt_task
            assistant_message = _last_assistant_message(session)
            if assistant_message is not None:
                yield _sse("message_complete", {"message": _message_to_dict(assistant_message)})
            if not turn_end_sent:
                yield _sse("turn_end", {
                    "session_id": session.id,
                    "message_count": len(session.messages),
                })
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})
        finally:
            runtime.event_bus.unsubscribe(queue)
            if prompt_task is not None and not prompt_task.done():
                prompt_task.cancel()

    @app.post("/sessions/{session_id}/messages/stream")
    async def prompt_stream(session_id: str, request: PromptRequest) -> StreamingResponse:
        return StreamingResponse(
            stream_events(session_id, request),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the StreamEventAgentSystem API server.")
    parser.add_argument("--config", required=True, help="Path to a JSON config file.")
    parser.add_argument("--db", default=None, help="Override persistence_config.session_db_path from the config file.")
    parser.add_argument("--host", default="127.0.0.1", help="Host to bind.")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind.")
    parser.add_argument("--no-events", action="store_true", help="Disable backend event logging.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = create_app(
        args.config,
        db_path=args.db,
        enable_event_logger=not args.no_events,
    )
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())