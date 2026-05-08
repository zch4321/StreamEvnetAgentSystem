# Memory 模块说明

`memory/` 现在已经从“单文件集中实现”重构为一组职责更清晰的模块。

这份文档不再描述未来设计草案，而是说明：

1. 这个模块现在包含什么；
2. 推荐从哪些入口接入；
3. 在主 Agent 中如何挂载；
4. 如何接入真实 LLM；
5. 如何运行和理解现有测试。

---

## 1. 模块定位

`memory/` 是主 Agent 系统的长期记忆子系统。

它的职责是：

1. 从对话中提取值得长期保留的信息；
2. 将这些信息按 `top_tag` / `sub_tags` / `summary` / `content` 结构化存储；
3. 在后续合适的时机召回相关记忆；
4. 通过弱语义 `system` message 的方式，把召回内容注入给主 Agent；
5. 尽量通过事件总线接入主流程，而不是侵入 `Agent.prompt()` 主循环。

当前实现遵循以下运行策略：

- `turn_start`：自动 recall；
- `turn_end`：自动 enqueue write；
- `session_close`：按配置 flush；
- 显式工具 `add_memory`：只入队，不阻塞；
- LLM 不可用或关闭时：自动降级到规则路径。

---

## 2. 当前目录结构

```text
memory/
    __init__.py
    README.md

    models.py
    repository.py
    sqlite_repository.py
    json_parser.py
    prompting.py
    policy.py
    tag_service.py
    write_pipeline.py
    worker.py
    recall_service.py
    service.py
    hooks.py
    tools.py
    bootstrap.py
    compat.py
```

---

## 3. 推荐入口

新代码建议优先从以下模块导入：

### 3.1 构建与挂载

```python
from memory.bootstrap import build_memory_service, attach_memory_to_bus
```

用途：

- 创建 `MemoryService`；
- 把 memory hooks 挂到主 `EventBus`。

### 3.2 主服务入口

```python
from memory.service import MemoryService
```

用途：

- 手动 enqueue / flush / recall；
- 启动或停止后台 worker；
- 作为对外 facade 使用。

### 3.3 工具门面

```python
from memory.tools import MemoryTools
```

用途：

- 向 `ToolManager` 暴露 `add_memory` / `recall_memory` / `list_top_tags` 等工具。

### 3.4 领域模型

```python
from memory.models import MemoryEntry, MemoryWriteTask, MemoryWriteDecision, RecallResult
```

用途：

- 测试；
- 底层实现；
- 手工构造任务或结果对象。

### 3.5 LLM 决策器

```python
from memory.policy import MemoryPolicy
```

用途：

- 单独测试 write / recall 的 LLM 决策；
- 在更细粒度层面替换或定制 memory LLM 行为。

### 3.6 存储实现

```python
from memory.sqlite_repository import SqliteMemoryRepository
```

用途：

- 底层存储测试；
- 手动创建 repository。

### 3.7 EventBus hooks

```python
from memory.hooks import register_memory_hooks
```

用途：

- 不走 bootstrap 时，直接将 hooks 挂到 `EventBus`。

---

## 4. 各模块职责

### `models.py`

定义 memory 子系统的核心数据模型：

- `TopTag`
- `SubTag`
- `MemoryEntry`
- `MemoryWriteTask`
- `SubTagProposal`
- `MemoryWriteDecision`
- `RecallDecision`
- `MemoryWriteResult`
- `RecallResult`

### `repository.py`

定义存储层协议 `MemoryRepository`。

### `sqlite_repository.py`

提供 SQLite 实现 `SqliteMemoryRepository`，负责：

- 初始化 schema；
- 读写 `top_tags` / `sub_tags` / `memory_entries`；
- 按条件列出记忆；
- 按 `dedupe_key` 查重。

### `json_parser.py`

从 LLM 返回中提取 JSON object，兼容：

- 纯 JSON；
- fenced JSON；
- 混杂文本中的 JSON。

### `prompting.py`

负责：

- write / recall 的系统提示词；
- prompt 格式化；
- 构造弱语义 `system` message；
- 提取 turn excerpt。

### `policy.py`

`MemoryPolicy` 负责 LLM 决策：

- `adecide_write(...)`
- `adecide_recall(...)`

### `tag_service.py`

负责标签治理：

- 校验 `top_tag`；
- 校验 / 新建 `sub_tag`；
- 选择默认 `top_tag`。

