# m09 自动化：触发器、工作流与审批

里程碑：M5 · 包：`mantle.automation` · 依赖：m01（事件）、m08（权限与放置）、m22（任务）、m29（作业队列、定时器、分发器）、m25 §25.3 · 技术设计：[模块 9](../../mantle/design/technical-design.md#module-9-automation-and-workflows)

## 1. 范围

让机器人在用户不在时可靠地工作：触发器把事件与时间转为任务；持久工作流编排多步工作（含计时器与等待）；审批让高风险步骤在用户确认后继续。

## 2. 数据模型

| 迁移 | 表 | 关键列 |
| --- | --- | --- |
| 0033、0043 | `approvals` | 复用 F-01，增加 `action`、`summary`、`estimate`、`tainted_by`、`expires_at`、`decided_via`、`consumed_at` 和加密 `invocation`。通过复合外键绑定属主与运行。 |
| 0044 | `triggers` | `id`、`owner_*`、`bot_id`、`name`、`kind`（`schedule|event|absence|webhook|manual`）、`spec jsonb`、`task_template jsonb`、`enabled`、`next_fire_at`、`last_fired_at`、`last_result`、`fire_count`、`version` |
| 0044 | `trigger_fires` | `trigger_id`、`owner_id`、`fired_at`、`dedupe_key`（属主、触发器内唯一）、`task_id`、`outcome`、`generation` 和加密 `context` |
| 0045 | `workflows`、`workflow_runs`、`workflow_steps` | 定义（`graph jsonb`、版本）；运行（状态、输入、当前节点集合、变量 `jsonb`）；步骤（节点 id、尝试、状态、输入、输出、开始结束、`wake_at`） |
| 0028、0043a | `runs` 上的租约 | M5-02 复用 `device_id`、`lease_epoch`、`lease_expires_at`。一个设备作业按步骤串行执行，每次运行只持有一个设备租约。工作流节点与计时器的持久化归 0045。详见[放置与恢复](../../development/m5-placement.md)。 |

## 3. 接口

```python
class TriggerEngine(Protocol):            # 持久消费者（m29 §4），单进程选主
    async def on_event(self, ctx, event, *, subscriptions=None) -> None
    async def tick(self, ctx, key) -> Fire | None  # 用注入时钟复核单个到期定义

class WorkflowEngine(Protocol):
    async def start(self, ctx, workflow_id, inputs) -> WorkflowRunId
    async def signal(self, ctx, run_id, name, payload) -> None   # 审批结果、外部回调
    async def cancel(self, ctx, run_id) -> None

class Approvals(Protocol):
    async def request(self, ctx, action: ActionRequest, summary) -> Approval
    async def decide(self, ctx, approval_id, approve: bool, *, via, remember=False) -> None
```

HTTP：`/v1/triggers`（增删改、启停、`POST /{id}/fire` 手动触发、`GET /{id}/fires`）、`POST /v1/hooks/{trigger_id}/{secret}`（Webhook 入口，秘密 HMAC 比较）、`/v1/workflows`、`/v1/workflow-runs`、`/v1/approvals`（列表、`POST /reply`、`POST /{id}/approve|deny`）。

## 4. 行为

### 4.1 触发器

- `schedule`：cron（5 字段）+ 时区；错过的触发（服务器停机）按 `catch_up: none|last|all`（默认 `last`）补发。
- `event`：事件类型 + 条件表达式（受限表达式语言：比较、逻辑、`in`、字段访问；用 `cel-python`，不允许任意代码）；例如 `run.ended where status == "failed" and bot == $self`。
- `absence`：在窗口内“某事未发生”（如每晚 23:00 前实验未产生结果记录）。
- `webhook`：外部 POST；负载 `untrusted`；限速每触发器 60/分钟。
- 去重：`dedupe_key = trigger_id + 计划时刻或事件 id`，唯一约束保证一次。
- 按 `task_template` 创建任务（m22），注入触发上下文。连续 5 次失败自动停用并通知。
- M5-03 的触发器写接口限本人近期验证的浏览器会话。通过 `PATCH` 携带 `version` 和 `enabled` 启停。Webhook 独立鉴权，正文为不超过 16 KiB 的 JSON 对象。全部触发输入按不可信数据处理，避免把外部输入当作系统指令。
- `all` 按到期顺序逐个补发，`none` 对迟到超过 5 秒的时刻只记跳过。缺席窗口左闭右开。事件订阅限个人已注册事件，跳过自动任务自身的任务和运行事件，防止递归。详见[示例及边界](../../development/m5-triggers.md)。

### 4.2 工作流

- 节点：`task`（机器人任务）、`tool`（直接工具调用）、`wait`（计时或条件）、`approval`、`branch`（条件）、`parallel` / `join`、`loop`（带最大次数与停止条件）、`notify`。
- 持久：每个步骤状态变化写表并发事件；引擎崩溃后从表恢复；计时器由作业队列 `run_after` 实现。
- 步骤幂等：每个步骤带 `(workflow_run_id, node_id, attempt)` 键，下游动作使用该键作为幂等键。
- 停止条件（夜间实验循环）：最大轮数、截止时间、预算（m27 限额）、指标阈值（读取记录字段）。
- M5-04 采用有界的嵌套节点列表，`parallel` 后必须紧跟 `join`，避免任意回边造成无法界定的重放。启动锁定版本和加密快照，删除定义不影响已启动运行。每次提交一个步骤的动作、状态、事件和下次唤醒。作业耗尽会由持有锁 12 的进程重新投递清理任务，旧修订不再执行。
- 直接工具仅支持读取本人记录标量的 `records.get`。有副作用的操作交给 `task` 走现有机器人权限与审批，避免绕过运行时的授权边界。工作流审批只允许一次性决定。通知发往收件箱，外部渠道归 M5-08。
- 预算沿用 [m27 预扣](m27-model-gateway.md)，按整个运行累计已入账输入、输出 token，模型请求前检查同一网关进程内的在途预扣。余额不足时持久化停止标记。估算与供应商实际用量可能有差异。示例、大小上限与回滚见[运行说明](../../development/m5-workflows.md)。
- 导入转换器（M5-09）：从 n8n、GitHub Actions 风格 YAML 的子集转换为图；不支持的节点列出并拒绝整体导入。详见[支持列表及样例](../../development/m5-workflow-import.md)。`POST /v1/workflows/import` 只生成预览。`POST /v1/workflows/import/confirm` 重新转换、校验摘要与资源归属并幂等保存，来源为 `import`。外部脚本没有执行入口。

### 4.3 审批

M5-01 复用 F-01 的 `DeviceAccessStore` 和 `GET /v1/approvals`。审批人限属主，`decided_via` 记录来源，`remember` 延用布尔列，实际规则写入 `bots.permission_mode`。`POST /v1/approvals/{id}/approve` 的 `remember: true` 和旧 `decide`、会话选择中的永久授权均要求近期二次验证。单次批准绑定机器人、任务、运行、目标和参数，消费时重新检查有效期。拒绝、过期、取消均关闭通知。详见[操作与回滚](../../development/m5-permissions.md)。

- 来源：权限引擎判定 `ask`（m08）或工作流 `approval` 节点。
- 投递：收件箱 + 通知（m25 §25.3）；卡片显示动作、目标、费用估计、污染来源。
- 用户可以在聊天审批卡或待审批列表的专用输入框提交“可以”“不要”“只批准第一个”。普通聊天和引用不触发授权，以免将随口答复变成权限决定。外部渠道依赖 M5-08。
- M5-05 只允许明确的一次性批准或拒绝。完整语句先确定唯一候选，再由 `classify` 对回复和候选数量进行判断。序号和决定都一致且置信度至少 0.9 才执行。缺模型、超时、文本含糊或涉及条件、改参、多项、长期规则时追问，保留原审批按钮。详见[文字审批与验证](../../development/m5-approval-replies.md)。
- 仅限属主的浏览器会话和有效 CSRF。列表绑定渲染时的有序 ID，分类后再次核对。聊天卡需绑定原机器人消息，在落库事务内锁定并核对会话、卡片和审批。决定来源写 `reply`，审计主体为登录用户。
- 过期：默认 24 小时（可配置），过期视为拒绝，运行 `waiting` 转为 `failed` 或按工作流分支。
- “记住此选择”生成自定义权限规则（m08），需二次确认，且不能覆盖污染规则。

## 5. 权限与安全

- 触发器创建的任务以触发器属主身份运行，权限与手动任务相同。
- Webhook 秘密只在创建时显示；URL 中的秘密不写日志（网关路由模板脱敏）。
- 审批决定只能由属主做出（群组中他人的审批请求不可代批）。

## 6. 性能

触发 → 运行开始 p95 < 1 s；计时器精度 ±5 s；1 万个启用的触发器下 tick < 100 ms。

## 7. 测试与验收

- 模拟时钟：cron 与时区（含夏令时）、补发策略、缺席检测。
- 去重：并发事件、引擎重启、分发器至少一次投递下只触发一次。
- 工作流：崩溃恢复（在每个节点后终止进程）、并行与汇合、循环停止条件、幂等步骤。
- 审批：自然语言标注集（≥ 150 条），含糊样本必须追问；过期；“记住”生成的规则只收紧不放宽污染约束。
- 旅程 2（m30）：夜间实验循环。

## 8. 工作项

M5-01（审批部分）、M5-03、M5-04、M5-05、M5-09。
