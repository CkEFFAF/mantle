# 下一阶段开发计划：完成 M1.0 硬化与 M1 身份模块

状态：待评审 · 编写日期：2026-12-08 · 基线：`main` 的 `7db734e`（合并 PR #1 之后）

本文件接续 [M1 开发文档](m1-accounts-and-devices.md)。那份文件给出了 M0 评审结论（R1–R23）、M1 的完整范围和 28 个工作项；本文件只讲**接下来要做的一段**：哪些问题还没解决、各自怎么解决、按什么顺序做、做到什么程度算完成。问题编号沿用 R1–R23，本轮新发现的问题编号为 N1–N9。

---

## 0. 当前状态

| 项目 | 状态 |
| --- | --- |
| M0 基础设施 | 完成，退出门槛满足 |
| M1.0 第一批（R1–R4、R6–R8、R10、R16、R17、R19） | 已合并（PR #1），CI：31 个单元测试、16 个 PostgreSQL 集成测试全部通过 |
| M1.0 本轮实现 | P-01 至 P-08 已提交实现供验收。P-08 的托管工作流与 Docker 开发栈待运行，各项结果见下表 |
| M1 规格 | P-09 已补齐阶段 A 草案 0001、0004、0005，待评审。0002、0003 留待阶段 B |
| 决定 | D1、D2、D4、D6 已确认。D3、D5、D7、D8 留到对应阶段 |

**下一阶段的定义**：完成 M1.0 剩余硬化，确认决定，扩写规格，然后实现 M1 的阶段 A（身份：账户、会话、二次验证、令牌）。设备（阶段 B）和 Web 界面（阶段 C）在下一份计划中展开，本文件只给出它们的前置条件。

**预计时长**：单人全职约 4 周（第 3 节）。

| 工作项 | 当前可验收内容 |
| --- | --- |
| P-01（N1） | 后台单次建池与退避、限时就绪检查。实库连通性恢复验证通过 |
| P-02（N2） | `Owner` 值对象及 fake 和 PostgreSQL 的三种属主契约 |
| P-03（R5、N8） | 迁移 `0002`、群组写授权、`admin` 存储和从 `0001` 升级测试。管理员业务仓储随 A-11 实现 |
| P-04（R22、N7） | 密钥初始化、启动校验、`doctor` 和 Compose 密钥挂载。设备 CA 随阶段 B 实现 |
| P-05（R21） | `Principal` 派生租户上下文及默认拒绝的网关依赖。真实会话来源随 A-05 实现 |
| P-06（R18） | JSON 日志、凭据过滤和独立指标监听。真实登录和锁定事件随 A-04 接入计数 |
| P-07（R23） | 可信 CIDR 和转发链解析，通过伪造头回归测试 |
| P-08（R15、N5、N6） | 固定 Actions 和镜像，配置 CodeQL、锁文件审计、Gitleaks 和 Dependabot。测试统一事件循环规则，弃用告警视为错误 |
| P-09（R20） | 0001、0004、0005 草案及决定记录，等待规格评审 |

---

## 1. 剩余问题与解决方案

优先级：**P0** 阻塞阶段 A，必须先做；**P1** 在阶段 A 期间完成；**P2** 可以推迟到阶段 B 或更晚，但要写明理由。

### 1.1 上一轮评审中尚未关闭的问题

