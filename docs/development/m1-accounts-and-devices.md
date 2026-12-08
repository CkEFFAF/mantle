# M1 开发文档：账户与设备

状态：待评审 · 编写日期：2026-12-08 · 基线提交：`bc8d336`（Initialize independent Mantle M0 foundations）

> 后续进展：M1.0 第一批修复已合并（见第 1.4 节）。剩余问题、新发现的问题和接下来 4 周的计划见 [下一阶段开发计划](next-phase-plan.md)。

本文件包含两部分：对当前代码库（M0）的完整评审，以及下一阶段 M1“账户与设备”的开发计划。设计依据是 [`docs/mantle/`](../mantle/README.md) 中的交接稿；本文件和交接稿冲突时，以交接稿为准，并在同一个 PR 中修正本文件。`docs/specs/` 中的三份 M1 规格需要按第 5 节扩写后再开工。

---

## 0. 摘要

- **M0 基本达到退出门槛。** CI 在 `bc8d336` 上通过，用时 1 分 04 秒：ruff、strict mypy（71 个文件）、import-linter（6 条契约全部保持）、27 个单元测试、Schemathesis 24 个生成用例、基准冒烟、9 个 PostgreSQL 隔离测试。分层、角色划分和失败时关闭的 RLS 都比交接稿要求得更严。
- **开工 M1 之前要先处理六个问题**（第 1.3 节，R1–R6）。其中两个是跨租户的完整性和信息泄露（外键穿透 RLS、文本主键可探测存在性），两个是性能结构问题（RLS 谓词无法走索引、没有连接池），两个是运维阻塞（`FORCE RLS` 让属主角色无法做数据迁移和 `pg_dump` 备份；身份表无法套用现有的“所有表都必须有 owner 列”的目录检查）。
- **M1 的范围**：模块 26 全部（注册、滑块、会话、二次验证、二次确认、令牌）、设备令牌登记与库存、设备协议 v4 核心（MessagePack + 双向 TLS）、设备私有与邀请授权、管理员功能、最小的 Web 界面和设备客户端。
- **M1 退出门槛**：三台真实设备完成登记并保持连接；隔离套件全绿（新增表全部纳入）；模块 29 的 API 目标达标（读 p95 < 50 ms，写 p95 < 100 ms，不含 Argon2 校验本身）。第 9 节把它拆成可逐项检查的清单。
- **需要你先拍板的 8 个决定**列在第 4 节。每项都有推荐方案，确认后即可开工。

---

## 1. 现状评审

### 1.1 评审方法

- 逐行阅读 `src/`、`migrations/`、`sim/`、`bench/`、`tests/`、CI、Compose 与 Dockerfile 的全部代码（不含 `uv.lock`）。
- 对照交接稿 `START-HERE.md` 第 4 节的 12 项 M0 任务，以及第 2 节的 10 条不可违反项。
- 读取 GitHub Actions 运行 48041888636 的完整日志，核实测试数量、跳过项和警告。
- 本地环境没有包索引和 Docker 守护进程，无法在本地复跑测试；结论依据代码阅读和 CI 日志。第 1.3 节中涉及 PostgreSQL 行为的结论（外键绕过 RLS、`SET` 子句阻止 SQL 函数内联、`FORCE RLS` 对属主生效）都是 PostgreSQL 的文档化行为，M1.0 的修复 PR 必须各附一个先失败后通过的测试来证实。

### 1.2 M0 任务对照

| # | M0 任务 | 状态 | 说明 |
| --- | --- | --- | --- |
| 1 | 包骨架与 import-linter | ✅ | 16 个包，6 条契约，含“与 Octopus 独立” |
| 2 | `core`：配置、时钟、UUIDv7、错误、`TenantContext` | ✅ | UUIDv7 单调、可注入随机源，有 Hypothesis 测试 |
| 3 | Alembic、0001、RLS 辅助函数、角色 | ✅ | 迁移前置检查角色权限；升级→降级→升级往返 |
| 4 | 仓储基类与租户事务 | ✅ | `SET LOCAL` 等价的 `set_config(..., true)`，缺上下文时不建连接 |
| 5 | 隔离套件 | ✅（有限） | 注册表只有一个查询，手工维护（见 R10） |
| 6 | 网关、错误信封、OpenAPI、Schemathesis | ✅ | `Idempotency-Key` 只读取不执行（预期中的桩） |
| 7 | 设备与供应商模拟器 | ✅（桩） | 设备帧是 JSON 而非 MessagePack，无身份校验（M1 升级） |
| 8 | 模型录制回放 | ✅ | 仅内存，没有磁盘夹具格式 |
| 9 | `mantle-bench` | ⚠️ 部分 | 只测 `/health` 和 `/openapi.json`；合成数据从未写入数据库；CI 没有基线，回归检查从不生效 |
| 10 | CI < 15 分钟 | ✅ | 实际 1 分钟 |
| 11 | `docs/specs/` M1 规格 | ⚠️ 过薄 | 三份规格各 3–4 条要点，没有表、端点、状态机和错误码，不足以直接实现 |
| 12 | Compose 开发栈 | ✅ | 三个独立密码，非 root 运行，健康检查 |

README 记录了一个偏离交接稿的决定：Mantle 使用独立仓库，而不是 Octopus 的 uv 工作区成员。这是合理的取舍，已经在 README 中写明，不需要再改交接稿。

### 1.3 发现的问题

严重程度：**高**＝会造成跨租户泄露、数据损坏或阻塞里程碑；**中**＝会在 M1 期间造成返工或违反设计目标；**低**＝卫生问题。“处理时机”中的 M1.0 指第 6 节的硬化阶段。

