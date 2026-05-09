"""Lightweight stub LLM client for tests.

The real ``LiteLLMClient`` performs network IO and publishes events on the
shared ``EventBus``. For unit and integration tests we want a zero-dependency
substitute that exposes the same ``async generate(request, session_id="")``
surface but returns scripted responses.

Two scripting modes are supported:

1. **List mode**: pass a list of ``LLMResponse`` / dict / str entries; each
   call consumes the next entry. ``dict`` entries are JSON-encoded into the
   response ``content`` so the memory service's JSON parsing path is exercised.
2. **Callable mode**: pass a callable ``(LLMRequest) -> LLMResponse | dict | str``
   that decides the response from the incoming request (useful for routing on
   prompt content or call index).
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Awaitable, Callable, Iterable, Union

from domain.domain import LLMRequest, LLMResponse


ScriptedItem = Union[LLMResponse, dict, str]
ScriptCallable = Callable[[LLMRequest], Union[ScriptedItem, Awaitable[ScriptedItem]]]


class StubLLMClient:
    """In-memory stand-in for ``LiteLLMClient``.

    Notes:
        - Does not publish events; tests that need event flow should still use
          the real ``LiteLLMClient`` or wrap this client in their own publish
          logic.
        - Records each received request in ``self.calls`` for assertion.
    """

    def __init__(
        self,
        script: Iterable[ScriptedItem] | ScriptCallable | None = None,
        *,
        default: ScriptedItem | None = None,
    ) -> None:
        if script is None:
            self._script: list[ScriptedItem] = []
            self._callable: ScriptCallable | None = None
        elif callable(script):
            self._script = []
            self._callable = script  # type: ignore[assignment]
        else:
            self._script = list(script)  # type: ignore[arg-type]
            self._callable = None
        self._default = default
        self._index = 0
        self.calls: list[LLMRequest] = []

    @property
    def call_count(self) -> int:
        return len(self.calls)

    def extend(self, items: Iterable[ScriptedItem]) -> None:
        self._script.extend(items)

    async def generate(self, request: LLMRequest, session_id: str = "") -> LLMResponse:
        self.calls.append(request)
        item: ScriptedItem | None
        if self._callable is not None:
            outcome = self._callable(request)
            if inspect.isawaitable(outcome):
                outcome = await outcome
            item = outcome  # type: ignore[assignment]
        elif self._index < len(self._script):
            item = self._script[self._index]
            self._index += 1
        else:
            item = self._default
        return self._coerce(item)

    @staticmethod
    def _coerce(item: ScriptedItem | None) -> LLMResponse:
        if item is None:
            return LLMResponse(content="")
        if isinstance(item, LLMResponse):
            return item
        if isinstance(item, dict):
            return LLMResponse(content=json.dumps(item, ensure_ascii=False))
        return LLMResponse(content=str(item))


def json_response(payload: Any) -> LLMResponse:
    """Helper to build an ``LLMResponse`` whose content is JSON-encoded payload."""
    return LLMResponse(content=json.dumps(payload, ensure_ascii=False))

