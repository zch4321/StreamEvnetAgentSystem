from typing import Any, Dict

from pydantic import BaseModel, Field


class LLMModel(BaseModel):
    name: str
    provider: str
    meta: Dict[str, Any] = Field(default_factory=dict)