| ID | 严重 | 问题 | 位置 | 处理 | 时机 |
| --- | --- | --- | --- | --- | --- |
| R1 | 高 | **外键检查绕过 RLS。** `scopes.parent_id REFERENCES public.scopes`，PostgreSQL 的引用完整性检查不受行安全策略约束。Alice 可以插入一个 `parent_id` 指向 Bob 私有作用域的子作用域，插入会成功，Bob 的作用域树里就挂上了 Alice 的节点；反过来，外键报错与否也能探测别人的作用域是否存在。以后每个跨表外键（`tasks.scope_id`、`device_grants.device_id` 等）都有同样的问题。 | `migrations/versions/0001_foundations.py:67` | 每个指向租户表的外键都配一个 `BEFORE INSERT OR UPDATE` 触发器（`SECURITY INVOKER`），在调用者的 RLS 视角下检查父行可见且属主一致；或者用复合外键 `(parent_id, owner_id) REFERENCES scopes (id, owner_id)` 强制同属主。推荐复合外键，表达力最强、无触发器开销。迁移辅助函数提供 `tenant_fk()`，目录测试检查所有指向租户表的外键都包含 `owner_id`。 | M1.0 |
| R2 | 中 | **文本主键可探测存在性。** `scopes.id` 是全局唯一的文本路径。插入一个与他人作用域同名的 id 会得到唯一约束冲突，从而泄露对方存在该路径。 | 同上 `:63` | 加 `CHECK`：`id` 必须以 `owner_kind:owner_id/` 开头（全局作用域以 `global/` 开头），使不同属主的 id 空间不相交；仓储层由服务端生成路径，不接受客户端传入的完整 id。 | M1.0 |
| R3 | 高 | **RLS 谓词无法走索引。** `mantle_can_read` 是带 `SET search_path` 的 SQL 函数；带 `SET` 子句的 SQL 函数不会被规划器内联，因此策略在每行上调用函数，`owner_id` 上的索引用不上。模块 29 要求“索引以 `owner_id` 开头，与 RLS 谓词一致，租户过滤由索引支撑”，在 10 万条记忆/用户的规模下这会直接击穿召回 p95 < 80 ms 的目标。 | `0001_foundations.py:40` | 改成可内联的形式：去掉 `SET` 子句，函数体内全部使用带模式名的调用（`pg_catalog.current_setting`）；或者在策略中直接写 `owner_id = ANY (mantle_visible_owners())`，后者是 `STABLE` 函数，返回 `uuid[]`，每条语句只算一次。用 `EXPLAIN` 测试锁定计划：在 10 万行上，Alice 的查询必须走 `owner_id` 索引。 | M1.0 |
| R4 | 高 | **属主角色在 `FORCE RLS` 下看不到任何行。** 测试 `test_role_access_and_database_readiness` 已经证实 `mantle_owner` 查询 `scopes` 结果为空。后果：（a）任何数据迁移（回填、改格式）以 `mantle_owner` 运行会静默地只处理 0 行；（b）`pg_dump` 会设置 `row_security = off`，遇到会过滤行的表直接报错，备份无法进行；（c）M3 的 Octopus 导入需要批量写入。 | `migrations/rls.py`、`bootstrap.sh` | 新增 `mantle_maintenance` 角色，`BYPASSRLS`、`NOLOGIN`，只授予 `mantle_owner` 以 `SET ROLE` 使用；数据迁移在需要时 `SET LOCAL ROLE mantle_maintenance`，备份使用独立的 `mantle_backup` 登录角色（`BYPASSRLS`，只读）。迁移前置检查同时校验这两个角色的属性。补一个测试：数据迁移示例能更新所有租户的行；`pg_dump --schema-only` 和完整 dump 都能成功。 | M1.0 |
| R5 | 中 | **群组和全局数据无法写入。** 插入、更新、删除策略只允许 `owner_kind = 'user'` 且属主是当前用户。群组 `editor` 无法写群组作用域，管理员无法写全局设置。这是比设计更严的默认值，但 M1 的管理员功能（注册模式、邀请码、实例设置）立即需要全局写入。 | `migrations/rls.py:13-34` | 见决定 D1。推荐：群组写入在策略中检查 `mantle.group_write_ids`（由服务端根据 `group_members.role IN ('owner','editor')` 计算后设置）；全局写入不走租户表，管理员功能使用独立的 `admin` 模式和独立仓储，由网关的管理员依赖项授权。 | M1.0 |
| R6 | 高 | **每个事务新建一个数据库连接。** `_connect` 每次调用 `asyncpg.connect`，没有连接池，也没有应用生命周期管理。本机建连通常要几毫秒，带 TLS 时更多，与读 p95 < 50 ms 的目标直接冲突；高并发下还会耗尽 `max_connections`。 | `src/mantle/substrate/database.py:13-21` | 在 FastAPI lifespan 中创建 `asyncpg.Pool`（`min_size`/`max_size` 可配置，`statement_cache_size` 保持默认），注入到仓储；事务内仍用 `set_config(..., true)`，事务结束时设置自动失效，池化是安全的。为“连接归还池后租户设置不残留”补测试（现有 `test_tenant_settings_expire_at_the_transaction_boundary` 的池化版本）。 | M1.0 |
| R7 | 低 | 就绪检查以 `scopes` 表存在作为“已迁移”的判据，迁移只做到一半或落后于代码时仍会报告就绪。 | `database.py:33` | 比较 `alembic_version.version_num` 与代码内置的 head 版本（构建时写入常量）。 | M1.0 |
| R8 | 中 | 请求上下文用 `@app.middleware("http")`（Starlette `BaseHTTPMiddleware`）实现。它会给每个请求增加一层任务开销，对流式响应和 `contextvars` 传播有已知问题；M1 有 WebSocket，M2 有流式输出。 | `src/mantle/gateway/app.py:67` | 改写为纯 ASGI 中间件，同时处理 HTTP 和 WebSocket 的请求 id；把请求 id 放进 `contextvars`，供日志使用（见 R18）。 | M1.0 |
| R9 | 中 | `Idempotency-Key` 只被读取，不做去重。M1 的注册、登记令牌签发、邀请领取都是需要幂等的写操作。 | `app.py:71-72` | 新表 `idempotency_keys`（`owner_id` 或匿名指纹、键、请求哈希、响应、过期时间），按设计实现：同键同请求返回缓存响应，同键不同请求返回 `422`。 | M1 |
| R10 | 中 | **隔离注册表靠手工维护。** `TENANT_READS` 是测试文件中的字典，新仓储方法忘记登记就完全不受隔离套件覆盖，这正是“没有表能被遗忘”所要避免的情况。 | `tests/integration/test_tenant_isolation.py:20` | 在 `substrate` 中提供 `@tenant_query` 装饰器，注册到模块级注册表；测试从注册表生成参数；另加一个测试扫描所有 `Postgres*Repository` 的公开协程方法，未注册即失败（或显式标注 `@not_tenant_scoped(reason=...)`）。 | M1.0 |
| R11 | 中 | 基准没有触及数据库：只测两个不读数据的端点，生成的合成数据没有导入工具，CI 每次都没有基线，所以“回归超过 10% 即失败”在 CI 中从不生效；结果文件也没有作为构建产物保存。 | `src/mantle/bench/`、`.github/workflows/mantle-ci.yml:39-42` | 增加 `mantle-bench load`（用 `COPY` 以 `mantle_maintenance` 导入 JSONL）；把 `GET /v1/scopes` 加入读基准；CI 上传结果为 artifact；夜间工作流在固定机器上维护基线（见 M1-24）。 | M1.0 / M1 |
| R12 | 低 | 13 个包的 `Protocol` 和 fake 是空壳，且 fake 显式继承 Protocol。交接稿要求每个包有“协议 + 内存实现 + 契约测试”，目前只有 `substrate` 和 `models` 做到了。 | `src/mantle/*/protocol.py` | 不必一次补齐。规定：一个包有了第一个真实方法时，必须同时提交 fake 和参数化的契约测试（`auth`、`fabric` 在 M1 第一批做到）。 | M1 |
| R13 | 低 | 设备模拟器使用 JSON 文本帧，没有身份校验，与 v4 协议（MessagePack、双向 TLS 或签名挑战）不一致。 | `sim/device.py` | M1-14 把模拟器升级为协议的参考客户端，与服务端共用帧定义。 | M1 |
| R14 | 低 | OpenCode Go 用量窗口的响应结构是 Mantle 自定的样本，README 已注明“M2 验收”。 | `sim/provider.py:102` | M2 用真实接口录制的样本替换。M1 不处理。 | M2 |
| R15 | 中 | CI 供应链卫生：Actions 没有固定到提交 SHA；`actions/checkout@v4`、`setup-uv@v6` 运行在已弃用的 Node 20 上；没有 CodeQL、依赖漏洞审计、密钥扫描和覆盖率；基础镜像没有固定摘要。交接稿的质量门槛包含 CodeQL。 | `.github/workflows/mantle-ci.yml`、`Dockerfile`、`compose.yaml` | Actions 固定 SHA 并升级到支持 Node 24 的版本；新增 CodeQL 工作流、`pip-audit`（或 `uv` 的审计）、gitleaks；`pytest --cov` 报告覆盖率（先只报告不设门槛）；镜像固定摘要，由 Dependabot/Renovate 更新。 | M1.0 |
| R16 | 低 | 两个弃用警告：`testcontainers.postgres` 应改为 `testcontainers.community.postgres`；Starlette 提示 TestClient 改用 `httpx2`。 | `tests/integration/conftest.py:59`、CI 日志 | 跟随依赖升级处理；在 pytest 配置里把弃用警告设为错误前先清理掉这两个。 | M1.0 |
| R17 | 低 | 角色名 `mantle_app`、`mantle_owner` 硬编码在引导脚本、迁移、仓储和就绪检查四处。 | 多处 | 集中为 `core` 中的常量；暂不做成可配置项（多实例共享一个 PostgreSQL 不是目标场景）。 | M1.0 |
| R18 | 中 | 没有结构化日志、指标和追踪。请求 id 只写进响应头，日志里没有。M1 起开始有安全审计需求（登录失败、锁定、令牌签发、设备撤销）。 | `src/mantle/gateway/app.py` | JSON 日志（`structlog` 或标准库 + JSON 格式化），每行带 `request_id`、`user_id`、`device_id`；Prometheus `/metrics`（仅本机或管理员可访问）；安全事件同时写入事件日志（见 M1-05）。日志过滤器统一屏蔽口令、令牌、Cookie、`Authorization` 头。 | M1.0 |
| R19 | 中 | **租户隔离依赖会话变量。** `mantle.user_id` 是应用角色自己可以设置的普通 GUC，任何一处 SQL 注入都能直接切换租户。这是该方案的固有代价。 | 设计层面 | 规定：仓储只用参数化查询；加一个测试或 ruff 自定义规则，禁止在 `execute`/`fetch*` 调用中使用 f-string 或 `%`/`+` 拼接 SQL；动态标识符只能经过白名单函数。 | M1.0 |
| R20 | 高 | **M1 规格过薄。** 三份规格各 3–4 条要点，没有数据表、端点清单、状态机、错误码、审计事件和测试矩阵，实现时会把设计决定推迟到写代码时临时做出。 | `docs/specs/0001–0003` | 按本文件第 5 节的内容扩写，每份规格单独评审后再写对应代码。 | M1.0 |
| R21 | 中 | `TenantContext` 只有 `user_id` 和 `group_ids`，没有主体类型（用户会话、个人令牌、设备、机器人运行）和授权来源；`group_ids` 由调用方传入，没有约定必须从 `group_members` 推导。 | `src/mantle/core/tenancy.py` | 扩展为 `Principal`（`kind`、`user_id`、`group_ids`、`group_write_ids`、`token_id`/`device_id`/`session_id`、`grants`、`step_up_at`），只能由 `auth` 的认证依赖项构造；`TenantContext` 从 `Principal` 派生。 | M1 |
| R22 | 中 | 配置中没有密钥管理。M1 需要口令 pepper、令牌 HMAC 密钥、设备 CA 私钥、会话签名或加密密钥，且设计要求 pepper 不进数据库。 | `src/mantle/core/settings.py` | 新增 `MANTLE_SECRETS_DIR`，每个密钥一个文件（Compose 用 `secrets:` 挂载，权限 0400），启动时校验存在性和长度；提供 `mantle-admin init-secrets` 生成；`Settings` 中密钥一律为 `SecretStr`。 | M1 |
| R23 | 低 | `uvicorn.run` 没有配置 `proxy_headers` 和 `forwarded_allow_ips`。M1 的按 IP 限速、新登录位置提醒都需要真实客户端地址；如果放在反向代理后面，当前取到的是代理地址。 | `app.py:146-148` | 配置项 `MANTLE_TRUSTED_PROXIES`，只信任列出的代理的 `X-Forwarded-For`。 | M1 |

