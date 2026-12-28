# m06 网关、公开 API、令牌与 MCP

里程碑：全部（M1 建立框架，M7 收口） · 包：`mantle.gateway` · 依赖：所有模块（组合根） · 技术设计：[模块 6](../../mantle/design/technical-design.md#module-6-access-gateway-and-external-clients)、[API 参考](../../mantle/design/api-reference.md)

## 1. 范围

网关负责：组合（`create_app` 装配所有 PostgreSQL 实现与服务）、认证（会话、个人令牌、设备证书、代理会话令牌）、授权（令牌授权检查）、请求上下文、错误映射、幂等、限速、WebSocket 中枢、MCP 服务器（M7，M6 前可先给设备侧）、ACP 服务端（M7）、OpenAPI。

## 2. 数据模型

**0006 `public.idempotency_keys`**（租户表；匿名请求的属主为全局零 UUID，`scope_key` 区分）：

| 列 | 说明 |
| --- | --- |
| `owner_kind`, `owner_id` | 已认证为用户；匿名为 `global` 零 UUID |
| `scope_key` | `user:<id>` 或 `anon:<SHA-256(浏览器绑定 Cookie 或客户端 IP)>` |
| `key` | 客户端提供，≤ 200 字符 |
| `method`, `route` | 路由模板 |
| `request_hash` | 规范化请求体的 SHA-256 |
| `status` | `processing`、`completed` |
| `response_status`, `response_body` | 完成后保存（不保存 Set-Cookie 等敏感头；带秘密的响应体见 §4.3） |
| `created_at`, `expires_at` | 默认 24 小时 |

主键 `(scope_key, key)`。匿名行的写入经 `SECURITY DEFINER` 函数（应用不能直接写全局属主行）。

## 3. 接口

### 3.1 组合

`create_app(settings, *, readiness, ids, metrics, overrides)`：`overrides` 允许测试替换任意服务或存储。路由按领域拆分到 `gateway/routes/*.py`，每个模块导出 `router: APIRouter` 和 `def install(app, deps)`。

### 3.2 认证依赖

| 依赖 | 行为 |
| --- | --- |
| `resolve_principal` | 依次尝试 `Authorization: Bearer mtl_pat_…`、`Authorization: Bearer mtl_agt_…`（代理会话，M5）、会话 Cookie；都没有返回 `None` |
| `current_principal` | `None` → 401；写请求且来源为 Cookie 时校验 `X-CSRF-Token` |
| `require_step_up` | 来源必须是会话且 `step_up_at` 在 10 分钟内，否则 `401 step_up_required`。完成二次确认后使用返回的新 Cookie 和 CSRF |
| `require_admin` | `principal.is_admin`，否则 `403 forbidden` |
| `require_grant(op, scope_param)` | 令牌主体：存在授权覆盖该作用域与操作；会话主体：全权（受 RLS 与服务层限制） |

请求带 `Authorization` 时只按该请求头认证，重复头和无效令牌返回未认证。权限拒绝仍按租户边界返回 404。匹配授权要求审批时，M1 返回 `approval_required`。同一令牌因相同原因被拒绝的访问事件每分钟记录一次。

### 3.3 操作清单（令牌授权的 `ops`）

`account.read`、`scopes.read`、`scopes.write`、`records.read`、`records.write[:Type|Type]`、`memory.recall`、`memory.write`、`events.read`、`tasks.read`、`tasks.write`、`messages.write`、`sessions.open[:bot]`、`triggers.write`、`files.read`、`files.write`、`devices.read`、`jobs.submit`、`library.read`、`library.write`、`usage.read`、`import.run`、`documents.read`、`documents.write`。新增操作须更新本表与 `core` 中的枚举。`account.read` 用于读取令牌持有者自己的 `/v1/me`。

### 3.4 错误码

在 `core.errors.ErrorCode` 现有基础上新增：`already_exists`（409）、`state_conflict`（409，当前资源状态无法执行该操作）、`step_up_required` 已有、`mfa_required` 已有、`idempotency_mismatch`（422）、`idempotency_in_progress`（409）、`payload_too_large`（413）、`unsupported_media_type`（415）。新增时同步 API 参考。

### 3.5 WebSocket 中枢（M2-06）

- `GET /v1/ws`，认证同 HTTP（Cookie 会话需 `Origin` 匹配公开地址）。
- 客户端消息：`{"op": "subscribe", "channels": [{"name": "thread:<id>", "after": <cursor>}]}`、`unsubscribe`、`ping`。
- 服务端消息：`{"channel": "...", "cursor": n, "type": "...", "data": {...}}`；`error`；`pong`。
- 频道与授权：`thread:<id>`、`task:<id>`、`tasks:<scope>`、`notifications`、`usage`、`devices`、`presence:<object>`；订阅时检查读取权限，失败返回 `not_found`。
- 背压：每连接发送队列上限 1,000 条，进度类消息可丢弃，终态不可丢；超限断开并要求带游标重连。
- 多进程部署时通过 `LISTEN mantle_events` 广播（m29）。

### 3.6 MCP（M6 设备侧先行，M7 服务端）

Streamable HTTP 端点 `/v1/mcp`，令牌认证；工具：`recall`、`remember`、`query_records`、`get_project_context`、`add_note`、`post_message`、`request_task`、`update_task`、`create_trigger`、`ask_user`、`publish_artifact`、`open_ref`、`ensure_available`、`import.*`。每个令牌只看到授权允许的工具；外部应用的断言使用现行记忆模型保存，写入 `fact`，来源标记为令牌，信任为 `untrusted`，初始层级为 `tentative`，须用户确认。当前开放的工具子集见 [MCP 服务器](../../development/m7-mcp-server.md)。

- 外部 MCP 依赖 `m1,m2,m7`。先认证再流式读取消息，最多 1 MiB、32 层。版本头存在时须为已支持版本。操作受 §4.4 限速，创建记录或记忆时传递调用方的 `Idempotency-Key`。
- MCP 记忆召回默认不含后代，显式递归时 REST 与 MCP 均检查递归授权及子路径的确认要求。PAT 查询任务时，指定路径按精确路径授权。省略路径须具备个人根递归授权，返回范围只含个人树及无作用域任务。组任务请指定路径。任务详情和运行记录按所属任务的实际路径校验。

## 4. 行为

### 4.1 请求流水线

`MetricsMiddleware` → `RequestContextMiddleware`（请求 id、客户端 IP、幂等键读取）→ 路由 → 依赖（认证、授权、幂等）→ 服务 → 错误映射。

### 4.2 幂等

- 只对路由声明 `idempotent=True` 的端点生效（依赖 `idempotency()`）。
- 无键：正常执行。有键：查 `(scope_key, key)`：不存在 → 插入 `processing` 并执行，完成后写 `completed` 与响应；存在且 `completed` 且 `request_hash` 相同 → 返回保存的响应并加 `Idempotent-Replayed: true`；哈希不同 → `422 idempotency_mismatch`；`processing` → `409 idempotency_in_progress`。
- 执行抛错（4xx）也保存结果；5xx 不保存，删除 `processing` 行，允许重试。
- 迁移 `0006` 使用带事务级非阻塞锁的 `(scope_key, key)`，将提交结果与业务写入一起提交。业务在保存点执行，4xx 回滚业务写入后保存错误，5xx 回滚外层声明和业务写入。路由把工作单元传给实际写入，SMTP 等外部效果由提交后的任务执行。
- 请求摘要使用经校验的 JSON、方法、实际路径和查询参数，按密钥 HMAC；重放也接受仍被保留的旧密钥。登录主体按用户隔离，注册优先按浏览器绑定隔离，其余匿名请求按可信客户端地址及用户代理的摘要隔离。匿名行只在事务内绑定同一匿名摘要时可见，过期结果不再重放。

### 4.3 含秘密的响应

返回一次性秘密的端点（创建令牌、登记令牌、恢复码、邀请码）在幂等记录中**不得**保存秘密：保存的响应体把秘密字段替换为 `null` 并加 `"secret_shown": true`。重放时返回这份保存的响应，客户端据此知道秘密已经展示过，需要的话重新创建。

路由需要显式列出衍生的秘密字段，例如包含凭证的链接、二维码和命令。缓存仅存 JSON 与状态码；重放用本次请求 ID，响应头从当前请求重新生成。

### 4.4 限速

- 网关级：每主体每分钟 600 个请求、每 IP 每分钟 300 个未认证请求（令牌桶，进程内 + `auth.rate_buckets` 作为跨进程窗口）。超出返回 `429 rate_limited` 与 `Retry-After`。
- 模块级限速（登录、领取邀请等）在各模块规格中定义。

### 4.5 访问事件

授权拒绝写 `access.denied` 事件（主体、操作、作用域、原因），同一主体同一原因 1 分钟内合并。

## 5. 权限与安全

- 所有路由必须显式声明认证依赖（`current_principal`、`require_admin` 或显式标注 `public=True`）；测试遍历路由表，断言没有未声明的路由。
- 跨租户一律 404。
- 请求体上限 1 MB（文件上传端点单独声明）；JSON 嵌套深度上限 32。
- CORS：默认关闭；`MANTLE_ALLOWED_ORIGINS` 显式配置时才开启，且不允许带凭证的通配。
- 安全响应头：`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`Cross-Origin-Opener-Policy: same-origin`；HTML 页面另加 CSP（m07）。

## 6. 性能

API 读 p95 < 50 ms、写 < 100 ms；事件到所有在线客户端 p95 < 200 ms；1,000 条 WebSocket 连接。

## 7. 测试与验收

- 路由表审计测试（§5）。
- 幂等：并发同键请求只执行一次；不同体返回 422；5xx 后可重试；秘密不入库。
- 限速：阈值边界与 `Retry-After`。
- WebSocket：订阅授权、游标补发、背压断开、终态必达。
- Schemathesis 对全部 `/v1` 端点运行（CI 已有）。

## 8. 工作项

A-03、A-14（令牌认证）、M2-06、M6-02、M7-04。
