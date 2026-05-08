from __future__ import annotations

import asyncio
import logging
import queue

from infrstructure.config import MemoryConfig
from memory.models import MemoryWriteResult, MemoryWriteTask
from memory.write_pipeline import MemoryWritePipeline


logger = logging.getLogger(__name__)


class MemoryWriteWorker:
    """Batch flush and background worker for memory write tasks."""

    def __init__(
        self,
        write_pipeline: MemoryWritePipeline,
        write_queue: queue.Queue[MemoryWriteTask],
        config: MemoryConfig,
    ):
        self.write_pipeline = write_pipeline
        self.write_queue = write_queue
        self.config = config
        self.dead_letters: list[MemoryWriteResult] = []
        self.processed_results: list[MemoryWriteResult] = []
        self._worker_task: asyncio.Task | None = None
        self._worker_stop: asyncio.Event | None = None

    def flush(self, limit: int | None = None) -> list[MemoryWriteResult]:
        """Sync flush; processes up to ``limit`` queued tasks via the no-LLM path."""
        max_items = limit or self.config.memory_write_batch_size
        results: list[MemoryWriteResult] = []
        for _ in range(max_items):
            try:
                task = self.write_queue.get_nowait()
            except queue.Empty:
                break

            try:
                result = self.write_pipeline.process_write_task(task)
            except Exception as exc:
                task.retry_count += 1
                result = MemoryWriteResult(
                    task_id=task.task_id, accepted=False, action="failed", error=str(exc),
                )
                if task.retry_count <= task.max_retries:
                    self.write_queue.put_nowait(task)
                else:
                    self.dead_letters.append(result)
            results.append(result)
        return results

    async def aflush(self, limit: int | None = None) -> list[MemoryWriteResult]:
        """Async flush; processes queued tasks via the LLM-aware path."""
        max_items = limit or self.config.memory_write_batch_size
        results: list[MemoryWriteResult] = []
        for _ in range(max_items):
            try:
                task = self.write_queue.get_nowait()
            except queue.Empty:
                break

            result = await self.safe_aprocess(task)
            results.append(result)
        return results

    async def safe_aprocess(self, task: MemoryWriteTask) -> MemoryWriteResult:
        try:
            result = await self.write_pipeline.aprocess_write_task(task)
        except Exception as exc:
            logger.exception("memory write task crashed: %s", exc)
            task.retry_count += 1
            failure = MemoryWriteResult(
                task_id=task.task_id, accepted=False, action="failed", error=str(exc),
            )
            if task.retry_count <= task.max_retries:
                try:
                    self.write_queue.put_nowait(task)
                except queue.Full:
                    self.dead_letters.append(failure)
            else:
                self.dead_letters.append(failure)
            return failure
        self.processed_results.append(result)
        return result

    async def start_worker(self, *, poll_interval: float = 0.05) -> None:
        if self._worker_task is not None and not self._worker_task.done():
            return
        self._worker_stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        self._worker_task = loop.create_task(
            self._worker_loop(poll_interval), name="memory-write-worker",
        )

    async def stop_worker(self) -> None:
        if self._worker_stop is not None:
            self._worker_stop.set()
        if self._worker_task is not None:
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass
        self._worker_task = None
        self._worker_stop = None

    async def _worker_loop(self, poll_interval: float) -> None:
        assert self._worker_stop is not None
        while not self._worker_stop.is_set():
            try:
                task = self.write_queue.get_nowait()
            except queue.Empty:
                try:
                    await asyncio.wait_for(self._worker_stop.wait(), timeout=poll_interval)
                except asyncio.TimeoutError:
                    pass
                continue
            await self.safe_aprocess(task)

    async def wait_until_idle(self, *, timeout: float = 5.0) -> bool:
        """Wait until the queue is empty (best-effort, used by tests)."""
        deadline = asyncio.get_event_loop().time() + timeout
        while asyncio.get_event_loop().time() < deadline:
            if self.write_queue.empty():
                return True
            await asyncio.sleep(0.02)
        return self.write_queue.empty()

    # Backward-compatible helper name formerly private on MemoryService.
    _safe_aprocess = safe_aprocess

