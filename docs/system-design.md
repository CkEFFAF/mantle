# Mantle 系统设计

状态：已批准，作为实现依据 · 版本：2026-12-08 · 适用代码基线：PR #2（`claude/m1-stage-a`，迁移头 `0004`）

本文件是实现者的系统设计总纲。产品层面的完整论证在 [`docs/mantle/design/technical-design.md`](mantle/design/technical-design.md)（下称“技术设计”），各模块的实现规格在 [`docs/specs/modules/`](specs/modules/README.md)，开发顺序在 [`docs/roadmap.md`](roadmap.md)。本文件与技术设计冲突时，**以本文件为准**：本文件记录了实现过程中已经落地并经过 CI 验证的决定（例如数据库角色、`auth`/`admin` 模式、全局属主零 UUID），技术设计中的对应描述视为已被替代。

---

## 1. 系统概览

Mantle 是自托管的个人上下文服务器：每个用户的知识与工作以带作用域的类型化数据保存；用户的设备（包括只能经另一台设备到达的内网机器）组成能力网络；机器人（原生机器人和 Claude Code、Codex 等现有代理）在用户授予的权限内读写数据、调用设备。一台服务器服务多个用户，用户之间硬隔离。

```mermaid
flowchart TB
  subgraph Clients[客户端]
    web[Web 工作区 React]:::c
    mobile[移动 Web/PWA]:::c
    cli[mantle CLI]:::c
    mcpc[MCP/ACP 客户端]:::c
  end
  subgraph Server[mantle-server（单进程 asyncio）]
    gw[gateway：/v1 HTTP、WebSocket、MCP、ACP]
    auth[auth：账户、会话、令牌]
    rt[runtime：机器人、监督器、运行、放置]
    auto[automation：触发器、工作流、审批]
    ctx[context：编译器、蒸馏器、唤醒包]
    trust[trust：来源、污染]
    models[models：模型网关、用量]
    fabric[fabric：设备、能力、代理、中继、传输]
    files[files：文件、文档、评论、资料库]
    convo[convo：会话、线程、摘要]
    attn[attention：通知、摘要推送]
    plug[plugins：插件宿主]
    sub[(substrate：唯一持久层)]
  end
  worker[mantle-worker ×N：蒸馏、嵌入、导入、预览、备份、定时器]
  pg[(PostgreSQL 16 + pgvector)]
  obj[(对象存储)]
  dev[设备客户端 device/]
  Clients --> gw
  gw --> auth & rt & auto & ctx & models & fabric & files & convo & attn & plug
  rt & auto & ctx & trust & models & fabric & files & convo & attn & plug & auth --> sub
  sub --> pg
  worker --> sub
  files & worker --> obj
  dev -- 出站 mTLS WebSocket，协议 v4 --> gw
```

## 2. 运行时与进程

| 进程 | 职责 | 入口 |
| --- | --- | --- |
| `mantle-server` | 网关与所有在线模块，单个 asyncio 进程（Linux 上使用 uvloop） | `mantle.gateway.app:main` |
| `mantle-worker` | 后台作业：蒸馏、嵌入、导入、文档转换、备份、定时器轮、分区维护 | `mantle.ops.worker:main` |
| `mantle-admin` | 运维命令：`init-secrets`、`doctor`，后续加入 `backup`、`restore`、`upgrade` | `mantle.gateway.admin:main` |
| `mantle-bench` | 基准数据生成、负载、预算检查 | `mantle.bench.cli:main` |
| PostgreSQL 16+ | 唯一服务器数据库，支持 pgvector、pg_trgm、citext 和[中日韩逐字短语检索](development/m2-cjk-search.md) | Compose `postgres` |
| 对象存储 | 本地目录或 S3 兼容；blob、资料库、导出、备份 | `MANTLE_STORAGE_PATH`（M4 引入 S3） |
| 反向代理（部署时） | TLS、HTTP/2、WebSocket；设备连接不经过它（见 §7.3） | Caddy/nginx |

**不引入** Redis、消息代理、独立搜索集群。每一项都有引入条件（技术设计模块 29），在达到条件前一律用 PostgreSQL 完成。

## 3. 代码结构与边界

