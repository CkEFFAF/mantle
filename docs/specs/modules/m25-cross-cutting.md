# m25 横切能力（可观测性、注意力、国际化、无障碍、配置）

里程碑：M1 起逐步 · 包：`mantle.gateway.telemetry`、`mantle.ops`、`mantle.attention`、前端 · 技术设计：[模块 25](../../mantle/design/technical-design.md#module-25-cross-cutting-capabilities)

## 1. 可观测性（M1 起）

- 日志：JSON 一行一条；字段 `ts`、`level`、`logger`、`msg`、`request_id`、`user_id`（哈希）、`route`、`status`、`duration_ms`；敏感字段名（`password`、`token`、`secret`、`cookie`、`authorization`、`credential`、`key`）值替换为 `[redacted]`；异常只记录栈帧（文件、行、函数），不记录异常消息（已在 PR #2 实现，保持）。
- 指标：Prometheus，独立端口 `MANTLE_METRICS_PORT`；HTTP（按路由模板）计数与直方图、数据库池、作业队列深度与延迟、WebSocket 连接数、设备在线数、模型调用（按适配器、模型、结果）、用量费用、分发器滞后。标签基数受控（无用户 id）。
- 追踪：OpenTelemetry（可选，`MANTLE_OTEL_ENDPOINT`）；请求、作业、运行、模型调用跨度；`request_id` 贯穿。
- 健康：`/healthz`（进程存活）、`/readyz`（数据库、迁移版本 = `SCHEMA_HEAD`、密钥可读）。
- 管理员健康页（M2）：版本、迁移、作业死信、分发器滞后、设备与供应商状态、磁盘。

## 2. 审计

安全相关事件（登录、会话、令牌、设备、授权、设置、审批、权限决策、导出、备份恢复）写入事件日志，`kind` 前缀 `audit.`；管理员与用户本人可查询自己的审计记录（`GET /v1/audit`）；保留 365 天（可配置）。

## 3. 注意力服务（M2 基础，M5 完整）

- 输入：通知意图 `{user, kind, priority: low|normal|high|urgent, title, body, link, dedupe_key}`。
- 路由：机器人 `notify` 规则（m08）+ 用户全局设置（免打扰时段、渠道）。渠道：应用内（M2）、Web Push（M4）、邮件（M2，仅高优先级与摘要）、Webhook/外部聊天（M5 插件）。
- 合并：同一 `dedupe_key` 10 分钟内合并；低优先级进入摘要；免打扰时段只投递 `urgent`。
- 表（迁移 0023）：`notifications`（`id`、`owner_*`、`kind`、`priority`、`payload`、`read_at`、`delivered jsonb`）。

## 4. 国际化

- 界面字符串：前端 i18n 目录（`zh-CN`、`en`），默认跟随浏览器；服务端错误码稳定，消息由客户端翻译。
- 时间：服务端存 UTC；显示与计划用用户时区（`users.timezone`）；DeepSeek 峰谷等时段显示在用户时区。
- 全文搜索支持中文（m20）。

## 5. 无障碍

WCAG 2.2 AA：键盘可达、焦点可见、ARIA 角色、对比度 4.5:1、减少动效偏好；流式文本用 `aria-live=polite` 合批朗读。Playwright 中运行 axe 检查（每个页面零严重问题）。

## 6. 配置

- 来源优先级：环境变量 > 配置文件（`MANTLE_CONFIG`，TOML）> 默认值；`pydantic-settings` 定义于 `mantle.core.config`；启动时校验并打印非敏感摘要。
- 运行时设置（注册策略、限速、默认限额）存在 `admin.settings`，经管理员接口修改，变更发 `NOTIFY` 让各进程刷新。
- 秘密只从 `MANTLE_SECRETS_DIR` 文件读取，永不来自环境变量（例外：测试）。

## 7. 测试与验收

日志脱敏属性测试（任意嵌套结构中的敏感键都被替换）；指标标签基数测试；注意力合并与免打扰的时钟测试；axe 检查；配置校验错误信息。

## 8. 工作项

A-06（已完成部分）、C-02、M2-07（应用内通知）、M4（Web Push）、M5-08。
