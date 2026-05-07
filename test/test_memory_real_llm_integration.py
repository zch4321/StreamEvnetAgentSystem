"""End-to-end live LLM integration test for the V1 memory pipeline.

Stage 4 of the V1 plan: exercise the full path described in
``memory/README.md`` against the real DeepSeek model:

1. Build an :class:`EventBus` and attach the event logger.
2. Construct a :class:`MemoryService` backed by a real
   :class:`SqliteBackend` and a :class:`MemoryAgent` driven by the live
   :class:`LiteLLMClient`.
3. Wire the service into the bus via :func:`register_memory_hooks` and
   start the background memory write worker.
4. Run two turns through the main :class:`Agent`:

   - Turn 1: user discloses a chronic health condition; ``turn_end``
     enqueues a write task and the worker persists the memory.
   - Turn 2: user asks about prior health issues; ``turn_start`` triggers
     the LLM-gated recall, injects a weak-semantic ``system`` message,
     and the assistant answer references the prior disclosure.

The test is gated by ``RUN_LIVE_LLM_TESTS=1`` and additionally requires
``DEEPSEEK_API_KEY`` / ``DEEPSEEK_API_BASE`` from ``.env``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
import unittest
from pathlib import Path

from agent.agent import Agent
from agent.runtime import create_session
from client.litellm_client import LiteLLMClient
from domain import events as domain_events
from infrstructure.config import (
    AgentConfig,
    EventLoggingConfig,
    LoggingConfig,
    MemoryConfig,
    ProviderConfig,
    ToolConfig,
)
from infrstructure.event_bus import EventBus
from infrstructure.logger import configure_logging
from interceptor.event_logger import log_all_event, EventLoggerHandle
from memory.agent import MemoryAgent
from memory.backend import SqliteBackend
from memory.integration import register_memory_hooks
from memory.service import MemoryService
from tools.tool_manager import ToolManager


def _load_dotenv() -> None:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _summarize_test_event(event: domain_events.Event) -> str:
    if isinstance(event, domain_events.SessionStartEvent):
        return f"workspace={event.session.workspace} messages={len(event.session.messages)}"
    if isinstance(event, domain_events.SessionCloseEvent):
        return f"workspace={event.session.workspace} messages={len(event.session.messages)}"
    if isinstance(event, domain_events.UserPromptEvent):
        return f"prompt={event.user_prompt}"
    if isinstance(event, domain_events.TurnStartEvent):
        return f"messages={len(event.session.messages)} workspace={event.session.workspace}"
    if isinstance(event, domain_events.TurnEndEvent):
        return f"messages={len(event.session.messages)} workspace={event.session.workspace}"
    if isinstance(event, domain_events.LLMRequestEvent):
        request = event.llm_request
        return (
            f"model={request.model or '<default>'} "
            f"messages={len(request.messages)} tools={len(request.tools)}"
        )
    if isinstance(event, domain_events.LLMResponseEvent):
        response = event.llm_response
        content = response.content if isinstance(response.content, str) else str(response.content)
        content = content.replace("\n", " ")
        if len(content) > 120:
            content = f"{content[:117]}..."
        return (
            f"model={response.model or '<unknown>'} "
            f"tool_calls={len(response.tool_calls)} content={content}"
        )
    if isinstance(event, domain_events.LLMChunkEvent):
        return f"chunks={len(event.stream_chunks)}"
    return str(event.model_dump(exclude_none=True))


def _labeled_event_sink(label: str):
    def sink(event: domain_events.Event) -> None:
        logging.getLogger(__name__).info(
            "[%s bus] event=%s session_id=%s %s",
            label,
            event.event_type.value,
            event.session_id,
            _summarize_test_event(event),
        )

    return sink


MODEL_NAME = "deepseek/deepseek-v4-flash"
MAIN_SESSION_ID = "memory-live-pipeline-session"
HEALTH_TAG = "健康信息"
DISEASE_TERM = "过敏性鼻炎"
WEAK_MARKER = "仅作为参考上下文"

TURN1_PROMPT = (
    "我有过敏性鼻炎，最近鼻塞、打喷嚏比较严重。常见的治疗"
    "药物有哪些？请简明回答，并提醒哪些情况需要去医院。"
)
TURN2_PROMPT = (
    "我之前说过自己有什么健康问"
    "题吗？请用一句话提醒我。"
)
HEALTH_TAG_DESCRIPTION = (
    "用户明确披露的疾病、过敏、"
    "慢性症状或需要长期记住的健"
    "康背景。"
)


@unittest.skipUnless(os.getenv("RUN_LIVE_LLM_TESTS") == "1", "integration test requires RUN_LIVE_LLM_TESTS=1")
class MemoryRealLLMIntegrationTest(unittest.IsolatedAsyncioTestCase):
    """Full live pipeline test: register_memory_hooks + worker + two turns."""

    def setUp(self):
        self.api_key = os.getenv("DEEPSEEK_API_KEY")
        self.base_url = os.getenv("DEEPSEEK_API_BASE")
        self.main_event_logger_handle: EventLoggerHandle | None = None
        self.memory_event_logger_handle: EventLoggerHandle | None = None
        self.memory_handle = None
        self.service: MemoryService | None = None
        self._tempdir: tempfile.TemporaryDirectory | None = None
        if not self.api_key or not self.base_url:
            self.skipTest("DEEPSEEK_API_KEY / DEEPSEEK_API_BASE are required in .env")

    async def asyncTearDown(self):
        # Stop background worker first so no in-flight task touches the bus
        # after teardown unwinds the rest of the wiring.
        if self.service is not None:
            try:
                await self.service.stop_worker()
            except Exception:  # pragma: no cover - defensive cleanup
                logging.getLogger(__name__).exception("stop_worker failed during teardown")
        if self.memory_handle is not None:
            try:
                self.memory_handle.unregister()
            except Exception:  # pragma: no cover
                logging.getLogger(__name__).exception("memory hooks unregister failed")
        if self.main_event_logger_handle is not None:
            await self.main_event_logger_handle.stop()
            self.main_event_logger_handle = None
        if self.memory_event_logger_handle is not None:
            await self.memory_event_logger_handle.stop()
            self.memory_event_logger_handle = None
        if self._tempdir is not None:
            self._tempdir.cleanup()
            self._tempdir = None

    # --------------------------------------------------------------- helpers

    def _start_event_logging(self, main_bus: EventBus, memory_bus: EventBus) -> None:
        logging_config = LoggingConfig(
            level="INFO",
            event=EventLoggingConfig(
                event_enabled={"llm_chunk": False},
            ),
        )
        configure_logging(logging_config)
        self.main_event_logger_handle = log_all_event(
            main_bus,
            config=logging_config.event,
            sink=_labeled_event_sink("main-agent"),
        )
        self.memory_event_logger_handle = log_all_event(
            memory_bus,
            config=logging_config.event,
            sink=_labeled_event_sink("memory-agent"),
        )

    def _build_client(self, bus: EventBus) -> LiteLLMClient:
        return LiteLLMClient(
            bus,
            model=MODEL_NAME,
            api_key=self.api_key,
            base_url=self.base_url,
        )

    def _build_memory_service(self, memory_bus: EventBus) -> MemoryService:
        # self._tempdir = tempfile.TemporaryDirectory()
        db_path = str(Path("memory_workspace") / "memory.sqlite3")

        # Merge default top tags with the health-info slot expected by the test.
        default_tags = dict(MemoryConfig().default_top_tags)
        # default_tags[HEALTH_TAG] = HEALTH_TAG_DESCRIPTION
        memory_config = MemoryConfig(
            default_top_tags=default_tags,
            llm_memory_manage=True,
            rag_recall=True,
            memory_manage_model=MODEL_NAME,
            max_recall_items=3,
            max_recall_token_budget=500,
        )

        backend = SqliteBackend(db_path, memory_config)
        # MemoryAgent uses its own dedicated bus to keep memory-LLM events
        # isolated from the main agent's event stream.
        memory_llm_client = self._build_client(memory_bus)
        memory_agent = MemoryAgent(memory_llm_client, memory_config, model=MODEL_NAME)
        return MemoryService(backend, memory_config, agent=memory_agent)

    def _build_main_agent(self, bus: EventBus, session, client: LiteLLMClient) -> Agent:
        return Agent(
            session_id=session.id,
            event_bus=bus,
            session=session,
            client=client,
            enabled_tools_name=[],
            agent_config=AgentConfig(
                default_provider=ProviderConfig(base_url="", api_key="", models=[]),
                default_model=MODEL_NAME,
                provider=[],
                max_step=2,
            ),
            tool_manager=ToolManager(ToolConfig(enabled_tools=[])),
        )

    async def _wait_for_worker(
        self,
        *,
        initial_processed_results: int = 0,
        initial_dead_letters: int = 0,
        timeout: float = 90.0,
    ) -> None:
        assert self.service is not None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            processed_ready = len(self.service.processed_results) > initial_processed_results
            dead_ready = len(self.service.dead_letters) > initial_dead_letters
            if self.service.write_queue.empty() and (processed_ready or dead_ready):
                return
            await asyncio.sleep(0.2)
        self.fail(
            "memory worker did not finish in time; "
            f"queue_empty={self.service.write_queue.empty()} "
            f"processed={self.service.processed_results} dead={self.service.dead_letters}"
        )

    # -------------------------------------------------------------- the test

    async def test_full_memory_pipeline_writes_and_recalls_allergic_rhinitis(self):
        main_bus = EventBus()
        memory_bus = EventBus()
        self._start_event_logging(main_bus, memory_bus)

        log = logging.getLogger(__name__)
        log.info("=== Live memory pipeline integration test starting ===")
        log.info("Using isolated buses: main agent bus != memory agent bus")

        service = self._build_memory_service(memory_bus)
        self.service = service
        self.memory_handle = register_memory_hooks(main_bus, service)
        await service.start_worker()

        main_client = self._build_client(main_bus)
        session = await create_session(
            workspace="test_workspace",
            bus=main_bus,
            session_id=MAIN_SESSION_ID,
        )
        agent = self._build_main_agent(main_bus, session, main_client)

        # ---- Turn 1: disclose chronic condition --------------------------
        log.info("Turn 1 prompt: %s", TURN1_PROMPT)
        processed_before_turn1 = len(service.processed_results)
        dead_before_turn1 = len(service.dead_letters)
        session = await agent.prompt(TURN1_PROMPT)
        turn1_assistant = next(
            (m.content for m in reversed(session.messages)
             if m.role == "assistant" and m.content),
            None,
        )
        self.assertTrue(turn1_assistant, "main agent must return an assistant answer for turn 1")
        log.info("Turn 1 assistant answer (truncated): %s", (turn1_assistant or "")[:200])

        # Wait for the background worker to consume the enqueued write task.
        await self._wait_for_worker(
            initial_processed_results=processed_before_turn1,
            initial_dead_letters=dead_before_turn1,
        )

        saved_health_memories = service.backend.list_memory(top_tag=HEALTH_TAG)
        log.info(
            "DB memories under %s after turn 1: %s",
            HEALTH_TAG,
            [m.model_dump() for m in saved_health_memories],
        )
        self.assertTrue(
            saved_health_memories,
            "expected at least one health-info memory after turn 1; "
            f"processed={service.processed_results} dead={service.dead_letters}",
        )
        combined_saved = "\n".join(
            f"{m.summary}\n{m.content}\n{','.join(m.sub_tags)}"
            for m in saved_health_memories
        )
        self.assertIn(DISEASE_TERM, combined_saved)

        # ---- Turn 2: ask the recall question -----------------------------
        log.info("Turn 2 prompt: %s", TURN2_PROMPT)

        # Capture turn_start events so we can verify the weak system
        # message injection happened before the user message was appended.
        # Use a hook with priority > 80 so it runs *after* the memory recall
        # hook registered by ``register_memory_hooks``.
        recorded_turn_starts: list[domain_events.TurnStartEvent] = []

        async def _capture_turn_start(event: domain_events.Event):
            if isinstance(event, domain_events.TurnStartEvent) and event.session_id == MAIN_SESSION_ID:
                recorded_turn_starts.append(event)
            return event

        main_bus.hook(domain_events.EventType.turn_start, _capture_turn_start, priority=90)

        session = await agent.prompt(TURN2_PROMPT)
        turn2_assistant = next(
            (m.content for m in reversed(session.messages)
             if m.role == "assistant" and m.content),
            None,
        )
        self.assertTrue(turn2_assistant, "main agent must return an assistant answer for turn 2")
        log.info("Turn 2 assistant answer (truncated): %s", (turn2_assistant or "")[:300])

        # Verify a weak-semantic system message was injected for turn 2.
        self.assertTrue(recorded_turn_starts, "expected at least one turn_start event for turn 2")
        last_turn_start = recorded_turn_starts[-1]
        weak_system_messages = [
            m for m in last_turn_start.session.messages
            if m.role == "system"
            and isinstance(m.content, str)
            and WEAK_MARKER in m.content
        ]
        self.assertTrue(
            weak_system_messages,
            "expected a weak-semantic system message to be injected at turn_start for turn 2",
        )
        weak_text = weak_system_messages[-1].content
        log.info("Injected weak system message: %s", weak_text)
        self.assertIn(DISEASE_TERM, weak_text)

        # Final assistant answer should mention the recalled term.
        self.assertIn(
            DISEASE_TERM, turn2_assistant or "",
            msg=f"turn 2 answer did not reference recalled memory: {turn2_assistant!r}",
        )

        # ---- session_close: ensure the flush hook does not error ---------
        await main_bus.publish(
            domain_events.SessionCloseEvent(session_id=MAIN_SESSION_ID, session=session)
        )

        log.info("=== Live memory pipeline integration test finished ===")


if __name__ == "__main__":
    unittest.main()

