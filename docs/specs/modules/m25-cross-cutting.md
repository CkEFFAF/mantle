# m25 横切能力

里程碑：M1 起逐步（§25.9 可观测性 M1；§25.1 引用 M2；§25.2–25.8 M4；通知渠道 M5） · 包：`mantle.refs`、`mantle.attention`、`mantle.actions`、`mantle.gateway.telemetry`、`mantle.core.config`、前端 · 技术设计：[模块 25](../../mantle/design/technical-design.md#module-25-cross-cutting-capabilities)

本规格按小节编号（路线图以 `m25 §25.N` 引用），每节内含数据、接口、行为与测试要点；§26–§27 汇总测试与工作项。

## 25.1 引用与置顶（M2-05，迁移 0015）

- 表 `refs`：`id`、`owner_*`、`kind`（`file|record|memory|task|message|url|selection|device`）、`target jsonb`（如 `{device_id, path, range}`、`{record_id, version}`）、`snapshot jsonb`（标题、摘要、内容哈希、取快照时间）、`created_by`、`created_at`。表 `pins`：`owner_*`、`scope_id`、`ref_id`（复合外键）、`position`、`pinned_by`。
- 解析服务 `RefResolver.resolve(ctx, ref) -> Resolved | Gone | Forbidden`：按种类分派；目标被删返回 `Gone`（界面显示快照并标“已删除”）；无权访问返回 `Forbidden`（界面只显示“无权查看”，不泄露快照内容给无权者）。
- 反向链接：`GET /v1/refs/backlinks?kind=&target=` 列出引用某对象的消息、记录、文档。
- 置顶项进入编译器的置顶槽位（m02）。
- 测试：每种目标的解析；跨租户引用不可解析（`404`）；删除后的快照行为。

## 25.2 命令面板与全局搜索（M4-09）

- `Ctrl/Cmd+K` 打开；输入前缀：无前缀（导航与搜索混合）、`>`（动作）、`@`（机器人与用户）、`#`（任务）、`/`（文件路径）。
- 后端 `GET /v1/search?q=&kinds=&limit=`：合并会话消息、记录、记忆、文件名（资料库与已索引设备）、任务、机器人；每类单独查询并按得分与最近使用排序；总时限 250 ms，超时的类别返回 `partial: true`。
- 导航项与动作在客户端本地索引（< 100 ms）。
- M4-09 的[检索与跳转规则](../../development/m4-command-search.md)只对浏览器登录会话开放。`kinds` 采用重复参数，按需选 `record`、`memory`、`message`、`task`、`bot`、`file`、`user`。`limit` 是合并去重后的上限。各类候选以标题命中程度、摘要命中和更新时间排序。类别查询共享 225 ms，剩余时间用于取消、排序和响应。`timed_out` 列出超时类别。其他异常走正常错误路径。
- `user` 只显示自己和当前同组成员的用户名。重新读取目标时沿用原有权限。仅能读取、无法挂载个人面板的记录可在面板内查看只读内容。个人令牌与设备令牌不得调用聚合接口。
- 文件匹配资料库中未删除的文件名与完整目录路径。设备端目前只有按需搜索，没有可供聚合的已索引设备。设备索引的授权、保存与撤销策略待定。全局搜索不扫描设备或自动上传路径。
- 测试：混合排序的黄金用例；超时部分结果；权限过滤。

## 25.3 注意力与收件箱（M4-10 应用内，M5-08 渠道，迁移 0041h）

- 表 `notifications`：`id`、`owner_*`、`kind`、`priority`（`low|normal|high|urgent`）、`title`、`body`、`link`、`dedupe_key`、`source jsonb`（机器人、任务、事件 id）、`read_at`、`snoozed_until`、`delivered jsonb`（各渠道结果）、`count`、`created_at`、`updated_at`、`resolved_at`。
- 入口 `Attention.notify(ctx, intent)`；路由按机器人 `notify` 规则（m08）与用户全局设置（免打扰时段、各渠道开关）。
- 合并：同一 `dedupe_key` 10 分钟内合并计数；`low` 只进入摘要；免打扰时段只投递 `urgent`。
- [M4-10](../../development/m4-inbox.md) 接通应用内通知与摘要列表。`0027` 已用于 M2-13，`0042` 保留给模板，因此使用 `0041h`。来源写入和 `notification.deliver` 入队共用事务。作业只含标识、状态和版本。写入前重新检查来源和任务转换版本。单个用户的收件箱写入串行，投递或自动关闭与作业确认共用事务。
- 十分钟从第一条算起。读过的通知不再合并。稍后提醒暂离未读数，到期或提前恢复后重新进入原列表。自动关闭只执行一次。账户时区用于展示和首次设置，免打扰可指定其他时区。跨午夜及夏令时回拨使用较晚的结束时刻。
- 个人根范围 `notifications.read` 允许读取列表与修改已读、未读、提醒状态。通知频道只发送变化信号。设置和操作详情仅限浏览器会话。展开后复查会话选择题、记忆选择卡或待审设备请求。回复和审批走原业务接口。自由文本问题回原会话答复，避免旧通知把新消息投给不同任务。记忆选择卡沿用 m02 的每日上限。
- Web Push、邮件、Telegram、QQ 和 Webhook 等外部渠道归路线图 M5-08。M4-13 负责移动布局与 PWA。渠道凭证沿用 m27 的信封加密。
- 离开期间摘要（M5）：用户超过 N 小时未活动后，回来时汇总夜间任务、失败、待答问题与用量。
- 收件箱界面：按优先级和来源分组，可标已读、稍后提醒、直接作答问题与审批。
- 测试：合并与免打扰的模拟时钟测试；渠道失败重试（作业队列）；收件箱权限。

## 25.4 动作日志与撤销（M4-11，迁移 0028）

- 表 `action_log`：`id`、`owner_*`、`actor`（用户或机器人）、`action`、`target`、`before jsonb`、`after jsonb`、`undo jsonb`（逆操作描述）、`undone_at`、`run_id`、`created_at`。
- 可撤销动作（记录修改、记忆写入与删除、文件写回、置顶、机器人设置修改）登记逆操作；不可逆动作（发邮件、设备命令）标记为不可撤销并在执行前按 m08 要求确认。
- `POST /v1/actions/{id}/undo`：校验目标当前版本等于 `after` 的版本，否则 `conflict`（显示差异由用户决定）。
- 测试：每种可撤销动作的往返；版本冲突；机器人动作可由属主撤销。

## 25.5 交接（M4-12）

用户把当前工作（会话、选区、打开的文件、任务）交给另一个机器人或另一设备上的自己：生成交接包（引用列表 + 摘要 + 下一步），作为新任务的初始上下文或在另一设备打开相同布局（m07 布局链接）。

## 25.6 模板库（M4-12，迁移 0029）

表 `templates`：`id`、`owner_*`（或全局）、`kind`（`bot|workflow|record_schema|layout|prompt`）、`name`、`version`、`body jsonb`、`source`（`builtin|user|plugin`）。从模板创建时复制内容并记录来源版本；模板更新不影响已创建对象，界面提示可升级。

## 25.7 在场（M4-12）

WebSocket `presence` 频道：同一会话或文档中在线的用户与机器人、各自光标或正在做的事（机器人显示当前运行阶段）；只在内存中，不持久化；30 s 无心跳视为离开。

## 25.8 移动视图（M4-13）

窄屏布局：单面板、底部标签（会话、任务、收件箱、设备）；聊天、审批、任务控制、通知可完整使用；文件查看只读；不支持多面板布局编辑。PWA 安装与 Web Push。

## 25.9 可观测性与审计（M1 起）

- 日志：JSON 一行一条；字段 `ts`、`level`、`logger`、`msg`、`request_id`、`user_id`（HMAC 后截断）、`route`、`status`、`duration_ms`；敏感字段名（`password`、`token`、`secret`、`cookie`、`authorization`、`credential`、`key`）的值替换为 `[redacted]`；异常只记录栈帧，不记录异常消息（PR #2 已实现，保持）。
- 指标：Prometheus，独立端口 `MANTLE_METRICS_PORT`；HTTP（按路由模板）、数据库池、作业队列深度与延迟、WebSocket 连接、设备在线数、模型调用（按适配器、模型、结果）、费用、分发器滞后。标签中不得有用户 id。
- 追踪：可选 OpenTelemetry（`MANTLE_OTEL_ENDPOINT`），`request_id` 贯穿请求、作业、运行、模型调用。
- 健康：`/healthz`、`/readyz`（数据库、迁移版本 = `SCHEMA_HEAD`、密钥可读）。
- 管理员健康页（M2）：版本、迁移、作业死信、分发器滞后、设备与供应商状态、磁盘。
- 审计：安全相关事件以 `audit.` 前缀写入事件日志（登录、会话、令牌、设备、授权、设置、审批、权限判定、导出、备份恢复）；`GET /v1/audit` 用户看自己的，管理员看全部；默认保留 365 天。

## 25.10 国际化与无障碍

- 界面字符串 `zh-CN`、`en`；服务端只返回稳定错误码，消息由客户端翻译。
- 服务端存 UTC；显示与计划用 `users.timezone`；峰谷时段等在用户时区显示。
- WCAG 2.2 AA：键盘可达、焦点可见、对比度 4.5:1、减少动效；流式文本以 `aria-live=polite` 合批。Playwright 中运行 axe，每页零严重问题。

## 25.11 配置

- 优先级：环境变量 > 配置文件（`MANTLE_CONFIG`，TOML）> 默认值；`mantle.core.config` 用 `pydantic-settings` 定义，启动时校验并打印非敏感摘要。
- 运行时设置存 `admin.settings`，经管理员接口修改，变更 `NOTIFY` 各进程刷新。
- 秘密只从 `MANTLE_SECRETS_DIR` 读取，不来自环境变量（测试例外）。

## 26. 测试与验收汇总

日志脱敏属性测试（任意嵌套结构）；指标标签基数测试；各小节列出的测试；axe 检查；配置校验错误信息。

## 27. 工作项

M2-05（§25.1）、M4-09（§25.2）、M4-10 与 M5-08（§25.3）、M4-11（§25.4）、M4-12（§25.5–25.7）、M4-13（§25.8）、A-06 与 C 系列（§25.9）。
