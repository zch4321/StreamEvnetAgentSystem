# StreamEventAgentSystem


> 🌐 [English](./README_EN.md)

一个以事件驱动为核心的多轮 LLM Agent 框架，集成长期记忆、工具执行、流式 REST API 与 Vue 3 Web 前端。框架的设计理念是**高可扩展性** —— Agent 生命周期中所有关键动作均被建模为事件，可在不修改核心循环的前提下，灵活注入自定义行为、可观测钩子或全新子系统。

---

## 核心特性

| 模块           | 说明                                                                                                        |
|--------------|-----------------------------------------------------------------------------------------------------------|
| **Agent 循环** | 多步工具调用循环：提示词 → LLM → 工具调用（并发）→ LLM → … → 最终响应                                                             |
| **LLM 后端**   | 基于 [LiteLLM](https://github.com/BerriAI/litellm) 流式接入，通过单一 model 字符串即可切换 DeepSeek、OpenAI、Anthropic 等主流供应商 |
| **事件总线**     | 支持优先级排序的 hook/listener 机制；hook 可在事件下发给 listener 前对其进行修改                                                   |
| **长期记忆**     | 基于标签体系的 SQLite 存储，支持 LLM 驱动的写入决策、规则型 RAG 召回，通过 `system` 消息注入                                              |
| **工具系统**     | 文件编辑（1-based 行号范围、`old_text` 校验）、交互式进程管理（stdin/stdout、提示词检测）                                              |
| **会话持久化**    | SQLite 会话快照，通过 Pydantic `model_dump()` 实现完整序列化/反序列化                                                       |
| **REST API** | FastAPI 服务端，同时提供阻塞式接口与 SSE 流式接口，支持取消正在执行的轮次                                                               |
| **Web 界面**   | Vue 3 + Naive UI 聊天界面，消费 SSE 事件流                                                                          |
| **测试覆盖**     | 100+ 单元/集成测试，覆盖所有子系统                                                                                      |

---

## 架构概览

```
┌────────────────────────────────────────────────────────────────┐
│                          interface                             │
│         CLI (api/cli.py)          REST + SSE (api/server.py)   │
│                                   Vue 3 Web (web/)             │
└───────────────────────┬────────────────────────────────────────┘
                        │ ServiceRuntime
┌───────────────────────▼────────────────────────────────────────┐
│                    service/service.py                          │
│     create_session · prompt() loop · cancel · close            │
└──────┬───────────┬───────────────┬────────────────┬────────────┘
       │           │               │                │
  EventBus    LiteLLMClient   ToolManager    SessionRepository
 （钩子与    （流式输出）    （同步工具）   （SQLite 快照）
  监听器）
       │
  ┌────┴──────────────────────────────────┐
  │            Hook / Listener            │
  │  system_prompt  event_logger          │
  │  memory hooks                         │
  └───────────────────────────────────────┘
       │
  ┌────┴──────────────────────────────────┐
  │          Memory                       │
  │  MemoryService · MemoryPolicy         │
  │  TagService · WritePipeline · Worker  │
  │  RecallService · SqliteRepository     │
  └───────────────────────────────────────┘
```

### 事件流

```
session_start
  └─ user_prompt
       └─ turn_start          ← 记忆召回注入点（若已挂载）
            └─ llm_request → llm_chunk* → llm_response
                 └─ [before_tool_call → after_tool_call]*   （并发）
                      └─ llm_request → … （下一步）
            └─ turn_end       ← 记忆写入入队点（若已挂载）
  └─ session_close            ← 记忆队列 flush（若已挂载）
```

---

## 目录结构

```
api/           CLI 与 FastAPI 服务端（用户入口）
client/        LiteLLMClient —— 流式、事件驱动的 LLM 封装
domain/        Pydantic 模型：Message、Tool、LLMRequest/Response、事件、Session
infrstructure/ EventBus、配置模型、日志初始化
interceptor/   系统提示注入钩子、事件日志（JSONL + 结构化日志）
memory/        长期记忆子系统（标签治理、写入流水线、召回、后台 Worker）
persistence/   SQLite 工具类、会话仓库、记忆仓库
service/       Service（Agent 主循环）、bootstrap（ServiceRuntime 工厂）
tools/         文件编辑工具、交互式进程/控制台工具、工具 schema 生成器
web/           Vue 3 + Naive UI 聊天前端（Vite）
test/          完整测试套件（unittest）
```

---

## 快速开始

### 环境要求

- Python 3.10+
- Node.js 18+（仅 Web 前端需要）

### 安装 Python 依赖

```bash
pip install -r requirements.txt
pip install litellm pydantic
```

### 配置

复制示例配置文件并填写供应商凭据：

```bash
cp config.example.json config.json
```

```json
{
  "providers_config": {
    "deepseek": {
      "base_url": "https://api.deepseek.com",
      "api_key": "YOUR_API_KEY",
      "models": ["deepseek/deepseek-v4-flash"]
    }
  },
  "agents_config": {
    "default_agent": {
      "model": "deepseek/deepseek-v4-flash",
      "workspace": ".",
      "enabled_tools": ["read_file", "list_files", "patch_file", "execute_command", "read_process_output", "send_input_to_process", "terminate_process"]
    }
  }
}
```

> `config.json` 已被 `.gitignore` 排除，请勿将密钥提交至版本库。

---

## 使用方式

### CLI

```bash
# 列出所有会话
python -m api --config config.json --list-sessions

# 发送提示词
python -m api --config config.json --prompt "整理当前目录下的文件结构"

# 恢复已有会话
python -m api --config config.json --session-id <id> --prompt "继续"
```

### REST API 服务端

```bash
python -m api.server --config config.json --host 127.0.0.1 --port 8000
```

| 方法 | 路径 | 说明 |
|------|------|------|
| `GET` | `/health` | 健康检查 |
| `POST` | `/sessions` | 创建新会话 |
| `GET` | `/sessions` | 列出会话（支持 `?status=`、`?limit=`、`?offset=`） |
| `GET` | `/sessions/{id}` | 获取会话详情 |
| `POST` | `/sessions/{id}/messages` | 发送提示词（阻塞式） |
| `POST` | `/sessions/{id}/messages/stream` | 发送提示词（SSE 流式） |
| `POST` | `/sessions/{id}/cancel` | 取消当前轮次 |
| `POST` | `/sessions/{id}/close` | 关闭会话 |

#### SSE 流式事件

| 事件名 | Payload |
|--------|---------|
| `token` | `{ content, reasoning_content }` |
| `tool_call_start` | `{ tool_call_id, name, arguments }` |
| `tool_call_result` | `{ tool_call_id, name, content }` |
| `turn_end` | `{ session_id, message_count }` |
| `message_complete` | `{ message }` |
| `error` | `{ message }` |

### Web 前端

```bash
cd web
npm install
npm run dev      # 开发服务器：http://127.0.0.1:5173
npm run build    # 生产构建 → web/dist/
```

---

## 长期记忆

记忆子系统是可选的事件总线集成层，赋予 Agent 跨会话的持久化记忆能力。**默认不启用**，需显式接入：

```python
from service.bootstrap import build_service_runtime
from memory.bootstrap import build_memory_service, attach_memory_to_bus
from infrstructure.config import MemoryConfig

runtime = build_service_runtime(config)

memory_service = build_memory_service(
    memory_config=MemoryConfig(llm_memory_manage=True, rag_recall=True),
    db_path="memory_workspace/memory.sqlite3",
    llm_client=memory_client,   # 可使用独立的 LiteLLMClient 和独立的事件总线
)
attach_memory_to_bus(runtime.event_bus, memory_service)
await memory_service.start_worker()
```

**工作机制：**

1. `turn_start` — 规则召回或 LLM-gated 召回；匹配到的记忆以弱语义 `system` 消息的形式，在用户消息之前注入给 LLM。
2. `turn_end` — 本轮对话摘要被入队，等待 LLM 决策写入操作（`create / update / supersede / skip`）。
3. `session_close` — 写入队列执行 flush。

记忆按两级标签体系（`top_tag` / `sub_tags`）存储，支持标签创建权限控制、预算限制、以及基于 `dedupe_key` 的去重。

**可注册的工具**（通过 `MemoryTools`）：`add_memory`、`recall_memory`、`list_memories`、`list_top_tags`、`list_tags`。

---

## 工具系统

内置工具由 `register_internal_tools()` 注册，完整列表定义在 `INTERNAL_TOOL_NAMES`：

| 工具 | 说明 |
|------|------|
| `read_file` | 按 1-based 行号范围读取文件 |
| `list_files` | 列出目录内容 |
| `patch_file` | 编辑指定行范围；可选 `old_text` 校验防止基于过期内容的错误修改 |
| `insert_file` | 在指定位置插入行 |
| `delete_file` | 删除文件 |
| `execute_command` | 启动后台进程 |
| `read_process_output` | 读取运行中进程的增量 stdout |
| `send_input_to_process` | 向进程 stdin 写入内容（应对交互式提示） |
| `terminate_process` | 终止进程 |

**添加自定义工具** —— 任意 Python 可调用对象均可注册；以下划线开头的参数对 LLM schema 不可见，由框架内部注入：

```python
def my_tool(query: str, _tool_call_context: ToolCallContext | None = None) -> str:
    workspace = _tool_call_context.workspace if _tool_call_context else "."
    ...

runtime.tool_manager.add_function_tool(my_tool)
```

---

## 通过事件总线扩展

所有关键生命周期节点均通过事件暴露。可注册 hook（在事件下发前运行，可修改事件）或 listener（观察者，不阻塞主流程）：

```python
from domain.events import EventType, TurnEndEvent

# Hook —— 在 listener 之前执行，可修改事件
@runtime.event_bus.hook(EventType.turn_end)
async def my_hook(event: TurnEndEvent) -> TurnEndEvent:
    # 检查或修改 event.session
    return event

# Listener —— 纯观察者，不阻塞
@runtime.event_bus.on(EventType.turn_end)
async def my_listener(event: TurnEndEvent) -> None:
    print(f"本轮结束：{event.session_id}")
```

Hook 优先级遵循升序规则（数值越小越先执行）。记忆钩子优先级为 `80`，会话持久化钩子为 `90`。

---

## 运行测试

```bash
# 完整套件
python -m unittest discover -s test

# 单模块
python -m unittest test.test_event_bus
python -m unittest test.test_memory_v2
python -m unittest test.test_service_runtime
```

测试覆盖范围：事件总线、LiteLLM 客户端（Mock）、会话持久化、记忆写入/召回流水线、工具 schema 生成、文件工具、控制台工具、API 服务端、CLI。

---

## 技术栈

| 层次 | 技术 |
|------|------|
| LLM 接入 | [LiteLLM](https://github.com/BerriAI/litellm)（DeepSeek、OpenAI、Anthropic 等） |
| API 框架 | [FastAPI](https://fastapi.tiangolo.com/) + [Uvicorn](https://www.uvicorn.org/) |
| 数据建模 | [Pydantic v2](https://docs.pydantic.dev/) |
| 持久化 | SQLite（标准库 `sqlite3`） |
| Web 前端 | [Vue 3](https://vuejs.org/) + [Naive UI](https://www.naiveui.com/) + [Vite](https://vitejs.dev/) |
| 测试框架 | Python `unittest` |
| 开发语言 | Python 3.10+ / TypeScript |

---

## 许可证

MIT
