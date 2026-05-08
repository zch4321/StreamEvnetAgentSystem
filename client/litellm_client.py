"""LiteLLM-backed LLMClient.

Why litellm: 一套 OpenAI-style API 兼容几乎所有模型供应商。模型/供应商通过
``model`` 字符串决定（例如 ``deepseek/deepseek-v4-flash``、``openai/gpt-4o-mini``、
``anthropic/claude-3-5-sonnet`` 等），让用户在不改代码的情况下切换后端。

参考：https://docs.litellm.ai/docs/completion/input
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional, List

import litellm

from infrstructure.event_bus import EventBus
from domain.events import LLMChunkEvent, LLMResponseEvent, LLMRequestEvent
from domain.domain import LLMRequest, LLMResponse, LLMStreamChunk, ToolCallFunction, ToolCall

logger = logging.getLogger(__name__)


def _get_value(obj: Any, key: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


class LiteLLMClient:
    """A thin LLMClient backed by ``litellm.acompletion``.
    - ``event_bus``: 用于发布事件的事件总线实例

    - ``api_key``: 请求使用的apikey
    - ``base_url``: 请求使用的url
    - ``model``: 默认从环境变量 ``LITELLM_MODEL`` 读取，可在构造时覆盖
    - ``extra``: 透传给 litellm 的额外参数（例如 ``api_base``、``api_key``、``num_retries``），尽量在request中传递参数，而不是在这里设置
    """

    def __init__(
            self,
            event_bus: EventBus,
            *,
            model: Optional[str] = None,
            api_key: Optional[str] = None,
            base_url: Optional[str] = None,
            extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        self.model = model or os.getenv("LITELLM_MODEL") or "deepseek/deepseek-chat"
        self.api_key = api_key
        self.base_url = base_url
        self.extra = dict(extra or {})
        self.event_bus = event_bus

    async def generate(self, request: LLMRequest, session_id: str = "") -> LLMResponse:
        event = await self.event_bus.publish(LLMRequestEvent(session_id=session_id, llm_request=request))
        request = event.llm_request

        args = dict(self.extra)
        args["model"] = request.model or self.model
        args['base_url'] = request.base_url or self.base_url
        args["api_key"] = request.api_key or self.api_key
        args['temperature'] = request.temperature
        args['stream'] = True
        args['messages'] = [message.to_message_block() for message in request.messages]
        if request.tools:
            args["tools"] = [tool.to_openai_tool_block() for tool in request.tools]
        args |= request.metadata

        model_response = await litellm.acompletion(**args)
        assert isinstance(model_response, litellm.CustomStreamWrapper)
        chunks = []
        async for chunk in model_response:
            chunks.append(chunk)
            choice = chunk.choices[0]
            if choice is None:
                continue
            delta = _get_value(choice, "delta", None)
            if delta is None:
                continue
            content = _get_value(delta, "content", "") or ""
            reasoning_content = _get_value(delta, "reasoning_content", None)
            stream_chunk = LLMStreamChunk(id=chunk.id, content=content, raw=chunk, reasoning_content=reasoning_content)
            chunk_event = LLMChunkEvent(llm_request=request, stream_chunks=[stream_chunk], session_id=session_id)
            await self.event_bus.publish(chunk_event)

        if not chunks:
            llm_response = LLMResponse(content="")
            event = LLMResponseEvent(
                llm_request=request,
                llm_response=llm_response,
                session_id=session_id)
            event = await self.event_bus.publish(event)
            return event.llm_response

        final_response = litellm.stream_chunk_builder(chunks, args['messages'])
        assert isinstance(final_response, litellm.ModelResponse)
        last_msg = final_response.choices[0].message
        tool_calls = []
        raw_tool_calls: List[litellm.ChatCompletionMessageToolCall] = _get_value(last_msg, 'tool_calls', []) or []
        for raw_tool_call in raw_tool_calls:
            function = _get_value(raw_tool_call, 'function', {})
            tool_name = _get_value(function, 'name')
            tool_arguments = _get_value(function, 'arguments', '') or ''
            tool_id = _get_value(raw_tool_call, 'id')
            if not tool_name or not tool_id:
                continue

            tool_call = ToolCall(
                id=tool_id,
                function=ToolCallFunction(name=tool_name, arguments=tool_arguments)
            )
            tool_calls.append(tool_call)

        llm_response = LLMResponse(content=_get_value(last_msg, 'content', '') or '',
                                   tool_calls=tool_calls,
                                   raw=final_response,
                                   model=_get_value(final_response, 'model'),
                                   reasoning_content=_get_value(last_msg, "reasoning_content"))
        event = LLMResponseEvent(
            llm_request=request,
            llm_response=llm_response,
            session_id=session_id)

        event = await self.event_bus.publish(event)
        return event.llm_response
