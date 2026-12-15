# M7-04 MCP 服务器

外部应用（Claude Desktop、Cursor 等支持 MCP 的客户端）可以用个人访问令牌连接 Mantle，读取记忆、记录、实验、任务与设备，并写入记忆和记录。本项实现 [m06 §3.6](../specs/modules/m06-gateway-api.md) 与详细设计中 `POST /v1/mcp` 的第一部分；ACP 服务端在后续部分实现。不需要新迁移。

## 启用与连接

1. 在 `MANTLE_FEATURES` 中启用 `m1,m2,m7`。未启用时 `/v1/mcp` 不存在。
2. 在「令牌」页面创建个人访问令牌，只勾选需要的操作，例如 `memory.recall`、`records.read`。
3. 在客户端配置 Streamable HTTP 服务器：地址 `https://<实例>/v1/mcp`，请求头 `Authorization: Bearer mtl_pat_…`。

## 协议

- 无会话的 Streamable HTTP：每个 `POST` 携带一条 JSON-RPC 2.0 消息，返回一条 JSON 响应；通知返回 `202`。不接受批量数组，也不提供 SSE（`GET` 返回 405）。
- 支持 `initialize`（协商 `2025-06-18`、`2025-03-26`、`2024-11-05`，未知版本回落到最新版）、`ping`、`tools/list`、`tools/call`；其他方法返回 `-32601`。
- 只接受个人访问令牌。会话 Cookie 和其他凭证一律 401，因此浏览器页面无法借用户会话调用。带有 `Origin` 且不等于实例源的请求返回 403，防止 DNS 重绑定。请求体上限 1 MiB，JSON 限 32 层。若发送 `MCP-Protocol-Version`，值须在上述列表内。每主体每分钟 600 次，未认证每 IP 每分钟 300 次，超限按 `Retry-After` 重试。

## 工具

| 工具 | 对应接口 | 需要的授权操作 |
| --- | --- | --- |
| `memory_recall` | `POST /v1/memory/recall` | `memory.recall` |
| `memory_remember` | `POST /v1/memory`（类型固定为 `fact`） | `memory.write` |
| `records_query` | `POST /v1/records/query` | `records.read` |
| `records_get` | `GET /v1/records/{id}` | `records.read` |
| `records_create` | `POST /v1/records` | `records.write` |
| `experiments_list`、`experiments_get`、`experiments_metrics` | `GET /v1/experiments…` | `experiments.read` |
| `tasks_list` | `GET /v1/tasks` | `tasks.read` |
| `devices_list` | `GET /v1/devices` | `devices.read` |

- 令牌在任一作用域上拥有该操作时，`tools/list` 才列出对应工具；调用未列出的工具返回 `-32602`。
- 每次调用以调用者自己的令牌在进程内重新经过应用发送到对应接口，因此授权（含作用域与类型限定、需要确认的授权）、校验、限速与来源记录都与 REST API 完全一致。一次 MCP 调用因此计两次网关限速。省略作用域时使用个人根作用域。
- 成功时返回 JSON 文本，结果为对象时同时作为 `structuredContent`；文本超过 64 KiB 时截断并去掉结构化结果。失败时返回 `isError: true` 和 `代码: 说明`，跨属主访问与不存在相同。
- 外部应用写入的记忆与记录按令牌来源标记为 `untrusted`，来源记为该令牌，与其他令牌写入相同。外部断言使用 `fact` 与 `tentative` 层级，需用户确认。创建时携带稳定的 `Idempotency-Key`，同一次写入的重试沿用该键。
- `memory_recall` 默认精确读取，显式传入 `descendants: true` 须具有递归授权。任务列表若不指定作用域则须有个人根递归授权，读取组任务请指定组路径。实验和设备列表使用上页返回的游标继续。

## 验证

[集成测试](../../tests/integration/test_mcp_http.py)覆盖 Cookie 与无令牌拒绝、外部 `Origin` 拒绝、版本协商、通知、按授权列出工具、只读令牌看不到写工具、创建与读取记录、跨属主读取、参数检查、记忆写入为不可信、未知方法、批量拒绝，以及未启用 `m7` 时端点不存在。

## 后续

`messages_post`、`tasks_create`、`ask_user`、`open_ref`、`publish_artifact` 等写入与交互工具；ACP 服务端（`GET /v1/acp`）；令牌页面上的 MCP 连接说明。