### 1.4 已修复的问题（M1.0 第一批）

以下问题已在本文件所在的 PR 中修复，CI 全部通过（31 个单元测试、16 个 PostgreSQL 集成测试，此前为 27 和 9）。迁移 0001 按第 8 节的建议直接修改，没有叠加新迁移；已有开发库需要 `docker compose down --volumes` 后重建，`.env` 需要新增 `MANTLE_BACKUP_PASSWORD`。

| ID | 修复 | 证明它的测试 |
| --- | --- | --- |
| R1 | `scopes.parent_id` 改为包含 `owner_kind`、`owner_id` 的复合外键；目录测试拒绝任何指向租户表却不含 `owner_id` 的外键 | `test_scopes_cannot_attach_to_or_probe_other_tenants`、`test_catalog_forces_isolation_on_all_application_tables` |
| R2 | 作用域 id 必须以属主开头（`user:<id>`、`group:<id>`、`global:<零 UUID>`） | 同上：占用他人 id 与不存在的 id 得到同一种错误 |
| R3 | `mantle_can_read` 改为可内联的 SQL 函数，每个分支都比较 `owner_id`；全局行使用零 UUID 作为属主（新约束 `<表>_global_owner_check`） | `test_tenant_filter_uses_the_owner_index`（2 万行他人数据下计划走 `owner_id` 索引）、目录测试检查函数可内联 |
| R4 | 新增 `mantle_maintenance`（不可登录、绕过 RLS、只能由 `mantle_owner` 切换）和 `mantle_backup`（只读、绕过 RLS）；数据迁移使用 `migrations.rls.maintenance()` | `test_maintenance_and_backup_roles_reach_every_tenant` |
| R6 | `asyncpg` 连接池由网关 lifespan 管理，数据库不可用时服务照常启动、就绪检查重试；每条新连接校验自己是 `mantle_app` | `test_pooled_connections_do_not_keep_tenant_settings`、`test_role_access_and_database_readiness` |
| R7 | 就绪检查比较 `alembic_version` 与 `mantle.core.roles.SCHEMA_HEAD`，落后时报告 `migrations` | `test_readiness_requires_the_expected_schema_head`、`test_schema_head_matches_the_latest_migration` |
| R8 | 请求 id 与兜底错误改为纯 ASGI 中间件，覆盖 WebSocket；请求 id 写入 `contextvars` 和每行服务端日志 | `test_request_id_is_set_for_websocket_connections` 与原有网关测试 |
| R10 | `@tenant_query` 注册表：公开的 PostgreSQL 仓储方法未注册、或注册的查询没有跨租户用例时测试失败 | `test_every_postgres_repository_method_is_registered_and_covered` |
| R16 | 改用 `testcontainers.community.postgres`（Starlette 的 `httpx` 弃用警告来自依赖本身，随依赖升级处理） | CI 日志中该警告消失 |
| R17 | 角色名与迁移版本集中在 `mantle.core.roles` | — |
| R19 | 静态检查拒绝用 f-string、`+`、`%`、`.format` 拼接的 SQL | `test_application_queries_are_parameterized` |

