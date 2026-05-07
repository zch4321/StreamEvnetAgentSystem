import asyncio
import json
import logging
import os
import unittest
from pathlib import Path

from client import litellm_client
from infrstructure.config import AgentConfig, EventLoggingConfig, LoggingConfig, ProviderConfig, SystemConfig, ToolConfig
from infrstructure.event_bus import EventBus
from infrstructure.logger import configure_logging
from agent.agent import Agent
from interceptor.event_logger import log_all_event
from interceptor.interceptor import system_prompt_interceptor
from tools import tool_manager, file_tools
from agent.runtime import create_session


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


def register_tools(tool_manager: tool_manager.ToolManager):
    tool_manager.add_function_tool(file_tools.read_file)
    tool_manager.add_function_tool(file_tools.patch_file)
    tool_manager.add_function_tool(file_tools.delete_file)
    tool_manager.add_function_tool(file_tools.insert_file)
    tool_manager.add_function_tool(file_tools.list_files)
    return ["read_file", "patch_file", "delete_file", "insert_file", "list_files"]

@unittest.skipUnless(os.getenv("RUN_LIVE_LLM_TESTS") == "1", "integration test requires RUN_LIVE_LLM_TESTS=1")
class SimpleTaskTest(unittest.IsolatedAsyncioTestCase):
    async def test_summary_project(self):
        bus = EventBus()
        configure_logging(level=logging.INFO)
        session_id = "test_session"
        system_config = SystemConfig(
            system_workspace="test_workspace",
            system_prompt_file_name="system_prompt.md",
            logging=LoggingConfig(
                level="INFO",
                event=EventLoggingConfig(
                    event_enabled={"llm_chunk": False},
                ),
            ),
        )
        system_prompt_interceptor(bus, system_config)
        configure_logging(system_config.logging)
        handle = log_all_event(bus, config=system_config.logging.event)

        try:
            session = await create_session(
                workspace="test_workspace",
                bus=bus,
                session_id=session_id
            )
            manager = tool_manager.ToolManager(ToolConfig(enabled_tools=["read_file"]))
            tool_names = register_tools(manager)
            client = litellm_client.LiteLLMClient(
                bus,
                model="deepseek/deepseek-v4-flash",
                api_key=os.getenv("DEEPSEEK_API_KEY"),
                base_url=os.getenv("DEEPSEEK_API_BASE")
            )
            agent_config = AgentConfig(
                default_provider=ProviderConfig(base_url="", api_key="", models=[]),
                default_model="deepseek/deepseek-v4-flash",
                provider=[],
                max_step=5,
            )
            agent = Agent(
                session_id=session_id,
                event_bus=bus,
                session=session,
                client=client,
                enabled_tools_name=tool_names,
                agent_config=agent_config,
                tool_manager=manager,
            )

            prompt = "请总结 das_analyze 项目"
            await agent.prompt(prompt)
            await asyncio.sleep(0.05)
            print(json.dumps([message.model_dump() for message in agent.session.messages], ensure_ascii=True, default=str))
        finally:
            await handle.stop()
