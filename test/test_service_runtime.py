import asyncio
import os
import tempfile
import unittest

from pathlib import Path

from api.cli import resolve_session_db_path, select_model
from domain import events
from domain.domain import LLMResponse, Message
from domain.llmmodel import LLMModel
from infrstructure.config import AgentConfig, Config, ProviderConfig, SystemConfig, ToolConfig
from service.bootstrap import DEFAULT_SYSTEM_PROMPT, build_service_runtime
from tools.tool_manager import available_internal_tool_names


def _run(coro):
    return asyncio.run(coro)


class FakeClient:
    def __init__(self):
        self.requests = []

    async def generate(self, request, session_id=""):
        self.requests.append((request.model_copy(deep=True), session_id))
        return LLMResponse(content="ok")


def _make_config() -> Config:
    return Config(
        providers_config={
            "default": ProviderConfig(base_url="https://example.test/v1", api_key="secret", models=["demo-model"]),
        },
        agents_config={
            "main": AgentConfig(model="demo-model", workspace=".", enabled_tools=["read_file"]),
        },
        system_config=SystemConfig(default_agent="main"),
        tool_config=ToolConfig(enabled_tools=["read_file"]),
    )


class ServiceRuntimeTests(unittest.TestCase):
    def make_runtime(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        db_path = os.path.join(temp_dir.name, "service.sqlite3")
        return build_service_runtime(_make_config(), db_path=db_path, attach_system_prompt=False)

    def test_bootstrap_registers_internal_tools(self):
        runtime = self.make_runtime()

        self.assertIn("read_file", runtime.tool_manager.function_tools)
        self.assertIn("execute_command", runtime.tool_manager.function_tools)

    def test_create_and_close_session_publish_lifecycle_and_persist(self):
        runtime = self.make_runtime()
        seen = []

        def on_session_start(event):
            seen.append(event.event_type)
            return event

        runtime.event_bus.hook(events.EventType.session_start, on_session_start)

        async def scenario():
            session = await runtime.service.create_session("s1", agent_name="main")
            await runtime.service.close_session(session.id)

        _run(scenario())

        self.assertEqual(seen, [events.EventType.session_start])
        self.assertEqual(runtime.session_repository.get("s1").agent_name, "main")
        self.assertEqual(runtime.session_repository.get_dao("s1").status, "closed")

    def test_prompt_keeps_turn_start_injected_context_before_user_message(self):
        runtime = self.make_runtime()
        fake_client = FakeClient()
        runtime.service.client = fake_client

        def inject_context(event):
            if isinstance(event, events.TurnStartEvent):
                session = event.session.model_copy(deep=True)
                session.messages.append(Message(role="system", content="context"))
                return event.model_copy(update={"session": session})
            return event

        runtime.event_bus.hook(events.EventType.turn_start, inject_context)

        session = _run(runtime.service.prompt(
            "hello",
            "s1",
            LLMModel(name="demo-model", provider="default"),
            agent_name="main",
        ))

        self.assertEqual([message.role for message in session.messages], ["system", "user", "assistant"])
        self.assertEqual([message.role for message in fake_client.requests[0][0].messages], ["system", "user"])

    def test_cli_select_model_uses_agent_model_and_single_provider(self):
        model = select_model(_make_config(), agent_name="main", provider_name=None, model_name=None)

        self.assertEqual(model.name, "demo-model")
        self.assertEqual(model.provider, "default")

    def test_cli_resolves_configured_db_path_relative_to_config_file(self):
        config = Config(persistence_config={"session_db_path": "data/service.sqlite3"})
        db_path = resolve_session_db_path(config, Path("configs/config.json"), None)

        self.assertEqual(db_path, Path("configs/data/service.sqlite3"))

    def test_bootstrap_adds_default_agent_with_all_tools_when_missing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Config(
                system_config=SystemConfig(
                    default_agent="main",
                    default_model="demo-model",
                    system_workspace=temp_dir,
                )
            )
            runtime = build_service_runtime(
                config,
                db_path=Path(temp_dir) / "service.sqlite3",
                attach_system_prompt=False,
            )

        self.assertEqual(list(runtime.config.agents_config), ["main"])
        self.assertEqual(runtime.config.agents_config["main"].enabled_tools, available_internal_tool_names())

    def test_bootstrap_resolves_relative_agent_workspace_from_system_workspace(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Config(
                providers_config={
                    "default": ProviderConfig(base_url="https://example.test/v1", api_key="secret", models=["demo-model"]),
                },
                agents_config={
                    "main": AgentConfig(model="demo-model", workspace="workspaces/main", enabled_tools=[]),
                },
                system_config=SystemConfig(default_agent="main", system_workspace=temp_dir),
            )
            runtime = build_service_runtime(
                config,
                db_path=Path(temp_dir) / "service.sqlite3",
                attach_system_prompt=False,
            )

            self.assertEqual(runtime.config.agents_config["main"].workspace, str(Path(temp_dir) / "workspaces" / "main"))
            self.assertEqual(runtime.service.agents["main"].workspace, str(Path(temp_dir) / "workspaces" / "main"))

    def test_bootstrap_creates_default_system_prompt_file(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config = Config(system_config=SystemConfig(system_workspace=temp_dir))

            build_service_runtime(config, db_path=Path(temp_dir) / "service.sqlite3")

            prompt_path = Path(temp_dir) / "system_prompt.md"
            self.assertEqual(prompt_path.read_text(encoding="utf-8"), DEFAULT_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()