### `write_pipeline.py`

负责写入路径：

- `enqueue_write(...)`
- `process_write_task(...)`
- `aprocess_write_task(...)`
- 应用 `create / update / supersede / skip` 决策。

### `worker.py`

负责：

- flush；
- 后台 worker；
- retry；
- dead letters；
- `processed_results`。

### `recall_service.py`

负责：

- 规则召回；
- LLM-gated recall；
- 评分；
- recall budget 控制。

### `service.py`

`MemoryService` 是对外 facade，组合：

- repository
- policy
- tag service
- write pipeline
- recall service
- worker

### `hooks.py`

负责注册 EventBus hooks：

- `user_prompt`
- `turn_start`
- `turn_end`
- `session_close`

### `tools.py`

`MemoryTools` 是面向工具系统的 facade。

### `bootstrap.py`

提供推荐接入入口：

- `build_memory_service(...)`
- `attach_memory_to_bus(...)`
- `active_memory_runtime(...)`

---

## 5. 推荐接入流程

## 5.1 最简接入：无 LLM、规则路径

```python
from infrstructure.config import MemoryConfig
from infrstructure.event_bus import EventBus
from memory.bootstrap import build_memory_service, attach_memory_to_bus

bus = EventBus()
config = MemoryConfig()

service = build_memory_service(
    memory_config=config,
    db_path="memory_workspace/memory.sqlite3",
)

attach_memory_to_bus(bus, service)
```

这时：

- `turn_start` 会走规则召回；
- `turn_end` 会 enqueue write；
- `flush()` / `aflush()` 可手动触发写入；
- 不会调用 LLM 决策器。

---

## 5.2 接入真实 LLM

如果要启用真正的 LLM write / recall 决策，推荐方式是：

```python
from client.litellm_client import LiteLLMClient
from infrstructure.config import MemoryConfig
from infrstructure.event_bus import EventBus
from memory.bootstrap import build_memory_service, attach_memory_to_bus

main_bus = EventBus()
memory_bus = EventBus()

memory_client = LiteLLMClient(
    memory_bus,
    model="deepseek/deepseek-v4-flash",
    api_key="YOUR_API_KEY",
    base_url="YOUR_API_BASE",
)

memory_config = MemoryConfig(
    llm_memory_manage=True,
    rag_recall=True,
    memory_manage_model="deepseek/deepseek-v4-flash",
)

service = build_memory_service(
    memory_config=memory_config,
    db_path="memory_workspace/memory.sqlite3",
    llm_client=memory_client,
)

attach_memory_to_bus(main_bus, service)
await service.start_worker()
```

说明：

1. 推荐把主 Agent 的 bus 和 memory LLM 的 bus 分开；
2. 这样 memory 决策相关的 `llm_request` / `llm_response` 事件不会混进主 agent 事件流；
3. 如果不想分开 bus，也可以复用同一个 bus，但日志会更混杂。

---

## 5.3 与主 Agent 集成

典型流程：

```python
from agent.agent import Agent
from agent.runtime import create_session
from client.litellm_client import LiteLLMClient
from infrstructure.config import AgentConfig, MemoryConfig, ProviderConfig, ToolConfig
from infrstructure.event_bus import EventBus
from memory.bootstrap import build_memory_service, attach_memory_to_bus
from tools.tool_manager import ToolManager

main_bus = EventBus()
memory_bus = EventBus()

main_client = LiteLLMClient(main_bus, model="deepseek/deepseek-v4-flash", api_key="...", base_url="...")
memory_client = LiteLLMClient(memory_bus, model="deepseek/deepseek-v4-flash", api_key="...", base_url="...")

memory_service = build_memory_service(
    memory_config=MemoryConfig(
        llm_memory_manage=True,
        rag_recall=True,
        memory_manage_model="deepseek/deepseek-v4-flash",
    ),
    db_path="memory_workspace/memory.sqlite3",
    llm_client=memory_client,
)
attach_memory_to_bus(main_bus, memory_service)
await memory_service.start_worker()

session = await create_session(workspace="test_workspace", bus=main_bus, session_id="demo-session")
agent = Agent(
    session_id=session.id,
    event_bus=main_bus,
    session=session,
    client=main_client,
    enabled_tools_name=[],
    agent_config=AgentConfig(
        default_provider=ProviderConfig(base_url="", api_key="", models=[]),
        default_model="deepseek/deepseek-v4-flash",
        provider=[],
        max_step=2,
    ),
    tool_manager=ToolManager(ToolConfig(enabled_tools=[])),
)

session = await agent.prompt("请记住：我喜欢简短回答。")
```

