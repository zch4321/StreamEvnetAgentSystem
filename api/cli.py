from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import sys
import uuid
from pathlib import Path
from typing import Sequence

from domain import events
from domain.domain import Message
from domain.llmmodel import LLMModel
from domain.session import Session
from infrstructure.config import Config
from infrstructure.config_file import load_config
from infrstructure.logger import configure_logging
from interceptor.event_logger import log_all_event
from service.bootstrap import ServiceRuntime, build_service_runtime


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the StreamEventAgentSystem CLI frontend.")
    parser.add_argument("--config", required=True, help="Path to a JSON config file.")
    parser.add_argument("--db", default=None, help="Override persistence_config.session_db_path from the config file.")
    parser.add_argument("--session-id", default=None, help="Session id to use. Defaults to a generated id.")
    parser.add_argument("--agent", default=None, help="Agent name. Defaults to system_config.default_agent.")
    parser.add_argument("--provider", default=None, help="Provider key from providers_config.")
    parser.add_argument("--model", default=None, help="Model name. Defaults to the selected agent model.")
    parser.add_argument("--prompt", "-p", default=None, help="Run one prompt and exit instead of opening the REPL.")
    parser.add_argument("--stream", action="store_true", help="Print LLM chunks as they arrive.")
    parser.add_argument("--events", action="store_true", help="Log backend events while the CLI is running. Enabled by default.")
    parser.add_argument("--no-events", action="store_true", help="Disable backend event logging for this CLI run.")
    parser.add_argument("--list-sessions", action="store_true", help="List persisted sessions and exit.")
    return parser


def resolve_session_db_path(config: Config, config_path: Path, db_override: str | None) -> Path:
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
        raise ValueError("No providers configured. Add providers_config or pass a config file that contains one.")
    raise ValueError("Multiple providers configured. Use --provider to choose one.")


def select_model(config: Config, *, agent_name: str | None, provider_name: str | None, model_name: str | None) -> LLMModel:
    resolved_agent_name = _select_agent_name(config, agent_name)
    resolved_provider_name = _select_provider_name(config, provider_name)
    agent_config = config.agents_config[resolved_agent_name]
    return LLMModel(
        name=model_name or agent_config.model or config.system_config.default_model,
        provider=resolved_provider_name,
    )


def last_assistant_content(session: Session) -> str:
    for message in reversed(session.messages):
        if message.role == "assistant" and isinstance(message.content, str):
            return message.content
    return ""


def _format_message(message: Message) -> str:
    content = message.content if isinstance(message.content, str) else str(message.content)
    return f"[{message.role}] {content}"


async def _stream_llm_chunks(runtime: ServiceRuntime, session_id: str, printed: list[bool]) -> None:
    queue: asyncio.Queue[events.Event] = asyncio.Queue()
    runtime.event_bus.subscribe(queue, events.EventType.llm_chunk)
    try:
        while True:
            event = await queue.get()
            if event.session_id != session_id or not isinstance(event, events.LLMChunkEvent):
                continue
            for chunk in event.stream_chunks:
                if chunk.content:
                    print(chunk.content, end="", flush=True)
                    printed[0] = True
    finally:
        runtime.event_bus.unsubscribe(queue, events.EventType.llm_chunk)


async def run_prompt(
    runtime: ServiceRuntime,
    *,
    user_input: str,
    session_id: str,
    model: LLMModel,
    agent_name: str | None,
    stream: bool,
) -> Session:
    printed = [False]
    stream_task = None
    if stream:
        stream_task = asyncio.create_task(_stream_llm_chunks(runtime, session_id, printed))
    try:
        session = await runtime.service.prompt(user_input, session_id, model, agent_name=agent_name)
    finally:
        if stream_task is not None:
            stream_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stream_task

    if stream and printed[0]:
        print()
    else:
        print(last_assistant_content(session) or "<no assistant response>")
    return session


def print_sessions(runtime: ServiceRuntime) -> None:
    sessions = runtime.service.list_sessions(limit=100)
    if not sessions:
        print("No sessions found.")
        return
    for session in sessions:
        print(f"{session.id}\tagent={session.agent_name}\tmessages={len(session.messages)}\trun_token={session.run_token}")


async def repl(runtime: ServiceRuntime, *, session_id: str, model: LLMModel, agent_name: str | None, stream: bool) -> None:
    print(f"Session: {session_id}")
    print("Type :help for commands, :exit to quit.")
    current_session_id = session_id
    while True:
        try:
            user_input = input("> ").strip()
        except EOFError:
            print()
            break

        if not user_input:
            continue
        if user_input in {":exit", ":quit"}:
            break
        if user_input == ":help":
            print(":sessions | :history | :new [session_id] | :close | :exit")
            continue
        if user_input == ":sessions":
            print_sessions(runtime)
            continue
        if user_input == ":history":
            session = runtime.session_repository.get(current_session_id)
            if session is None:
                print("No history for this session.")
            else:
                for message in session.messages:
                    print(_format_message(message))
            continue
        if user_input.startswith(":new"):
            parts = user_input.split(maxsplit=1)
            current_session_id = parts[1].strip() if len(parts) > 1 else f"session-{uuid.uuid4().hex[:12]}"
            await runtime.service.create_session(current_session_id, agent_name=agent_name)
            print(f"Session: {current_session_id}")
            continue
        if user_input == ":close":
            await runtime.service.close_session(current_session_id)
            print(f"Closed session: {current_session_id}")
            continue

        await run_prompt(
            runtime,
            user_input=user_input,
            session_id=current_session_id,
            model=model,
            agent_name=agent_name,
            stream=stream,
        )


async def async_main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    config = load_config(config_path)
    configure_logging(config.logging_config)
    runtime = build_service_runtime(config, db_path=resolve_session_db_path(config, config_path, args.db))
    event_logger = log_all_event(runtime.event_bus, config=config.event_logging_config) if not args.no_events else None
    try:
        if args.list_sessions:
            print_sessions(runtime)
            return 0

        model = select_model(config, agent_name=args.agent, provider_name=args.provider, model_name=args.model)

        session_id = args.session_id or f"session-{uuid.uuid4().hex[:12]}"
        if args.prompt is not None:
            await run_prompt(
                runtime,
                user_input=args.prompt,
                session_id=session_id,
                model=model,
                agent_name=args.agent,
                stream=args.stream,
            )
            return 0

        await runtime.service.create_session(session_id, agent_name=args.agent)
        await repl(runtime, session_id=session_id, model=model, agent_name=args.agent, stream=args.stream)
        return 0
    finally:
        if event_logger is not None:
            await event_logger.stop()


def main(argv: Sequence[str] | None = None) -> int:
    try:
        return asyncio.run(async_main(argv))
    except KeyboardInterrupt:
        print()
        return 130
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    finally:
        logging.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())