| ID | 优先级 | 问题 | 解决方案 | 验收 |
| --- | --- | --- | --- | --- |
| R20 | P0 | M1 规格过薄，无法据此实现 | 扩写 `0001`（账户与会话）并新增 `0004-m1-admin.md`、`0005-m1-platform.md`；`0002`、`0003` 留到阶段 B 前扩写。每份规格包含：数据表（字段、约束、索引、属于哪个模式）、端点清单（方法、路径、请求与响应模型、错误码、是否需要二次确认、是否幂等）、状态机（状态、转换、触发者、事件）、审计事件、威胁与对策、测试矩阵、决定记录 | 用户评审后状态改为“已批准” |
| R5 | P0 | 群组和全局数据无法写入（写策略只允许个人属主） | 采用决定 D1 的推荐方案：① 全局数据不放在租户表中，实例设置、注册模式、邀请码放进新的 `admin` 模式，由只在管理员依赖项后面可用的仓储读写；② 群组写入在策略中检查新的会话变量 `mantle.group_write_ids`，其值由服务端从 `group_members.role IN ('owner','editor')` 计算。M1 没有群组功能，②只加策略和测试，不加端点 | 管理员能改实例设置；普通用户的应用连接无法写 `admin` 模式；`group_write_ids` 之外的群组行写入失败 |
| R21 | P0 | `TenantContext` 没有主体信息，`group_ids` 可由调用方任意传入 | 新增 `mantle.core.principal.Principal`（`kind`：`session` / `pat` / `device` / `agent`；`user_id`；`group_ids`；`group_write_ids`；`session_id` / `token_id` / `device_id`；`grants`；`step_up_at`；`is_admin`）。只有 `mantle.auth` 能构造它（构造函数接受一个模块私有的哨兵对象）；`TenantContext` 改为由 `Principal.tenant()` 派生。网关所有需要身份的端点依赖 `current_principal` | 测试：在 `mantle.auth` 之外构造 `Principal` 会抛错；伪造的群组 id 无法经任何端点传入 |
| R22 | P0 | 没有密钥管理（口令 pepper、令牌 HMAC 密钥、数据加密密钥、设备 CA） | `MANTLE_SECRETS_DIR` 下每个密钥一个文件：`password_pepper`、`token_hmac_key`、`data_key`（AES-256-GCM，加密 TOTP 种子等）、`device_ca.key` / `device_ca.crt`（阶段 B 使用）。`mantle-admin init-secrets` 生成缺失的密钥且不覆盖已有的；启动时校验存在、长度和权限（POSIX 上不得对组和其他用户可读）。Compose 用 `secrets:` 挂载。轮换：密钥文件可带版本后缀，旧版本只用于解密和校验 | 缺失、过短或权限过宽时启动失败，错误信息不含密钥内容 |
| R18 | P1 | 只有请求 id 日志，没有结构化日志和指标 | ① JSON 日志：标准库 `logging` 加一个 JSON 格式化器（不引入新依赖），字段为 `ts`、`level`、`logger`、`msg`、`request_id`、`user_id`、`device_id`；`MANTLE_LOG_FORMAT=json\|text`。② 统一的敏感字段过滤器：屏蔽 `password`、`token`、`secret`、`cookie`、`authorization`、`otp`、`code` 等键，以及形如 `mtl_pat_…` 的值。③ `/metrics`：Prometheus 文本格式，`prometheus-client` 依赖；只在 `MANTLE_METRICS_BIND` 指定的单独端口暴露，默认仅回环地址。首批指标：请求数与延迟直方图（按路由模板）、连接池使用、登录成功与失败、锁定次数 | 日志扫描测试：运行认证相关测试时捕获全部日志，断言不含任何测试口令、令牌和验证码 |
| R9 | P1 | `Idempotency-Key` 只读取不生效 | 表 `idempotency_keys`（`scope_key` = 已登录时为 `user:<id>`，匿名时为 `anon:<客户端指纹哈希>`；`key`；`request_hash`；`status_code`；`response`；`expires_at` 默认 24 小时）。中间件之后、路由之前由依赖项处理：同键同请求返回缓存响应并加 `Idempotent-Replayed: true`；同键不同请求返回 `422 validation_failed`；处理中的重复请求返回 `409`。只对声明为幂等的端点生效 | 并发两次相同注册请求只创建一个账户 |
| R11 | P1 | 基准不触及数据库；CI 没有基线 | ① `mantle-bench load`：以 `mantle_maintenance` 身份用 `COPY` 导入 `generate` 产生的 JSONL。② 读基准增加 `GET /v1/me`、`GET /v1/me/sessions`（阶段 A 完成后）和一个按租户列出作用域的内部端点；写基准增加 `POST /v1/tokens`。③ CI 上传 `bench-results.json` 为构建产物。④ 新增夜间工作流：在固定的自托管或固定规格的运行器上跑 `reference` 数据集，基线存为上次成功运行的产物，超出 10% 失败 | 夜间工作流至少连续 3 次稳定运行 |
| R15 | P1 | CI 供应链：Actions 未固定 SHA、运行在已弃用的 Node 20、无 CodeQL、无依赖审计、镜像未固定摘要 | ① 由你或有权限的会话查询 `actions/checkout`、`astral-sh/setup-uv`、`github/codeql-action` 当前支持 Node 24 的版本，把 `uses:` 改为 `owner/repo@<完整 40 位 SHA> # vX.Y.Z`；② 新增 `codeql.yml`（Python，`security-and-quality` 查询集，PR 和每周运行）；③ 依赖审计：`uvx pip-audit` 读取 `uv export --frozen` 的结果；④ gitleaks 扫描；⑤ Dockerfile 与 Compose 中的镜像加 `@sha256:` 摘要；⑥ `.github/dependabot.yml` 覆盖 `github-actions`、`pip`（uv）、`docker` 三类 | 引入一个已知漏洞版本的依赖时审计步骤失败 |
| R23 | P1 | 未配置可信代理，客户端 IP 不可信 | `MANTLE_TRUSTED_PROXIES`（CIDR 列表，默认空）。只有来自这些地址的请求才读取 `X-Forwarded-For` 的最右侧非可信地址作为客户端 IP；结果放进请求上下文，供限速和登录提醒使用。不使用 uvicorn 的 `--forwarded-allow-ips '*'` | 测试：非可信来源伪造的 `X-Forwarded-For` 被忽略 |
| R12 | P2 | 13 个包的协议和 fake 是空壳 | 规则不变：包有了第一个真实方法时，同时提交 fake 和参数化契约测试。阶段 A 中 `auth` 必须做到 | `auth` 的契约测试同时跑 fake 和 PostgreSQL 实现 |
| R13 | P2 | 设备模拟器使用 JSON 帧、没有身份校验 | 阶段 B 的 M1-18 处理 | — |
| R14 | P2 | OpenCode Go 用量样本是自定格式 | M2 用真实接口录制的样本替换 | — |

