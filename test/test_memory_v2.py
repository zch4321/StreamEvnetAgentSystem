"""Unit tests for the LLM-driven memory write/recall path and bus integration.

These tests use ``client.mock_client.StubLLMClient`` instead of a live LLM, so
they should remain fast and deterministic.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
import uuid
from typing import Any

from client.mock_client import StubLLMClient
from domain import events
from domain.domain import LLMRequest, LLMResponse, Message
from domain.session import Session
from infrstructure.config import MemoryConfig
from infrstructure.event_bus import EventBus
from memory.hooks import register_memory_hooks
from memory.models import (
    MemoryWriteDecision,
    MemoryWriteTask,
    RecallDecision,
    SubTagProposal,
)
from memory.policy import MemoryPolicy
from memory.service import MemoryService
from memory.sqlite_repository import SqliteMemoryRepository


def _run(coro):
    return asyncio.run(coro)


def _make_service(config_overrides: dict | None = None, *, llm_script=None):
    temp_dir = tempfile.TemporaryDirectory()
    db_path = os.path.join(temp_dir.name, "memory.sqlite3")
    config = MemoryConfig(**(config_overrides or {}))
    backend = SqliteMemoryRepository(db_path, config)
    client = StubLLMClient(llm_script) if llm_script is not None else None
    agent = MemoryPolicy(client, config) if client is not None else None
    return MemoryService(backend, config, agent=agent), temp_dir, client


class StubClientTests(unittest.TestCase):
    def test_stub_returns_scripted_responses_in_order(self):
        client = StubLLMClient([
            {"action": "skip"},
            LLMResponse(content="raw text"),
        ])
        first = _run(client.generate(LLMRequest(model="m", messages=[])))
        second = _run(client.generate(LLMRequest(model="m", messages=[])))
        self.assertEqual(json.loads(first.content), {"action": "skip"})
        self.assertEqual(second.content, "raw text")
        self.assertEqual(client.call_count, 2)

    def test_stub_callable_routes_per_request(self):
        def router(request: LLMRequest) -> dict:
            assert request.messages
            return {"echo": request.messages[-1].content}

        client = StubLLMClient(router)
        result = _run(client.generate(LLMRequest(model="m", messages=[Message(role="user", content="hi")])))
        self.assertEqual(json.loads(result.content), {"echo": "hi"})


class MemoryAgentDecisionTests(unittest.TestCase):
    def test_write_decision_skip_when_llm_says_skip(self):
        service, _tmp, client = _make_service(llm_script=[{"should_save": False, "action": "skip", "reason": "trivial"}])
        task = MemoryWriteTask(content="今天天气不错。", source_session_id="s1")
        result = _run(service.aprocess_write_task(task))
        self.assertEqual(result.action, "skipped")
        self.assertIsNotNone(result.decision)
        self.assertEqual(result.decision.action, "skip")
        self.assertEqual(client.call_count, 1)

    def test_write_decision_creates_with_new_sub_tag(self):
        service, _tmp, client = _make_service(llm_script=[{
            "should_save": True,
            "action": "create",
            "top_tag": "用户偏好",
            "sub_tags": [{"name": "代码风格", "description": "编码风格偏好", "is_new": True}],
            "summary": "用户偏好简洁回答。",
            "content": "用户希望回答先给结论，再给细节。",
            "confidence": 0.9,
            "importance": 0.7,
            "reason": "稳定偏好",
        }])
        task = MemoryWriteTask(content="用户：请你回答先给结论。", source_session_id="s1")
        result = _run(service.aprocess_write_task(task))
        self.assertEqual(result.action, "created")
        self.assertIsNotNone(result.memory_id)
        memory = service.backend.get(result.memory_id)
        self.assertEqual(memory.top_tag, "用户偏好")
        self.assertIn("代码风格", memory.sub_tags)
        sub_tags = service.backend.list_sub_tags("用户偏好")
        self.assertIn("代码风格", {tag.name for tag in sub_tags})

    def test_write_decision_supersedes_old_memory(self):
        service, _tmp, client = _make_service()
        # Seed an existing memory directly.
        seed = service.process_write_task(MemoryWriteTask(
            content="旧偏好：回答尽量长。",
            summary="旧偏好",
            top_tag="用户偏好",
            sub_tags=["回答风格"],
            dedupe_key="seed-1",
        ))
        self.assertEqual(seed.action, "created")
        old_id = seed.memory_id

        # Now wire a stub service that supersedes the old memory.
        client = StubLLMClient([{
            "should_save": True,
            "action": "supersede",
            "top_tag": "用户偏好",
            "sub_tags": ["回答风格"],
            "summary": "新偏好：简洁",
            "content": "用户改变主意，回答尽量简洁。",
            "superseded_memory_ids": [old_id],
            "confidence": 0.95,
            "importance": 0.8,
        }])
        service.set_agent(MemoryPolicy(client, service.config))

        task = MemoryWriteTask(content="用户：现在我希望回答简洁一点。", source_session_id="s2")
        result = _run(service.aprocess_write_task(task))
        self.assertEqual(result.action, "superseded")
        self.assertEqual(result.superseded_memory_ids, [old_id])
        old = service.backend.get(old_id)
        self.assertEqual(old.status, "superseded")
        active = service.backend.list_memory(top_tag="用户偏好")
        self.assertEqual(len(active), 1)
        self.assertNotEqual(active[0].id, old_id)

    def test_write_decision_updates_existing_memory(self):
        service, _tmp, _client = _make_service()
        seed = service.process_write_task(MemoryWriteTask(
            content="项目使用 unittest。",
            summary="测试框架",
            top_tag="项目上下文",
            sub_tags=["测试"],
            dedupe_key="proj-1",
        ))
        target_id = seed.memory_id

        client = StubLLMClient([{
            "should_save": True,
            "action": "update",
            "top_tag": "项目上下文",
            "sub_tags": ["测试"],
            "summary": "测试框架（更新：包含 pytest 兼容）",
            "content": "项目使用 unittest，并兼容 pytest。",
            "target_memory_id": target_id,
            "confidence": 0.92,
            "importance": 0.6,
        }])
        service.set_agent(MemoryPolicy(client, service.config))

        task = MemoryWriteTask(content="用户：补充：也兼容 pytest。", source_session_id="s3")
        result = _run(service.aprocess_write_task(task))
        self.assertEqual(result.action, "updated")
        self.assertEqual(result.memory_id, target_id)
        updated = service.backend.get(target_id)
        self.assertIn("pytest", updated.content)
        self.assertEqual(updated.status, "active")

    def test_recall_decision_gates_recall(self):
        # Seed a memory.
        service, _tmp, _client = _make_service()
        service.process_write_task(MemoryWriteTask(
            content="项目主入口是 python -m unittest discover -s test。",
            summary="测试入口命令",
            top_tag="项目上下文",
            sub_tags=["测试"],
            dedupe_key="cmd-1",
        ))

        # When LLM says recall=false, no memories returned even if rule-based would match.
        client = StubLLMClient([{"should_recall": False, "reason": "不相关"}])
        service.set_agent(MemoryPolicy(client, service.config))
        result = _run(service.arecall_for_prompt("How do I run unittest?"))
        self.assertEqual(result.memories, [])
        self.assertIsNotNone(result.decision)
        self.assertFalse(result.decision.should_recall)

        # When LLM says recall=true on top_tag 项目上下文, rule-based returns the memory.
        client = StubLLMClient([{"should_recall": True, "top_tags": ["项目上下文"], "reason": "相关"}])
        service.set_agent(MemoryPolicy(client, service.config))
        result = _run(service.arecall_for_prompt("How do I run unittest?"))
        self.assertEqual(len(result.memories), 1)
        self.assertIn("unittest", result.memories[0].content)

    def test_recall_decision_filters_unknown_top_tags(self):
        service, _tmp, _client = _make_service()
        client = StubLLMClient([{"should_recall": True, "top_tags": ["不存在的tag"], "reason": "x"}])
        agent = MemoryPolicy(client, service.config)
        decision = _run(agent.adecide_recall(
            user_prompt="hi", top_tags=service.backend.list_top_tags(),
        ))
        # Unknown tag filtered out, but should_recall=true falls back to all tags.
        self.assertTrue(decision.should_recall)
        self.assertNotIn("不存在的tag", decision.top_tags)

    def test_recall_falls_back_when_llm_sub_tags_do_not_match(self):
        service, _tmp, _client = _make_service({
            "default_top_tags": {
                **MemoryConfig().default_top_tags,
                "健康信息": "长期健康背景",
            }
        })
        service.process_write_task(MemoryWriteTask(
            content="用户有过敏性鼻炎，近期鼻塞、打喷嚏。",
            summary="用户有过敏性鼻炎",
            top_tag="健康信息",
            sub_tags=["过敏性鼻炎"],
            dedupe_key="health-1",
        ))
        client = StubLLMClient([{
            "should_recall": True,
            "top_tags": ["健康信息"],
            "sub_tags": ["过敏", "慢性症状"],
            "reason": "相关健康问题",
        }])
        service.set_agent(MemoryPolicy(client, service.config))

        result = _run(service.arecall_for_prompt("我之前说过自己有什么健康问题吗？"))

        self.assertEqual(len(result.memories), 1)
        self.assertIn("过敏性鼻炎", result.memories[0].content)
        self.assertIsNotNone(result.decision)
        self.assertEqual(result.decision.sub_tags, ["过敏", "慢性症状"])

    def test_write_decision_invalid_json_returns_skip(self):
        client = StubLLMClient([LLMResponse(content="not a json at all")])
        service, _tmp, _ = _make_service()
        service.set_agent(MemoryPolicy(client, service.config))
        task = MemoryWriteTask(content="x", source_session_id="s")
        result = _run(service.aprocess_write_task(task))
        self.assertEqual(result.action, "skipped")
        self.assertIn("parse_error", (result.decision.reason or ""))

    def test_write_decision_handles_markdown_fenced_json(self):
        client = StubLLMClient([LLMResponse(content="```json\n{\"should_save\": false, \"action\": \"skip\"}\n```")])
        service, _tmp, _ = _make_service()
        service.set_agent(MemoryPolicy(client, service.config))
        task = MemoryWriteTask(content="x", source_session_id="s")
        result = _run(service.aprocess_write_task(task))
        self.assertEqual(result.action, "skipped")
        self.assertEqual(result.decision.action, "skip")


class WorkerTests(unittest.TestCase):
    def test_background_worker_processes_queued_tasks(self):
        service, _tmp, _client = _make_service(llm_script=[
            {"should_save": True, "action": "create", "top_tag": "用户偏好",
             "sub_tags": [], "summary": "偏好A", "content": "内容A",
             "confidence": 0.9, "importance": 0.5},
            {"should_save": False, "action": "skip", "reason": "无价值"},
        ])

        async def scenario():
            await service.start_worker(poll_interval=0.01)
            try:
                service.enqueue_write(content="用户偏好：A", source_session_id="s")
                service.enqueue_write(content="今天的天气如何？", source_session_id="s")
                # Wait a bit for worker to drain.
                for _ in range(50):
                    if len(service.processed_results) >= 2:
                        break
                    await asyncio.sleep(0.02)
            finally:
                await service.stop_worker()

        _run(scenario())
        actions = [item.action for item in service.processed_results]
        self.assertIn("created", actions)
        self.assertIn("skipped", actions)


class IntegrationTests(unittest.TestCase):
    def test_turn_start_injects_weak_system_message(self):
        service, _tmp, _client = _make_service()
        # Seed memory.
        service.process_write_task(MemoryWriteTask(
            content="项目主入口是 python -m unittest discover -s test。",
            summary="测试入口",
            top_tag="项目上下文",
            sub_tags=["测试"],
            dedupe_key="cmd-2",
        ))
        # Wire a stub service that says recall=true.
        client = StubLLMClient([{"should_recall": True, "top_tags": ["项目上下文"], "reason": "相关"}])
        service.set_agent(MemoryPolicy(client, service.config))

        bus = EventBus()
        register_memory_hooks(bus, service)

        async def scenario():
            session_id = "sess-1"
            session = Session(id=session_id, agent_name="main")
            session.messages.append(Message(role="user", content="placeholder"))

            await bus.publish(events.UserPromptEvent(
                session_id=session_id, user_prompt="How do I run unittest?",
            ))
            turn_event = await bus.publish(events.TurnStartEvent(
                session_id=session_id, session=session.model_copy(deep=True),
            ))
            return turn_event.session

        new_session = _run(scenario())
        # The injected weak-semantic message should be the new last message.
        self.assertGreater(len(new_session.messages), 1)
        last = new_session.messages[-1]
        self.assertEqual(last.role, "system")
        self.assertIn("仅作为参考上下文", last.content)
        self.assertIn("python -m unittest", last.content)

    def test_turn_end_enqueues_write_task(self):
        service, _tmp, _client = _make_service()
        bus = EventBus()
        register_memory_hooks(bus, service, excerpt_max_messages=5)

        async def scenario():
            session = Session(id="sess-2", agent_name="main")
            session.messages.extend([
                Message(role="user", content="请你记住：我喜欢简短回答。"),
                Message(role="assistant", content="好的，已记住。"),
            ])
            await bus.publish(events.TurnEndEvent(session_id="sess-2", session=session))

        _run(scenario())
        self.assertFalse(service.write_queue.empty())
        task = service.write_queue.get_nowait()
        self.assertIn("简短", task.content)
        self.assertEqual(task.source_session_id, "sess-2")

    def test_session_close_flushes_queue(self):
        service, _tmp, _client = _make_service(llm_script=[
            {"should_save": False, "action": "skip", "reason": "no-op"}
        ])
        bus = EventBus()
        register_memory_hooks(bus, service)

        async def scenario():
            session = Session(id="sess-3", agent_name="main")
            service.enqueue_write(content="一些内容", source_session_id="sess-3")
            await bus.publish(events.SessionCloseEvent(session_id="sess-3", session=session))

        _run(scenario())
        self.assertTrue(service.write_queue.empty())
        # The flush goes through the LLM-aware path; result was "skipped".
        self.assertTrue(any(r.action == "skipped" for r in service.processed_results))


class ExcerptTests(unittest.TestCase):
    def test_extract_turn_excerpt_returns_user_and_following(self):
        session = Session(id="x", agent_name="main")
        session.messages.extend([
            Message(role="system", content="sys"),
            Message(role="user", content="first"),
            Message(role="assistant", content="reply1"),
            Message(role="user", content="second"),
            Message(role="assistant", content="reply2"),
            Message(role="tool", content="tool-out", name="t", tool_call_id="tc1"),
        ])
        excerpt = MemoryService.extract_turn_excerpt(session, max_messages=8)
        self.assertIn("[user] second", excerpt)
        self.assertIn("[assistant] reply2", excerpt)
        self.assertIn("[tool] tool-out", excerpt)
        self.assertNotIn("first", excerpt)


if __name__ == "__main__":
    unittest.main()



