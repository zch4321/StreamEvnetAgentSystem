import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from api.server import create_app
from domain import events
from domain.domain import LLMResponse, LLMStreamChunk, ToolCall, ToolCallFunction
from infrstructure.config import AgentConfig, Config, ProviderConfig, SystemConfig, ToolConfig
from infrstructure.config_file import save_config
from service.bootstrap import build_service_runtime


class StaticClient:
    def __init__(self, content="ok"):
        self.content = content
        self.requests = []

    async def generate(self, request, session_id=""):
        self.requests.append((request.model_copy(deep=True), session_id))
        return LLMResponse(content=self.content)


class StreamingClient:
    def __init__(self, bus):
        self.bus = bus

    async def generate(self, request, session_id=""):
        await self.bus.publish(events.LLMChunkEvent(
            session_id=session_id,
            llm_request=request,
            stream_chunks=[LLMStreamChunk(id="chunk-1", content="he", raw={})],
        ))
        await self.bus.publish(events.LLMChunkEvent(
            session_id=session_id,
            llm_request=request,
            stream_chunks=[LLMStreamChunk(id="chunk-2", content="llo", raw={}, reasoning_content="thinking")],
        ))
        return LLMResponse(content="hello", reasoning_content="thinking")


class ToolClient:
    def __init__(self):
        self.calls = 0

    async def generate(self, request, session_id=""):
        self.calls += 1
        if self.calls == 1:
            return LLMResponse(
                content="",
                tool_calls=[ToolCall(
                    id="call-1",
                    function=ToolCallFunction(name="echo_tool", arguments=json.dumps({"text": "hi"})),
                )],
            )
        return LLMResponse(content="done")


def echo_tool(text: str) -> str:
    """Echo text for API server tests."""
    return f"echo:{text}"


class ApiServerTests(unittest.TestCase):
    def make_runtime(self, *, enabled_tools=None):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        root = Path(temp_dir.name)
        system_dir = root / "system"
        system_dir.mkdir()
        (system_dir / "system_prompt.md").write_text("You are a test assistant.", encoding="utf-8")
        config = Config(
            providers_config={
                "default": ProviderConfig(base_url="https://example.test/v1", api_key="secret", models=["demo-model"]),
            },
            agents_config={
                "main": AgentConfig(
                    model="demo-model",
                    workspace=str(root),
                    enabled_tools=enabled_tools or [],
                ),
            },
            system_config=SystemConfig(default_agent="main", system_workspace=str(system_dir)),
            tool_config=ToolConfig(enabled_tools=enabled_tools or []),
            logging_config={"app_file": {"enabled": False}},
            event_logging_config={"json_file": {"enabled": False}},
            persistence_config={"session_db_path": str(root / "service.sqlite3")},
        )
        runtime = build_service_runtime(config, attach_system_prompt=True)
        return runtime, root

    def make_app(self, *, enabled_tools=None):
        runtime, root = self.make_runtime(enabled_tools=enabled_tools)
        config_path = root / "config.json"
        save_config(runtime.config, config_path)
        app = create_app(config_path, runtime=runtime, enable_event_logger=False)
        return app, runtime

    def test_health_endpoint(self):
        app, _runtime = self.make_app()

        with TestClient(app) as client:
            response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

    def test_session_rest_lifecycle(self):
        app, runtime = self.make_app()

        with TestClient(app) as client:
            create_response = client.post("/sessions", json={"session_id": "s1", "agent_name": "main"})
            list_response = client.get("/sessions")
            get_response = client.get("/sessions/s1")
            cancel_response = client.post("/sessions/s1/cancel", json={})
            close_response = client.post("/sessions/s1/close")

        self.assertEqual(create_response.status_code, 200)
        self.assertEqual(create_response.json()["id"], "s1")
        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(list_response.json()[0]["id"], "s1")
        self.assertEqual(get_response.status_code, 200)
        self.assertEqual(get_response.json()["agent_name"], "main")
        self.assertEqual(cancel_response.status_code, 200)
        self.assertTrue(cancel_response.json()["ok"])
        self.assertEqual(close_response.status_code, 200)
        self.assertEqual(runtime.session_repository.get_dao("s1").status, "closed")

    def test_non_streaming_prompt_endpoint(self):
        app, runtime = self.make_app()
        fake_client = StaticClient("hello")
        runtime.service.client = fake_client

        with TestClient(app) as client:
            response = client.post("/sessions/s1/messages", json={"content": "hi"})

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["assistant_message"]["content"], "hello")
        self.assertEqual(payload["session"]["id"], "s1")
        self.assertEqual(fake_client.requests[0][1], "s1")

    def test_streaming_prompt_emits_tokens_and_completion(self):
        app, runtime = self.make_app()
        runtime.service.client = StreamingClient(runtime.event_bus)

        with TestClient(app) as client:
            with client.stream("POST", "/sessions/s1/messages/stream", json={"content": "hi"}) as response:
                text = "".join(response.iter_text())

        self.assertEqual(response.status_code, 200)
        self.assertIn("event: token", text)
        self.assertIn('"content": "he"', text)
        self.assertIn('"reasoning_content": "thinking"', text)
        self.assertIn("event: message_complete", text)
        self.assertIn("event: turn_end", text)

    def test_streaming_prompt_emits_tool_events(self):
        app, runtime = self.make_app(enabled_tools=["echo_tool"])
        runtime.tool_manager.add_function_tool(echo_tool)
        runtime.service.client = ToolClient()

        with TestClient(app) as client:
            with client.stream("POST", "/sessions/s-tool/messages/stream", json={"content": "use tool"}) as response:
                text = "".join(response.iter_text())

        self.assertEqual(response.status_code, 200)
        self.assertIn("event: tool_call_start", text)
        self.assertIn("event: tool_call_result", text)
        self.assertIn("echo:hi", text)
        self.assertIn("event: message_complete", text)
        self.assertIn("done", text)

    def test_missing_session_returns_404(self):
        app, _runtime = self.make_app()

        with TestClient(app) as client:
            response = client.get("/sessions/missing")

        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()