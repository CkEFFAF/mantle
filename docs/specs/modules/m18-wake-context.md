# m18 唤醒包

里程碑：M5 · 包：`mantle.context.wake` · 依赖：m02、m09、m22、m14 · 技术设计：[模块 18](../../mantle/design/technical-design.md#module-18-wake-context)

## 1. 范围

机器人被触发器、计时器或等待条件唤醒时，没有用户在场的对话上下文。唤醒包是一份结构化简报，让它知道为什么醒来、上次做到哪、现在该做什么。

## 2. 数据模型

无新表。唤醒包作为运行的第一条系统消息保存（`messages.role=system`，`content` 中 `kind=wake`），并在 `runs.checkpoint.wake` 中保存结构化版本。

## 3. 接口

```python
class WakeBuilder(Protocol):
    async def build(self, ctx, cause: WakeCause, task: Task) -> WakePacket

@dataclass(frozen=True)
class WakePacket:
    cause: str                      # 触发器名与条件、计时到期、审批结果、设备上线等
    goal: str                       # 任务目标与停止条件
    last_state: str                 # 上次运行摘要、检查点、未完成的下一步
    changes_since: tuple[str, ...]  # 自上次运行以来的相关事件（新结果记录、失败、用户消息）
    constraints: tuple[str, ...]    # 预算余量、安静时段、可用设备、待批审批
    open_questions: tuple[str, ...] # 用户未答的问题
```

## 4. 行为

- `changes_since`：从事件日志取上次运行结束后、该任务作用域内的事件，按类型过滤与合并（如“12 条新实验记录，2 条失败”），上限 20 行，超出时给出计数与查询方式（机器人可调用 `records.query`）。
- `constraints`：查询 m27 限额与配额窗口、m08 允许设备在线情况、安静时段。
- 唤醒包放在编译器置顶槽位之后（m02 槽位 4 与 5 之间），预算 ≤ 10%。
- 夜间策略（`bots.night_policy`）：`quiet`（只做不打扰的工作，问题累积到早间摘要）、`normal`、`urgent_only`。

## 5. 权限与安全

唤醒包只包含任务作用域内主体可读的数据；事件中的 `untrusted` 内容保持标注。

## 6. 性能

构建 p95 < 150 ms（不含模型；摘要使用已有的运行摘要，不额外调用模型）。

## 7. 测试与验收

黄金测试：给定事件序列 → 唤醒包快照；预算截断；夜间策略下的问题累积；旅程 2 中第二晚的运行能接续第一晚的下一步。

## 8. 工作项

M5-06。