仍未处理、留在 M1.0 的：R5（等待决定 D1）、R11（基准接入数据库）、R15（Actions 固定 SHA、CodeQL、依赖审计，需要能访问这些仓库来核对提交号）、R18 的 JSON 日志与指标（请求 id 部分已完成）、R20（扩写规格）。

### 1.5 值得保留的做法

这些做法在 M1 中应当继续，并写进贡献约定：

- **失败时关闭**：`mantle_can_read` 在没有 `mantle.user_id` 时对所有行返回 `false`；仓储在没有上下文时不建立连接；就绪检查同时核对角色身份和 `rolbypassrls`。
- **迁移自检**：0001 在执行任何 DDL 之前检查 PostgreSQL 版本、当前角色和应用角色的权限属性。
- **写入策略分离**：SELECT、INSERT、UPDATE、DELETE 各自一条策略，`WITH CHECK` 限制写入的属主。比交接稿的单条策略更严，方向正确（R5 只是补上群组写入）。
- **错误不泄露内部信息**：未处理异常只返回通用信封，日志只记异常类型和请求 id；配置错误不回显连接串中的口令（有测试覆盖）。
- **离线测试**：模型网关录制回放、供应商和设备模拟器，CI 从不访问外网。
- **基准工具的输入校验**：只接受回环地址，预算文件格式严格校验。

---

## 2. 下一阶段：M1 账户与设备

### 2.1 目标

M1 结束时，一个新实例可以完成：首位管理员注册 → 管理员设置注册模式并发放邀请码 → 第二个用户注册并开启 TOTP → 两个用户各自用令牌登记设备，设备以双向 TLS 保持连接并上报库存 → Alice 邀请 Bob 使用她的一台设备，Bob 只能看到被授予的权限范围 → Alice 撤销授权或撤销设备，连接立即断开、重连失败。整个过程中，任何一方都看不到对方未共享的数据。

这对应端到端旅程 1 的前半段（注册、令牌登记设备）和旅程 4 的前半段（邀请、撤销）；在设备上实际运行任务属于 M5/M6。

### 2.2 范围

**包含：**

1. 模块 26：注册（三种注册模式、邮件验证或管理员审批）、滑块挑战与邮件替代入口、Argon2id + pepper、泄露口令拦截、登录限速与锁定、TOTP、通行密钥、恢复码、服务端会话、CSRF、二次确认、会话列表与撤销、密码重置、个人访问令牌（含授权范围）、新登录提醒（M1 只做收件箱事件和邮件，不做推送渠道）。
2. 设备：登记令牌、`/v1/devices/enroll`、设备 CA 与 90 天证书、自动续期、撤销与吊销检查、库存采集与刷新、能力广告的最小推导（只从库存推导，不做调度）。
3. 设备协议 v4 核心：握手、身份认证、库存、心跳、在线状态、版本协商、撤销断开、服务端主动关闭码。
4. 设备私有与邀请：邀请码（权限、有效期、使用次数、需确认）、领取、拥有者确认、授权、撤销、宽限期、双方可见的审计事件。
5. 管理员：用户的创建、停用、重置、删除（软删除 + 宽限期）；注册模式；邀请码；全局二次验证要求；健康检查。管理员不能读取用户数据或设备。
6. 平台基础：连接池、纯 ASGI 中间件、幂等键、结构化日志与指标、事件日志（`events` 表与 outbox 的最小实现，只覆盖本阶段的事件）、密钥管理。
7. 客户端：`device/` 设备客户端与 `mantle` CLI 的设备子命令；`clients/web/` 最小 Web 界面（见 D5）。

**不包含**（留给后续里程碑）：模型、机器人、对话（M2）；记忆与导入（M3）；工作区布局与文件（M4）；调度与触发器（M5）；中继、离线同步、访客沙箱的系统级隔离（M6）；单点登录、插件令牌、代理会话令牌的签发（M7，M1 只建表和验证接口的骨架）；中文分词器选择（M2）。

---

## 3. M1.0 硬化（开工前完成）

这些工作不新增功能，但会改变后续每个功能的写法，所以放在最前面，尽量在一周内合并完。每项一个 PR，每个 PR 附带证明问题存在的失败测试。

本轮在 PR #1 基础上加入就绪退避、属主类型、`0002` 升级与群组策略、密钥初始化、主体依赖、日志与指标、可信代理和 CI 加固。对应编号及本地验收结果维护在[下一阶段计划](next-phase-plan.md#0-当前状态)。M1-05 的事件实现在阶段 A 进行，其迁移顺序按新计划。