```
src/mantle/
  core/        配置、id、时钟、错误、租户上下文、主体、密钥、角色常量（不依赖任何包）
  substrate/   持久层：数据库连接池、仓储实现、各领域的 *_protocol.py 契约与 *_fakes.py
  auth/        模块 26：账户、会话、二次验证、令牌、滑块
  context/     模块 2、14、18、35（工作面与设置解析、记忆敏感度、共享空间、访问审计）
  trust/       模块 13
  runtime/     模块 3、8、22
  automation/  模块 9、21
  models/      模块 27
  fabric/      模块 4、10、11、12、23、35（MCP 连接器）
  files/       模块 19、24
  convo/       模块 20
  attention/   模块 25.3
  plugins/     模块 5、17
  importer/    模块 28
  research/    模块 32、33：想法与变体、队列、基线、研究库、写作、论文阅读（M8）
  learning/    模块 31：学习收纳、生成工坊、阅读器、知识网、练习与考核、公开站（ML）
  daily/       模块 34：收件箱、集合、日历与目标、例程编译、设备代办、日报（MD）
  ops/         模块 15、16、worker
  gateway/     模块 6：组合根、HTTP 路由、WebSocket、MCP、ACP、中间件、遥测
  bench/       模块 29 的基准工具
clients/web/   React 工作区（M4 起）
device/        设备客户端与 mantle CLI（独立可安装包 mantle-device，M1 阶段 B 起）
packages/mantle-protocol/  设备协议 v4 帧定义（服务端与设备客户端共用，M1 阶段 B）
sim/           设备、供应商模拟器
migrations/    Alembic 迁移与 rls.py 辅助函数
tests/unit、tests/integration
```

### 3.1 边界规则（import-linter 强制）

1. `core` 不导入 `mantle` 的任何其他包。
2. `substrate` 只导入 `core`。
3. 功能包（`auth`、`context`、`trust`、`runtime`、`automation`、`models`、`fabric`、`files`、`convo`、`attention`、`plugins`、`importer`、`ops`、`research`、`learning`、`daily`）之间互不导入；只能导入 `core` 与 `substrate` 的**契约模块**（`substrate.protocol`、`substrate.*_protocol`）。
4. 只有 `gateway` 可以导入所有包，并在 `create_app` 中把 PostgreSQL 实现装配给功能包。
5. `mantle` 不导入 Octopus 的任何包。

**跨功能包协作**通过三种方式之一，绝不直接导入：(a) 在 `substrate` 的契约中共享数据；(b) 通过事件（outbox，§6.4）；(c) 由 `gateway` 注入对方的 Protocol 实例（依赖倒置：被依赖方的 Protocol 放在 `core` 或 `substrate` 的契约模块中）。

### 3.2 每个领域的标准文件

| 文件 | 内容 |
| --- | --- |
| `substrate/<domain>_protocol.py` | 记录类型（`@dataclass(frozen=True, slots=True)`）、`Protocol`、领域错误、校验函数 |
| `substrate/<domain>.py` | PostgreSQL 实现；SQL 只出现在这里 |
| `substrate/<domain>_fakes.py` | 内存实现，行为与 PostgreSQL 实现一致 |
| `<package>/service.py` | 业务逻辑；只依赖契约与 `core` |
| `gateway/routes/<domain>.py` | HTTP 路由；只做鉴权、参数解析、调用服务、映射错误 |
| `tests/integration/test_<domain>_store.py` | 契约测试：同一组用例对 fake 与 PostgreSQL 各跑一遍 |
| `tests/unit/test_<package>_*.py` | 服务逻辑单元测试（使用 fake） |

## 4. 数据与租户隔离

### 4.1 数据库角色

| 角色 | 登录 | 绕过 RLS | 用途 |
| --- | --- | --- | --- |
| `mantle_owner` | 是 | 否（受强制 RLS 约束） | 拥有所有对象，运行迁移 |
| `mantle_app` | 是 | 否 | 应用唯一连接身份；无 DDL；连接池在建连时校验身份 |
| `mantle_maintenance` | 否 | 是 | 跨租户数据迁移；只能由 `mantle_owner` 在迁移事务中 `SET LOCAL ROLE`（`migrations.rls.maintenance()`） |
| `mantle_backup` | 是 | 是 | 只读逻辑备份（`pg_dump`） |

