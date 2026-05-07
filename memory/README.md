## LLM 驱动的 Memory 管理设计

本文档描述 `memory/` 子系统的目标设计，不代表当前目录下代码已经全部实现完成。当前仓库的主干架构是事件驱动的 Agent 系统，因此 Memory 也应优先通过事件总线接入，而不是侵入主对话循环。

---

## 1. 设计目标

Memory 子系统的目标不是“保存所有历史对话”，而是将对后续任务持续有帮助的信息沉淀为结构化记忆，并在合适时机召回给主 Agent。

核心目标：

1. **低侵入接入主 Agent**：尽量通过事件总线与后台 worker 实现，不阻塞主对话。
2. **结构化管理**：通过 `top_tag` / `sub_tag` / `summary` / `content` 组织记忆，而不是只存一段原始文本。
3. **可控召回**：召回时先粗筛，再精排，避免把无关历史塞满上下文。
4. **可治理**：标签数量、描述长度、召回预算、去重与更新规则都要可配置。
5. **兼容当前仓库架构**：遵循 `turn_start` / `turn_end` / `session_close` 等生命周期事件。

非目标：

1. 不追求把所有对话原文永久存档为 memory。
2. 不在 V1 中追求完全自治的标签体系扩张。
3. 不要求主 Agent 每轮都显式走一次 memory 工具调用链。

---

## 2. 与当前仓库的集成原则

当前仓库的重要生命周期如下：

- `session_start`：会话创建
- `turn_start`：单轮开始
- `llm_request` / `llm_chunk` / `llm_response`：模型请求与流式响应
- `before_tool_call` / `after_tool_call`：工具调用前后
- `turn_end`：单轮结束
- `session_close`：会话结束（预期由前端触发）

Memory 子系统应遵循以下接入原则：

1. **召回**主要挂在 `turn_start`。
2. **自动写入**主要挂在 `turn_end`。
3. `session_close` 只作为 **flush / 补漏 / 收尾** 的补充触发器，不能作为唯一入口。
4. 主 Agent 暴露的 `add_memory` 工具只负责 **异步入队**，不在前台阻塞等待真正的记忆分析与写库完成。

---

## 3. 数据模型

### 3.1 基础结构

`MemoryEntry` 是记忆的基本单位。

建议结构：

1. `id`：记忆唯一标识。
2. `top_tag`：主标签，用于高层分类与召回路由。
3. `sub_tags`：子标签列表，用于细粒度组织。
4. `content`：真正召回给主 Agent 的内容。
5. `summary`：供 memory agent 做筛选、更新、打分时使用的摘要。
6. `timestamp`：创建时间。
7. `update_timestamp`：最近更新时间。

建议后续补充字段：

- `source_session_id`：来源会话
- `source_turn_range` 或来源摘要：便于追踪生成来源
- `status`：如 `active` / `archived` / `superseded`
- `confidence`：置信度
- `importance`：重要度
- `dedupe_key`：用于去重与幂等处理

### 3.2 标签结构

#### `TopTag`

主标签是高层分类，例如：

- 用户偏好
- 项目上下文
- 技术约束
- 历史决策
- 长期任务

`top_tag` 的名称与描述会被注入 memory agent 的上下文，因此：

- 总量必须受限
- 描述长度必须受限
- V1 默认不建议让 LLM 自由新增

#### `SubTag`

子标签挂在某个 `top_tag` 下，用于局部分类与召回细分。

`sub_tag` 也会被注入 memory agent 的上下文，因此：

- 每个 `top_tag` 下的数量需要限制
- 描述长度建议限制
- V1 可以允许 LLM 提议新增，但必须经过系统校验后再写入

---

## 4. 标签治理策略

### 4.1 V1 默认策略

1. **`top_tag` 固定集合**：由产品或开发者预设，不允许 LLM 直接自由创建。
2. **`sub_tag` 允许提议新增**：但只是“候选新增”，不是直接入库。
3. 新增 `sub_tag` 前必须做：
   - 重名检查
   - 相似标签检查
   - 长度检查
   - 所属 `top_tag` 下数量上限检查
4. Memory agent 应优先复用已有标签，而不是每次新建。

### 4.2 为什么不能只靠提示词约束 LLM

即使上下文中提供了现有标签及描述，LLM 仍然可能：

- 创建近义标签
- 改变标签粒度
- 用不同命名重复表达同一类概念

因此“给出已有标签列表”只能降低漂移概率，不能替代系统级校验。

---

## 5. 记忆写入路径

### 5.1 自动写入：以 `turn_end` 为主入口

自动写入的主触发点应为 `turn_end`。

原因：

1. 每轮结束时对话信息最完整。
2. 不依赖前端是否成功发送 `session_close`。
3. 更容易做增量处理与失败重试。

推荐流程：

1. `turn_end` 触发 memory 写入任务。
2. 任务被投递到后台异步队列。
3. worker 提取本轮新增上下文，判断是否存在值得保存的信息。
4. memory agent 选择 `top_tag`。
5. 根据 `top_tag` 注入候选 `sub_tag` 列表，由 memory agent 选择或提议新增。
6. 系统列出候选已有记忆，memory agent 决定：
   - 新增
   - 更新
   - 合并
   - 标记旧记忆失效
7. backend 落库。

### 5.2 `session_close`：补充 flush，不是唯一入口

`session_close` 预期由前端触发，例如关闭对话标签页时发送。

这个触发器是合理的，但不可靠到足以承担唯一职责，因为可能出现：

- 页面直接关闭
- 进程崩溃
- 网络中断
- 前端未成功上报 close 事件

因此 `session_close` 应主要用于：

- flush 队列
- 补做最后一次总结
- 汇总尚未处理的候选记忆

### 5.3 显式写入：`add_memory` 工具只负责入队