| 编号 | 内容 | 关闭的问题 | 验收 |
| --- | --- | --- | --- |
| M1-01 | 迁移 0002：`mantle_can_read` 改为可内联形式或 `mantle_visible_owners()`；`scopes` 加复合外键与 id 前缀约束；迁移辅助函数增加 `tenant_fk()`；目录测试检查外键包含 `owner_id`、检查策略谓词可内联 | R1 R2 R3 | 新测试：跨租户 `parent_id` 插入被拒；同名 id 在不同属主下不冲突；10 万行 `EXPLAIN` 使用 `owner_id` 索引 |
| M1-02 | `mantle_maintenance`（`BYPASSRLS NOLOGIN`）与 `mantle_backup` 角色；引导脚本与迁移前置检查更新；数据迁移的 `maintenance()` 上下文管理器 | R4 | 示例数据迁移能更新所有租户的行；`pg_dump` 成功；应用角色无法 `SET ROLE mantle_maintenance` |
| M1-03 | `asyncpg` 连接池接入 lifespan；仓储依赖注入；就绪检查比较迁移 head；角色名集中为常量 | R6 R7 R17 | 池化下租户设置不残留；读基准在池化后下降；迁移落后时 `/v1/ready` 返回 503 并指明 `migrations` |
| M1-04 | 纯 ASGI 请求上下文中间件（HTTP 与 WebSocket）；请求 id 入 `contextvars`；JSON 日志与敏感字段过滤；`/metrics` | R8 R18 | 日志每行带 `request_id`；口令、令牌、Cookie 不出现在任何日志（用夹具扫描测试日志输出） |
| M1-05 | 迁移 0003：`events` 分区表（只建当前月和下月分区，并由 worker 每月创建下一个）、`event_cursors`；`substrate` 中的 `append_event()`；事件类型注册表 | 为审计和 WebSocket 推送打基础 | 事件与业务写入在同一事务；事务回滚则事件不存在 |
| M1-06 | `@tenant_query` 注册表与自动发现测试；SQL 拼接检查 | R10 R19 | 新增一个未注册的仓储方法会让测试失败；f-string SQL 会让检查失败 |
| M1-07 | CI 加固：Actions 固定 SHA 并升级；CodeQL；依赖审计；gitleaks；覆盖率报告；镜像固定摘要；清理弃用警告并把 `DeprecationWarning` 设为错误 | R15 R16 | 工作流全绿；故意引入一个已知漏洞版本的依赖会失败 |
| M1-08 | 扩写 `docs/specs/0001–0003`，新增 `0004-m1-admin.md` 和 `0005-m1-platform.md`（幂等、事件、密钥、日志） | R20 | 用户评审通过 |

---

## 4. 需要确认的决定

项目负责人于 2026-12-08 确认 D1、D2、D4、D6 均采用下表的推荐方案。D3、D5、D7、D8 保留到对应阶段确认。

每项给出推荐方案。确认后写入 `docs/specs/` 对应规格的“决定”一节。

| 编号 | 问题 | 推荐 | 备选 |
| --- | --- | --- | --- |
| D1 | 群组与全局数据如何写入（R5） | 群组：策略检查服务端计算的 `mantle.group_write_ids`；全局：不放在租户表中，实例设置放进 `admin` 模式，只有管理员仓储可写 | 群组写入全部通过 `SECURITY DEFINER` 函数；或 M1 暂不开放群组写入（M1 没有群组功能，可推迟到 M4） |
| D2 | 身份类表放在哪里。`users`、`login_sessions`、`credentials`、`slider_challenges`、限速计数等在登录前就要查询，没有租户上下文，不能套用 `public` 的“必须有 owner 列和 tenant 策略”的目录检查 | 新建 `auth` 模式：不启用租户 RLS，只授予应用角色所需的列和操作；只有 `mantle.auth` 的仓储可以引用 `auth.` 前缀（用测试扫描源码强制）；目录测试对 `public` 保持原规则，对 `auth` 使用显式白名单 | 放在 `public` 并为每张表写“本人可见”策略，登录前查询通过 `SECURITY DEFINER` 函数完成（更严，但函数数量多、维护成本高） |
| D3 | 双向 TLS 在哪里终止 | 设备连接走独立端口，由 Mantle 进程直接终止 TLS 并校验客户端证书（uvicorn `ssl_cert_reqs=CERT_REQUIRED` + 实例设备 CA）；浏览器流量照常经反向代理。另实现设计中的“签名挑战”作为代理终止 TLS 时的后备 | 反向代理终止 mTLS 并以头部转发证书（Caddy/nginx）；需要严格限制可信代理，配置更脆弱 |
| D4 | 邮件发送 | SMTP 配置可选；未配置时注册改为管理员审批、密码重置改为管理员发放一次性重置链接，界面明确提示；开发环境用 Mailpit 容器 | 必须配置 SMTP 才能开放注册 |
| D5 | M1 的 Web 界面做到什么程度 | 在 `clients/web/` 建 React + TypeScript + Vite 工程，只做认证（注册、滑块、登录、二次验证、重置）、账户安全（会话、凭证、令牌）、设备（列表、登记、详情、邀请、授权）、管理员页面；视觉沿用原型，布局系统留到 M4。OpenAPI 生成 TypeScript 客户端 | M1 只做 API 与 CLI，Web 全部推迟到 M4（退出门槛仍可达成，但注册滑块没有真实界面可测） |
| D6 | 限速与锁定计数放在哪里 | PostgreSQL：`auth.rate_buckets`（键、窗口开始、计数），`INSERT … ON CONFLICT` 原子递增；单进程内再加一层内存令牌桶削峰。不引入 Redis（模块 29 的约定） | 仅内存（多进程部署时失效） |
| D7 | 设备客户端形态 | Python，放在本仓库 `device/` 下作为独立的可安装包 `mantle-device`（同一 uv 工作区或独立 `pyproject.toml`），先用 `uv tool install` 分发，打包成单文件可执行程序推迟到 M6；私钥存系统密钥库（`keyring`），不可用时存 0600 文件并警告 | 独立仓库 |
| D8 | 设备 CA | 实例首次启动时由 `mantle-admin init-secrets` 生成 Ed25519 CA 密钥与自签证书，存放在密钥目录；设备证书 90 天，剩余三分之一寿命时续期；吊销以数据库中的 `revoked_at` 为准，服务端内存缓存，在每次握手和每 60 秒检查一次已连接设备 | 引入外部 CA（如 step-ca），部署更复杂 |

---

## 5. 设计细化

本节是扩写 M1 规格的提纲和约束。表结构以 [`database-schema.md`](../mantle/design/database-schema.md) 的 0002/0003 为起点，下列为需要的改动。

### 5.1 数据表（迁移 0004–0007）