迁移 0001 在执行任何 DDL 前检查这四个角色的属性，不符合即失败。

### 4.2 三类模式

| 模式 | 内容 | 隔离方式 |
| --- | --- | --- |
| `public` | 所有租户数据 | 每张表：`owner_kind`、`owner_id`；`ENABLE`+`FORCE ROW LEVEL SECURITY`；四条策略（读用 `mantle_can_read`，写只允许个人属主或 `group_write_ids` 中的群组）；`<表>_global_owner_check`（全局行属主为零 UUID）；`<表>_owner_immutable` 触发器（属主不可改，`mantle_maintenance` 除外）；指向租户表的外键必须包含 `owner_id`（复合外键） |
| `auth` | 登录前要读的身份数据：用户、会话、凭证、一次性链接、滑块、限速 | 不用租户 RLS；应用只有逐表列出的权限（目录测试比对）；只有 `mantle/substrate/auth.py` 可以在 SQL 中引用 `auth.` 表（源码扫描测试） |
| `admin` | 实例设置、注册邀请码 | 应用**没有任何表权限**，只能执行 `admin` 模式中白名单内的 `SECURITY DEFINER` 函数（固定 `search_path`）；目录测试比对函数白名单 |

新增表时必须先决定它属于哪一类，并在规格中写明。**默认是 `public` 租户表。**

### 4.3 租户上下文

- 会话变量：`mantle.user_id`、`mantle.group_ids`、`mantle.group_write_ids`，只在事务内有效（`set_config(..., true)`）。
- `Database.tenant_transaction(context)`：没有上下文直接抛 `MissingTenantContext`，不建立连接。
- `Database.unscoped_transaction()`：只给 `auth`、`admin` 仓储和登录前流程使用；在其中查询租户表得到空结果（失败时关闭）。
- `TenantContext` 只能由 `Principal.tenant()` 派生；`Principal` 只能由 `mantle.auth` 签发（源码扫描测试强制）。群组集合由服务端从成员关系计算，绝不来自请求。
- 读策略函数 `mantle_can_read` 是可内联的 SQL 函数，每个分支都比较 `owner_id`，因此租户过滤走 `owner_id` 开头的索引（计划测试锁定）。

### 4.4 作用域

- 作用域 id 是路径，以属主开头：`user:<uuid>`、`group:<uuid>`、`global:00000000-0000-0000-0000-000000000000`，下级用 `/kind:name` 追加，例如 `user:<uuid>/domain:research/project:3dssg/task:edge-pool-v2`。CHECK 约束强制前缀。
- 父子作用域必须同属主（复合外键 `(parent_id, owner_kind, owner_id)`）。
- 读取顺序（编译器）：任务 → 项目 → 领域 → 机器人私有 → 用户档案 → 群组 → 全局参考。

### 4.5 标识、时间与版本

| 项 | 约定 |
| --- | --- |
| 主键 | UUIDv7（`core.ids.UUID7Source`，可注入时钟和随机源）；事件、作业队列等高频表用 `bigint identity` |
| 时间 | 全部 `timestamptz`，UTC；代码中只通过注入的 `Clock` 取时间 |
| 乐观并发 | 可编辑记录带 `version int`；写入带 `if_version`，不匹配返回 `409 version_conflict` |
| 软删除 | 只用于用户账户（`deleted_at` + 宽限期）；其余删除为硬删除，并通过动作日志支持撤销（模块 25.4） |
| 金额 | `numeric(14,6)` + 币种；接口中为十进制字符串 |

### 4.6 迁移规则