主 Agent 可以暴露 `add_memory` 工具，但它的职责应尽量简单：

1. 接收需要保存的内容或上下文定位信息。
2. 构造 memory 写入任务。
3. 将任务放入异步队列。
4. 立即返回已接收状态。

不推荐在该工具中同步执行：

- LLM 分析
- 标签选择
- 查重
- 数据库写入

因为当前主 Agent 的工具执行链是同步的，这些操作会直接阻塞主对话。

### 5.4 队列与后台 worker 要求

异步入队不是简单 `put()` 即可，还需要：

1. `task_id`：任务唯一标识。
2. `dedupe_key`：避免重复写入。
3. 重试策略：处理失败时可重试。
4. 死信处理：多次失败后可追踪。
5. 观测性：记录 enqueue、开始处理、成功、失败、失败原因。

---

## 6. 记忆召回路径

### 6.1 触发时机：`turn_start`

召回应在 `turn_start` 执行，使主 Agent 在发起本轮 `llm_request` 前拿到相关记忆。

推荐流程：

1. 读取当前用户输入。
2. memory agent 基于用户输入、`top_tag` 列表和 always memory 上下文判断是否需要召回。
3. 若需要，返回候选 `top_tag` 列表。
4. 根据候选 `top_tag` 注入对应 `sub_tag` 列表。
5. memory agent 调用 `list_memory` 或等价接口，先看 `summary` 做筛选与排序。
6. 只选择 top-k 记忆的 `content` 注入给主 Agent。

### 6.2 粗筛 + 精排

召回不应只依赖标签选择。

推荐分两步：

1. **粗筛**：用 `top_tag` / `sub_tag` 决定候选集合。
2. **精排**：用 `summary`、规则或向量能力对候选集合排序。

这样可以减少标签漂移对召回质量的影响。

### 6.3 预算控制

不要依赖“估计不会超过上下文长度”。Memory 需要明确预算，例如：

- 最大召回条数
- 最大召回 token 预算
- 最大标签描述长度
- 每个 `top_tag` 注入的最大 `sub_tag` 数量

原则是：先给 memory agent 足够做决策的摘要信息，再只把真正需要的少量 `content` 注入主 Agent。

---

## 7. 召回内容如何注入主 Agent

### 7.1 默认方案：弱语义的 `system` message

自动 recall 的默认注入方式为一条**弱语义的 `system` message**。

这里的“弱语义”是指：

- 明确声明这些内容只是历史记忆与参考上下文
- 不是必须遵循的硬规则
- 若与当前用户请求冲突，以当前用户本轮请求为准
- 记忆可能过时，需要结合当前上下文判断

推荐原因：

1. 与 `turn_start` 自动注入机制最匹配。
2. 不需要伪造工具调用历史。
3. 能明确告诉模型：这些内容来自系统整理，而不是用户当前新输入。

### 7.2 为什么不默认注入为 `user`

不建议把 recall memory 注入为 `user` message，因为这会把“历史记忆”伪装成“用户当前表达”。

风险包括：

1. 污染用户真实意图。
2. 让历史偏好看起来像当前强要求。
3. 当前用户请求与历史记忆冲突时，模型更难判断优先级。

### 7.3 为什么不默认注入为 `tool`

`tool` message 的自然语义是“某次工具调用的返回结果”。

如果当前并没有对应的 assistant `tool_call`，直接插入 `tool` message` 会导致对话历史语义不完整。虽然可以人为伪造一组 `memory_recall` 工具调用链，但这更适合作为可选工程技巧，而不是默认设计。

### 7.4 何时使用真正的 memory 工具调用

若未来主 Agent 需要主动查询记忆，可以提供真实的 `recall_memory` 工具，并通过正常的 tool-calling 流程返回结果。该场景与“系统在 `turn_start` 自动注入 recall”应视为两条不同路径。

---

## 8. 配置建议

建议在 `MemoryConfig` 或等价配置中增加如下参数：

- `max_top_tags`
- `max_sub_tags_per_top_tag`
- `max_tag_description_length`
- `max_memory_summary_length`
- `max_recall_items`
- `max_recall_token_budget`
- `allow_top_tag_creation`
- `allow_sub_tag_creation`
- `memory_write_queue_size`
- `memory_write_retry_times`
- `memory_write_batch_size`
- `memory_flush_on_session_close`

若启用向量能力，还应补充：

- embedding 模型与 provider
- 向量索引更新策略
- recall 精排策略

---

## 9. V1 / V2 实施建议

### V1：先做稳定可用版本

1. 固定 `top_tag` 集合。
2. `sub_tag` 允许提议新增，但必须校验后入库。
3. `turn_end` 负责自动写入入队。
4. `session_close` 负责 flush 和补漏。
5. `add_memory` 工具只负责 enqueue。
6. `turn_start` 负责 recall。
7. recall 默认用弱语义 `system` message 注入。
8. 优先做摘要排序，不强依赖向量检索。

### V2：再做增强能力

1. 引入更完善的去重与合并策略。
2. 引入 embedding / vector store 作为召回精排能力。
3. 支持记忆归档、失效和压缩。
4. 支持更精细的多 session / 多 workspace 范围控制。
5. 视效果决定是否放开有限度的 `top_tag` 新增能力。

---

## 10. 一句话总结

本设计将 Memory 视为一个**事件驱动、后台异步、结构化治理**的子系统：

- 写入以 `turn_end` 为主，`session_close` 为补充，`add_memory` 为显式入队工具；
- 召回以 `turn_start` 为主，采用**语义降权的 `system` message**向主 Agent 提供历史参考；
- 标签体系在 V1 中保持受控，避免 LLM 自由扩张；
- 队列、去重、重试、预算和可观测性是实现可靠性的关键。
