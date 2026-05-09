from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from infrstructure.config import Config
from infrstructure.event_bus import EventBus
from interceptor.interceptor import system_prompt_interceptor
from persistence.session_repository import SessionRepository
from service.service import Service
from tools.tool_manager import ToolManager, register_internal_tools


@dataclass
class ServiceRuntime:
    config: Config
    event_bus: EventBus
    session_repository: SessionRepository
    tool_manager: ToolManager
    service: Service


def build_service_runtime(
    config: Config,
    *,
    db_path: str | Path | None = None,
    register_tools: bool = True,
    attach_system_prompt: bool = True,
) -> ServiceRuntime:
    event_bus = EventBus()
    resolved_db_path = db_path or config.persistence_config.session_db_path
    session_repository = SessionRepository(str(resolved_db_path))
    tool_manager = ToolManager(config.tool_config)
    if register_tools:
        register_internal_tools(tool_manager)
    if attach_system_prompt:
        system_prompt_interceptor(event_bus, config.system_config)

    service = Service(
        config=config,
        event_bus=event_bus,
        session_repository=session_repository,
        tool_manager=tool_manager,
    )
    return ServiceRuntime(
        config=config,
        event_bus=event_bus,
        session_repository=session_repository,
        tool_manager=tool_manager,
        service=service,
    )