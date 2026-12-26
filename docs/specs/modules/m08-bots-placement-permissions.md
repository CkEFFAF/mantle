# m08 机器人、放置与权限模式

里程碑：M2（机器人记录、角色模板、知识边界）、M5（权限引擎、审批、放置、通知路由） · 包：`mantle.runtime`（机器人、放置、权限） · 依赖：m01、m04、m22、m09 · 技术设计：[模块 8](../../mantle/design/technical-design.md#module-8-bots-roles-placement-and-sharing)、[安全与权限](../../mantle/design/technical-design.md#security-and-permission-model)

## 1. 范围

| 版本 | 内容 |
| --- | --- |
| M2 | `bots` 表、角色模板（全局，8 个首批）、创建向导 API、项目成员关系与知识边界、模型档案、并发上限 |
| M5 | 动作类别与权限模式引擎、审批、放置引擎（首选设备 → 允许设备 → 常驻服务器 → 等待）、租约与纪元、迁移类别、通知路由 |

## 2. 数据模型

**0018 `bots`**（租户表）：`id`、`owner_*`、`name`、`avatar_color`、`role`（`template@version`）、`scope_id`（机器人私有作用域 `…/agent:<slug>`）、`home_device`、`allowed_devices uuid[]`（含常驻服务器设备）、`projects text[]`（项目作用域 id）、`publishes text[]`（知识种类）、`sidebar jsonb`、`permission_mode jsonb`、`notify jsonb`、`chat_access`（`own_bots|invited`）、`model_profiles jsonb`、`max_concurrent_runs int DEFAULT 3`、`night_policy`、`runtime jsonb`（外部代理，m10）、`status`（`active|paused|degraded`）、`version`。

角色模板放 `admin.role_templates`（全局，经函数读取）：`id`、`version`、`name`、`sidebar`、`default_home_capabilities`、`publishes`、`default_permission_mode`、`instructions`（Markdown）、`tools`。

**0033、0043 `approvals`**。M5-01 扩展 F-01 的审批表，权限规则留在 `bots.permission_mode`。实际操作和启用方式见[权限模式与审批](../../development/m5-permissions.md)。

## 3. 接口

```python
class PermissionEngine(Protocol):
    async def decide(self, ctx, action: ActionRequest) -> Decision        # allow | ask | deny，附原因与适用规则

@dataclass(frozen=True)
class ActionRequest:
    bot_id: UUID; run_id: UUID | None
    action_class: ActionClass
    scope_id: str; device_id: UUID | None
    amount: Amount | None            # GPU 小时、费用等，用于限额规则
    tainted_by: tuple[RefId, ...]    # m13
    irreversible: bool

class Placement(Protocol):
    async def place(self, ctx, descriptor: PlacementDescriptor) -> PlacementResult   # 设备 + 租约，或 waiting(reason)
    async def renew_lease(self, run_id, epoch) -> bool
    async def release(self, run_id, epoch) -> None
```

HTTP：`/v1/bots`（列表、创建、修改、暂停）、`GET /v1/role-templates`、`GET /v1/bots/{id}/permissions/preview?action=…`（解释某动作会怎样判定）、`/v1/approvals`（M5，见 m09）。

## 4. 行为

### 4.1 动作类别与预设

类别与“询问高风险”默认值见系统设计 §5.3 与技术设计“Action classes”表。预设：`ask_every_time`、`ask_for_risky`（默认）、`autopilot_within_limits`（需要 GPU 小时/日、费用/日、允许设备、安静时段四个限额）、`full_trust`（操作放权，什么都不问，见 [0011 §1.3](../0011-bot-model.md)）、`custom`。

`web.read`（上网搜索和看公开网页）默认允许，`ask_every_time` 时询问；它只用于本地 Agent 的联网请求，判定见 [0020 §7](../0020-agent-led-learning.md)。

只批准一次的写入，授权范围恰好是那个路径。设备端不允许写授权边界本身，所以服务端把该路径所在文件系统的顶层作为边界发给设备（`device_root`）；路径已在服务端匹配，设备仍检查自己的允许范围和符号链接。

规则形式：`{class, scope?, device?, limit?: {unit, per, amount}, decision}`。判定：最具体的规则胜出（有 device 的胜过无 device 的；有 scope 的胜过无 scope 的；更深的 scope 胜过更浅的）；无规则时用预设默认值。叠加约束（任何一个都可以把结果收紧，不能放宽）：

1. 污染规则（m13）：会话被污染时，高风险类别强制 `ask`；
2. 不可逆动作按详细设计 §9.2 至少 `ask`，显式拒绝保持 `deny`。
3. 用量限额（m27）；
4. 设备本地策略（设备端最终裁决）。

执行前写 `permission.decided`（类别、结果、规则、是否污染）。同等具体时采用更严格的决定。跨范围读取覆盖所有实际查询范围和子范围的规则边界，取其中最严格的决定。背景预装上下文仅纳入获准的内容。预览只解释，不触发审批或消耗授权。

每个机器人最多 100 条规则。启动作业、支出缺少可信估算时需要询问，日限额缺少服务端用量时拒绝。安静时段以 UTC 判定，`quiet` 缺省采用 22:00 至 08:00，外发暂不执行。渠道调度属于 M5-08。

### 4.2 放置

M5-02 通过[设备作业 API](../../development/m5-placement.md)实现本节。机器人在 `0027` 已保存设备顺序，运行在 `0028` 已有设备与租约。`0043a` 只增加作业密文、连接能力和归属约束，保留 `0044` 给触发器。当前共享授权不授予执行权，只有本人设备可执行。常驻设备需列入允许列表并标记 `always-on`。m11 接入实测路径前，等分时按配置顺序。跨设备恢复限于声明了相同环境或镜像的独立步骤，已发出且结果未知的步骤需要重新确认。

- 描述符：所需能力与属性、数据位置（记录 / 某设备上的文件）、环境、是否可检查点、截止时间。
- 迁移类别：`stateless`、`checkpointable`、`data_bound`、`device_bound`（由描述符推导）。
- 顺序：首选设备 → 允许设备（按列表顺序，且满足能力与类别）→ 常驻服务器设备 → 等待（`waiting_on=device`，通知用户）。**永不在服务器进程运行。**
- 只考虑用户拥有或持有有效授权且授权覆盖所需权限的设备；路径（m11）的跳数与带宽参与打分。
- 租约：运行持有 `(lease_epoch, lease_expires_at)`，心跳续期（默认 30 s 租期、10 s 心跳）；过期 → `lost` → 按类别重新放置并递增纪元；旧设备的写入带旧纪元被拒（m12）。
- 返回策略：默认迁移后的运行留在后备设备直到完成；可选自动返回（可检查点任务在下一个检查点返回）。

### 4.3 知识边界

- 机器人只能读取其 `projects` 中的项目作用域、自己的私有作用域与用户档案；个人机器人（无项目）只读用户作用域与私有作用域。
- 每个机器人是其 `publishes` 种类的权威来源；冲突时权威版本胜出，冲突进入审阅队列（m14）。

### 4.4 通知路由

`notify` 规则：事件类型 × 优先级 → 渠道列表；由 m25 §25.3 的注意力服务执行。M4-10 支持 `in_app` 与 `digest`。例如 `{"task.done":{"normal":["digest"]}}` 将普通完成通知留在摘要。缺省规则沿用用户设置，空列表关闭对应类型和级别的提醒。机器人无法绕过个人开关、优先级下限和免打扰。外部渠道归 M5-08。

## 5. 权限与安全

- 创建与修改机器人需要会话主体（令牌需 `bots.write`）；修改权限模式为更宽松时需二次确认。
- 群组聊天中他人的机器人只能作用于其属主的资源。

## 6. 性能

权限规则计算 p95 < 2 ms。只缓存按内容解析的规则，执行前读取最新机器人，版本变化则停止。放置决策 p95 < 50 ms。

## 7. 测试与验收

- 权限：规则特异性排序的表驱动测试；每个叠加约束只收紧；污染强制询问；判定事件。
- 放置：四个类别 × 设备在线组合；不回退服务器进程；租约过期重放与纪元围栏；授权范围外的设备不被选择。
- 知识边界：个人机器人读取项目作用域被拒（跨边界泄露为零的场景测试，m14）。

## 8. 工作项

M2-13、M5-01、M5-02、M5-08（路由部分）。
