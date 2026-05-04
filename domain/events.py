from dataclasses import dataclass
from enum import Enum
from typing import ClassVar

from domain.domain import LLMRequest, LLMResponse, LLMStreamChunk, ToolCall, ToolCallResult

class EventType(Enum):
    """
    一般来讲，流程是这样的
    session_start: 用户创建一个新的session
    user_prompt: 用户输入请求
    turn_start: 开始一轮agent循环，这里可以注入llm request
    llm_request: 发起llm request(调用acomplish)，log具体请求
    llm_chunk: llm开始stream返回chunk
    llm_response_finish: llm响应结束，如果包含工具调用，则进行工具调用，如果没有工具调用，则跳到turn end
    before_tool_call: 每一个工具调用前发起，一次响应可能有多个工具调用，这里可以注入对工具调用的审查
    tool_call: 发起工具调用
    after_tool_call: 工具调用响应，展示工具调用结果
    turn_end: 当llm响应不存在工具调用后，展示完整响应，一轮agent循环结束，如果用户继续输入，则返回user_prompt
    session_close: 用户发起关闭session

    """
    session_start = "session_start"
    session_close = "session_close"

    user_prompt = "user_prompt"
    turn_start = "turn_start"
    turn_end = "turn_end"
    llm_request = "llm_request"
    llm_response = "llm_response"
    llm_response_error = "llm_response_error"

    llm_chunk = "llm_chunk"
    before_tool_call = "before_tool_call"
    tool_call = "tool_call"
    after_tool_call = "after_tool_call"

class Event:
    event_type: ClassVar[EventType]
    session_id: str

@dataclass
class SessionStartEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.session_start

@dataclass
class SessionCloseEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.session_close

@dataclass
class UserPromptEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.user_prompt
    user_prompt:str

@dataclass
class TurnStartEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.turn_start
    llm_request: LLMRequest


@dataclass
class TurnEndEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.turn_end
    llm_request: LLMRequest
    llm_response: LLMResponse

@dataclass
class LLMRequestEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.llm_request
    llm_request: LLMRequest

@dataclass
class LLMResponseEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.llm_response
    llm_request: LLMRequest
    llm_response: LLMResponse

@dataclass
class LLMChunkEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.llm_chunk
    llm_request: LLMRequest
    stream_chunks: list[LLMStreamChunk]

@dataclass
class ToolCallEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.tool_call
    llm_request: LLMRequest
    llm_response: LLMResponse
    tool_call: ToolCall

@dataclass
class BeforeToolCallEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.before_tool_call
    llm_request: LLMRequest
    llm_response: LLMResponse
    tool_call: ToolCall

@dataclass
class AfterToolCallEvent(Event):
    session_id: str
    event_type: ClassVar[EventType] = EventType.after_tool_call
    llm_request: LLMRequest
    llm_response: LLMResponse
    tool_call: ToolCall
    tool_call_result: ToolCallResult

