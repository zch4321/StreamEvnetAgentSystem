from dataclasses import dataclass
from typing import List

from pydantic import BaseModel



class ProviderConfig(BaseModel):
    base_url: str
    api_key: str
    models: List[str]



class AgentConfig(BaseModel):
    default_provider: ProviderConfig
    default_model: str
    provider: List[ProviderConfig]
    max_step: int = 100
    default_workspace: str = "~/.agent_workspace"



class ToolConfig(BaseModel):
    enabled_tools: List[str]
    safe_mode: str = "default"


class SystemConfig(BaseModel):
    system_workspace: str = "~/.agent_system"
    system_prompt_file_name: str = "system_prompt.md"
