from datetime import datetime
from typing import List

from pydantic import BaseModel, Field

from domain.domain import Message


class Session(BaseModel):
    id: str
    agent_name: str
    messages: List[Message] = Field(default_factory=list)
    run_token: int = 0
    create_time: float = Field(default_factory=lambda: float(datetime.now().timestamp()))
