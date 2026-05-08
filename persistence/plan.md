# Persistence / DAO 重构计划

## 目标

将数据库持久化统一收敛到 `persistence/` 包：

- `sqlite.py`：统一 SQLite 连接、schema 初始化、JSON / datetime helper。
- `dao.py`：定义数据库存储类型 DAO，并包含 DAO 与 domain/model 的转换。
- `memory_repository.py`：Memory 的 SQLite repository 实现。
- `session_repository.py`：Session 的 SQLite repository 实现。
- `session_hooks.py`：通过 EventBus 挂载 Session 持久化，不侵入 `Agent.prompt()`。

本次重构统一的是数据库基础设施与 repository 风格，不合并 Memory 与 Session 的业务模型。

## 设计边界

### Domain / Model

- `domain/domain.py:Session` 仍然是会话领域模型。
- `domain/domain.py:Message` 仍然是消息领域模型。
- `memory/models.py:MemoryEntry`、`TopTag`、`SubTag` 仍然是 memory 领域模型。

### DAO

DAO 表示数据库中的存储形态，例如：

- `TopTagDao`
- `SubTagDao`
- `MemoryEntryDao`
- `SessionDao`

DAO 可以包含 SQLite-friendly 字段：

- `sub_tags_json`
- `messages_json`
- `env_json`
- ISO datetime 字符串

DAO 不替代 domain/model；转换逻辑集中放在 DAO 层附近。

### Repository

Repository 负责：

- 初始化自身需要的 schema。
- 调用 `SqliteDatabase` 获取连接。
- 将 domain/model 转为 DAO 后写入数据库。
- 将数据库 row 转为 DAO，再转回 domain/model。

Repository 不负责：

- memory recall 策略。
- memory write pipeline。
- agent turn loop。
- event replay。

## 目标目录结构

```text
persistence/
	__init__.py
	dao.py
	memory_repository.py
	plan.md
	session_hooks.py
	session_repository.py
	sqlite.py
```

## 数据库组织

采用单 SQLite 文件、多张表方案。

同一个数据库文件可同时包含：

### Memory 表

- `top_tags`
- `sub_tags`
- `memory_entries`

### Session 表

- `sessions`

第一阶段 Session 使用 snapshot 持久化，将 `messages` 和 `env` 序列化为 JSON 存在 `sessions` 表中。暂不拆分 `session_messages` 表。

## 兼容策略

保留旧导入路径：

- `memory.sqlite_repository.SqliteMemoryRepository`
- `memory.sqlite_repository.SqliteBackend`

旧模块仅作为薄包装 re-export，真实实现迁移到：

- `persistence.memory_repository.SqliteMemoryRepository`

这样现有 memory 调用方和测试无需一次性修改。

## 实施步骤

### Phase 1：抽取 SQLite 基础设施

完成 `persistence/sqlite.py`：

- `SqliteDatabase`
- `connect()`
- `init_schema()`
- `execute()` / `executemany()`
- `dumps_json()` / `loads_json()`
- `format_datetime()` / `parse_datetime()`
- `utc_now()`

### Phase 2：建立 DAO 层

完成 `persistence/dao.py`：

- Memory DAO：`TopTagDao`、`SubTagDao`、`MemoryEntryDao`
- Session DAO：`SessionDao`
- Memory 转换：`memory_entry_to_dao()`、`memory_entry_dao_from_row()`
- Session 转换：`session_to_dao()`、`session_dao_from_row()`

### Phase 3：迁移 Memory Repository

完成 `persistence/memory_repository.py`：

- 迁移原 `memory/sqlite_repository.py` 实现。
- 使用 `SqliteDatabase` 管理连接和 schema 初始化。
- 使用 DAO helper 进行 row/domain 转换。
- 保持原 public API 不变。

将 `memory/sqlite_repository.py` 改为兼容 re-export。

### Phase 4：新增 Session Repository

完成 `persistence/session_repository.py`：

- `SqliteSessionRepository.save()`
- `SqliteSessionRepository.get()`
- `SqliteSessionRepository.exists()`
- `SqliteSessionRepository.mark_closed()`
- `SqliteSessionRepository.delete()`
- `SqliteSessionRepository.list_sessions()`

Session 表结构：

- `id TEXT PRIMARY KEY`
- `workspace TEXT NOT NULL`
- `env_json TEXT NOT NULL`
- `messages_json TEXT NOT NULL`
- `status TEXT NOT NULL DEFAULT 'active'`
- `created_at TEXT NOT NULL`
- `updated_at TEXT NOT NULL`

### Phase 5：新增 Session 持久化 Hooks

完成 `persistence/session_hooks.py`：

- `session_start`：保存 active session。
- `turn_end`：保存最新 active session 快照。
- `session_close`：保存 closed session 快照。

持久化通过 EventBus hook 接入，不修改 `Agent.prompt()` 主流程。

### Phase 6：测试验证

新增测试：

- `test/test_persistence_sqlite.py`
- `test/test_session_repository.py`
- `test/test_session_persistence_hooks.py`

回归测试：

```powershell
python -m unittest test.test_memory_v1
python -m unittest test.test_memory_v2
python -m unittest test.test_persistence_sqlite
python -m unittest test.test_session_repository
python -m unittest test.test_session_persistence_hooks
python -m unittest discover -s test
```

## 后续演进

以下暂不纳入第一阶段：

- 引入 ORM。
- 引入 migration 框架。
- 将 session message 拆表。
- event sourcing / replay。
- 大规模重命名 memory 业务模块。

如果 `persistence/dao.py` 后续膨胀，可拆为：

- `persistence/memory_dao.py`
- `persistence/session_dao.py`

