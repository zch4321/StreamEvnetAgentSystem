"""LLM client abstraction + a tiny EchoLLM for local demos/tests."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

import litellm
from pydantic import BaseModel, Field, ConfigDict


class ContentBlock(BaseModel):
    type: Literal["text", "image_url", "input_audio", "video_url", "file", "document"] = "text"
    text: Optional[str] = None
    image_url: Optional[str] = None
    input_audio: Optional[str] = None
    video_url: Optional[str] = None
    file: Optional[str] = None
    document: Optional[str] = None

    def to_content_block(self) -> Dict[str, Any]:
        return self.model_dump(exclude_none=True)

    @staticmethod
    def from_content_block(block: Dict[str, Any]) -> ContentBlock:
        return ContentBlock.model_validate(block)


class Message(BaseModel):
    role: Literal["user", "assistant", "system", "function", "tool"] = "user"
    content: Union[str, List[ContentBlock]] = ""
    function_call: Optional[dict] = None
    tool_calls: Optional[List[ToolCall]] = None
    reasoning_content: Optional[str] = None
    # tool call name
    name: Optional[str] = None
    tool_call_id: Optional[str] = None


    def to_message_block(self) -> Dict[str, Any]:
        payload = self.model_dump(exclude_none=True)
        if not payload.get("tool_calls"):
            payload.pop("tool_calls", None)
        return payload

    @staticmethod
    def from_block(payload: Dict[str, Any]) -> Message:
        return Message.model_validate(payload)


class Session(BaseModel):
    id: str
    messages: List[Message] = Field(default_factory=list)
    workspace: str
    env: Dict[str, Any] = Field(default_factory=dict)


class ChatCompletionMessage(Message):
    role: Literal["assistant"] = "assistant"
    content: str = ""
    refusal: Optional[str] = None
    tool_calls: List[ToolCall] = Field(default_factory=list)


class ToolCallFunction(BaseModel):
    name: str
    arguments: str


class ToolCall(BaseModel):
    id: str
    function: ToolCallFunction
    type: str = "function"


class ToolCallResult(BaseModel):
    tool_id: str
    content: str


class ToolCallContext(BaseModel):
    session_id: str
    workspace: str
    env: Dict[str, Any] = Field(default_factory=dict)


# ── Tool（扁平化，去掉 FunctionTool / FunctionCallParameters 等中间层） ──

class ToolParameter(BaseModel):
    """描述单个工具参数。"""
    name: str
    type: str
    description: str = ""
    required: bool = False


class Tool(BaseModel):
    """扁平化的工具定义，直接持有参数列表，序列化为 OpenAI function-calling 格式。"""
    name: str
    description: str = ""
    parameters: List[ToolParameter] = Field(default_factory=list)
    type: str = "function"

    def to_openai_tool_block(self) -> Dict[str, Any]:
        """序列化为 OpenAI tool 格式。"""
        properties = {p.name: {"type": p.type, "description": p.description} for p in self.parameters}
        required = [p.name for p in self.parameters if p.required]
        return {
            "type": self.type,
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                },
            },
        }


# ── LLM Request / Response ──

class LLMRequest(BaseModel):
    messages: List[Message] = Field(default_factory=list)
    tools: List[Tool] = Field(default_factory=list)
    model: Optional[str] = None
    temperature: float = 1
    max_tokens: Optional[int] = 128 * 1024
    metadata: Dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    content: Union[str, List[ContentBlock]] = ""
    tool_calls: List[ToolCall] = Field(default_factory=list)
    raw: Optional[Any] = None
    model: Optional[str] = None
    reasoning_content: Optional[str] = None


class LLMStreamChunk(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    id: str
    content: str
    raw: Any
    reasoning_content: Optional[str] = None



# Resolve forward references
Session.model_rebuild()
Message.model_rebuild()
ChatCompletionMessage.model_rebuild()