| 迁移 | 表 | 模式 | 相对交接稿的改动 |
| --- | --- | --- | --- |
| 0004 身份 | `users` | `auth` | 加 `deleted_at`、`approved_at`（管理员审批模式）、`password_params`（记录 Argon2 参数，便于登录时升级）；`username` 约束 3–32 字符、`citext` |
| | `login_sessions` | `auth` | 加 `csrf_secret_hash`、`created_ip`、`last_ip`、`absolute_expires_at`（30 天）与 `idle_expires_at`（14 天）分开 |
| | `credentials` | `auth` | `secret_enc` 用实例密钥加密（AES-GCM，密钥在密钥目录）；通行密钥存 `credential_id`、`public_key`、`sign_count`、`transports` |
| | `email_verifications`、`password_resets` | `auth` | 新增：令牌哈希、用途、过期、已用时间；30 分钟有效、单次使用 |
| | `slider_challenges` | `auth` | 加 `trace_verdict`（记录判定原因，便于调参，不存原始轨迹超过 24 小时） |
| | `rate_buckets` | `auth` | 新增（D6） |
| | `invite_codes` | `admin` | 新增：管理员发放的注册邀请码（区别于设备邀请） |
| | `instance_settings` | `admin` | 新增：注册模式、二次验证要求、SMTP 是否启用等，键值 + 版本号 |
| 0005 令牌 | `access_tokens`、`grants` | `public` | 保持租户表（属主是用户），`prefix` 唯一，`secret_hash` 为 HMAC-SHA256（密钥在密钥目录），`last_used_at` 异步批量更新，避免每次请求写库 |
| 0006 设备 | `devices`、`device_enrollment_tokens`、`capability_ads`、`device_invitations`、`device_grants` | `public` | `device_enrollment_tokens` 补 `owner_kind`；所有指向 `devices` 的外键使用 `(device_id, owner_id)` 复合外键（R1）；`devices` 加 `public_key`、`cert_serial`、`last_inventory_at`、`inventory_hash`；`device_grants` 的访客策略按交接稿，另加 `grantee_id` 可读的 `FOR SELECT` 策略 |
| 0007 平台 | `idempotency_keys` | `public` | 新增（R9）；匿名请求（注册）以客户端指纹 + 键作为作用域 |

`device_links` 属于 M6（中继），M1 不建。

### 5.2 端点

以 [`api-reference.md`](../mantle/design/api-reference.md) 的“Auth and account”“Devices”和“Admin”三组为准，M1 全部实现，另加：

- `GET /v1/auth/config`：返回注册模式、是否需要滑块、是否启用邮件、可用的二次验证方式，供 Web 和 CLI 决定流程。
- `POST /v1/auth/slider/{id}/email-fallback`：滑块的无障碍替代入口。
- `GET /v1/devices/{id}/inventory`、`GET /v1/devices/{id}/events`：设备详情页需要。
- `POST /v1/devices/{id}/renew` 由设备以双向 TLS 调用（或经协议内的续期帧，二选一，见 5.4）。

所有标注 ↑ 的端点（新建令牌、登记令牌、邀请、凭证变更、改密码或邮箱、删除）在最近一次二次验证超过 10 分钟时返回 `401 step_up_required`。所有写端点接受 `Idempotency-Key`。所有列表端点使用键集分页。

### 5.3 状态机

规格中每个状态机都要画出来，并为每个转换列出触发者、前置条件、产生的事件和错误码。

- **用户**：`pending_verification` → `pending_approval`（可选）→ `active` ⇄ `suspended` → `deleted`（宽限期后硬删除）。
- **会话**：`active` →（闲置 14 天或绝对 30 天）`expired`；`active` →（用户、管理员或改密码）`revoked`；登录和权限变化时轮换 id。
- **登记令牌**：`issued` →（15 分钟到 24 小时）`expired`；`issued` →（设备登记成功，同一事务内）`consumed`；`issued` →（用户）`revoked`。
- **设备**：`enrolled` → `online` ⇄ `offline` → `revoked`；证书 `valid` →（剩余三分之一寿命）`renewing` → `valid`；吊销是终态。
- **设备邀请**：`open` →（领取）`pending_confirmation`（需确认时）→ `accepted` / `refused`；`open` →（到期或次数用尽）`closed`；拥有者随时 `cancelled`。
- **授权**：`active` →（到期）`expired`；`active` →（拥有者撤销）`revoking`（宽限期 `grace_seconds` 内只允许收尾，不接受新操作）→ `revoked`。

### 5.4 设备协议 v4 核心

帧定义放在 `src/mantle/fabric/protocol_v4.py`，服务端、模拟器和设备客户端共用同一份 Pydantic 模型，以 MessagePack 编码（`msgpack`），每帧 `{"t": 类型, "id": 帧序号, "p": 负载}`。

| 方向 | 帧 | 内容 |
| --- | --- | --- |
| 设备→服务端 | `hello` | 支持的协议版本范围、功能标志、客户端版本 |
| 服务端→设备 | `welcome` | 选定版本、启用的功能、心跳间隔（默认 25 秒）、服务端时间 |
| 设备→服务端 | `auth_proof` | 仅在“签名挑战”模式下：对服务端随机数和会话参数的 Ed25519 签名 |
| 设备→服务端 | `inventory` | 完整库存（首次和启动时）或差量（每日刷新），带 `inventory_hash` |
| 双向 | `ping` / `pong` | 心跳；连续 3 次未收到即判定离线 |
| 服务端→设备 | `renew_required` | 证书需要续期 |
| 服务端→设备 | `revoked` | 设备被撤销；随后以关闭码 4401 断开 |
| 服务端→设备 | `error` | 机器可读的错误码，与 HTTP 错误码同一枚举 |

关闭码：4400 帧格式错误、4401 身份无效或已撤销、4406 协议版本不兼容、4408 心跳超时、4429 重连过于频繁。服务端以设备证书的序列号和公钥绑定连接与设备，同一设备的新连接会让旧连接以 4409 关闭。连接状态变化写入 `devices.status` 并产生 `device.online` / `device.unreachable` 事件。

### 5.5 安全细节

- **口令**：Argon2id（`argon2-cffi`），起始参数为 64 MB、3 次迭代、1 条并行通道，部署后以 250 ms 为目标调参；pepper 以 HMAC 预处理后再进 Argon2；参数变化时在下次登录升级哈希。泄露口令列表随代码打包（前 10 万条常见口令的 SHA-1 前缀集合），离线检查。
- **校验放到线程池**：Argon2 在 `asyncio.to_thread` 中运行，并用信号量限制并发，防止登录洪泛占满事件循环。
- **用户名枚举**：注册、登录、重置的响应在“用户不存在”和“口令错误”时内容与耗时一致（不存在时也计算一次假哈希）。
- **限速**：按账户和按 IP 两个维度，递增延迟；10 次失败锁定 15 分钟并发邮件；滑块在 3 次失败后或陌生浏览器时出现。
- **会话**：`__Host-mantle_session`，`HttpOnly; Secure; SameSite=Lax; Path=/`；数据库只存会话 id 的哈希；CSRF 使用会话绑定的令牌，写请求必须带 `X-CSRF-Token`；WebSocket 校验 `Origin`。
- **个人访问令牌**：`mtl_pat_` + 前缀（8 字符，用于查找和展示）+ 密文（32 字节随机数，Base32），只显示一次；授权以 `scope_pattern` + `ops` 表示，网关的权限依赖项统一检查。
- **审计事件**：`user.registered`、`login.succeeded`、`login.failed`、`account.locked`、`session.revoked`、`credential.added`、`credential.removed`、`token.created`、`token.revoked`、`device.enrolled`、`device.revoked`、`invitation.created`、`invitation.redeemed`、`grant.created`、`grant.revoked`、`access.denied`。事件只记录标识和元数据，不记录口令、令牌、验证码。