- `0001`–`0004` 已冻结；之后只追加。CI 从上一个已发布版本升级到 head 再跑隔离套件。
- 扩展再收缩：先加列/表、代码切换、下一个版本再删旧结构。
- 每个迁移必须能降级到上一版本（CI 执行 head→0001→head）。
- 迁移编号由路线图统一分配（[路线图 §6](roadmap.md#6-迁移编号分配)），避免并行开发冲突。
- 新租户表调用 `enable_tenant_rls(table)` 与 `protect_owner(table)`；外键用复合键。

## 5. 身份与权限

### 5.1 主体

`core.principal.Principal`：`kind`（`session`、`pat`、`device`、`agent`）、`user_id`、`group_ids`、`group_write_ids`、`session_id`/`token_id`/`device_id`、`grants`、`step_up_at`、`is_admin`。网关依赖项 `current_principal` 解析 Cookie 会话或 `Authorization: Bearer` 令牌，默认拒绝。

### 5.2 权限判定的五层

1. **网关**：认证、令牌授权（`scope_pattern` × `ops`）、限速、访问事件。
2. **权限引擎**（模块 8，`runtime`）：动作类别 × 机器人权限模式 × 污染规则 × 用量限制 × 审批。
3. **数据库**：RLS、`auth`/`admin` 的权限白名单。
4. **设备**：本地策略最终裁决；访客在独立系统账户或容器中运行。
5. **沙箱**：插件与面板只能通过受限 API 与消息桥访问数据。

### 5.3 动作类别

`read`、`record.write`、`memory.write`、`files.write`、`device.exec`、`job.launch`、`job.move`、`trigger.create`、`agent.elevate`、`external.send`、`spend`、`delete`、`share.outside_project`、`device.share`。定义与默认值见技术设计“Security and permission model”，实现见 [模块 08 规格](specs/modules/m08-bots-placement-permissions.md)。

### 5.4 密钥

`MANTLE_SECRETS_DIR` 下的文件：`password_pepper`、`token_hmac_key`、`data_key`（各 32 字节），以及轮换保留的 `<name>.vN`。阶段 B 加入 `device_ca.key`/`device_ca.crt`，模块 27 加入 `instance_key`（信封加密的包装密钥）。启动时校验长度与权限；Compose 由入口脚本复制到 tmpfs 后降权。所有用密钥生成的数据都记录**密钥标识**（`kid` = 密钥 SHA-256 的前 8 个十六进制字符），以便轮换后仍能校验旧数据。

## 6. 平台约定

### 6.1 HTTP API

- 前缀 `/v1`，管理接口 `/admin/v1`；OpenAPI 在 `/v1/openapi.json` 是唯一事实来源，生成 TypeScript 与 Python 客户端。
- 错误信封：`{"error": {"code", "message", "details", "request_id"}}`；错误码枚举在 `core.errors.ErrorCode`，新增错误码必须同步 [API 参考](mantle/design/api-reference.md)。
- 跨租户访问一律返回 `404 not_found`（不返回 403，避免泄露存在性）。
- 所有写端点接受 `Idempotency-Key`；声明为幂等的端点由 `idempotency_keys` 表保证（模块 06）。
- 列表端点：键集分页 `?after=<cursor>&limit=`（最大 200），响应含 `next`。
- Cookie 会话的写请求必须带 `X-CSRF-Token`；Bearer 令牌请求不需要。
- 请求 id：每个 HTTP/WebSocket 连接一个 UUIDv7，写入响应头 `X-Request-ID`、`contextvars` 和每行日志。

### 6.2 WebSocket

每个浏览器标签页或设备一条连接，`GET /v1/ws`。客户端发送 `subscribe`（频道列表 + 每个频道的游标），服务端推送增量；重连带游标补发。进度消息合并（每流每秒最多约 10 条），终态必达。设备使用独立的 v4 协议端点（模块 26 阶段 B）。

### 6.3 作业队列

`jobs` 表（`lane`、`kind`、`payload`、`priority`、`run_after`、`attempts`、`idempotency_key`、`locked_until`），`SELECT … FOR UPDATE SKIP LOCKED` 取任务；交互通道与后台通道分开；按用户公平；指数退避重试。由 `ops.worker` 运行。实现见 [模块 29 规格](specs/modules/m29-performance-platform.md)。

### 6.4 事件与 outbox

- `events` 表按月分区，`(owner_id, scope_id, id)` 索引，`ts` 上 BRIN。
- 业务写入与事件在**同一事务**中追加（`substrate.events.append`）。
- 分发器以 `event_cursors` 记录各消费者位置，`LISTEN/NOTIFY` 唤醒；至少一次投递，处理函数幂等。
- 事件负载不含秘密；写入前经同一个脱敏函数。
- 事件类型集中注册（`substrate/event_types.py`），未注册的类型拒绝写入。

### 6.5 日志与指标

- JSON 日志：`ts`、`level`、`logger`、`msg`、`request_id`、`user_id`、`device_id`，异常时加 `exc_type` 与 `stack`（只有文件、行号、函数名）；凭据字段与 `mtl_pat_`、Bearer 值被屏蔽；**从不**记录异常消息和请求体。
- Prometheus：独立端口（`MANTLE_METRICS_BIND`），按路由模板计数和计时；连接池在抓取时读取。新模块的指标以 `mantle_<module>_` 为前缀。
- 追踪（OpenTelemetry）在 M2 引入。

### 6.6 配置

全部来自 `MANTLE_*` 环境变量（`core.settings.Settings`）和密钥目录；实例级可在运行时修改的设置存 `admin.instance_settings`，通过 `admin` 函数修改。新增配置项须写入 README 与 `.env.example`（如适用）。

## 7. 部署

### 7.1 Compose 开发栈

`postgres`（引导脚本建四个角色）→ `migrate`（`alembic upgrade head`，以 `mantle_owner`）→ `mantle-server`（root 启动、复制密钥到 tmpfs、降权为 `mantle`）+ `mantle-worker`。HTTP 与指标端口只映射到宿主机回环地址。

### 7.2 生产参考部署

单台服务器（4 vCPU / 8 GB 参考规格），容器运行 Mantle 与 PostgreSQL，反向代理终止浏览器 TLS。镜像与 Actions 固定摘要，Dependabot 更新。

### 7.3 设备连接

设备连接走独立端口，由 Mantle 直接终止 TLS 并校验客户端证书（决定 D3 推荐方案，阶段 B 确认）；在只能通过反向代理的部署中使用签名挑战模式。

## 8. 质量门槛

| 门槛 | 工具 | 时机 |
| --- | --- | --- |
| 代码风格与静态检查 | ruff（含 TID251）、strict mypy、import-linter | 每个 PR |
| 单元与契约测试 | pytest、Hypothesis | 每个 PR |
| 集成与隔离 | PostgreSQL（Testcontainers 或 Compose），目录测试、跨租户测试、升级测试 | 每个 PR |
| API 契约 | Schemathesis 针对 `/v1/openapi.json` | 每个 PR |
| 基准 | `mantle-bench`（冒烟每个 PR，参考规模每晚） | 每个 PR / 每晚 |
| 供应链 | gitleaks、pip-audit、CodeQL、Dependabot | 每个 PR / 每周 |
| 端到端 | Playwright（M1 阶段 C 起） | 冒烟每个 PR，完整每晚 |
| 发布前 | 8 条端到端旅程人工走查、恢复演练 | 每次发布 |

性能目标见 [模块 29 规格](specs/modules/m29-performance-platform.md)，测试策略见 [模块 30 规格](specs/modules/m30-testing.md)。

## 9. 与技术设计的差异记录

| 主题 | 技术设计原文 | 现行决定 | 依据 |
| --- | --- | --- | --- |
| 仓库 | Octopus 仓库中的新包 | 独立仓库 `CkEFFAF/mantle` | README |
| 数据库角色 | 应用角色 + 属主角色 | 四个角色（§4.1） | PR #1 |
| 全局行属主 | 未规定 | 零 UUID，CHECK 约束 | PR #1 |
| 写策略 | 单条租户策略 | 分离的读写策略，群组写入需 `group_write_ids` | PR #2（0002） |
| 属主变更 | 未规定 | 禁止，触发器强制 | PR #2（0003） |
| 实例设置与邀请码 | 管理员 API 直接读写 | `admin` 模式 + `SECURITY DEFINER` 函数 | PR #2（0003） |
| 身份表 | `public`，RLS | `auth` 模式，逐表授权 | 决定 D2，PR #2（0004） |
| 包名 | `octop.substrate` 等 | `mantle.*` | M0 |
| 仓储位置 | 各功能包 | PostgreSQL 实现集中在 `substrate`，契约在 `substrate/*_protocol.py` | import-linter 契约 |
