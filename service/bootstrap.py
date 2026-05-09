from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from infrstructure.config import Config
from infrstructure.config_file import ensure_config_defaults
from infrstructure.event_bus import EventBus
from interceptor.interceptor import system_prompt_interceptor
from persistence.session_repository import SessionRepository
from service.service import Service
from tools.tool_manager import ToolManager, register_internal_tools


DEFAULT_SYSTEM_PROMPT = "You are a helpful assistant.\n"


@dataclass
class ServiceRuntime:
    config: Config
    event_bus: EventBus
    session_repository: SessionRepository
    tool_manager: ToolManager
    service: Service


def ensure_system_prompt_file(config: Config) -> Path:
    system_workspace = Path(config.system_config.system_workspace).expanduser()
    prompt_path = system_workspace / config.system_config.system_prompt_file_name
    if not prompt_path.exists():
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text(DEFAULT_SYSTEM_PROMPT, encoding="utf-8", newline="\n")
    return prompt_path


def resolve_agent_workspaces(config: Config) -> Config:
    system_workspace = Path(config.system_config.system_workspace).expanduser()
    agents_config = {}
    for agent_name, agent_config in config.agents_config.items():
        workspace = Path(agent_config.workspace).expanduser()
        if workspace.is_absolute():
            agents_config[agent_name] = agent_config
        else:
            agents_config[agent_name] = agent_config.model_copy(update={
                "workspace": str(system_workspace / workspace),
            })
    return config.model_copy(update={"agents_config": agents_config})


def build_service_runtime(
    config: Config,
    *,
    db_path: str | Path | None = None,
    register_tools: bool = True,
    attach_system_prompt: bool = True,
) -> ServiceRuntime:
    config = resolve_agent_workspaces(ensure_config_defaults(config))
    if attach_system_prompt:
        ensure_system_prompt_file(config)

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