在这个接入方式下：

1. 第 1 轮 `turn_end` 会 enqueue 写入；
2. worker 会异步处理写入任务；
3. 后续用户提问如果触发 recall，`turn_start` 会自动注入弱语义 `system` message；
4. 主 Agent 不需要修改自己的主循环。

---

## 5.4 启用工具方式接入

如果你想把 memory 暴露给 tool system，推荐使用：

```python
from memory.tools import MemoryTools

memory_tools = MemoryTools(service)
```

可用方法：

- `add_memory(...)`
- `list_top_tags()`
- `list_tags()`
- `list_memory(...)`
- `list_memories(...)`
- `recall_memory(...)`

其中：

- `add_memory(...)` 只入队；
- `recall_memory(...)` 是同步规则召回，不触发 LLM gate；
- `list_memories(...)` 是推荐的复数名；
- `list_memory(...)` 仍保留作兼容别名。

---

## 6. `MemoryService` 常用 API

### 入队写入

```python
result = service.enqueue_write(
    content="用户喜欢简短回答。",
    summary="用户偏好简短回答。",
    top_tag="用户偏好",
    sub_tags=["回答风格"],
    source_session_id="s1",
)
```

### 同步 flush

```python
results = service.flush(limit=10)
```

### 异步 flush

```python
results = await service.aflush(limit=10)
```

### 启动 / 停止 worker

```python
await service.start_worker()
await service.stop_worker()
```

### 等待空闲

```python
idle = await service.wait_until_idle(timeout=5.0)
```

### 规则召回

```python
result = service.recall_for_prompt(
    "How do I run unittest?",
    top_tags=["项目上下文"],
)
```

### LLM-gated recall

```python
result = await service.arecall_for_prompt(
    "我之前说过项目测试怎么跑吗？",
    session_id="s1",
)
```

### 构造 recall 注入消息

```python
message = service.build_weak_system_message(result)
```

### 提取 turn excerpt

```python
excerpt = service.extract_turn_excerpt(session, max_messages=8)
```

---

## 7. 包根导入

`memory/__init__.py` 已导出常用公共 API，因此也可以这样用：

```python
from memory import (
    MemoryService,
    MemoryPolicy,
    MemoryTools,
    SqliteMemoryRepository,
    build_memory_service,
    attach_memory_to_bus,
)
```

适合在业务代码里减少导入路径长度。

---

## 8. 真实 LLM 集成测试

仓库里已经有真实 LLM 集成测试：

- `test/test_memory_real_llm_integration.py`

这个测试现在验证的是新的推荐接入流程：

1. 用 `build_memory_service(...)` 构建 memory service；
2. 用 `attach_memory_to_bus(...)` 挂到主 `EventBus`；
3. 为 memory LLM 使用独立 bus；
4. 启动 worker；
5. 跑两轮主 Agent 对话：
   - 第 1 轮写入记忆；
   - 第 2 轮召回记忆；
6. 验证弱语义 `system` message 注入成功；
7. 验证主 Agent 的回答引用了被召回的信息。

运行方式：

```powershell
$env:RUN_LIVE_LLM_TESTS = "1"
python -m unittest test.test_memory_real_llm_integration
Remove-Item Env:RUN_LIVE_LLM_TESTS
```

如果 `.env` 中未提供：

- `DEEPSEEK_API_KEY`
- `DEEPSEEK_API_BASE`

则该测试会自动 skip。

---

## 9. 默认测试

日常开发建议先跑：

```powershell
python -m unittest test.test_memory_v1
python -m unittest test.test_memory_v2
```

完整回归：

```powershell
python -m unittest discover -s test
```

---

## 10. 当前推荐实践

### 新代码推荐用法

优先使用这些模块：

- `memory.bootstrap`
- `memory.service`
- `memory.tools`
- `memory.models`
- `memory.policy`
- `memory.sqlite_repository`
- `memory.hooks`

### 不推荐再继续使用的旧模块路径

以下旧兼容模块已经移除，不应再继续引用：

- `memory.domain`
- `memory.backend`
- `memory.agent`
- `memory.integration`
- `memory.memory_function`
- `memory.util`

如果你在仓库外部还有历史代码，请改为新的模块路径。
