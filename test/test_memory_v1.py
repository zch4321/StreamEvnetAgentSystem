import os
import tempfile
import unittest

from infrstructure.config import MemoryConfig
from memory.models import MemoryEntry, MemoryWriteTask
from memory.service import MemoryService
from memory.sqlite_repository import SqliteMemoryRepository


class MemoryV1Tests(unittest.TestCase):
    def make_service(self, **config_overrides):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        db_path = os.path.join(temp_dir.name, "memory.sqlite3")
        config = MemoryConfig(**config_overrides)
        backend = SqliteMemoryRepository(db_path, config)
        return MemoryService(backend, config)

    def test_backend_seeds_default_top_tags_and_persists_memory(self):
        service = self.make_service()

        top_tags = service.list_top_tags()
        self.assertIn("项目上下文", {tag.name for tag in top_tags})

        memory = MemoryEntry(
            top_tag="项目上下文",
            sub_tags=["测试"],
            content="项目使用 unittest 作为主要单元测试入口。",
            summary="测试框架是 unittest。",
            dedupe_key="m1",
        )
        service.backend.add_sub_tag("测试", "项目上下文", "测试相关信息")
        saved = service.backend.add_memory(memory)
        loaded = service.backend.get(saved.id)

        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.content, memory.content)
        self.assertEqual(loaded.sub_tags, ["测试"])

    def test_service_enqueue_flush_and_dedupe(self):
        service = self.make_service()

        first = service.enqueue_write(
            content="用户偏好回答先给结论。",
            summary="用户偏好先给结论。",
            top_tag="用户偏好",
            sub_tags=["回答风格"],
            source_session_id="s1",
            dedupe_key="same-key",
        )
        second = service.enqueue_write(
            content="用户偏好回答先给结论。",
            summary="用户偏好先给结论。",
            top_tag="用户偏好",
            sub_tags=["回答风格"],
            source_session_id="s1",
            dedupe_key="same-key",
        )

        self.assertTrue(first.accepted)
        self.assertTrue(second.accepted)
        results = service.flush(limit=10)

        self.assertEqual([item.action for item in results], ["created", "duplicate"])
        memories = service.backend.list_memory(top_tag="用户偏好")
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0].sub_tags, ["回答风格"])

    def test_unknown_top_tag_is_rejected_when_creation_disabled(self):
        service = self.make_service(allow_top_tag_creation=False)
        task = MemoryWriteTask(content="内容", top_tag="不存在的标签")

        with self.assertRaises(ValueError):
            service.process_write_task(task)

    def test_recall_returns_budgeted_weak_system_message(self):
        service = self.make_service(max_recall_items=1, max_recall_token_budget=100)
        service.enqueue_write(
            content="当前项目的 focused test 命令是 python -m unittest test.test_memory_v1。",
            summary="记录 memory v1 的 focused unittest 命令。",
            top_tag="项目上下文",
            sub_tags=["测试"],
            dedupe_key="recall-1",
        )
        service.enqueue_write(
            content="用户喜欢简短回答。",
            summary="用户偏好简短回答。",
            top_tag="用户偏好",
            sub_tags=["回答风格"],
            dedupe_key="recall-2",
        )
        service.flush(limit=10)

        result = service.recall_for_prompt("How do I run unittest for memory v1?", top_tags=["项目上下文"])
        message = service.build_weak_system_message(result)

        self.assertEqual(len(result.memories), 1)
        self.assertIsNotNone(message)
        self.assertEqual(message.role, "system")
        self.assertIn("仅作为参考上下文", message.content)
        self.assertIn("以当前用户请求为准", message.content)
        self.assertIn("python -m unittest", message.content)


if __name__ == "__main__":
    unittest.main()

