"""LLM client abstraction + a tiny EchoLLM for local demos/tests."""

import copy
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Protocol, Union, runtime_checkable, Callable


import litellm


@dataclass
class Session:
    messages: List[Message] = field(default_factory=list)

    def copy(self):
        return copy.deepcopy(self)

@dataclass
class ContentBlock:
    type: Literal["text", "image_url", "input_audio", "video_url", "file", "document"] = "text"
    text: Optional[str] = None
    image_url: Optional[str] = None
    input_audio: Optional[str] = None
    video_url: Optional[str] = None
    file: Optional[str] = None
    document: Optional[str] = None

    def to_content_block(self):
        block = {
            "type": self.type,
        }
        if self.text:
            block["text"] = self.text
        if self.image_url:
            block["image_url"] = self.image_url
        if self.input_audio:
            block["input_audio"] = self.input_audio
        if self.video_url:
            block["video_url"] = self.video_url
        if self.file:
            block["file"] = self.file
        if self.document:
            block["document"] = self.document
        return block

    def copy(self):
        return copy.copy(self)

    @staticmethod
    def from_content_block(block: Dict[str, Any]):
        content_block = ContentBlock(
            type=block["type"],
            text=block.get("text", None),
            image_url=block.get("image_url", None),
            input_audio=block.get("input_audio", None),
            video_url=block.get("video_url", None),
            file=block.get("file", None),
            document=block.get("document", None),
        )
        return content_block


@dataclass
class Message:
    role: Literal["user", "assistant", "system", "function", "tool"] = "user"
    content: Union[str, List[ContentBlock]] = ""
    name: Optional[str] = None
    function_call: Optional[dict] = None  # for assistant messages that call tools/functions
    tool_call_id: Optional[str] = None
    reasoning_content: Optional[
        str] = None  # DeepSeek-style thinking trace; LLM provider adapter should carry it over in both request and response if present

    def to_message_block(self):
        payload: Dict[str, Any] = {"role": self.role}

        if isinstance(self.content, list):
            payload["content"] = [item.to_content_block() for item in self.content]
        else:
            payload["content"] = self.content

        if self.name:
            payload["name"] = self.name
        if self.function_call:
            payload["function_call"] = self.function_call
        if self.tool_call_id:
            payload["tool_call_id"] = self.tool_call_id
        if self.reasoning_content:
            payload["reasoning_content"] = self.reasoning_content

        return payload

    def copy(self):
        if isinstance(self.content, list):
            return copy.deepcopy(self)
        else:
            return copy.copy(self)


    @staticmethod
    def from_block(payload: Dict[str, Any]):
        if isinstance(payload["content"], list):
            content = [ContentBlock.from_content_block(item) for item in payload["content"]]
        else:
            content = payload["content"]
        msg = Message(
            role=payload["role"],
            content=content,
            name=payload.get("name", None),
            function_call=payload.get("function_call", None),
            tool_call_id=payload.get("tool_call_id", None),
            reasoning_content=payload.get("reasoning_content", None),
        )
        return msg


@dataclass
class ChatCompletionMessage(Message):
    role = "assistant"
    content: str
    refusal: Optional[str] = None
    tool_calls: List[ToolCall] = field(default_factory=list)


@dataclass
class ToolCall:
    id: str
    function: ToolCallFunction
    type = "function"


@dataclass
class ToolCallFunction:
    name: str
    arguments: str


@dataclass
class Tool:
    function: FunctionTool
    type: str = "function"

    def to_block(self):
        block = {
            "type": self.type,
            "function": self.function.to_function_block(),
        }
        return block


@dataclass
class FunctionTool:
    name: str
    parameters: FunctionCallParameters
    description: Optional[str] = ""

    def to_function_block(self):
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters.to_function_block(),
        }


@dataclass
class FunctionCallParameters:
    properties: List[FunctionCallParametersProperties]
    type: str = "object"

    def to_function_block(self):
        properties = {}
        required = []
        for p in self.properties:
            properties |= p.to_function_block()
            if p.required:
                required.append(p.name)
        return {
            "type": self.type,
            "properties": properties,
            "required": required,
        }


@dataclass
class FunctionCallParametersProperties:
    name: str
    type: str
    description: str = ""
    required: bool = False

    def to_function_block(self):
        return {
            self.name: {
                "type": self.type,
                "description": self.description,
            }
        }


@dataclass
class LLMRequest:
    messages: List[Message] = field(default_factory=list)
    tools: List[Tool] = field(default_factory=list)
    model: Optional[str] = None
    temperature: float = 1
    max_tokens: Optional[int] = 128 * 1024
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class LLMResponse:
    content: str | List[ContentBlock] = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    raw: litellm.ModelResponse = None
    # usage: Dict[str, Any] = field(default_factory=dict)
    model: Optional[str] = None
    reasoning_content: Optional[str] = None  # DeepSeek-style thinking trace


@dataclass
class LLMStreamChunk:
    id: str
    content: str
    raw: litellm.ModelResponseStream
    reasoning_content: Optional[str] = None


@dataclass
class ToolCallResult:
    tool_id: str
    content: str

#
# @runtime_checkable
# class LLMClient(Protocol):
#     async def generate(self, request: LLMRequest) -> LLMResponse:  # pragma: no cover - protocol
#         ...
#
#
# @runtime_checkable
# class StreamingLLMClient(Protocol):
#     """可选协议：客户端如果支持流式，再实现这个。
#
#     runtime / interceptor 不会强依赖；前端 SSE 通道会先 isinstance 检查再用。
#     """
#
#     def stream(self, request: LLMRequest) -> AsyncIterator[LLMStreamChunk]:  # pragma: no cover
#         ...
