import logging
from typing import Any, List, Dict

from pydantic import BaseModel, Field, field_validator

from domain.events import EventType


def _normalize_log_level(level: str | int) -> str:
    if isinstance(level, int):
        level_name = logging.getLevelName(level)
        if isinstance(level_name, str):
            return level_name
        raise ValueError(f"Unsupported log level: {level}")

    normalized = level.upper()
    numeric_level = logging.getLevelName(normalized)
    if isinstance(numeric_level, int):
        return normalized
    raise ValueError(f"Unsupported log level: {level}")

def _normalize_event_map(raw_value: Any) -> dict[str, Any]:
    if raw_value is None:
        return {}
    if not isinstance(raw_value, dict):
        raise TypeError("event override config must be a mapping")

    normalized: dict[str, Any] = {}
    for raw_key, value in raw_value.items():
        key = raw_key.value if isinstance(raw_key, EventType) else str(raw_key)
        try:
            event_type = EventType(key)
        except ValueError as exc:
            raise ValueError(f"Unsupported event type in logging config: {raw_key}") from exc
        normalized[event_type.value] = value
    return normalized

class EventLoggingConfig(BaseModel):
    class JsonEventFileConfig(BaseModel):
        enabled: bool = True
        path: str | None = ".log/events.jsonl"
        append: bool = True
        flush_each_write: bool = True
        capture_all_events: bool = True

        @field_validator("path", mode="before")
        @classmethod
        def _normalize_path(cls, value: Any) -> str | None:
            if value is None:
                return None
            normalized = str(value).strip()
            return normalized or None

        def is_enabled(self) -> bool:
            return self.enabled and self.path is not None

    enabled: bool = True
    default_enabled: bool = True
    default_level: str = "INFO"
    queue_maxsize: int = 100
    event_enabled: dict[str, bool] = Field(default_factory=lambda: {EventType.llm_chunk.value: False})
    event_levels: dict[str, str] = Field(default_factory=dict)
    json_file: JsonEventFileConfig = Field(default_factory=JsonEventFileConfig)

    @field_validator("default_level", mode="before")
    @classmethod
    def _validate_default_level(cls, value: str | int) -> str:
        return _normalize_log_level(value)

    @field_validator("event_enabled", mode="before")
    @classmethod
    def _validate_event_enabled(cls, value: Any) -> dict[str, bool]:
        normalized = _normalize_event_map(value)
        return {key: bool(item) for key, item in normalized.items()}

    @field_validator("event_levels", mode="before")
    @classmethod
    def _validate_event_levels(cls, value: Any) -> dict[str, str]:
        normalized = _normalize_event_map(value)
        return {key: _normalize_log_level(item) for key, item in normalized.items()}

    def should_log(self, event_type: EventType) -> bool:
        if not self.enabled:
            return False
        return self.event_enabled.get(event_type.value, self.default_enabled)

    def get_level(self, event_type: EventType) -> str:
        return self.event_levels.get(event_type.value, self.default_level)

    def should_persist(self, event_type: EventType) -> bool:
        if not self.json_file.is_enabled():
            return False
        if self.event_enabled.get(event_type.value) is False:
            return False
        if self.json_file.capture_all_events:
            return True
        return self.should_log(event_type)

class LoggingConfig(BaseModel):
    class AppFileLogConfig(BaseModel):
        enabled: bool = True
        path: str | None = ".log/app.log"
        append: bool = True
        level: str = "INFO"
        format: str | None = None
        date_format: str | None = None

        @field_validator("path", mode="before")
        @classmethod
        def _normalize_path(cls, value: Any) -> str | None:
            if value is None:
                return None
            normalized = str(value).strip()
            return normalized or None

        @field_validator("level", mode="before")
        @classmethod
        def _validate_level(cls, value: str | int) -> str:
            return _normalize_log_level(value)

        def is_enabled(self) -> bool:
            return self.enabled and self.path is not None

    enabled: bool = True
    level: str = "INFO"
    format: str = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    date_format: str = "%H:%M:%S"
    force: bool = True
    capture_warnings: bool = True
    app_file: AppFileLogConfig = Field(default_factory=AppFileLogConfig)
    event: EventLoggingConfig = Field(default_factory=EventLoggingConfig)

    @field_validator("level", mode="before")
    @classmethod
    def _validate_level(cls, value: str | int) -> str:
        return _normalize_log_level(value)

class ProviderConfig(BaseModel):
    base_url: str
    api_key: str
    models: List[str]


class AgentConfig(BaseModel):
    name: str = ""
    provider: ProviderConfig | None = None
    model: str
    max_step: int = 100
    workspace: str = "~/.agent_workspace"
    enabled_tools: List[str] = Field(default_factory=list)


class ToolConfig(BaseModel):
    enabled_tools: List[str] = Field(default_factory=list)
    safe_mode: str = "default"

class SystemConfig(BaseModel):
    system_workspace: str = "~/.agent_system"
    system_prompt_file_name: str = "system_prompt.md"
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    default_model: str = "deepseek/deepseek-v4-flash"
    default_agent: str = "default_agent"

class MemoryConfig(BaseModel):
    enabled: bool = True
    rag_recall: bool = True
    rag_recall_top_k: int = 5
    llm_memory_manage: bool = True
    memory_manage_model: str | None = None
    memory_manage_provider: ProviderConfig | None = None
    vector_store_enabled: bool = False
    embedding_model: str | None = None
    embedding_provider: ProviderConfig | None = None

    default_top_tags: Dict[str, str] = Field(default_factory=lambda: {
        "用户偏好": "用户长期稳定的表达、格式、交互和工作偏好。",
        "项目上下文": "当前或历史项目的背景、目录、模块、约定和运行环境。",
        "技术约束": "技术栈、依赖版本、平台限制、兼容性要求和不可违反的工程约束。",
        "历史决策": "已经讨论并形成结论的设计选择、取舍和原因。",
        "长期任务": "跨多轮或跨会话持续推进的目标、待办和阶段性状态。",
    })
    max_top_tags: int = 20
    max_sub_tags_per_top_tag: int = 50
    max_tag_description_length: int = 500
    max_memory_summary_length: int = 1000
    max_recall_items: int = 5
    max_recall_token_budget: int = 1000
    allow_top_tag_creation: bool = False
    allow_sub_tag_creation: bool = True
    memory_write_queue_size: int = 100
    memory_write_retry_times: int = 3
    memory_write_batch_size: int = 20
    memory_flush_on_session_close: bool = True

class PersistenceConfig(BaseModel):
    session_db_path: str = "service.sqlite3"

class Config(BaseModel):
    event_logging_config: EventLoggingConfig = Field(default_factory=EventLoggingConfig)
    logging_config: LoggingConfig = Field(default_factory=LoggingConfig)
    providers_config: Dict[str, ProviderConfig] = Field(default_factory=dict)
    agents_config: Dict[str, AgentConfig] = Field(default_factory=dict)
    tool_config: ToolConfig = Field(default_factory=ToolConfig)
    system_config: SystemConfig = Field(default_factory=SystemConfig)
    memory_config: MemoryConfig = Field(default_factory=MemoryConfig)
    persistence_config: PersistenceConfig = Field(default_factory=PersistenceConfig)

    @field_validator("agents_config", mode="after")
    @classmethod
    def _fill_agent_names(cls, value: Dict[str, AgentConfig]) -> Dict[str, AgentConfig]:
        return {
            key: agent_config if agent_config.name else agent_config.model_copy(update={"name": key})
            for key, agent_config in value.items()
        }