### 5.6 设备客户端与 CLI

```
device/
  pyproject.toml          # 包名 mantle-device，入口 mantle
  src/mantle_device/
    cli.py                # mantle device enroll|status|inventory|run|revoke-local
    keystore.py           # keyring，后备为 0600 文件
    inventory/            # linux.py、macos.py、windows.py、gpu.py、agents.py
    connection.py         # v4 客户端：TLS、重连（指数退避加抖动）、心跳、续期
  tests/
```

- `mantle device enroll --server URL --token TOKEN`：先显示将要上报的库存，允许用 `--exclude` 关闭类别，确认后提交。
- 库存只采集交接稿列出的类别；采集函数全部可在测试中用夹具输出替换（`/proc`、`nvidia-smi`、`system_profiler`、WMI 的样本放在 `device/tests/fixtures/`）。
- `mantle device run` 作为前台进程运行；M1 提供 systemd unit、launchd plist 和 Windows 计划任务的示例文件，不做安装器。
- 设备客户端不得导入 `mantle`（服务端）包，只共享 `mantle.fabric.protocol_v4` 中的帧定义。做法是把帧定义拆成一个很小的独立包 `mantle-protocol`，两边都依赖它；import-linter 增加对应契约。

---

## 6. 工作分解

按依赖顺序排列。每项一个或几个 PR，每个 PR 都要满足第 9 节的完成定义。编号接续第 3 节。

### 阶段 A：身份（依赖 M1.0）

| 编号 | 内容 | 验收 |
| --- | --- | --- |
| M1-09 | 密钥目录与 `mantle-admin init-secrets`；`Settings` 扩展；Compose `secrets:` | 缺少或过短的密钥导致启动失败，错误信息不包含密钥内容 |
| M1-10 | 迁移 0004（`auth`、`admin` 模式）；`auth` 仓储与 fake；契约测试；`auth.` 前缀使用范围检查 | 目录测试对两种模式分别生效 |
| M1-11 | `Principal` 与认证依赖项（会话 Cookie、个人令牌两种来源）；`TenantContext` 改为由 `Principal` 派生；群组 id 从 `group_members` 推导 | 伪造的 `group_ids` 无法通过任何公开接口传入 |
| M1-12 | 注册、首位管理员（事务内判定，并发安全）、注册模式、邀请码、邮件验证或管理员审批 | 两个并发注册只有一个成为管理员；验证码过期和重复使用被拒 |
| M1-13 | 滑块挑战：图片生成（Pillow）、一次性、绑定浏览器会话、轨迹判定、邮件替代入口 | 重放、直线匀速轨迹、超时提交、跨会话提交均被拒；真人样本轨迹被接受（样本集放在测试夹具中） |
| M1-14 | 登录、限速、锁定、会话、CSRF、会话列表与撤销、退出所有会话 | 第 7.2 节的账户与会话测试全部通过 |
| M1-15 | TOTP、通行密钥（`webauthn` 库）、恢复码、二次确认（step-up） | 管理员要求二次验证时，未配置的账户登录后只能进入配置流程 |
| M1-16 | 密码重置（含二次验证账户需恢复码）、改邮箱、改密码（使其他会话失效） | 重置后所有会话失效 |
| M1-17 | 个人访问令牌与授权；权限依赖项 | 授权外的范围和操作返回 `403 scope_forbidden` |

### 阶段 B：设备（依赖 A 的 M1-11）

| 编号 | 内容 | 验收 |
| --- | --- | --- |
| M1-18 | `mantle-protocol` 包与 v4 帧定义；设备模拟器改写为参考实现 | 模拟器与服务端共用帧定义，往返编码有属性测试 |
| M1-19 | 设备 CA、证书签发与续期；迁移 0006 | 证书链校验；过期和吊销证书被拒 |
| M1-20 | 登记令牌签发（step-up）、`/v1/devices/enroll`、新设备通知事件 | 令牌单次使用、过期、重放、越权签发全部被拒 |
| M1-21 | v4 服务端：独立 TLS 端口、握手、心跳、在线状态、撤销断开、签名挑战后备 | 第 7.3 节的协议测试全部通过 |
| M1-22 | 设备列表、详情、库存、事件端点；能力广告的最小推导 | 访客只能看到被授权的设备；没有 `device.view` 权限时连设备行也不可见，有该权限时只能看到设备名称、状态和库存，看不到拥有者的其他设备和数据 |
| M1-23 | 设备邀请、领取、确认、授权、撤销、宽限期；双方审计事件 | 第 7.4 节的邀请测试全部通过 |
| M1-24 | `device/` 客户端与 CLI：密钥、库存（三个平台）、登记、连接 | 在 Linux、macOS、Windows 三台真实机器上登记并保持 24 小时在线 |

### 阶段 C：管理员与客户端（可与 B 并行）

| 编号 | 内容 | 验收 |
| --- | --- | --- |
| M1-25 | 管理员 API：用户生命周期、注册模式、邀请码、二次验证要求、实例健康 | 管理员调用任何用户数据或设备端点都返回 `403`（测试遍历全部路由） |
| M1-26 | `clients/web/` 工程、OpenAPI 生成的 TS 客户端、认证页面 | Playwright：注册（含滑块）→ 验证 → 登录 → 开启 TOTP |
| M1-27 | Web 设备页面：列表、登记弹窗（命令、二维码）、详情、邀请弹窗、授权管理；管理员页面 | Playwright：登记一台模拟设备 → 邀请第二个用户 → 撤销 |
| M1-28 | 基准扩展：`mantle-bench load`；读写端点基准（`/v1/me`、`/v1/devices`、`/v1/scopes`、创建令牌）；1,000 个模拟设备并发连接的心跳基准；夜间基准工作流与基线 | 第 9 节的性能目标全部达标 |

### 建议节奏

M1.0 约 1 周；阶段 A 约 2–3 周；阶段 B 约 2–3 周（与 A 后半段重叠）；阶段 C 与 B 并行约 2 周；三台真机验证与修复 1 周。合计约 6–8 周，单人全职、按小 PR 推进。这是粗估，以第一个阶段的实际速度修正。

