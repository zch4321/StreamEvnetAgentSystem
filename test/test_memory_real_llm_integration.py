import json
import logging
import os
import tempfile
import unittest
from pathlib import Path

from agent.agent import Agent
from agent.runtime import create_session
from client.litellm_client import LiteLLMClient
from domain.domain import LLMRequest, Message
from infrstructure.config import AgentConfig, EventLoggingConfig, LoggingConfig, MemoryConfig, ProviderConfig, ToolConfig
from infrstructure.event_bus import EventBus
from infrstructure.logger import configure_logging
from interceptor.event_logger import log_all_event, EventLoggerHandle
from memory.backend import SqliteBackend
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


def _extract_json_object(raw_text: str) -> dict:
    raw_text = raw_text.strip()
    if raw_text.startswith("```"):
        lines = raw_text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].startswith("```"):
            lines = lines[:-1]
        raw_text = "\n".join(lines).strip()

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        return json.loads(raw_text[start:end + 1])


@unittest.skipUnless(os.getenv("RUN_LIVE_LLM_TESTS") == "1", "integration test requires RUN_LIVE_LLM_TESTS=1")
class MemoryRealLLMIntegrationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api_key = os.getenv("DEEPSEEK_API_KEY")
        self.base_url = os.getenv("DEEPSEEK_API_BASE")
        self.event_logger_handle: EventLoggerHandle | None = None
        if not self.api_key or not self.base_url:
            self.skipTest("DEEPSEEK_API_KEY / DEEPSEEK_API_BASE are required in .env")

    async def asyncTearDown(self):
        if self.event_logger_handle is not None:
            await self.event_logger_handle.stop()
            self.event_logger_handle = None

    def _start_event_logging(self, bus: EventBus) -> None:
        logging_config = LoggingConfig(
            level="INFO",
            event=EventLoggingConfig(
                event_enabled={"llm_chunk": False},
            ),
        )
        configure_logging(logging_config)
        self.event_logger_handle = log_all_event(bus, config=logging_config.event)

    async def _build_client(self, bus: EventBus) -> LiteLLMClient:
        return LiteLLMClient(
            bus,
            model="deepseek/deepseek-v4-flash",
            api_key=self.api_key,
            base_url=self.base_url,
        )

    async def _run_main_agent_turn(self, bus: EventBus) -> tuple[str, str]:
        session = await create_session(
            workspace="test_workspace",
            bus=bus,
            session_id="memory-live-test-session",
        )
        client = await self._build_client(bus)
        agent = Agent(
            session_id=session.id,
            event_bus=bus,
            session=session,
            client=client,
            enabled_tools_name=[],
            agent_config=AgentConfig(
                default_provider=ProviderConfig(base_url="", api_key="", models=[]),
                default_model="deepseek/deepseek-v4-flash",
                provider=[],
                max_step=2,
            ),
            tool_manager=ToolManager(ToolConfig(enabled_tools=[])),
        )

        user_prompt = "我有过敏性鼻炎，最近鼻塞、打喷嚏比较严重。常见的治疗药物有哪些？请给我一个简明回答，并提醒我哪些情况需要去医院。"
        session = await agent.prompt(user_prompt)
        assistant_messages = [message for message in session.messages if message.role == "assistant"]
        self.assertTrue(assistant_messages, "main agent should produce an assistant answer")
        assistant_answer = assistant_messages[-1].content
        self.assertIsInstance(assistant_answer, str)
        self.assertTrue(assistant_answer.strip())
        return user_prompt, assistant_answer

    async def _ask_memory_agent(self, bus: EventBus, user_prompt: str, assistant_answer: str) -> dict:
        client = await self._build_client(bus)
        request = LLMRequest(
            model="deepseek/deepseek-v4-flash",
            temperature=0,
            metadata={"response_format": {"type": "json_object"}},
            messages=[
                Message(
                    role="system",
                    content=(
                        "你是一个 memory agent，负责判断一段对话中是否存在值得长期保存的用户信息。"
                        "请严格只返回 JSON 对象，不要输出额外解释。"
                        "你只能从给定 top_tag 中选择一个：['健康信息', '用户偏好', '项目上下文', '技术约束', '历史决策', '长期任务']。"
                        "判断标准：只保存对后续对话持续有帮助、且相对稳定的信息。"
                        "返回字段：should_save(boolean), top_tag(string), sub_tags(array of string), summary(string), content(string), reason(string)。"
                    ),
                ),
                Message(
                    role="user",
                    content=(
                        "请评估下面这段对话是否应写入记忆。\n"
                        f"用户：{user_prompt}\n"
                        f"助手：{assistant_answer}\n"
                        "如果不应保存，should_save=false，其余字段可尽量简短。"
                    ),
                ),
            ],
        )
        response = await client.generate(request, session_id="memory-decision-session")
        self.assertIsInstance(response.content, str)
        decision = _extract_json_object(response.content)
        return decision

    async def test_live_llm_can_decide_and_persist_memory_for_allergic_rhinitis(self):
        bus = EventBus()
        self._start_event_logging(bus)

        logging.getLogger(__name__).info("Starting live memory integration test for allergic rhinitis scenario")
        user_prompt, assistant_answer = await self._run_main_agent_turn(bus)
        decision = await self._ask_memory_agent(bus, user_prompt, assistant_answer)
        logging.getLogger(__name__).info("Memory decision: %s", json.dumps(decision, ensure_ascii=False))

        self.assertTrue(decision.get("should_save"), msg=f"memory agent decided not to save: {decision}")
        self.assertEqual(decision.get("top_tag"), "健康信息", msg=decision)
        self.assertIsInstance(decision.get("sub_tags"), list, msg=decision)
        self.assertTrue(decision.get("summary"), msg=decision)
        self.assertTrue(decision.get("content"), msg=decision)
        combined_text = json.dumps(decision, ensure_ascii=False)
        self.assertIn("过敏性鼻炎", combined_text)

        with tempfile.TemporaryDirectory() as temp_dir:
            db_path = str(Path(temp_dir) / "memory.sqlite3")
            memory_config = MemoryConfig(
                default_top_tags={
                    **MemoryConfig().default_top_tags,
                    "健康信息": "用户明确披露的疾病、过敏、慢性症状或需要长期记住的健康背景。",
                },
                max_recall_items=3,
                max_recall_token_budget=500,
            )
            service = MemoryService(SqliteBackend(db_path, memory_config), memory_config)
            queued = service.enqueue_write(
                content=decision["content"],
                summary=decision["summary"],
                top_tag=decision["top_tag"],
                sub_tags=decision.get("sub_tags") or ["过敏性鼻炎"],
                source_session_id="memory-live-test-session",
                source_summary=decision.get("reason"),
            )
            self.assertTrue(queued.accepted)
            flush_results = service.flush(limit=10)
            logging.getLogger(__name__).info(
                "Memory flush results: %s",
                json.dumps([item.model_dump() for item in flush_results], ensure_ascii=False),
            )
            self.assertEqual(len(flush_results), 1)
            self.assertEqual(flush_results[0].action, "created", msg=flush_results[0].model_dump())

            saved_memories = service.backend.list_memory(top_tag="健康信息")
            self.assertEqual(len(saved_memories), 1)
            saved = saved_memories[0]
            self.assertEqual(saved.top_tag, "健康信息")
            saved_text = f"{saved.summary}\n{saved.content}"
            self.assertIn("过敏性鼻炎", saved_text)
            recall_result = service.recall_for_prompt("我之前说过自己有什么健康问题吗？", top_tags=["健康信息"])
            weak_system_message = service.build_weak_system_message(recall_result)
            self.assertEqual(len(recall_result.memories), 1)
            self.assertIsNotNone(weak_system_message)
            self.assertIn("仅作为参考上下文", weak_system_message.content)
            self.assertIn("过敏性鼻炎", weak_system_message.content)
            logging.getLogger(__name__).info("Weak recall system message: %s", weak_system_message.content)


if __name__ == "__main__":
    unittest.main()

