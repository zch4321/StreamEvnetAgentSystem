from dataclasses import dataclass
from typing import List


@dataclass
class ProviderConfig:
    base_url: str
    api_key: str
    models: List[str]


@dataclass
class AgentConfig:
    default_provider: ProviderConfig
    default_model: str
    provider: List[ProviderConfig]
    max_step: int = 100