### 1.2 本轮新发现的问题

| ID | 优先级 | 问题 | 位置 | 解决方案 |
| --- | --- | --- | --- | --- |
| N1 | P0 | **数据库不可用时 `/v1/ready` 可能超过健康检查超时。** `DatabaseProvider.get()` 每次被调用都尝试建池，最长 5 秒；Compose 健康检查超时是 4 秒，未来的 Kubernetes 探针通常 1 秒。数据库宕机期间，每次探针都会卡住并占用一个协程。 | `src/mantle/gateway/readiness.py:39-55` | 失败后进入退避：记录失败时间，按 1、2、4…最长 30 秒的间隔才再次尝试；间隔内直接报告 `database`。整个就绪检查加 1.5 秒的总超时。建池放到后台任务，就绪检查只读取结果，从不等待建池 |
| N2 | P0 | **全局属主约定只靠迁移辅助函数保证。** 全局行必须使用零 UUID，否则读策略不会返回它们；内存 fake 和未来手写的 SQL 可能忘记。 | `migrations/rls.py`、`src/mantle/substrate/fakes.py` | 在 `substrate` 提供 `Owner` 值对象（`Owner.user(id)`、`Owner.group(id)`、`Owner.global_()`），仓储方法只接受 `Owner`；所有写入通过它取得 `owner_kind`、`owner_id`。目录测试已经检查每张租户表都有 `_global_owner_check` 约束，继续保留 |
| N3 | P1 | 连接池的 `command_timeout=5` 是全局设置。M3 的导入、蒸馏和批量写入会超过 5 秒。 | `src/mantle/substrate/database.py` | 保留 5 秒为交互请求的默认值；`Database.transaction(..., timeout=)` 允许调用方显式放宽；worker 使用独立的池（`MANTLE_WORKER_DATABASE_POOL_*`），默认超时 300 秒 |
| N4 | P1 | `scopes` 为复合外键新增的唯一约束 `(id, owner_kind, owner_id)` 与主键重复建索引，每次写入多一次索引维护。 | `migrations/versions/0001_foundations.py` | 目前可以接受：复合外键要求被引用的列上有唯一约束，这个索引无法省掉。M2 实现作用域写入时用基准测量；如果写入 p95 超出预算，改为用 `BEFORE INSERT OR UPDATE` 触发器检查父作用域与子作用域属主相同，并删除该唯一约束和复合外键（目录测试相应改为检查触发器存在）。先测量，后决定 |
| N5 | P1 | 测试中混用两种异步写法：新测试使用 pytest-asyncio 的 `async def`，旧的单元测试仍用 `asyncio.run`。后者无法共享事件循环里的连接池等资源。 | `tests/unit/test_models.py` 等 | 统一为 `async def` 测试；在 `pyproject.toml` 中把 `asyncio.run` 加入 ruff 的禁用 API 列表（`flake8-tidy-imports` 的 `banned-api`，仅对 `tests/`） |
| N6 | P1 | 测试依赖 Starlette 已弃用的 `httpx` TestClient 路径，CI 每次都有警告；一旦依赖升级就会失败。 | `tests/unit/test_gateway.py` | 跟随 FastAPI/Starlette 的迁移说明更换客户端；之后在 `pytest` 配置中加入 `filterwarnings = ["error::DeprecationWarning"]`，阻止新弃用项悄悄进入 |
| N7 | P2 | `check_database()`（一次性连接的数据库检查）在生产代码中已不再使用，只剩测试调用。 | `src/mantle/substrate/database.py` | 保留，阶段 A 新增的 `mantle-admin doctor` 命令使用它检查配置；若届时仍无调用方则删除 |
| N8 | P2 | 迁移只有一个版本且被就地修改过，没有“从上一版本升级”的测试；M1 开始新增迁移后，就地修改已发布的迁移会破坏已有数据库。 | `migrations/` | 从现在起冻结 0001，只追加新迁移。CI 增加一步：检出 `main` 上一次发布的迁移、升级到 head，再运行隔离套件（模块 30 的“从上一版本迁移”要求） |
| N9 | P2 | 开发文档 `m1-accounts-and-devices.md` 第 3 节、第 9 节的清单状态没有与第 1.4 节同步。 | `docs/development/` | 每个关闭问题的 PR 同时更新两份开发文档的状态列 |