---

## 7. 测试计划

### 7.1 隔离

- 所有新租户表自动纳入目录测试；`auth` 和 `admin` 模式用白名单。
- 所有新仓储方法通过 `@tenant_query` 进入跨用户测试（M1-06）。
- 新增 API 级跨租户模糊测试：对每个带路径参数 `{id}` 的端点，用另一个用户的真实 id 访问，必须返回 `404 not_found`（而不是 `403`，以免泄露存在性）。
- 新增“管理员看不到用户数据”测试（M1-25）。

### 7.2 账户与会话（模块 30 覆盖表对应行）

滑块重放与脚本拖动被拒；暴力破解限速与锁定；会话固定、CSRF、Cookie 属性；二次确认的执行；令牌过期与撤销；用户名枚举的响应一致性（内容与耗时，耗时差用统计检验，阈值宽松以免抖动）；首位管理员的并发竞争；口令哈希升级。

### 7.3 设备协议与登记

令牌单次使用与过期；登记重放；三个平台的库存解析（夹具）；证书续期与吊销；错误身份、无效证书、撤销后重连；心跳超时判定离线；同一设备双连接；版本不兼容；1,000 个模拟设备并发（基准）。

### 7.4 设备共享

邀请的权限矩阵（每种权限允许和拒绝的操作）；邀请码过期、单次使用、领取限速；确认前访问被拒；撤销后新操作被拒、订阅被终止；宽限期内只允许收尾。

### 7.5 端到端

Playwright 两条旅程（对应旅程 1 和旅程 4 的 M1 部分），在 CI 中以设备模拟器运行；三台真机的验证作为发布前的手工检查，结果记录在 `docs/development/m1-device-lab.md`。

### 7.6 CI 时间预算

每个 PR 的 CI 保持在 15 分钟以内。Playwright 只跑冒烟用例，完整旅程和 1,000 设备基准放到夜间工作流。

---

## 8. 风险

| 风险 | 影响 | 缓解 |
| --- | --- | --- |
| 双向 TLS 在用户的反向代理、NAS 或内网穿透工具后面不可用 | 设备无法连接 | 签名挑战后备模式与双向 TLS 同时交付并同样测试（D3） |
| 滑块判定误伤真人或被脚本绕过 | 注册受阻或防护失效 | 判定原因记录（`trace_verdict`），阈值可配置；邮件替代入口；真正的防护依靠限速与锁定 |
| Windows 与 macOS 库存采集差异大 | 设备客户端拖延 | 采集按类别独立、单类失败不影响登记；先保证系统、CPU、内存、GPU 四类 |
| RLS 改造（R1–R3）影响已有测试 | M1.0 延期 | 0001 尚未在任何生产环境运行，可以直接修改 0001 而不是叠加 0002（推荐，见下） |
| 规格扩写占用时间 | 编码开始晚 | 规格与 M1.0 并行；每份规格评审后即可开工对应阶段 |

关于 0001：目前没有任何部署依赖它，M1-01 和 M1-02 可以直接修改 0001，而不是新增迁移。这样迁移历史更干净。前提是在合并前确认没有人在用旧版 0001 建出的数据库；若已有开发库，`docker compose down --volumes` 重建即可。

---

## 9. M1 完成定义与退出门槛

### 每个 PR

- 行为有测试；单元、契约、集成、隔离、API 契约全部通过。
- 新表启用并强制 RLS（或在 `auth`/`admin` 白名单中有说明）；新外键包含 `owner_id`；新仓储方法已注册。
- import-linter 通过，没有新增越界导入。
- 日志、事件、错误响应中没有口令、令牌、验证码、Cookie。
- 规格如有偏离已同步更新。
- 基准在预算内。

### 退出门槛（逐项勾选）

已通过平台层的 PostgreSQL 迁移和隔离套件。身份 API 的端到端隔离、规格评审、托管 CI 和设备验收仍是退出条件。

- [ ] R1–R23 中标注 M1.0 和 M1 的问题全部关闭，或在本文件中写明推迟原因。
- [ ] 五份 M1 规格评审通过，状态改为“已批准”。
- [ ] 三台真实设备（Linux、macOS、Windows 各一台，其中一台带 NVIDIA GPU）通过令牌登记，库存正确，连续在线 24 小时，证书续期在测试中以缩短的寿命验证通过。
- [ ] 撤销一台设备后，其连接在 5 秒内断开，重连被拒。
- [ ] 两个用户互相看不到对方的设备；邀请后访客只获得授权范围内的能力；撤销后立即失效。
- [ ] 隔离套件全绿，覆盖所有新表与仓储方法；API 跨租户模糊测试全绿。
- [ ] 模块 29 目标：API 读 p95 < 50 ms、写 p95 < 100 ms（参考硬件，排除 Argon2 本身）；1,000 个模拟设备连接下心跳处理不丢失，服务端空闲内存 < 500 MB；设备客户端空闲 < 50 MB 内存、< 1% CPU。
- [ ] Playwright 旅程（注册 → 登录 → 二次验证 → 登记 → 邀请 → 撤销）在 CI 中通过。
- [ ] CodeQL、依赖审计、密钥扫描无未处理的高危项。

---

## 附录 A：评审依据的文件

`src/mantle/core/*`、`src/mantle/substrate/*`、`src/mantle/gateway/*`、`src/mantle/models/*`、`src/mantle/bench/*`、`src/mantle/ops/worker.py`、13 个占位包的 `protocol.py`/`fakes.py`；`migrations/env.py`、`migrations/rls.py`、`migrations/bootstrap.sh`、`migrations/versions/0001_foundations.py`；`sim/device.py`、`sim/provider.py`；`tests/unit/*`、`tests/integration/*`；`.github/workflows/mantle-ci.yml`、`Dockerfile`、`compose.yaml`、`pyproject.toml`、`bench/budgets.json`；`docs/specs/0001–0003`；CI 运行 48041888636 的日志。

## 附录 B：交接稿中与 M1 相关的章节

- 模块 26（账户、会话与设备登记）：[`technical-design.md`](../mantle/design/technical-design.md#module-26-accounts-sessions-and-device-enrollment)
- 设备邀请共享：[`technical-design.md`](../mantle/design/technical-design.md#device-sharing-by-invitation)
- 安全与权限模型：[`architecture.md`](../mantle/architecture.md#7-security-and-permission-model)
- 数据表 0002/0003：[`database-schema.md`](../mantle/design/database-schema.md)
- 端点、错误码、事件类型：[`api-reference.md`](../mantle/design/api-reference.md)
- 模块 29 性能目标与模块 30 测试策略：[`requirements.md`](../mantle/requirements.md)
