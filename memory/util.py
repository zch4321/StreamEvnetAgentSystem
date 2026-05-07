from infrstructure.config import MemoryConfig
from infrstructure.event_bus import EventBus
from memory.backend import SqliteBackend
from memory.service import MemoryService


async def register_memory_interceptor(main_bus: EventBus):
    """Reserved integration point.

    V1 core implementation intentionally does not register turn_start/turn_end
    hooks automatically; concrete project wiring is left to the caller.
    """
    return main_bus


def active_memory_runtime(memory_config: MemoryConfig, db_path: str = "memory_workspace/memory.sqlite3") -> MemoryService:
    backend = SqliteBackend(db_path, memory_config)
    return MemoryService(backend, memory_config)