---

## 2. 需要先确认的决定

D1、D2、D4、D6 已于 2026-12-08 由项目负责人确认，均采用下表方案。完整的备选方案见 [M1 开发文档第 4 节](m1-accounts-and-devices.md#4-需要确认的决定)。

| 编号 | 问题 | 推荐 | 影响的工作项 |
| --- | --- | --- | --- |
| D1 | 群组与全局数据怎么写 | 全局放 `admin` 模式；群组写入检查 `mantle.group_write_ids` | P-03 |
| D2 | 登录前要查询的身份表放在哪里 | 独立 `auth` 模式，不启用租户 RLS，只有 `mantle.auth` 的仓储可引用（源码扫描测试强制） | P-05 起全部阶段 A 工作 |
| D4 | 邮件 | SMTP 可选；未配置时注册改为管理员审批，重置由管理员发一次性链接；开发环境用 Mailpit | A-02、A-06 |
| D6 | 限速计数存哪里 | PostgreSQL `auth.rate_buckets` 加进程内令牌桶，不引入 Redis | A-04 |
| D5 | M1 的 Web 界面范围 | 阶段 C 再做；阶段 A 的验收用 API 测试和 CLI，不依赖 Web | 不阻塞阶段 A，阶段 C 之前确认 |

D3（双向 TLS 终止）、D7（设备客户端形态）、D8（设备 CA）在阶段 B 开工前确认即可。

---

## 3. 工作分解与顺序

每项一个 PR；每个 PR 必须满足第 5 节的完成定义。编号：P 为平台硬化，A 为身份功能。依赖关系写在“前置”列。

### 第 1 周：平台硬化（P）

| 编号 | 内容 | 关闭 | 前置 | 验收 |
| --- | --- | --- | --- | --- |
| P-01 | 就绪检查退避与后台建池；就绪总超时 1.5 秒 | N1 | — | 数据库宕机时 `/v1/ready` 在 1.5 秒内返回 503；数据库恢复后 30 秒内变为就绪 |
| P-02 | `Owner` 值对象；`substrate` 写入接口只接受它；fake 同步 | N2 | — | fake 与 PostgreSQL 的契约测试覆盖全局、个人、群组三种属主 |
| P-03 | 迁移 0002：`admin` 模式（`instance_settings`、`invite_codes`）、群组写入策略与 `mantle.group_write_ids`；冻结 0001 并在 CI 增加“从上一版本升级”检查 | R5 N8 | D1 | 群组写入测试；从 0001 升级到 0002 后隔离套件通过 |
| P-04 | 密钥目录、`mantle-admin init-secrets`、`mantle-admin doctor`；Compose secrets | R22 N7 | — | 缺失或权限过宽的密钥阻止启动 |
| P-05 | `Principal` 与 `current_principal` 依赖项骨架（此时只有测试用的假认证来源）；`TenantContext` 由其派生 | R21 | D2 | 在 `auth` 之外构造 `Principal` 失败 |
| P-06 | JSON 日志、敏感字段过滤器、`/metrics` | R18 | — | 日志扫描测试 |
| P-07 | 可信代理与客户端 IP | R23 | — | 伪造的转发头被忽略 |
| P-08 | CI 供应链：固定 SHA、CodeQL、依赖审计、gitleaks、镜像摘要、Dependabot；统一异步测试；清理弃用警告并设为错误 | R15 N5 N6 | 需要查询 Actions 的提交号 | 全部工作流通过；弃用警告导致测试失败 |
| P-09 | 扩写规格 `0001`，新增 `0004-m1-admin.md`、`0005-m1-platform.md` | R20 | D1 D2 D4 D6 | 用户评审通过 |

P-01、P-02、P-04、P-06、P-07、P-08 互不依赖，可以并行；P-09 与它们同时进行。

### 第 2–4 周：身份功能（A）

| 编号 | 内容 | 前置 | 验收 |
| --- | --- | --- | --- |
| A-01 | 迁移 0003：`auth` 模式（`users`、`login_sessions`、`credentials`、`email_verifications`、`password_resets`、`slider_challenges`、`rate_buckets`）；`auth` 仓储、fake 与契约测试；源码扫描确保只有 `mantle.auth` 引用 `auth.` | P-03 P-05 P-09 | 契约测试同时跑 fake 和 PostgreSQL；目录测试对 `auth` 模式使用白名单 |
| A-02 | 注册：首位管理员（同一事务内用 `SELECT … FOR UPDATE` 锁住 `admin.instance_settings` 的单行来判定，防止并发）、注册模式、邀请码、邮件验证或管理员审批；口令策略与离线泄露口令表 | A-01 P-04 | 两个并发注册只有一个成为管理员；验证码过期与重放被拒 |
| A-03 | 滑块挑战与邮件替代入口；判定原因记录 | A-01 | 重放、直线匀速轨迹、超时、跨会话提交被拒；真人样本被接受 |
| A-04 | 登录：Argon2id（线程池 + 并发上限）、pepper、哈希升级、按账户与 IP 限速、锁定、用户名枚举防护（不存在的用户也计算假哈希） | A-01 P-07 | 第 4 节的登录测试 |
| A-05 | 会话：`__Host-` Cookie、闲置 14 天与绝对 30 天、登录与提权时轮换、CSRF 令牌、会话列表、撤销与“退出所有设备”；`current_principal` 接入会话来源 | A-04 P-05 | 会话固定、CSRF、Cookie 属性测试 |
| A-06 | 密码重置、改口令、改邮箱（全部使其他会话失效） | A-05 | 重置后旧会话全部失效 |
| A-07 | 二次验证：TOTP（种子以 `data_key` 加密）、通行密钥（`webauthn` 库）、10 个单次恢复码；管理员可要求全员开启 | A-05 | 未配置二次验证的账户在强制模式下只能访问配置端点 |
| A-08 | 二次确认（step-up）：10 分钟窗口，覆盖设计列出的敏感操作 | A-07 | 超过 10 分钟的敏感操作返回 `401 step_up_required` |
| A-09 | 个人访问令牌：`mtl_pat_` 前缀、HMAC 存储、到期必填（最长一年）、授权范围；`current_principal` 接入令牌来源；`last_used_at` 批量异步更新 | A-08 R9 | 授权外操作返回 `403 scope_forbidden` |
| A-10 | 幂等键表与依赖项 | A-01 | 并发重复注册只建一个账户 |
| A-11 | 管理员：用户创建、停用、重置、软删除；注册模式与邀请码；二次验证要求 | A-02 P-03 | 管理员访问任何用户数据端点返回 `403`（遍历全部路由的测试） |
| A-12 | 审计事件：事件表最小实现（迁移 0004，按月分区）与阶段 A 的事件类型；新登录提醒写入事件 | A-04 | 业务写入与事件同事务，回滚则事件不存在 |
| A-13 | 基准：`mantle-bench load`、身份读写端点基准、CI 产物、夜间工作流 | A-09 | 第 5 节的性能目标 |

建议顺序：A-01 → A-02/A-03/A-10 并行 → A-04 → A-05 → A-06/A-07 → A-08 → A-09 → A-11/A-12 → A-13。

### 时间表

| 周 | 内容 | 里程碑检查 |
| --- | --- | --- |
| 1 | P-01 至 P-09；确认 D1、D2、D4、D6 | 规格评审通过；CI 供应链加固完成 |
| 2 | A-01、A-02、A-03、A-10 | 可以注册并完成邮件验证或管理员审批 |
| 3 | A-04 至 A-08 | 可以登录、开启二次验证、管理会话 |
| 4 | A-09 至 A-13；修复与文档同步 | 第 5 节的退出门槛全部满足 |

这是单人全职的粗估。第 1 周结束时按实际速度重新估算第 2–4 周。

---

## 4. 阶段 A 的测试重点

在 [M1 开发文档第 7 节](m1-accounts-and-devices.md#7-测试计划)的基础上，阶段 A 必须覆盖：

- **隔离**：所有新的 `public` 表自动进入目录测试和 `@tenant_query` 注册表；`auth`、`admin` 模式使用显式白名单，并有测试证明应用的普通租户事务无法读取 `auth.users` 中其他用户的行。
- **API 跨租户模糊测试**：对每个带 `{id}` 的端点，用另一个用户的真实 id 访问必须返回 `404`。
- **认证**：滑块重放与脚本轨迹；暴力破解的递增延迟与锁定；用户名枚举（响应内容一致，耗时差用统计检验并留出宽松阈值）；会话固定；CSRF；Cookie 属性；二次确认；令牌到期与撤销；首位管理员并发；口令哈希升级。
- **敏感信息**：日志扫描（P-06）同时覆盖事件负载和错误响应。
- **性能**：Argon2 不计入 API 目标，单独记录登录 p95 和并发上限下的排队时间。

---

## 5. 本阶段的完成定义与退出门槛

### 每个 PR

- 有覆盖新行为的测试；CI 全绿且无新增警告。
- 新表启用并强制 RLS，或在 `auth` / `admin` 白名单中写明原因；新外键包含 `owner_id`；新仓储方法已用 `@tenant_query` 注册并有跨租户用例。
- 日志、事件、错误响应中没有口令、令牌、验证码、Cookie。
- 两份开发文档中对应问题的状态已更新（N9）。

### 退出门槛

- [ ] R5、R9、R11、R15、R18、R20、R21、R22、R23 与 N1–N3、N5、N6、N8 关闭；R12 在 `auth` 包中做到。
- [x] D1、D2、D4、D6 已确认并写入规格。
- [ ] 规格 0001、0004、0005 状态为“已批准”。
- [ ] A-01 至 A-13 合并。
- [ ] 端到端（API 级）流程在 CI 中通过：首位管理员注册 → 设置邀请制 → 第二个用户凭邀请码注册 → 验证 → 登录 → 开启 TOTP → 二次确认后创建个人访问令牌 → 用令牌调用 `/v1/me` → 撤销令牌后调用失败 → 退出所有设备。
- [ ] 性能：身份相关读端点 p95 < 50 ms，写端点 p95 < 100 ms（不含 Argon2）；夜间基准连续 3 次稳定。
- [ ] CodeQL、依赖审计、密钥扫描没有未处理的高危项。

---

## 6. 之后的阶段

达到上面的退出门槛后，编写下一份计划，覆盖：

- **阶段 B（设备）**：确认 D3、D7、D8；扩写规格 0002、0003；实现 M1-18 至 M1-24（协议 v4、设备 CA、登记、在线状态、邀请与授权、设备客户端）；用三台真实设备验证。
- **阶段 C（Web 与收尾）**：按 D5 的结论实现 `clients/web/` 的认证、设备和管理员页面；Playwright 旅程；M1 的整体退出门槛（见 [M1 开发文档第 9 节](m1-accounts-and-devices.md#9-m1-完成定义与退出门槛)）。
