# m26 账户、会话与设备登记

里程碑：M1 · 包：`mantle.auth`（服务）、`mantle.substrate.auth*`（存储）、`mantle.gateway.routes.auth|me|admin|devices` · 依赖：m01（事件）、m06（令牌、幂等）、m04（设备协议） · 技术设计：[模块 26](../../mantle/design/technical-design.md#module-26-accounts-sessions-and-device-enrollment)、[设备共享](../../mantle/design/technical-design.md#device-sharing-by-invitation) · 细化规格：[0001](../0001-m1-accounts-and-enrollment.md)、[0004](../0004-m1-admin.md)、[0005](../0005-m1-platform.md)

## 1. 范围

M1 全部交付：注册（三种模式、首位管理员、邀请码、邮件验证或审批）、滑块挑战、口令策略、登录限速与锁定、服务端会话与 CSRF、TOTP、恢复码、通行密钥、二次确认、个人访问令牌、密码重置、管理员用户生命周期、设备登记令牌、设备证书、设备邀请与授权。

不包含：单点登录（OIDC/LDAP，M7 之后按需）、代理会话令牌签发（M5，结构在本规格中定义）、插件令牌（M7）、设备上的访客沙箱执行（[M6-06](../../development/m6-guest-sandbox.md)）。

## 2. 数据模型

### 2.1 已有（迁移 0002–0004，冻结）

- `admin.instance_settings`（单例，`settings` jsonb：`registration_mode` ∈ `open|invite|closed`，默认 `invite`；`mfa_required` ∈ `none|admins|all`，默认 `none`；`first_admin_id`），`version`。
- `admin.invite_codes`（`id`、`code_hash`（32 字节）、`created_by`、`created_at`、`expires_at`、`used_at`、`used_by`、`revoked_at`）。
- `admin` 函数：`registration_policy()`、`claim_first_admin(uuid)`、`update_settings(int, jsonb)`、`issue_invite(...)`、`consume_invite(bytea, uuid)`、`revoke_invite(uuid)`、`list_invites(int)`。
- `auth.users`、`auth.login_sessions`、`auth.credentials`、`auth.one_time_tokens`、`auth.slider_challenges`、`auth.rate_buckets`（列见迁移 0004 与 `substrate/auth_protocol.py`）。

### 2.2 新增

**登录浏览器绑定（A-08）**：`auth.login_sessions.browser_binding_hash` 存 32 字节 SHA-256，可为空以兼容已有会话。按 `(user_id, browser_binding_hash)` 建部分索引。判断陌生浏览器时包括该用户已经撤销或过期的会话。

**个人资料（A-09）**：`auth.users` 增加可空的 `locale`、`time_zone`。已有或新注册账户未设置时返回 `null`。仅修改 PATCH 中出现的字段，显式 `null` 清除设置。语言使用 BCP 47 形式的标签，时区由 PostgreSQL 时区目录校验。

**邮箱变更（A-10）**：`auth.one_time_tokens` 增加 `change_email` 用途及可空的 `email_target`。只有该用途保存一个待验证的新地址。既有注册验证与口令重置记录继续有效。

**A-14 `public.access_tokens`**（租户表，属主为用户。迁移编号按合并顺序分配）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `id` | uuid PK | |
| `owner_kind`, `owner_id` | | 用户 |
| `kind` | text | `personal`、`agent_session`、`plugin` |
| `name` | text ≤ 100 | 用户起的名字 |
| `prefix` | text UNIQUE | 8 个 base32 字符，用于查找与展示 |
| `secret_hash` | bytea(32) | `HMAC-SHA256(token_hmac_key, secret)` |
| `key_id` | text | 计算哈希所用密钥的 kid |
| `created_at` | timestamptz | 创建时间 |
| `expires_at` | timestamptz NOT NULL | 个人令牌最长一年 |
| `revoked_at`, `last_used_at` | timestamptz | `last_used_at` 批量异步更新（精度 1 分钟） |
| `created_by_session` | uuid | 创建时的会话 |

**A-14 `public.token_grants`**（租户表）：`id`、`owner_*`、`token_id`（复合外键到 `access_tokens(id, owner_kind, owner_id)`，级联删除）、`scope_pattern`（作用域路径，可带结尾 `/**`）、`ops text[]`（见 m06 操作清单）、`confirm`（`never|first|always`）。

令牌查找发生在认证之前，没有租户上下文。`public.mantle_resolve_token(p_prefix text)` 通过固定搜索路径的 `SECURITY DEFINER` 函数按前缀返回 `id, owner_id, secret_hash, key_id, expires_at, revoked_at, kind`，只授予 `mantle_app` 执行权。两张表开启强制 RLS，应用的普通列表查询不读取 HMAC 或 kid。查找函数仅能匹配指定前缀，授权列表在校验 HMAC 后通过租户事务读取。

**B-03 设备**（租户表）：`devices`、`device_enrollment_tokens`、`capability_ads`，列见 [数据库模式 0003 节](../../mantle/design/database-schema.md#0003-devices)，补充：`devices.public_key bytea`、`cert_serial text UNIQUE`、`last_inventory_at`、`inventory_hash bytea`；`device_enrollment_tokens` 加 `owner_kind`；所有指向 `devices` 的外键为 `(device_id, owner_id)` 复合键。登记时按令牌查找同样经 `SECURITY DEFINER` 函数 `public.mantle_claim_enrollment(p_token_hash bytea, p_now timestamptz)`（原子消费，返回令牌属主和建议的名称与标签）。

设备表在当前迁移链中使用下一个编号 `0013`，外键同时包含 `owner_kind`。登记令牌消费、设备登记和审计在同一事务中提交。握手根据设备编号经 `public.mantle_device_identity(uuid)` 读取活动账户的证书状态，该函数不返回库存或账户资料。项目标识作为登记建议保留，不授予项目权限。

**B-07 设备共享**：当前迁移链 `0015` 新增 `device_invitations`、`device_grants`。授权表的 SELECT 策略允许授予者和被授予者读取各自涉及的授权。来宾通过限定字段的函数读取设备摘要和能力广告，原始表保留属主 RLS。持有 `device.manage` 的来宾可以查看库存和修改设备名称、标签。`public.mantle_redeem_invitation(p_code_hash, p_grant, p_grantee, p_now)` 使用服务器生成的授权 ID，领取和双方审计在同一事务中完成。

## 3. 接口

### 3.1 服务（`mantle.auth.service.AuthService`）

构造依赖：`AuthStore`、`InstanceAdmin`、`PasswordHasher`、可选 `Mailer`、`MantleSecrets`、`Clock`、`IdSource`、`AuthSettings`（公开地址、会话时长等）。所有方法异步，失败抛 `MantleError`。

| 方法 | 说明 |
| --- | --- |
| `create_slider(binding: bytes) -> SliderChallenge` | 返回 id、背景图与拼块（PNG，base64）、拼块 y 坐标、宽度、过期时间 |
| `register(req, binding, client_ip) -> RegisterResult` | 见 §4.2 |
| `verify_email(token) -> None` | |
| `login(req, binding, client_ip, user_agent) -> LoginResult` | 返回会话令牌、CSRF 令牌、`mfa_required` |
| `complete_mfa(session_token, code) -> LoginResult` | TOTP 或恢复码；轮换会话 |
| `authenticate_session(token, csrf, method, now) -> Principal` | 网关依赖项调用 |
| `authenticate_bearer(token) -> Principal` | 个人访问令牌 |
| `step_up(principal, password | code) -> None` | |
| `logout`、`list_sessions`、`revoke_session`、`revoke_all` | |
| `begin_totp`、`confirm_totp`、`disable_totp`、`regenerate_recovery_codes` | |
| `begin_passkey`、`finish_passkey`、`passkey_login_options`、`passkey_login` | WebAuthn |
| `request_password_reset(email)`、`reset_password(token, new)`、`change_password`、`change_email` | |
| `create_token`、`list_tokens`、`revoke_token` | 个人访问令牌 |
| 管理：设置、注册邀请码、用户审批、创建、停用、恢复、重置 MFA、软删除及重置口令链接 | 只经管理员路由调用 |

### 3.2 HTTP 端点

所有请求与响应模型为 Pydantic，进入 OpenAPI。“↑”表示需要 10 分钟内的二次确认；“幂等”表示由 `idempotency_keys` 保证。

| 方法与路径 | 请求 | 成功响应 | 错误码 |
| --- | --- | --- | --- |
| `GET /v1/auth/config` | — | `registration_mode`、`mail_enabled`、`mfa_methods`、`slider_required` | — |
| `POST /v1/auth/slider` | — | 201 `SliderChallenge` | `rate_limited` |
| `POST /v1/auth/slider/{id}/email-fallback` | `email`、已有的浏览器绑定 Cookie | 202 `{id, proof, expires_at}`（`id` 是新的邮件挑战） | `slider_failed`、`validation_failed`、`rate_limited`、`service_unavailable` |
| `POST /v1/auth/register`（幂等） | `username`、`email`、`password`、`invite_code?`、`slider: {challenge_id, x, trace}` 或 `{challenge_id, code, proof}` | 201 `{user_id, status}` | `validation_failed`（字段级）、`slider_required`、`slider_failed`、`forbidden`（注册关闭或邀请码无效）、`already_exists`（409，用户名或邮箱已用，`details.field`） |
| `POST /v1/auth/verify-email` | `token` | 204，确认注册或新邮箱 | `not_found`（无效或过期，统一）、`already_exists`（新邮箱被占用） |
| `POST /v1/auth/login` | `login`、`password`、`slider?` | 200 `{mfa_required, csrf_token}` + Cookie | `unauthenticated`（统一）、`forbidden`（正确口令且账户未激活）、`slider_required`、`slider_failed`、`locked`、`rate_limited` |
| `POST /v1/auth/mfa` | `code` 或 `recovery_code`，二选一 | 200 `{csrf_token}` + 新 Cookie | `unauthenticated`、`forbidden`、`rate_limited` |
| `POST /v1/auth/passkey/options` | — | 200 `{challenge_id, public_key}`，公开且不接收登录标识 | `rate_limited`、`service_unavailable` |
| `POST /v1/auth/passkey/login` | `challenge_id`、`credential`（WebAuthn 断言 JSON） | 200 `{mfa_required: false, csrf_token}` + 新 Cookie | `unauthenticated`、`rate_limited`、`service_unavailable` |
| `POST /v1/auth/step-up` | `password` 或 `code`，二选一 | 204 + 新 Cookie 和 `X-CSRF-Token` | `unauthenticated`、`forbidden`、`rate_limited` |
| `POST /v1/auth/logout` | — | 204，撤销当前会话并清除 Cookie。没有有效会话时也清除 Cookie | `forbidden`（有效会话缺少或提供了无效 CSRF） |
| `GET /v1/auth/session` | — | 200 `{user_id, mfa_pending, csrf_token}`（读取当前会话的 CSRF 令牌，令牌在同一会话中保持稳定） | `unauthenticated` |
| `POST /v1/auth/password-reset` | `email`、`slider` | 202（无论是否存在） | `rate_limited`、`slider_required`、`slider_failed` |
| `POST /v1/auth/password-reset/confirm` | `token`、`password`、`code?`（TOTP 或恢复码） | 204 | `not_found`、`validation_failed`、`mfa_required`、`rate_limited` |
| `GET /v1/me`、`PATCH /v1/me` | PATCH `{locale?, time_zone?}` | `{user_id, username, email, email_verified_at, is_admin, mfa_enabled, locale, time_zone}` | `unauthenticated`、`forbidden`、`validation_failed` |
| `POST /v1/me/password` ↑ | `current`、`new` | 204 | `unauthenticated`、`step_up_required`、`validation_failed` |
| `POST /v1/me/email` ↑ | `email` | 202（发验证） | `step_up_required`、`already_exists`、`service_unavailable` |
| `GET /v1/me/sessions` | — | 当前账户的有效会话，按最近活动排序，当前标记 `current` | `unauthenticated` |
| `DELETE /v1/me/sessions/{id}` | — | 204 | `not_found` |
| `DELETE /v1/me/sessions` | 查询参数 `keep_current`，默认 `false` | 204 | `unauthenticated`、`forbidden` |
| `POST /v1/me/totp` ↑ | — | `{secret, otpauth_uri}` | `already_exists` |
| `POST /v1/me/totp/confirm` ↑ | `code` | `{recovery_codes: [10], csrf_token}` + 新 Cookie | `not_found`、`validation_failed`、`rate_limited` |
| `DELETE /v1/me/totp` ↑ | — | 204 + 新 Cookie 和 `X-CSRF-Token` | `not_found`、`forbidden` |
| `POST /v1/me/recovery-codes` ↑ | — | `{recovery_codes}` | `mfa_required` |
| `POST /v1/me/passkeys/options` ↑ | — | 200 `{challenge_id, public_key}` | `step_up_required`、`rate_limited`、`service_unavailable` |
| `POST /v1/me/passkeys` ↑ | `challenge_id`、`credential`（WebAuthn 注册结果 JSON）、`label?` | 201 `{id, csrf_token, recovery_codes?}` + 新 Cookie | `step_up_required`、`validation_failed`、`already_exists` |
| `DELETE /v1/me/passkeys/{id}` ↑ | — | 204 + 新 Cookie 和 `X-CSRF-Token` | `step_up_required`、`not_found`、`forbidden` |
| `GET /v1/tokens` | Cookie 会话，`limit?`、`cursor?` | 200 `{items, next_cursor}`，含令牌状态、最后使用时间与授权 | `unauthenticated`、`validation_failed` |
| `POST /v1/tokens` ↑（幂等） | Cookie 会话及 CSRF，`name`、`expires_at`、`grants[]` | 201 令牌元数据与一次展示的 `token`。幂等重放返回 `token: null` 和 `secret_shown: true` | `step_up_required`、`validation_failed`、`scope_forbidden` |
| `DELETE /v1/tokens/{id}`（幂等） | Cookie 会话及 CSRF | 204 | `unauthenticated`、已撤销或他人的令牌统一 `not_found` |
| `POST /v1/devices/enrollment-tokens` ↑ | `name?`、`labels?`、`projects?`、`ttl_minutes`（15–1440） | `{token, expires_at, commands: {linux, macos, windows}, qr_payload, link}` | |
| `POST /v1/devices/enroll` | `token`、`public_key`（Ed25519，原始 32 字节 base64）、`csr`、`inventory`、`client_version`、`protocol_versions` | 201 `{device_id, certificate_pem, ca_pem, device_endpoint}` | `not_found`（令牌无效，统一）、`validation_failed` |
| `POST /v1/devices/{id}/revoke` ↑ | — | 204 | `not_found` |
| `POST /v1/devices/{id}/invitations` ↑ | 权限、`access_ends_at?`、`code_ttl_hours`、`max_uses`、`requires_confirmation` | `{code, link}` | |
| `POST /v1/invitations/redeem` | `code` | 202 `{status}` | `not_found`、`rate_limited` |
| `POST /v1/invitations/{id}/confirm` | `approve: bool` | 204 | `not_found` |
| `GET /v1/devices/{id}/grants`、`PATCH /v1/grants/{id}`、`POST /v1/grants/{id}/revoke` | | | |
| 管理 `/admin/v1/...` | 见 [0004](../0004-m1-admin.md)：设置、邀请码、用户列表/创建/审批/停用/重置/删除、重置链接 | | `forbidden`（非管理员） |

Cookie：`__Host-mantle_session`（`HttpOnly; Secure; SameSite=Lax; Path=/`），浏览器绑定 Cookie `__Host-mantle_browser`（随机 32 字节，一年，用于滑块绑定与“陌生浏览器”判断，服务端只存其 SHA-256）。

### 3.3 事件类型

`user.registered`、`user.verified`、`user.approved`、`user.suspended`、`user.deleted`、`login.succeeded`、`login.failed`、`account.locked`、`session.created`、`session.revoked`、`credential.added`、`credential.removed`、`password.changed`、`password.reset`、`email.changed`、`token.created`、`token.revoked`、`device.enrollment_token.created`、`device.enrolled`、`device.revoked`、`invitation.created`、`invitation.redeemed`、`invitation.confirmed`、`grant.created`、`grant.changed`、`grant.revoked`、`access.denied`。负载只含标识、结果与非敏感元数据（客户端 IP 的 /24 或 /48 前缀、用户代理摘要）。

A-15 增加 `instance.settings_changed`、`registration.invite_issued`、`registration.invite_revoked`、`user.reactivated`、`user.mfa_reset` 和 `password.reset_link_issued`。管理员写操作的事件记录操作者和目标，随业务同事务提交。

### 3.4 邮件传输

`mantle.auth.mail.Mailer.send(message)` 异步向单个收件人发送纯文本邮件。应用组合根根据 `MANTLE_SMTP_HOST` 配置该协议，主机未配置时使用管理员处理流程。SMTP 由环境变量配置，发送方来自 `MANTLE_SMTP_FROM`。

- `MANTLE_SMTP_SECURITY` 默认为 `starttls`，默认端口 587。`tls` 使用直接 TLS，默认端口 465。TLS 校验中继的证书和主机名，握手失败时结束发送。
- `plain` 模式仅用于免认证的回环地址、`localhost` 或 Compose 的 `mailpit` 服务，默认端口 1025。开发时从 `mailpit` profile 启动捕获服务，Web 界面只绑定主机回环地址。发信测试使用记录型 fake 或模拟 SMTP 客户端。
- `MANTLE_SMTP_PORT` 可覆盖默认端口。SMTP 认证同时要求 `MANTLE_SMTP_USERNAME` 与 `MANTLE_SMTP_PASSWORD`，仅在 TLS 建立后传送凭据。`MANTLE_SMTP_TIMEOUT` 为单次套接字操作超时，默认为 10 秒。
- SMTP 传输只向调用方返回成功或固定的 `MailDeliveryError`，不会记录原始 SMTP 响应、邮件内容、收件地址或凭据。传输层不自动重试，避免重复发送一次性链接。

## 4. 行为

### 4.1 口令

- 长度 10–1024 个字符（按 Unicode 码点），任意字符；NFKC 规范化后计算。
- 拒绝内置泄露口令表中的口令（`src/mantle/auth/data/common-passwords.txt`，至少 10,000 条，存储 scrypt 派生摘要；测试中可用小表）与包含用户名或邮箱本地部分的口令。
- 存储格式为 `$mantle$v2$<kid>$<argon2id 编码串>`。以 pepper 为 PBKDF2-HMAC-SHA256 的密钥输入，以 `b"Mantle password pepper v2\x00" + NFKC(password).encode("utf-8")` 为带领域标记的上下文，迭代 100,000 次，取 32 字节作为 Argon2id 输入。Argon2id 仍使用每条记录随机盐，默认参数为 `time_cost=3, memory_cost=65536, parallelism=1`，可由配置覆盖。
- 校验在线程池中执行，进程内信号量限制并发（默认 4）；用户不存在时也对固定假哈希校验一次，使耗时一致。
- 参数或 pepper 变化时，登录成功后在同一请求中重新哈希。
- A-04 只实现密码和密钥原语。注册和改密调用 `PasswordHasher.hash_new` 校验新口令，登录调用 `verify` 并在登录成功后保存返回的替换哈希。校验已存哈希时只做 NFKC 与基础长度校验，拒绝表用于设置新口令。
- `MANTLE_PASSWORD_KDF` 接受 JSON 对象，用 `time_cost`、`memory_cost_kib`、`parallelism` 和 `concurrency` 覆盖默认值。已存哈希含完整的 Argon2id v19 PHC 字符串（包括开头的 `$`），因此 kid 后有连续两个 `$`。损坏、超出计算上限或找不到 pepper 的哈希按缺失哈希处理。线程结束后才释放并发名额，即使调用方已取消请求。
- 拒绝表存放 10,000 条符合长度策略、经 NFKC 规范化后用 scrypt 计算的 8 字节摘要，以 16 个小写十六进制字符存储。scrypt 使用固定领域标记 `b"Mantle password denylist v1"`，参数 `N=4096, r=8, p=1`，只用于离线拒绝查询。口令长度按规范化后的字符计数，用户名与邮箱本地部分以 Unicode casefold 后的子串检查。拒绝查询和 Argon2id 存储计算共用受限的本地执行器。

### 4.2 注册

1. 读取 `registration_policy()`。`closed` 且已有管理员 → `forbidden`。
2. 校验滑块（§4.4）。
3. 校验用户名（3–32，`[A-Za-z0-9][A-Za-z0-9_.-]*`）、邮箱（语法 + 长度）、口令（§4.1）。
4. 状态判定：
   - 尚无管理员（`claim_first_admin` 成功）→ `active` + `is_admin`，无需邀请与验证。
   - `invite` 模式：`consume_invite(hash(code))` 失败 → `forbidden`；成功 → 邮件可用时 `pending_verification`，否则 `active`。
   - `open` 模式：邮件可用 → `pending_verification`；否则 `pending_approval`。
5. 用户插入、邀请消费、首位管理员判定、令牌哈希和 `user.registered` 审计事件在同一个 PostgreSQL 事务中提交。幂等重放直接返回保存的结果。首次请求的挑战在业务保存点之前核验，注册被 4xx 拒绝时仍消耗已尝试的挑战。
6. `pending_verification` 时在提交后发送验证邮件。SMTP 启用时配置公开 Web origin `MANTLE_PUBLIC_URL`（HTTPS 或本机 HTTP）。C-02 验证页从 `/verify-email#token=…` 读取令牌并调用验证 API，片段不会随页面请求发送。邮件包含 32 字节随机令牌，数据库仅保存哈希，有效期为 30 分钟。发送失败时账户保持待验证。
7. 邮箱验证仅激活 `pending_verification` 账户，令牌消费、激活和 `user.verified` 审计事件同时提交。无效、过期、已消费的令牌及不处于待验证状态的账户均返回 `not_found`。

### 4.3 登录、限速、锁定

- PostgreSQL 以 UTC 固定 15 分钟窗口记录失败数，分别按账户 ID、登录标识和可信来源前缀计数。登录标识与来源键用 HMAC。IPv4 按 /32，IPv6 按 /64。进程内每个来源最多突发 50 次，每秒补充 5 次。没有可信来源的请求返回 503。
- 同一登录标识失败 3 次后要求滑块，存在与不存在的账号适用相同规则。切换用户名或邮箱时，如果账户已有 3 次失败，只在口令正确时提示补做滑块。使用邮件挑战时，登录标识填写发放验证码所用的邮箱。
- 活动账户在窗口内失败 10 次锁定 15 分钟。没有活动账户的登录标识在同一窗口内失败 10 次也锁定 15 分钟，锁定记录使用该标识的 HMAC 键。锁定计时从触发时开始，可跨过计数窗口。只有账户的锁定通知在事务提交后发送一次。登录成功清零账户及此次登录标识的失败计数，保留来源计数。
- IP：15 分钟内失败 50 次 → `rate_limited`（`Retry-After`）。
- 口令错误和查无账户统一返回 `unauthenticated`。账户或登录标识锁定后，服务端在滑块和口令校验前拒绝请求，统一返回 `423 locked` 和 `Retry-After`，不增加失败计数或延长锁定。失败入库和会话签发会再次检查锁定，处理与锁定并发的请求。
- 状态非 `active` 的账户口令正确时返回 `forbidden` 与 `details.status`（`pending_verification` 等），以便界面引导。
- 用户开启了二次验证：创建 `mfa_pending` 会话（5 分钟），只能调用 `/v1/auth/mfa` 与登出。
- 新浏览器（浏览器绑定 Cookie 未见过该用户）登录成功：发新登录提醒邮件并写事件。会话写入、旧会话撤销、口令重哈希与成功审计在同一事务提交。未知账号只写限速计数。

### 4.4 滑块

- 图片：Pillow 生成 320×160 背景（随机渐变 + 噪声 + 随机几何形状），缺口为 44×44 带凸起的拼块形状，x ∈ [60, 260]。
- 挑战 2 分钟有效、绑定浏览器、只能提交一次（`take_challenge` 原子）。
- 通过条件：|x − gap_x| ≤ 6；轨迹由 `{x,t_ms}` 点组成，包含 8–2048 个有限值，时间严格递增，总时长 300 ms–20 s。末点与提交位置相差不超过 6 px，x 回退不超过 15 px，速度变异系数至少 0.15。固定判定原因写入 `verdict`。
- 图形端点以可信来源的 IPv4 单地址或 IPv6 `/64` 限速，每自然分钟 30 次。缺少可信来源时拒绝发放。两条发放路由随 `MANTLE_FEATURES=m1` 启用，响应使用 `Cache-Control: no-store`。
- 邮件端点以邮箱为单位，每自然小时最多发放 3 次。只接受普通 ASCII 邮箱地址。切换在同一数据库事务内验证图形挑战和浏览器绑定，再领取邮箱额度、消费原挑战并创建 `gap_x=0` 的邮件挑战。无效挑战不占用邮件额度。额度用尽时保留原图形挑战，用户可以继续在页面完成拼图。已切换但未完成发放时，客户端可以重新发起图形挑战。
- 邮件发放生成有效期 10 分钟的 6 位验证码和带 HMAC 校验的 `proof`。注册、登录后续流程将 `id, proof, code` 连同原邮箱交给服务。证明绑定挑战 ID 与邮箱校验值，浏览器绑定由数据库验证。一次绑定的提交先消费记录，再校验证明和验证码。邮箱和验证码原文不进数据库。邮件发送由应用装配注入，尚未装配时端点返回 `503` 并保留原图形挑战。

### 4.5 会话

- 会话令牌为 32 字节随机数（base64url），数据库存 SHA-256。CSRF 令牌由带用途前缀的会话令牌摘要和 `token_hmac_key` 通过 HMAC-SHA256 派生，数据库存 CSRF 摘要。保留历史密钥直到相关会话过期，可在轮换服务端密钥后继续返回签发时的令牌。升级前的随机 CSRF 令牌在原会话中继续有效，页面刷新会获得派生令牌，无需更新会话行。
- 闲置 14 天、绝对 30 天；每次认证若距上次更新超过 1 分钟则更新 `last_seen_at` 与 `idle_expires_at`（异步，不阻塞请求）。
- 登录、完成二次验证、提权时轮换：新建会话、撤销旧会话。
- 改口令、重置口令、停用账户：撤销该用户全部会话（改口令时保留当前会话）。
- `authenticate_session` 拒绝已撤销、过期或账户非 `active` 的会话。待二次验证会话只能读取自己的会话状态、调用 MFA 验证或登出。强制二次验证而用户未配置时，另外允许读取 `/v1/me` 与访问二次验证配置入口。
- Cookie 会话写请求使用 `X-CSRF-Token`，缺失或不匹配返回 `403 forbidden`。`GET /v1/auth/session` 在校验会话和账户状态后返回现有 CSRF 令牌，不写入会话或延长闲置期限。重新登录、二次验证、二次确认及其他会话轮换都会签发新令牌。
- CSRF 校验在写入前拒绝请求，响应包含 `X-Mantle-CSRF-Refresh: required`。Web 客户端刷新会话后仅在账户一致且会话状态允许该操作时重试一次，并复用原幂等键。
- 会话列表包含标识、创建与最后活动时间、闲置与绝对到期、二次验证状态、浏览器用户代理和 IPv4 /24 或 IPv6 /48 前缀。撤销只作用于当前账户的有效会话。其他用户、过期或已撤销的会话统一返回 `not_found`。撤销与审计同事务提交，撤销当前会话时清除会话 Cookie。

### 4.6 TOTP、恢复码、通行密钥

- TOTP：RFC 6238，SHA-1，6 位，30 秒，允许 ±1 步；种子 20 字节，以 `data_key` AES-256-GCM 加密（AAD 为凭证 UUID 的 16 字节网络序表示），密文编码为 12 字节随机 nonce、加密数据及 16 字节认证标签，`key_version` 存 kid；旧密钥只用于解密；`public_data.last_step` 拒绝重放。
- 恢复码：10 个，每个 10 个 base32 字符（显示为 `xxxxx-xxxxx`），存 `HMAC-SHA256(token_hmac_key, 规范化值)`，使用原子单次。
- TOTP 待确认记录使用现有凭证表，保存在 `public_data.setup_session_id` 的会话内有效 10 分钟。同一账户的新申请替换未确认记录。确认时记录已使用的 TOTP 时间步，生成一组恢复码。恢复码只在首次生成或重新生成时返回，重新生成使此前的恢复码失效。
- 完成登录的二次验证时，在同一事务消费验证码或恢复码，撤销待验证会话并发放完整会话及新 CSRF 令牌。登录及设置验证分别按账户每 5 分钟最多 5 次，按可信来源每 15 分钟最多 50 次。
- 启用或关闭 TOTP 时撤销旧会话，向当前浏览器发放一条保持原绝对到期时间的新会话。关闭最后一种二次验证方式时清除恢复码。实例要求该账户开启二次验证时，需要保留至少一种已确认的方式。
- 通行密钥使用 `webauthn` 库。RP ID 为 `MANTLE_PUBLIC_URL` 的 DNS 主机名，验证浏览器的完整 origin、RP ID 与用户验证标记。支持 HTTPS 和用于开发的 `http://localhost`。无可用 RP 时，通行密钥发放和验证返回 `service_unavailable`，配置接口不宣告此方法。
- 注册要求可发现凭证，只允许 `ES256` 与 `EdDSA`，不请求设备身份证明。用户句柄使用账户 UUID 的 16 字节。登录不接收用户名或邮箱，使用凭证 ID 找到账户，并比较认证器返回的用户句柄。验证成功直接签发完整会话，记录二次确认时间。
- `public_key` 为可传给 WebAuthn 浏览器选项解析器的 JSON。挑战有效期 2 分钟，注册绑定当前会话，登录绑定浏览器 Cookie。PostgreSQL 存挑战摘要，每次匹配的提交先原子消费挑战。发放和验证分别按可信来源每 15 分钟最多 50 次，注册另按账户每 5 分钟最多 5 次。
- 已注册的凭证 ID 在实例内唯一。只保存外部凭证 ID、COSE 公钥、签名计数和凭证元数据。通过签名校验后在同一事务比较当前计数并写入新会话。两个计数均为零时允许无计数的认证器。任一计数非零且新计数未递增时拒绝登录，记录可疑凭证事件并在配置了 SMTP 时通知账户。
- 添加或移除通行密钥需要二次确认，并轮换当前会话、撤销其余会话。首次开启二次验证同时生成恢复码，只在这次响应中返回。已有二次验证方式的账户保留其恢复码。移除最后一种方式遵守实例强制策略，并在允许移除时清除恢复码。

### 4.7 二次确认

`step_up_at` 在 10 分钟内有效。表 §3.2 中标“↑”的端点，以及 m06 中声明 `step_up=True` 的端点，过期返回 `401 step_up_required`。个人访问令牌不能用于标“↑”的端点。

- 二次确认需要当前的完整 Cookie 会话和 CSRF。可验证当前口令、TOTP 或一次性恢复码。待二次验证的登录仍须走 `/v1/auth/mfa`。强制开启 MFA 且尚未配置的账号可通过口令二次确认，然后进入配置流程。
- 会话轮换保留原来的绝对到期时间。证明消费、旧会话撤销、新令牌签发与会话审计同事务完成。客户端通过 `X-CSRF-Token` 响应头取得新 CSRF，或用 `GET /v1/auth/session` 重新取得。
- 二次确认按账户每 5 分钟最多 5 次，按可信来源的 IPv4 /32 或 IPv6 /64 每 15 分钟最多 50 次。

### 4.8 个人访问令牌

格式：`mtl_pat_<prefix 8>_<secret 32 字节 base32>`。认证：按 prefix 查找 → 比较 HMAC（尝试 kid 对应的密钥）→ 检查过期与撤销 → 读授权。到期必填，最长 365 天。授权的 `scope_pattern` 必须在令牌属主可写的作用域之内（创建时校验）。

- 前缀和秘密为大写 base32，省略填充。只支持当前密钥和仍保留的旧密钥。认证时复查账户状态、实例的 MFA 要求和令牌有效性。停用账户、撤销令牌及到期立即阻止后续请求。令牌主体没有管理员和会话权限。
- 属主的个人根 `user:<uuid>` 可用于授权。其他授权根须属于令牌持有人可写的作用域，且路径存在。结尾 `/**` 匹配原路径及其下级。指定范围内还须匹配操作。配置为 `first` 或 `always` 的匹配授权需要审批，M1 返回 `approval_required`。
- 令牌创建与撤销和审计同时提交。列表按令牌 UUID 降序分页，包含仍有效、已到期和已撤销的令牌。成功认证后异步更新时间，单个令牌每分钟最多写一次。
- 读取 `/v1/me` 的令牌必须在自己的个人根有 `account.read` 授权。修改账户、管理会话和令牌需要 Cookie 会话。

### 4.9 设备登记与证书

- 登记令牌：32 字节随机数，存 SHA-256，默认 15 分钟（最长 24 小时），单次。
- 登记请求附 CSR（Ed25519）；服务端用设备 CA 签发 90 天证书，主题 `CN=<device_id>`，扩展中带 `owner_id`（自定义 OID）；吊销以 `devices.revoked_at` 为准。
- 证书进入剩余三分之一寿命的窗口后，服务端发送 `renew`，设备以 `renew_csr` 提交新 CSR。服务端签发待启用证书，在设备持新证书或新公钥重新认证后更新 `cert_serial`。
- 撤销：更新 `revoked_at`，通知连接服务立即以 4401 关闭现有连接，后续握手拒绝。
- 实例在受保护的密钥目录运行 `mantle-admin init-device-ca`，原子生成 `device_ca.pem`，其中包含 Ed25519 根私钥和十年有效的自签名证书。重复执行会校验并保留原 CA。设备只收到公开的 CA 证书。
- 登记要求 CSR 的签名有效且公钥与请求中的 Ed25519 公钥相同。服务器独立构造主题和扩展，并签发仅用于客户端认证的证书。`2.25.78630494940925308396220186841081203411` 扩展值为 `owner_id` 的 16 个 UUID 字节；序列号以小写十六进制存储。
- 证书验证同时核对设备编号、属主、公钥和当前序列号，并拒绝过期或已吊销的登记。续期允许更换设备密钥，登记存储仅在旧序列号仍有效且未吊销时原子更新公钥与序列号。
- 登记由 M1 功能开关启用，要求配置 `MANTLE_PUBLIC_URL` 与 `MANTLE_DEVICE_ENDPOINT`（`wss://…/device/v4`）。签发返回的命令和二维码链接含单次令牌，链接使用 URL 片段。签发接口的幂等重放会隐藏全部含令牌的字段；登记接口同一请求的幂等重放会返回同一公开证书。
- 库存数据以设备协议的九类对象提交，`excluded` 列出的类别不得出现在报告中。库存和排除列表的规范 JSON 最大 256 KiB，哈希包含两者。

### 4.10 设备邀请

- 邀请码 10 个 base32 字符，存 SHA-256；默认 24 小时有效、单次、需确认。属主可显式设置 1 至 168 小时和 1 至 32 次使用。每位来宾只能领取同一邀请一次。
- 每次领取绑定一个来宾账户并计入使用次数。数据库函数仅接受与事务租户一致的来宾 ID，身份缺失或不一致时返回 `not_found`，且不影响邀请及其限速桶。需要确认时进入 `pending_confirmation` 并通知拥有者。当同一邀请有多个待确认来宾时，确认请求需包含 `grantee_id`。
- 目录测试固定跨租户 RLS 策略清单，逐项检查表、命令、角色、策略模式和谓词。变更这些例外需要更新清单并单独评审。
- 权限键：`device.view`、`files.read`（可带路径列表）、`files.write`、`exec`、`capability.use:<name>`、`relay`、`device.manage`；预设 `view`、`use`、`full`。
- M6-06 使用同时包含 `exec` 及 `device.view` 或 `device.manage` 的生效授权提交访客短作业，要求浏览器会话、CSRF 和逐次确认。禁止由多个授权拼接权限。设备本地默认关闭访客作业，最多同时执行一项。开始与结束的 `guest.job` 事件均写双方个人事件流。历史接口只投影本人最近 20 条状态，不含输入与输出。
- 撤销：`revoking` 状态立即撤下设备共享访问，在 `grace_seconds`（默认 600）内只允许后续任务机制进行收尾，之后 `revoked`。
- 领取错误码限速：每账户每小时 10 次失败。

### 4.11 口令恢复及邮箱变更

- 重置申请先限制可信来源（IPv4 /32 或 IPv6 /64，每 15 分钟 15 次），再核验滑块。通过后同一邮箱每小时最多接受 3 次申请。公开响应对已存在、未知和停用的账户一致。SMTP 可用时后台向活动账号发送链接。未配置 SMTP 时，由 A-15 的管理员接口签发同格式链接。
- 重置链接和邮箱变更链接有效 30 分钟，含 32 字节随机令牌。数据库只存令牌的 SHA-256。使用配置的公开 Web 地址和 URL 片段传递令牌。重置确认每来源每 15 分钟最多 30 次，每个可用令牌每 15 分钟最多 5 次。
- 重置口令需通过新的口令策略。已经开启 MFA 的账号还需有效的 TOTP 或单次恢复码。重置、二次验证材料消费、撤销会话及失效其他恢复链接在同一事务提交。口令重置清除账户锁定。改口令需要当前口令和有效的二次确认，保留当前会话并撤销其余会话。
- 邮箱变更需要有效的二次确认和 SMTP。每次申请替换此前待确认的新地址，登录邮箱在新地址通过验证后才更新。确认时再次校验邮箱唯一性并使此前的重置链接失效。邮箱验证无需同浏览器。口令和邮箱变更都在同一事务写入审计，审计不保存地址、口令、令牌或验证码。

## 5. 权限与安全

- 管理员不能读取任何用户内容；管理路由测试遍历全部非管理路由断言管理员访问他人数据得到 404。
- 所有秘密比较用 `hmac.compare_digest`。
- 日志扫描测试：运行本模块全部测试时捕获日志与事件，断言不含测试口令、令牌、验证码、恢复码、Cookie 值。
- 邮件内容只包含链接与必要说明，不包含账户是否存在的差异（重置请求对不存在的邮箱不发信但返回相同响应）。

## 6. 性能

- `GET /v1/me` p95 < 50 ms；会话认证在 2 ms 内完成（不含数据库往返）。
- 登录 p95 < 400 ms（含 Argon2），并发 50 时排队可见于指标 `mantle_auth_hash_queue`。
- 默认口令参数下，重置确认 p95 < 400 ms，验证旧口令并保存新口令的改密请求 p95 < 800 ms。
- 完成 TOTP 或恢复码登录的 API p95 < 100 ms。
- 使用口令的二次确认 p95 < 400 ms（含 Argon2）。
- 通行密钥登录验证 p95 < 100 ms。
- 使用个人访问令牌读取个人资料 p95 < 50 ms。

## 7. 测试与验收

- 存储契约测试（已有 `test_auth_store.py`）扩展到新增方法。
- 服务单元测试：§4 每条规则一个以上用例，包括并发首位管理员、并发邀请消费、限速阈值边界、锁定、枚举一致性（响应体逐字节相同；耗时用分布比较，阈值宽松）、会话轮换、CSRF 缺失与错误、二次确认过期、TOTP 重放、恢复码单次、令牌授权外操作、登记令牌重放、证书吊销后握手失败、邀请过期与超次。
- 路由测试：每个端点的成功、认证缺失、校验失败、跨租户 404。
- API 端到端（A-16）：首位管理员注册 → 设为邀请制 → 发邀请码 → 第二个用户注册与验证 → 登录 → 开启 TOTP → 二次确认 → 创建令牌 → 用令牌访问 `/v1/me` → 撤销令牌后失败 → 全部退出。

## 8. 工作项

路线图 M1 阶段 A：A-02 至 A-16；阶段 B：B-02、B-03、B-04、B-07。
