from typing import List, Dict, Any, Optional

from pydantic import BaseModel

class Agent(BaseModel):
    name: str
    workspace: str
    enabled_tools: List[str] = []
    max_step: int = 100
    env: Dict[str, Any] = {}
