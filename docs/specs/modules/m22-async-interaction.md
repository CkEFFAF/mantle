# m22 异步与并发交互

里程碑：M2（任务、运行、监督器、路由、转向、并发）、M5（等待条件扩展、夜间策略） · 包：`mantle.runtime.supervisor`、`mantle.runtime.routing` · 依赖：m03、m20、m21、m29 · 技术设计：[模块 22](../../mantle/design/technical-design.md#module-22-asynchronous-interaction)

## 1. 范围

用户可以在机器人工作时继续发消息；一个机器人可以同时运行多个任务。本模块定义任务与运行的状态、监督器、消息路由、转向与并发控制。

## 2. 数据模型（迁移 0028、0030）

| 表 | 关键列 |
| --- | --- |
| `tasks` | `id`、`owner_*`、`bot_id`（复合外键）、`scope_id`、`conversation_id`、`title`、`description`、`status`（`queued|running|waiting|paused|done|failed|cancelled`）、`waiting_on`（`user|approval|device|quota|schedule|dependency|null`）、`waiting_reason`、`progress jsonb`（百分比、阶段、下一步）、`priority`、`parent_id`、`trigger_id`、`created_by`、`version`、时间戳 |
| `runs` | `id`、`owner_*`、`task_id`（复合外键）、`attempt int`、`status`（同上加 `lost`）、`device_id`、`lease_epoch int`、`lease_expires_at`、`checkpoint jsonb`、`model_bindings jsonb`、`started_at`、`ended_at`、`error_code`、`summary` |
| `steering_messages` | `id`、`owner_*`、`run_id`、`message_id`、`kind`（`steer|interrupt`）、`delivered_at` |

索引：`tasks (owner_id, bot_id, status)`、`runs (owner_id, status, lease_expires_at)`。

迁移 0030 加入 `messages.routed_at`、路由作业过滤和到期运行查询。运行查询只返回属主和运行 ID，恢复在该属主的租户事务中执行。

## 3. 接口

```python
class Supervisor(Protocol):
    async def start(self, ctx, task_id) -> RunHandle
    async def steer(self, ctx, run_id, message_id) -> None
    async def interrupt(self, ctx, run_id) -> None
    async def pause(self, ctx, task_id) -> None
    async def resume(self, ctx, task_id) -> None
    async def cancel(self, ctx, task_id) -> None

class MessageRouter(Protocol):
    async def route(self, ctx, message: Message) -> RouteDecision
    # new_task | steer(run_id) | answer(question_id) | ask(candidates) | chat_only
```

HTTP：`/v1/tasks`（列表、筛选、创建、修改，`active_only=true` 先筛选排队、运行、等待和暂停中的任务，再按创建时间和 ID 倒序分页。下一页的 `cursor` 为末条记录的 `created_at`、下划线和 `id` 拼接）、`POST /v1/tasks/{id}/pause|resume|cancel`、`POST /v1/runs/{id}/interrupt`、`GET /v1/tasks/{id}/runs`。WebSocket 频道 `tasks:<bot_id>`：`task.created`、`task.updated`、`run.started`、`run.progress`、`run.ended`。

## 4. 行为

### 4.1 状态机

```
queued → running → done | failed | cancelled
running ↔ waiting(on=…)      running → paused → queued（恢复）
running → lost（租约过期）→ queued（新 attempt，纪元 +1）
```

非法转换返回 `conflict`。每次转换写 `task.*`/`run.*` 事件，带 `version` 乐观锁。

### 4.2 路由

群聊先按 [0015 §3](../0015-group-collaboration.md) 确定接收的机器人，再对该机器人执行以下步骤。

1. 消息显式引用同一会话的任务（回复任务卡、`#task:<UUID>`、提问的答复）直接路由。引用的任务已结束时，新建任务延续该话题（[0015 §3.4](../0015-group-collaboration.md)）。机器人在本会话没有做过任务时直接新建，没有参与机器人时只保留消息。
2. 其余消息使用 `classify` 档案。输入为消息、当前会话中该机器人的活动任务标题与进展，以及最近结束的任务，结构化输出为 `{decision, task_id?, confidence}`。
3. `confidence < 0.75` 或在多个活动任务间不确定 → 有活动任务时 `ask`：机器人在会话中发一条带选项的消息（各任务 + “新任务”），用户选择后路由。
4. 分类器失败或超时（10 s）→ 有活动任务时 `ask`。没有活动任务时不询问：2 小时内结束的任务视为延续，否则新建。
5. 标注集 `tests/fixtures/routing/*.jsonl` 覆盖至少 200 条消息，使用脚本化分类结果验证显式引用、置信度、目标校验及降级行为。

接收消息时持久化 `conversation.route` 作业。同一会话按接收顺序领取。路由标记、创建或转向任务、回复或生成选项在一个事务中提交，作业重领时已提交的选择只生效一次。

### 4.3 转向

转向消息写入 `steering_messages`，运行时只在安全点（m03 §4.1）读取并注入为用户消息，标注“运行中补充”。中断：下一个安全点停止并 `waiting(on=user)`。

[0017](../0017-continuous-chat-and-steering.md) §5 细化了何时打断：所有者的消息会立刻停下正在生成的回复、只读工具和本地 Agent 的当前一轮；会改动东西的工具先做完。没有明说的情形仍按本节的安全点。

暂停或取消通过已提交的 `run.ended` 事件停止活动运行。租约每 10 秒续期，到期后将原运行标为 `lost` 并重新排队。新尝试读取同一任务的持久化对话和最近已记录的工具结果。工具执行期间失联时，恢复上下文会将结果标为待确认。

### 4.4 并发

- 每个机器人 `max_concurrent_runs`（默认 3）、每个用户上限（默认 10，实例配置）；超出则 `queued`，按优先级与创建时间出队。等用户回答的任务不占名额（2026-12-26，几个没人回答的问题曾让后面的任务一直排队）；用户一回答它立即继续，可能短暂超过上限。等设备、等批准等其他等待仍占名额。
- 并行运行之间通过兄弟摘要共享状态（编译器 §兄弟运行），不共享运行内部的消息流。会话中其他任务最近的完整消息作为近况附上，仅供参考（[0015 §3.3](../0015-group-collaboration.md)）。
- 同群机器人之间用 `bots.handoff` 交接，交接是普通任务，完成后由 `handoff.finished` 作业唤醒发起方（[0015 §4](../0015-group-collaboration.md)）。
- 应用内的路由问题和运行等待通过会话和任务频道送达。独立通知中心随 M4 上线。
- R-17 的自动处理由服务器规则执行。科研通知直接以本人的规则触发记录为来源，沿用 [m25 §25.3](m25-cross-cutting.md) 的收件箱作业。规则通知不创建机器人任务，不启动运行，也不触发会话路由。
- 同一作用域的写冲突由乐观锁处理；冲突时运行收到 `conflict` 工具结果并重读。

### 4.5 等待

- `waiting_on` 必须带人类可读原因；侧栏与任务卡显示。
- M5：`approval`（m09 审批）、`device`（放置等待）、`quota`（m27 窗口重置）、`schedule`（夜间策略）、`dependency`（父任务）。条件满足时由对应服务发事件唤醒。

## 5. 权限与安全

任务与运行跟随所属机器人的属主；访客可以看到他们触发的任务（经共享会话授权）但不能取消他人任务。

## 6. 性能

路由决策 p95 < 1.5 s（不含分类模型的响应时间，后者上限 10 s）、显式引用 < 20 ms；状态变更推送 < 200 ms。

## 7. 测试与验收

- 状态机的属性测试（随机操作序列，不变量：终态不再变化、attempt 递增、纪元单调）。
- 路由：标注集回放决策一致率 ≥ 90%，不确定样本 100% 询问。真实模型的意图识别准确率由使用方的模型和档案决定。
- 并发：三个任务同时运行；超限排队；取消一个不影响其他（旅程 7）。
- 转向只在安全点生效（用脚本化假模型断言时序）。

## 8. 工作项

M2-14、M2-17、M5-03 与 M5-01/M5-02（等待条件接入）。
