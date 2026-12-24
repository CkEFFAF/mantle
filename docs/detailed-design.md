# Mantle 完整设计（M2–M7）

状态：已批准 · 版本：2026-12-09 · 适用：M1 合并后（`main` 迁移头 `0017`）的全部后续开发

本文件一次性给出剩余全部功能的设计：数据模型（含确定的迁移编号）、完整 API、实时协议、事件与作业目录、核心流程、安全模型、包结构、前端、设备端与实施顺序。

**优先级。** 本文件与模块规格（`docs/specs/modules/`）冲突时以本文件为准；与[系统设计](system-design.md)冲突时，本文件只在 §1.3 列出的条目上覆盖系统设计，其余以系统设计为准。模块规格继续提供单模块的细节（算法参数、测试清单）。路线图 §6 的迁移编号表由本文件 §4.1 取代。

---

## 1. 基线与总原则

### 1.1 M1 已实现（不再重复设计）

| 领域 | 已有 |
| --- | --- |
| 数据库 | 四个角色；`public`/`auth`/`admin` 三模式；`scopes`；`events`（按月分区、事件注册表）；`idempotency_keys`；`admin.jobs` 与定时器；事件分区维护 |
| 身份 | 注册（滑块、邀请码、首位管理员）、邮箱验证、口令登录与锁定、Cookie 会话、稳定 CSRF、TOTP、恢复码、通行密钥、step-up、个人访问令牌与授权、口令找回、邮箱变更、管理员（注册策略、邀请码、用户管理、健康） |
| 设备 | 设备 CA、登记令牌、登记、mTLS 与签名挑战两种连接、协议 v4 编解码、心跳与在线状态、库存与能力广告、证书续期、撤销、邀请与访客授权 |
| 平台 | 请求上下文、JSON 日志脱敏、Prometheus、可信代理、就绪检查、幂等中间件、作业 worker |
| 客户端 | Web（React + TypeScript + Vite）：注册、登录、账户安全、设备、共享、管理员；设备客户端 `mantle-device` |

### 1.2 不变的原则

1. 租户数据一律放 `public`，带 `owner_kind`/`owner_id`、强制 RLS、属主不可变触发器、包含 `owner_id` 的复合外键（AGENTS.md §4）。
2. 应用只以 `mantle_app` 连接；跨租户访问返回 `404`。
3. 业务写入与事件在同一事务中追加；事件类型集中注册。
4. 不引入 Redis、消息代理、ORM、独立搜索服务；PostgreSQL 承担队列、通知、全文与向量检索。
5. 服务器进程永不执行用户代码或设备任务。
6. 外部内容（网页、邮件、文件、工具与供应商返回、他人消息、导入数据）一律 `untrusted`。
7. 时间来自注入的 `Clock`，标识来自注入的 `IdSource`（UUIDv7）。

### 1.3 本文件对系统设计的修订

| # | 修订 | 原因 |
| --- | --- | --- |
| D-1 | 新的跨租户查找函数由 `mantle_maintenance`（`BYPASSRLS`、`NOLOGIN`）持有，**不再**为 `mantle_owner` 新增 `session_user = 'mantle_app'` 策略。已有的 10 条此类策略保持并继续由目录测试固定清单。 | M1 评审 R3：宽泛策略会被之后每个属主为 `mantle_owner` 的函数继承 |
| D-2 | 事件分发改用“事务号水位”游标，删除实例级咨询锁（§4.3）。 | M1 评审 R4 |
| D-3 | 信任级别沿用已有枚举 `trust_level`（`trusted`、`internal`、`untrusted`），不新增 m13 规格中的四级；来源细节放在 `provenance jsonb`。 | 已有列与数据，避免枚举迁移 |
| D-4 | `instance_key` 不单独引入：信封加密的包装密钥（KEK）使用已有的 `data_key`（按 `kid` 选版本）。 | 已有密钥轮换机制 |
| D-5 | 包名以代码为准：会话为 `mantle.convo`，导入为 `mantle.importer`。 | 规格中的 `mantle.conversations`、`mantle.imports` 为笔误 |
| D-6 | 列表分页统一 `?cursor=&limit=`（最大 200），响应 `next_cursor`。 | M1 已按此实现（设备列表） |

---

## 2. 总体架构

### 2.1 进程与连接

```mermaid
flowchart LR
  B[浏览器 Web 客户端] -- HTTPS /v1 + WS /v1/ws --> S
  D[设备客户端 mantle-device] -- mTLS v4 :8443 --> S
  S[mantle-server<br/>网关 · 在线模块 · 分发器 · WS 中枢 · 设备连接] -- asyncpg --> P[(PostgreSQL 16<br/>pgvector · pg_trgm · citext · 中文分词)]
  W[mantle-worker<br/>作业 · 定时器 · 蒸馏 · 嵌入 · 导入 · 备份] -- asyncpg --> P
  S -- HTTPS --> M[模型供应商]
  W -- HTTPS --> M
  S & W -- 文件 / S3 --> O[(对象存储)]
  H[插件宿主 mantle-plugin-host<br/>M7] -- Unix socket RPC --> S
  C[Collabora（可选，M4）] -- WOPI --> S
```

- `mantle-server` 与 `mantle-worker` 可以各运行多个实例；需要单实例的消费者（触发器引擎、持久分发消费者）用 PostgreSQL 咨询锁选主（键见 §6.4）。
- 进程间通知用 `LISTEN/NOTIFY`。`mantle_events` 通知新事件及运行结束，`mantle_cache` 通知缓存失效，`mantle_devices` 通知设备撤销和授权变更。

### 2.2 包结构（最终）

| 包 | 职责 | 引入 |
| --- | --- | --- |
| `mantle.core` | 主体、租户上下文、错误、时钟、标识、配置、授权、设备 PKI | M0–M1 |
| `mantle.substrate` | 全部 SQL：每个领域 `<d>_protocol.py` / `<d>.py` / `<d>_fakes.py` | M0 起 |
| `mantle.auth` | 身份、会话、令牌、主体签发（含群组成员关系） | M1 |
| `mantle.fabric` | 设备连接、登记、共享、放置（M5）、路径与中继（M6）、传输（M6） | M1 |
| `mantle.models` | 模型网关、适配器、路由、用量、限额 | M2 |
| `mantle.convo` | 会话、消息、线程、摘要、搜索 | M2 |
| `mantle.runtime` | 机器人、任务、运行、监督器、路由器、工具循环、工具注册表、权限引擎（M5） | M2 |
| `mantle.context` | 上下文编译器、蒸馏器、唤醒包、记忆生命周期 | M3 |
| `mantle.trust` | 信任派生、污染跟踪、隔离读取器、注入语料 | M3 |
| `mantle.importer` | 导入任务与配方 | M3 |
| `mantle.files` | 资料库、blob、设备文件代理、查看器后端、文档与评论、WOPI | M4 |
| `mantle.attention` | 通知、收件箱、渠道、摘要、动作日志、在场 | M2–M5 |
| `mantle.automation` | 触发器、工作流、审批 | M5 |
| `mantle.plugins` | 插件安装、宿主 RPC、面板资源 | M7 |
| `mantle.ops` | worker、定时器、备份、恢复、导出、升级 | M1 起 |
| `mantle.gateway` | 组合根：路由、依赖装配、WS 中枢、设备连接服务、静态文件 | M0 起 |

import-linter 契约保持现有五条。每个新的 `substrate/<d>_protocol.py` 加入“Feature packages only use the substrate protocol”的 `ignore_imports`。领域包之间不互相导入：需要协作时经由 `gateway` 装配的协议对象（例如 `runtime` 需要 `models.ModelGateway`，由网关注入一个实现了 `runtime` 侧协议的适配对象）。跨领域共享的值类型放在 `mantle.core`（例如 `ActionClass`、`TrustLevel`、`RefId`）。

### 2.3 功能开关

`MANTLE_FEATURES` 取值 `m1`…`m7`。每个里程碑的路由、WS 频道、worker 作业种类只在对应开关打开时装配；退出门槛通过后，下一个里程碑开始时把默认值加上该开关。测试与 Compose 开发栈默认打开到当前开发中的里程碑。

---

## 3. 横切约定（新增部分）

### 3.1 数据库函数的三种形态

| 形态 | 何时用 | 属主 | 要求 |
| --- | --- | --- | --- |
| 普通租户查询 | 主体自己能看到的行 | — | 经 `tenant_transaction`，RLS 生效，仓储方法 `@tenant_query` |
| 查找/变更函数（`public.mantle_*`） | 需要跨越 RLS 的受控操作：成员关系、按用户名找人、实例账户可见性、受控的状态转换 | `mantle_maintenance` | `SECURITY DEFINER`、`SET search_path = pg_catalog, pg_temp`、`STRICT`；函数体第一步把调用者绑定到 `current_setting('mantle.user_id')` 并检查角色；`REVOKE ALL FROM PUBLIC`，只 `GRANT EXECUTE TO mantle_app`；授权在改属主之前完成；降级时在 `maintenance()` 中删除 |
| 系统函数（`admin.*`） | 实例级、非租户：作业、游标、设置、模型目录、角色模板 | `mantle_owner`（读写 `admin` 表）或 `mantle_maintenance`（需要读租户表时） | 同上；列入 `APP_ADMIN_FUNCTIONS` 白名单 |

目录测试新增一项：`public` 中所有 `SECURITY DEFINER` 函数必须固定 `search_path`、属主为 `mantle_owner` 或 `mantle_maintenance`，且列在 `tests/integration/test_tenant_isolation.py` 的 `PUBLIC_DEFINER_FUNCTIONS` 清单中。

### 3.2 标识、版本与软删除

- 主键 UUIDv7；作用域 id 为路径（`user:<id>/project:<slug>`）。
- 可编辑实体带 `version int`，更新使用 `WHERE version = $n`，冲突返回 `409 version_conflict`，响应含当前版本。
- 资料库条目和会话归档使用 `deleted_at` 或 `archived_at` 支持恢复。触发器删除后保留不可恢复的标记以支持已排队任务读取输入和结算，删除时立即清除 Webhook 密钥摘要。工作流定义删除后停用并保留标记，既有运行按启动时的版本快照结束。其余对象硬删除并写事件。
- 所有 `jsonb` 列在应用层有 Pydantic 模型并限制大小（默认 64 KiB，消息内容 256 KiB，动作日志内机器人多字段差异的加密信封上限 512 KiB，见 [m25 §25.4](specs/modules/m25-cross-cutting.md)）。

### 3.3 信任与来源（D-3）

- `trust_level`：`trusted`（系统、用户本人输入、用户批准的记忆）、`internal`（用户自己机器人在只读可信输入时的输出）、`untrusted`（其余）。
- `provenance jsonb`：`{"kind": "system|user|bot|tool|provider|web|email|file|import|peer|device|agent|unknown", "ref": "<RefId>", "bot_id"?, "tool"?}`。事件回放携带写入时的信任级别和结构化来源，保留元数据。缺少来源的历史事件以 `unknown`、`untrusted` 回放。读取共享内容时按当前读者重新判定信任级别。
- 派生输出沿用输入中的最低信任级别，机器人与摘要的上限为 `internal`（`mantle.core.trust.derive`）。浏览器本人输入为 `trusted`，令牌提交、设备输出和历史来源不明的内容以 `untrusted` 进入模型上下文。编辑保留原内容与新内容中的较低级别，显式批准后的内容可提升为 `trusted`。
- 运行在租约保护下将收到的低信任来源写入 `runs.tainted_by`，在恢复与重试时沿用。记录版本和会话摘要保留各自的信任级别与来源。迁移 0036 的旧摘要和旧记录版本默认为 `untrusted`。

### 3.4 共享值类型（`mantle.core`）

`ActionClass`（§9.1）、`TrustLevel`、`RefId`（`<kind>:<id>[#<fragment>]`）、`Money`（`Decimal` + 币种）、`TokenCounts`、`ScopePath`（解析与校验，复用 `grants._SEGMENT`）。

### 3.5 缓存

进程内 LRU，键前缀与失效：

| 前缀 | 内容 | 失效 |
| --- | --- | --- |
| `membership:<user>` | 群组成员关系（30 s TTL） | 成员关系变更 `NOTIFY mantle_cache` |
| `scope:<id>` | 作用域树片段 | 作用域写入 |
| `bot:<id>` | 机器人定义、权限规则 | 机器人更新 |
| `models` | 模型目录与路由档案 | 目录刷新、路由设置 |
| `prefix:<bot>:<scope>` | 编译器稳定前缀 | 机器人、置顶、档案变化 |
| `template:<id>@<v>` | 角色模板 | 不失效（版本化） |

---

## 4. 数据模型

### 4.1 迁移编号（确定）

`0001` 至 `0036` 已合并且冻结。后续编号为计划，合并时写回实际编号，已合并的编号不得复用。

| 编号 | 内容 | 工作项 |
| --- | --- | --- |
| 0018 | `groups`、`group_members`、成员关系函数 | M2-01 |
| 0019 | `admin.record_schemas`、`records`、`record_versions`、`record_links` | M2-03 |
| 0020 | `memory_items`、`memory_embeddings` | M2-04 |
| 0021 | `refs`、`pins` | M2-05 |
| 0022 | 事件事务号水位：`events.xid`、新游标函数，删除咨询锁 | M2-06 |
| 0023 | 中日韩逐字索引函数、`records` 与 `memory_items` 的 `search` 生成列与 GIN 索引 | M2-07 |
| 0024 | 个人与实例 `provider_accounts`、`admin.models`、`model_enablement` | M2-08 |
| 0025 | `usage_records`（按月分区）、`usage_hourly`、`quota_windows`、`usage_limits` | M2-10 |
| 0026 | `routing_profiles` | M2-11 |
| 0027 | `admin.role_templates`、`bots` | M2-13 |
| 0028 | `tasks`、`runs`、`steering_messages` | M2-14 |
| 0029 | `conversations`、`threads`、`messages`、`summaries` | M2-16 |
| 0030 | `messages.routed_at`、路由作业领取过滤、运行回收查询 | M2-17 |
| 0031 | 摘要覆盖索引、消息修改失效与空闲会话查询 | M2-18 |
| 0032 | 记忆读取策略复用语句级租户上下文 | M2-20 |
| 0033 | `device_folder_grants`、`approvals` | F-01 |
| 0034 | `experiments`、`experiment_metrics` | F-03 |
| 0035 | 限制作业领取候选范围并按主键加锁 | R5 |
| 0036 | 事件、记录版本与会话摘要的来源和信任字段 | M3-01 |
| 0036a | `hosted_model_preferences`、`hosted_model_reservations` | M3-02 |
| 0037 | `episodes`、`episode_embeddings` | M3-03 |
| 0038 | `context_traces`、`memory_search_terms`、记忆 HNSW 索引、`usage_records` 提示采样列 | M3-04 |
| 0039 | `memory_items.tier`、`expired` 状态、`episode_id`；`memory_lineage`、`memory_questions` | M3-05 |
| 0040 | `eval_cases`、`eval_runs` | M3-10 |
| 0041 | `import_jobs`、`import_memory_sources`、`conversations.provenance`，派生对象及笔记版本的来源索引和撤销权限 | M3-08 |
| 0041a | `memory_nights`、`memory_items` 的召回与使用计数、`context_traces.recalled_item_ids`、过期墓碑清除权限 | M3-09 |
| 0041b | `eval_runs` 全局每周汇总，`admin.record_longmemeval` 只在当前公共作业租约内追加结果 | M3-10 |
| 0041c | `layouts` 个人工作区、项目和机器人布局 | M4-01 |
| 0041d | `blobs`、`library_items`、`file_versions`、`upload_sessions` | M4-03 |
| 0041e | `documents`、`document_updates` | M4-06 |
| 0041f | `comments` | M4-07 |
| 0041g | `office_locks`、`office_handles`、`office_previews` | M4-08 |
| 0041h | `notifications`、`notification_settings`、`tasks.transition_version` | M4-10 |
| 0041i | `action_log`、`pin_revisions` | M4-11 |
| 0042 | `templates`、`template_instances`、`device_handoffs` | M4-12 |
| 0043 | 扩展 F-01 的 `approvals` | M5-01 |
| 0043a | `tasks.device_job` 加密信封、`devices.job_features`、`runs` 设备所有者复合外键及索引，沿用 0028 的租约字段 | M5-02 |
| 0044 | `triggers`、`trigger_fires` | M5-03 |
| 0045 | `workflows`、`workflow_runs`、`workflow_steps` | M5-04 |
| 0046 | `notification_channels` | M5-08 |
| 0047 | `device_links` | M6-03 |
| 0048 | `agent_installs`、`agent_sessions` | M6-01 |
| 0049 | `transfers`、`transfer_chunks` | M6-05 |
| 0050 | `sync_epochs`、`device_outbox_receipts` | M6-04 |
| 0050a | `mantle_backup` 读取 `admin.record_schemas` 与 `admin.jobs_id_seq`（备份可读全部表与序列） | M7-05 |
| 0050b | `transfers` 的 `source_device` 可空，个人资料库来源通过所有者、条目、版本外键绑定 `file_versions` | M6-05 |
| 0051 | `plugin_installs`、`plugin_storage` | M7-01 |
| 0052 | `admin.backup_destinations`、`admin.backup_runs`、`export_jobs` | M7-05 |
| 0053 | `user_data_keys` 的口令包装模式与加密列标记 | M7-07 |

### 4.2 表定义

约定：未写出的列 `owner_kind`、`owner_id` 对所有 `public` 租户表都存在；“读/写”列说明应用的访问路径（RLS = 普通租户查询；函数 = §3.1 查找/变更函数）。索引一律以 `owner_id` 开头，例外单独注明。

#### M2 底座

| 表 | 关键列 | 读/写 |
| --- | --- | --- |
| `groups` | `id`（= `owner_id`）、`name`（1–80）、`created_by`、`created_at`、`updated_at` | RLS 读；函数写 |
| `group_members` | `group_id`（= `owner_id`）、`user_id` → `auth.users`、`role` ∈ `owner|editor|viewer`、`added_by`；主键 `(owner_id, user_id)`；索引 `(user_id)`（成员关系查找，例外） | RLS 读；函数写 |
| `admin.record_schemas` | `type`、`version`、`json_schema`、`summary_template`、`plugin`、`scope_kinds text[]`；主键 `(type, version)` | `admin.record_schema(type, version)`、`admin.list_record_schemas()` |
| `records` | `id`、`scope_id`（复合外键 → `scopes`）、`type`、`schema_version`、`body jsonb`、`title`（由摘要模板生成）、`trust`、`provenance`、`version`、`created_by jsonb`、`updated_by jsonb`、时间戳；索引 `(owner_id, scope_id, type, updated_at DESC)` | RLS |
| `record_versions` | `record_id`、`version`、`body`、`actor jsonb`、`created_at`；主键 `(owner_id, record_id, version)` | RLS（只追加） |
| `record_links` | `src_id`、`rel`（`[a-z_]{1,32}`）、`dst_id`、`created_at`；主键 `(owner_id, src_id, rel, dst_id)`；两端同属主 | RLS |
| `memory_items` | `id`、`scope_id`、`kind` ∈ `fact|preference|decision|procedure|result|todo|profile`、`content`（≤ 4,000 字符）、`summary`（≤ 200）、`importance real`、`confidence real`、`trust`、`provenance`、`status` ∈ `active|superseded|archived|deleted`、`superseded_by`、`authority_bot_id`、`valid_until`、`last_used_at`、`use_count`、`feedback int`、`version`、时间戳 | RLS |
| `memory_embeddings` | `memory_id`、`model`、`dim`、`embedding vector`；主键 `(owner_id, memory_id, model)`；每个启用模型一个 HNSW 部分索引（`WHERE model = '<名>'`，维度固定，由迁移按配置创建；新增模型由维护命令 `mantle-admin embeddings add-index` 创建） | RLS |
| `refs` | `id`、`kind` ∈ `file|record|memory|task|message|url|selection|device|document`、`target jsonb`、`snapshot jsonb`（标题、摘要、哈希、时间）、`created_by`、`created_at` | RLS |
| `pins` | `scope_id`、`ref_id`（复合外键）、`position`、`pinned_by`；主键 `(owner_id, scope_id, ref_id)` | RLS |
| `events`（修改） | 新增 `xid xid8 NOT NULL DEFAULT pg_current_xact_id()`；索引 `(xid, id)`（分发用，例外） | 见 §4.3 |

#### M2 模型与用量

| 表 | 关键列 | 读/写 |
| --- | --- | --- |
| `user_data_keys` | `kid`、`wrapped_dek bytea`、`wrap_kid`（`data_key` 版本）、`mode` ∈ `server|passphrase`、`created_at`、`retired_at`；主键 `(owner_id, kid)` | RLS（只由模型网关与 M7 加密使用） |
| `provider_accounts` | `id`、`adapter`、`label`、`base_url`、`credential_ciphertext`、`credential_nonce`、`dek_kid`、`masked_hint`、`allowed jsonb`（实例账户：允许的用户/群组；用户账户：允许的机器人与项目）、`status` ∈ `ok|invalid|unreachable`、`last_checked_at`、`version`；实例账户属主为全局 | RLS（用户账户）；`public.mantle_instance_accounts(p_user)` 函数读实例账户元数据（不含密文）；网关解密实例账户经 `public.mantle_instance_credential(p_account)`（只有模型网关调用，校验 `allowed`） |
| `admin.models` | `adapter`、`model`、`info jsonb`（窗口、最大输出、模态、工具、结构化输出、推理、缓存）、`prices jsonb`（带生效日期数组）、`refreshed_at`；主键 `(adapter, model)` | `admin.list_models()`；worker 刷新经 `admin.upsert_models(...)` |
| `model_enablement` | `account_id`（复合外键）、`model`、`enabled`；主键 `(owner_id, account_id, model)` | RLS |
| `usage_records`（按月分区） | `id bigint identity`、`ts`、`account_id`、`adapter`、`model`、`bot_id`、`scope_id`、`task_id`、`run_id`、`input_tokens`、`cached_tokens`、`output_tokens`、`reasoning_tokens`、`cost numeric(14,6)`、`currency`、`rate_period` ∈ `standard|peak|off_peak`、`provider_cost`、`latency_ms`、`first_token_ms`、`outcome` ∈ `ok|error|rate_limited|cancelled`、`source` ∈ `gateway|agent`、`request_id`；主键 `(id, ts)` | RLS（追加由网关；分区维护复用 C-07 的函数） |
| `usage_hourly` | `hour`、`account_id`、`model`、`bot_id`、`scope_id`、`requests`、各类 token、`cost`、`currency`；主键 `(owner_id, hour, account_id, model, bot_id, scope_id)`（空值用零 UUID / 空串） | RLS；worker 汇总经 `public.mantle_rollup_usage(p_hour)`（maintenance 持有） |
| `quota_windows` | `account_id`、`kind` ∈ `rolling_5h|daily|weekly|monthly|balance|rpm|tpm`、`limit_value`、`used_value`、`unit` ∈ `usd|cny|tokens|requests|percent`、`resets_at`、`source` ∈ `provider|mantle|user`、`status` ∈ `ok|near|limited`、`observed_at`；主键 `(owner_id, account_id, kind)` | RLS |
| `usage_limits` | `id`、`target jsonb`（`bot|project|account|model|workflow` 之一）、`period` ∈ `day|week|month|task`、`amount`、`unit`、`action` ∈ `warn|ask|pause|switch`、`switch_profile`、`enabled`、`version` | RLS |

#### M2 机器人、任务与会话

| 表 | 关键列 | 读/写 |
| --- | --- | --- |
| `admin.role_templates` | `id`、`version`、`name`、`instructions`、`sidebar jsonb`、`tools text[]`、`publishes text[]`、`default_permission_mode jsonb`、`default_capabilities text[]`、`model_profiles jsonb`；主键 `(id, version)` | `admin.role_template(id, version)`、`admin.list_role_templates()`；迁移种入 8 个首批模板（研究、编码、实验、写作、日程、资料、运维、通用） |
| `bots` | `id`、`slug`（属主内唯一）、`name`、`avatar_color`、`role`（`<模板>@<版本>`）、`instructions`（用户补充）、`scope_id`（`…/agent:<slug>`，迁移内由函数同时创建作用域）、`projects text[]`、`publishes text[]`、`home_device`、`allowed_devices uuid[]`、`sidebar jsonb`、`permission_mode jsonb`、`notify jsonb`、`model_profiles jsonb`、`tools text[]`、`max_concurrent_runs`（1–10，默认 3）、`night_policy` ∈ `quiet|normal|urgent_only`、`runtime jsonb`（`{"kind":"native"}` 或外部代理，M6）、`status` ∈ `active|paused|degraded`、`version` | RLS |
| `tasks` | `id`、`bot_id`（复合外键）、`scope_id`、`conversation_id`、`title`、`description`、`status` ∈ `queued|running|waiting|paused|done|failed|cancelled`、`waiting_on` ∈ `user|approval|device|quota|schedule|dependency`、`waiting_reason`、`progress jsonb`、`priority`、`parent_id`、`trigger_id`、`workflow_run_id`、`created_by jsonb`、`version`、时间戳；索引 `(owner_id, bot_id, status)` | RLS |
| `runs` | `id`、`task_id`、`attempt`、`status`（任务状态 + `lost`）、`device_id`、`lease_epoch`、`lease_expires_at`、`checkpoint jsonb`、`model_bindings jsonb`、`tainted_by jsonb`、`wake jsonb`、`summary`、`error_code`、`started_at`、`ended_at`；索引 `(owner_id, status, lease_expires_at)` | RLS |
| `steering_messages` | `run_id`、`message_id`、`kind` ∈ `steer|interrupt`、`created_at`、`delivered_at`；主键 `(owner_id, run_id, message_id)` | RLS |
| `conversations` | `id`、`kind` ∈ `direct|project|group`、`scope_id`、`title`、`bot_ids uuid[]`、`members jsonb`（M4 群组会话）、`archived_at`、`last_message_at`、`version` | RLS |
| `threads` | `id`、`conversation_id`、`root_message_id`、`task_id`、`title`、`created_at` | RLS |
| `messages` | `id`（UUIDv7，排序键）、`conversation_id`、`thread_id`、`author_kind` ∈ `user|bot|system`、`author_id`、`role` ∈ `user|assistant|tool|system`、`content jsonb`（块数组，§5.6）、`task_id`、`run_id`、`reply_to`、`status` ∈ `streaming|complete|failed|redacted`、`trust`、`provenance`、`edited_at`、`created_at`；索引 `(owner_id, conversation_id, id DESC)` | RLS |
| `summaries` | `id`、`conversation_id`、`thread_id`、`upto_message_id`、`content`、`model`、`kind` ∈ `idle|manual|rolling`、`created_at` | RLS |
| `notifications` | `id`、`kind`、`priority` ∈ `low|normal|high|urgent`、`title`、`body`、`link`、`dedupe_key`、`count`、`source jsonb`、`read_at`、`resolved_at`、`snoozed_until`、`delivered jsonb`、`created_at`、`updated_at`；唯一 `(owner_id, dedupe_key)` 在未读时（部分索引） | RLS |
| `notification_settings` | 主键 `owner_id`；`quiet_hours jsonb`、`channels jsonb`（各渠道开关与最低优先级）、`digest jsonb`、`version` | RLS |

群组会话（M4）中他人的消息存放在会话属主（群组）之下：`kind = group` 的会话属主为群组，成员按群组角色读写，消息的 `author_id` 标明作者。

#### M3 记忆与导入

| 表 | 关键列 |
| --- | --- |
| `episodes` | `id`、`scope_id`、`source_kind` ∈ `conversation|run|agent_session|import`、`source_id`、`started_at`、`ended_at`、`title`、`summary`、`message_ids uuid[]`、`trust`、`provenance`、`status` ∈ `active|archived`、`last_used_at`、全文列、时间戳 |
| `episode_embeddings` | 结构同 `memory_embeddings`：`episode_id`（复合外键）、`model`、`dim`、`embedding` |
| `memory_items`（0039 增列） | `tier` ∈ `confirmed|observed|tentative`、`status` 增加 `expired`、`episode_id` |
| `memory_search_terms` | `memory_id`（复合外键）、`term`；主键 `(owner_id, owner_kind, term, memory_id)`。由记忆更新事务同步，用于缩小全文检索的候选范围 |
| `memory_lineage` | `id`、`memory_id`、`op` ∈ `add|reinforce|update|supersede|expire|promote|demote|archive|edit|forget|undo`、`before jsonb`、`after jsonb`、`actor jsonb`、`episode_id`、`evidence jsonb`、`undone_by`、`created_at` |
| `memory_questions` | `id`、`new_memory_id`、`existing_memory_id`、`reason`、`status` ∈ `open|answered|expired`、`answer` ∈ `use_new|keep_old|keep_both`、`message_id`、`created_at`、`answered_at` |
| `context_traces` | `run_id`、`blocks jsonb`、`prefix_hash`、`tokens`、`created_at`（30 天后清除） |
| `usage_records`（0038 增列） | `prompt_adapter`、`prompt_bytes`。按租户与供应商校准每周 token 估算 |
| `eval_cases` | `id`、`suite`、`input jsonb`、`expected jsonb`、`created_from` ∈ `user|feedback|repeat|fixture`、`memory_id`、`message_id`、`lineage_id`、`created_at` |
| `eval_runs` | `id`、`suite`、`config jsonb`、`metrics jsonb`、`cursor_id`、`started_at`、`ended_at`（属主为用户；全局基准结果属主为全局） |
| `import_jobs` | `id`、`recipe` ∈ `chatgpt|claude|octopus|mantle`、`status` ∈ `uploaded|parsing|preview|sampling|importing|summarizing|writing|done|failed|cancelled|undoing|undone`、`source_path`、`source_sha256`、`options jsonb`、`stats jsonb`、`progress jsonb`、`error_code`、`version`、时间戳 |

所有表为租户表（`owner_*`、强制 RLS、属主开头的索引、复合外键）。导入产生的对象在 `provenance` 中带 `import_job_id` 与 `original_id`，不另加引用列；`conversations` 原本没有 `provenance`，由 0041 增加。

#### M4 工作区

| 表 | 关键列 |
| --- | --- |
| `blobs` | 主键 `(owner_id, sha256)`；`size`、`media_type`、`storage_key`、`encrypted`、`kid`、`refcount`、`created_at` |
| `upload_sessions` | `id`、`size`、`part_size`、`received jsonb`（已收块与哈希）、`expected_sha256`、`expires_at` |
| `library_items` | `id`、`scope_id`、`parent_id`、`name`、`kind` ∈ `folder|file|link`、`current_version_id`、`tags text[]`、`trust`、`provenance`、`deleted_at`、`version`；唯一 `(owner_id, scope_id, parent_id, name)` 在未删除时 |
| `file_versions` | `id`、`item_id`、`blob_sha256`（复合外键）、`author jsonb`、`message`、`created_at` |
| `documents` | `id`、`library_item_id`、`format` ∈ `markdown|richtext`、`ydoc_state bytea`、`state_vector bytea`、`seq`、`compacted`、`snapshot_seq`、`snapshot_version_id`、`updated_at` |
| `document_updates` | `document_id`、`seq bigint`、`update bytea`、`author jsonb`、`created_at`；主键 `(owner_id, document_id, seq)` |
| `comments` | `id`、`target_key`、`item_id`、`target jsonb`、`anchor jsonb`、`thread_root`、`author_kind`、`author_id`、`body`、`kind` ∈ `comment|suggestion`、`suggestion jsonb`、`bot_status`、`status` ∈ `open|resolved|accepted|rejected|orphaned`、`trust`、`version`、时间戳 |
| `layouts` | `owner_kind=user`、`owner_id`、`id`、`scope_id`（空值代表个人工作区）、`name`、`name_key`、`tree jsonb`、`is_default`、`version`、`updated_at`。同一用户和范围内名称唯一且最多一个默认布局 |
| `action_log` | `id`、`scope_id`、`target_owner_id`、`sensitive`、`actor jsonb`、`action`、`target jsonb`、`before jsonb`、`after jsonb`、`undo jsonb`、`undoable`、`undone_at`、`run_id`、`created_at` |
| `pin_revisions` | `scope_id`、`ref_id`、`version bigint`。同一条引用在不同范围独立计数，取消置顶时保留修订号 |
| `templates` | `id`、`kind` ∈ `bot|workflow|record_schema|layout|prompt`、`name`、`version`、`body jsonb`、`source` ∈ `builtin|user|plugin`（内置模板属主为全局） |

#### M5 自动化

| 表 | 关键列 |
| --- | --- |
| `approvals` | `id`、`bot_id`、`run_id`、`task_id`、`action jsonb`（`ActionRequest` 快照）、`summary`、`estimate jsonb`、`tainted_by jsonb`、`status` ∈ `pending|approved|denied|expired|cancelled`、`decided_via` ∈ `ui|reply|rule|channel`、`decided_at`、`expires_at`、`remember jsonb` |
| `triggers` | `id`、`bot_id`、`name`、`kind` ∈ `schedule|event|absence|webhook|manual`、`spec jsonb`、`task_template jsonb`、`enabled`、`next_fire_at`、`last_fired_at`、`last_result`、`fire_count`、`failure_streak`、`webhook_secret_hash`、`version`；索引 `(next_fire_at) WHERE enabled`（定时扫描，例外，经函数） |
| `trigger_fires` | `trigger_id`、`dedupe_key`（唯一）、`fired_at`、`task_id`、`outcome` |
| `workflows` | `id`、`name`、`version`、`graph jsonb`（加密）、`source` ∈ `user|template|import`、`enabled`、`deleted_at` |
| `workflow_runs` | `id`、`workflow_id`、`workflow_version`、加密 `graph` 快照、`revision`、`wake_at`、`max_tokens`、`spent_tokens`、`budget_blocked`、`status` ∈ `running|waiting|done|failed|cancelled`、`inputs jsonb`、`variables jsonb`、`active_nodes text[]`、`stop jsonb`、`started_at`、`ended_at` |
| `workflow_steps` | `id`、`workflow_run_id`、`node_id`、`attempt`、`ordinal`、`kind`、`task_id`、`approval_id`、`status`、加密 `input jsonb`、`output jsonb`、`wake_at`、`started_at`、`ended_at`；主键 `(owner_id, workflow_run_id, node_id, attempt)` |
| `notification_channels` | `id`、`kind` ∈ `email|webpush|telegram|qq|webhook`、`config jsonb`、`credential_ciphertext`、`credential_nonce`、`dek_kid`、`verified_at`、`enabled` |

#### M6 设备网络

| 表 | 关键列 |
| --- | --- |
| `device_links` | `id`、`from_device`、`to_device`、`kind` ∈ `lan|ssh|relay`、`target jsonb`（不含凭证）、`status`、`rtt_ms`、`bandwidth_mbps`、`last_probe_at` |
| `agent_installs` | `id`、`device_id`、`adapter`、`version`、`tier` ∈ `acp|cli|terminal`、`auth_status`、`detected_at` |
| `agent_sessions` | `id`、`run_id`、`install_id`、`workspace jsonb`、`external_session_id`、`status`、`usage jsonb` |
| `transfers` | `id`、`source jsonb`、`dest jsonb`、`size`、`chunk_size`、`manifest_sha256`、`status`、`route` ∈ `direct_lan|direct_overlay|via_server|via_relay`、`bytes_done`、`on_conflict`、`run_id`、`error_code`、时间戳 |
| `transfer_chunks` | `transfer_id`、`index`、`sha256`、`verified_at`；主键 `(owner_id, transfer_id, index)` |
| `sync_epochs` | `resource`、`epoch`、`holder_device`、`updated_at`；主键 `(owner_id, resource)` |
| `device_outbox_receipts` | `device_id`、`seq`、`received_at`、`result` ∈ `applied|duplicate|fenced|rejected`；主键 `(owner_id, device_id, seq)` |

#### M7 平台

| 表 | 关键列 |
| --- | --- |
| `plugin_installs` | `id`、`plugin_id`、`version`、`manifest jsonb`、`granted jsonb`、`enabled`、`config_ciphertext`、`dek_kid`、`installed_at`（实例级安装属主为全局） |
| `plugin_storage` | `install_id`、`key`、`value jsonb`；主键 `(owner_id, install_id, key)`；每个安装 ≤ 10 MB（触发器统计） |
| `admin.backup_destinations` | `id`、`kind` ∈ `local|s3|sftp`、`config jsonb`、`credential_ciphertext`、`retention jsonb` |
| `admin.backup_runs` | `id`、`destination_id`、`started_at`、`ended_at`、`status`、`size`、`manifest_sha256`、`schema_head`、`verified_at`、`error_code` |
| `export_jobs` | `id`、`status`、`blob_sha256`、`download_token_hash`、`expires_at`、`created_at` |

### 4.3 事件分发水位（D-2，迁移 0022）

- 每个事件行记录写入事务号 `xid`（`xid8`，默认 `pg_current_xact_id()`）。
- 新函数 `admin.events_after_xid(p_xid xid8, p_id bigint, p_limit int)`（maintenance 持有）：返回 `(xid, id) > (p_xid, p_id)` 且 `xid < pg_snapshot_xmin(pg_current_snapshot())` 的行，按 `(xid, id)` 排序。所有 `xid` 小于当前快照 xmin 的事务都已结束，不会再有新行落入已读区间，因此游标不会跳过延迟提交的事件。
- `admin.event_cursors` 增加 `last_xid xid8`；`admin.advance_cursor` 增加 `(consumer, xid, id)` 重载，旧重载保留到 M3。
- 删除 `events_order_append` 触发器与 `mantle_lock_event_append()`。
- 代价：长事务会推迟其后所有事件的分发（不再阻塞写入）。在指标中暴露 `mantle_events_dispatch_lag_seconds`；超过 30 秒告警。

---

## 5. HTTP API

约定沿用系统设计 §6.1。下表“认证”列：`S` = 浏览器会话（CSRF），`S↑` = 需 step-up，`T:<op>` = 也接受带该授权操作的个人访问令牌，`A` = 管理员。所有写端点接受 `Idempotency-Key`；标 `I` 的端点由幂等表保证重放一致。新增的授权操作（`GrantOperation`）：`groups.read`、`groups.write`、`bots.read`、`bots.write`、`conversations.read`、`providers.write`、`approvals.decide`、`notifications.read`。

### 5.1 底座（M2-01–M2-06）

| 方法与路径 | 认证 | 说明 |
| --- | --- | --- |
| `GET /v1/groups` | S, T:groups.read | 我所在的群组与角色 |
| `POST /v1/groups` | S, I | `{name}` → 群组（创建者为 owner，同时创建作用域 `group:<id>`） |
| `GET /v1/groups/{id}` | S, T:groups.read | 不是成员 → 404 |
| `PATCH /v1/groups/{id}` | S | `{name}`，仅 owner |
| `GET /v1/groups/{id}/members` | S, T:groups.read | 成员列表（用户名、角色） |
| `PUT /v1/groups/{id}/members/{username}` | S↑ | `{role}`，仅 owner；最后一个 owner 不能降级（409 `state_conflict`） |
| `DELETE /v1/groups/{id}/members/{user_id}` | S | owner 移除他人，或本人退出；最后一个 owner 不能退出 |
| `GET /v1/scopes?parent=` | S, T:scopes.read | 子作用域 |
| `POST /v1/scopes` | S, T:scopes.write | `{parent, kind: project|task|domain, slug, title}` |
| `GET/PATCH /v1/scopes/{id}` | S, T:scopes.* | 标题、状态（`active|archived`）、`settings` |
| `POST /v1/records/query` | S, T:records.read | `{scope, descendants, types, where, cursor, limit}`，按更新时间与 UUID 逆序。过滤操作为 `eq/ne/lt/le/gt/ge/in/contains/exists`。令牌递归查询须覆盖整个子树，并遵守子作用域的确认要求 |
| `POST /v1/records` | S, T:records.write:<type>, I | 按模式校验 `body` |
| `GET /v1/records/{id}` | S, T:records.read | 当前记录 |
| `PATCH/DELETE /v1/records/{id}` | S, T:records.write:<type> | `PATCH` 带 `version`，冲突返回 `details.current_version` |
| `GET /v1/records/{id}/history` | S, T:records.read | 版本列表 |
| `GET /v1/records/{id}/links` | S | 读取入向与出向链接 |
| `PUT/DELETE /v1/records/{id}/links/{rel}/{dst}` | S, T:records.write:<type> | 令牌须能写入来源记录，并能读取目标记录 |
| `GET /v1/record-schemas` | S | 已注册模式 |
| `POST /v1/memory` | S, T:memory.write, I | 用户手写记忆（`trusted`） |
| `POST /v1/memory/recall` | S, T:memory.recall | `{scopes, query, kinds, limit≤50}` → 带得分与解释 |
| `GET /v1/memory?scope=&kind=&status=` | S, T:memory.recall | 列表 |
| `GET/PATCH /v1/memory/{id}` | S, T:memory.* | 详情含证据与谱系（M3） |
| `POST /v1/memory/{id}/retract` | S | 软删除（保留墓碑 30 天） |
| `POST /v1/memory/{id}/feedback` | S | `{signal: useful|wrong|stale}` |
| `POST /v1/refs` / `GET /v1/refs/{id}` / `POST /v1/refs/resolve` | S | 创建、读取、批量解析（`Resolved|Gone|Forbidden`） |
| `GET /v1/refs/backlinks?kind=&target=` | S | 反向链接 |
| `PUT/DELETE /v1/scopes/{id}/pins/{ref_id}` | S | 置顶 |
| `GET /v1/events?scope=&types=&cursor=&limit=` | S, T:events.read | 事件查询 |
| `GET /v1/search?q=&kinds=&limit=` | S | 全局搜索。M2 保留消息、记录与记忆。M4 新增资料库路径、任务、机器人、自己及同组成员，合并限量并返回超时分类。见[命令面板](development/m4-command-search.md) |

迁移 0019 在 `admin.record_schemas` 注册内置类型的首版 JSON Schema。项目作用域保留路径 ID，`project` 记录使用 UUIDv7，并以 `scope_id` 唯一对应项目。项目创建与首版记录在同一事务，标题与归档状态通过作用域 API 更新。旧项目在迁移中补齐首版。记录写入时校验注册的模式，插件在 M7 接入新模式的注册流程。浏览器输入标记为 `trusted`，令牌写入的内容标记为 `untrusted`。

### 5.2 模型与用量（M2-08–M2-12）

| 方法与路径 | 认证 | 说明 |
| --- | --- | --- |
| `GET /v1/providers` | S | 自有账户与可用的实例账户（掩码） |
| `POST /v1/providers` | S↑, I | `{adapter, label, base_url?, credential}` → 保存后立即测试 |
| `PATCH /v1/providers/{id}` | S↑ | 标签、地址、`allowed`、替换凭证 |
| `DELETE /v1/providers/{id}` | S↑ | |
| `POST /v1/providers/{id}/test` | S | |
| `GET /v1/models` | S | 目录 × 我可用的账户 × 启用状态 |
| `PATCH /v1/models/{account_id}/{model}` | S | `{enabled}` |
| `GET/PUT /v1/routing` | S | 档案 → 有序绑定与条件（用户级）；项目、机器人级在各自对象上 |
| `GET /v1/usage?group_by=bot|project|model|provider&from=&to=` | S, T:usage.read | 来自 `usage_hourly` |
| `GET /v1/usage/windows` / `POST /v1/usage/windows/refresh` | S | 配额窗口及来源与时效 |
| `GET /v1/usage/cards` | S | OpenCode Go 与 DeepSeek 卡片数据（m27 §4.5） |
| `GET/POST/PATCH/DELETE /v1/usage/limits[/{id}]` | S | 用户限额 |
| `GET/POST/PATCH/DELETE /admin/v1/providers[/{id}]` | A↑ | 实例账户 |
| `POST /admin/v1/models/refresh` | A | 入队目录刷新 |

### 5.3 机器人、任务、会话（M2-13–M2-19）

| 方法与路径 | 认证 | 说明 |
| --- | --- | --- |
| `GET /v1/role-templates` | S | |
| `GET /v1/bots` / `POST /v1/bots` | S, T:bots.* / S, I | 创建：`{template, name, slug, projects, model_profiles?, instructions?}` |
| `GET/PATCH /v1/bots/{id}` | S, T:bots.* | 改设备范围、权限模式或打开工具需 S↑（[0011 §1.2](specs/0011-bot-model.md)） |
| `POST /v1/bots/{id}/pause` / `resume` | S | |
| `GET /v1/bots/{id}/sidebar` | S | 侧栏聚合（m21） |
| `GET /v1/bots/{id}/permissions/preview?action=` | S | 判定解释（M5） |
| `GET /v1/tasks?bot=&status=&scope=` / `POST /v1/tasks` | S, T:tasks.* | |
| `GET/PATCH /v1/tasks/{id}` | S, T:tasks.* | |
| `POST /v1/tasks/{id}/pause|resume|cancel` | S, T:tasks.write | |
| `GET /v1/tasks/{id}/runs` / `GET /v1/runs/{id}` | S | |
| `POST /v1/runs/{id}/interrupt` | S | |
| `GET /v1/runs/{id}/context` | S | 最后一次编译的解释（M3） |
| `GET /v1/conversations` / `POST /v1/conversations` | S, T:conversations.read / S | |
| `GET/PATCH /v1/conversations/{id}` | S | 标题、机器人、归档 |
| `GET /v1/conversations/{id}/messages?before=&limit=` | S, T:conversations.read | |
| `POST /v1/conversations/{id}/messages` | S, T:messages.write, I | `{content, reply_to?, thread_id?, task_id?}` → 201 返回消息，后台路由 |
| `PATCH /v1/messages/{id}` | S | 编辑自己的用户消息 |
| `POST /v1/messages/{id}/choose` | S | `{option_id}` → 202 保存选择和路由结果，相同选项可重试 |
| `GET /v1/conversations/{id}/activity` | S | 非用户发起的任务，用于唤醒标识（[0015 §5](specs/0015-group-collaboration.md)） |
| `GET /v1/conversations/{id}/memories` | S | 该会话产生的记忆改动，不含正文（[0016 §5](specs/0016-conversation-memory.md)） |
| `GET /v1/conversations/{id}/summaries?limit=` | S | 读取最新摘要，按覆盖边界倒序 |
| `POST /v1/conversations/{id}/summaries` | S | 202 确认手动摘要请求，返回 `queued` 和目标消息 ID |
| `GET /v1/notifications` / `POST /v1/notifications/read` / `PATCH /v1/notifications/{id}` | S, T:notifications.read | 个人根范围。按 `inbox/unread/later/digest` 分页并返回未读数。批量已读和单条已读、未读、稍后提醒、恢复支持 I |
| `GET /v1/notifications/tasks` | S | 未读任务通知对应的任务标题、对话、等待原因与最后回复摘录（≤100 条，≤600 字）。`private, no-store`；个人令牌不可用，见 0015 §5.3 |
| `GET /v1/notifications/{id}/action` | S | 在展开时复查当前审批、会话选择题或记忆问题。提交仍使用原业务接口 |
| `GET/PUT /v1/notification-settings` | S | 个人通知开关、最低优先级、摘要、时区与免打扰时段。PUT 支持 I，版本冲突返回 409 |

### 5.4 M3

| 方法与路径 | 认证 | 说明 |
| --- | --- | --- |
| `GET /v1/memory?scope=&kind=&tier=&q=&cursor=` | S, T:memory.recall | 在授权范围内按内容和摘要搜索，按读者可见层级筛选 |
| `POST /v1/memory/browse` | S | 个人记忆面板。范围可省略，支持内容、层级、类型、状态、最近七天和游标。使用请求体避免搜索词出现在地址中 |
| `GET /v1/memory/{id}` | S, T:memory.recall | 条目。M3 浏览器会话还可读取证据、谱系、最近一次确认使用的上下文元数据和墓碑 |
| `PATCH /v1/memory/{id}` / `DELETE /v1/memory/{id}` | S | 编辑后为 `confirmed`；删除内容与嵌入 |
| `POST /v1/memory/{id}/feedback` | S | 保留 M2 的 `useful`、`wrong`、`stale`。面板带上 `version`，删除时使用同名查询参数 |
| `POST /v1/memory/lineage/{id}/undo` | S | 沿用已合并的 `?target=change|episode|import`。路径参数随目标分别为变更、情节或导入任务 ID |
| `GET /v1/memory/questions` / `POST /v1/memory/questions/{id}` | S | `{answer: use_new|keep_old|keep_both}` |
| `GET /v1/episodes?scope=&q=&cursor=` / `GET /v1/episodes/{id}` | S, T:memory.recall | 情节与其消息 |
| `POST /v1/context/preview` | S | `{bot_id, query, conversation_id?}`，不调用模型 |
| `POST /v1/imports` | S↑ | multipart 上传（M4 前 ≤ 2 GB） |
| `GET /v1/imports`、`GET /v1/imports/{id}` | S | 最近 20 项、任务状态和预览 |
| `POST /v1/imports/{id}/sample`、`confirm`、`cancel` 和 `DELETE /v1/imports/{id}/data` | S | 试导入、全量、停止、撤销。前两项正文带版本与范围，后两项在查询参数中带版本 |
| `POST /v1/imports/{id}/octopus-review` | S | 按导入包与条目指纹匹配本人当前可核对的暂定记忆，只读，最多 20 条 |
| `GET /v1/evals/cases` / `POST /v1/evals/cases` / `DELETE /v1/evals/cases/{id}` | S | 个人用例分页、手动新增与删除，仅浏览器本人会话 |
| `POST /v1/evals/runs` / `GET /v1/evals/runs` | S | 个人集异步评估与最近 20 次汇总，仅浏览器本人会话。场景套件仍在 CI 中运行 |
| `GET /v1/evals/signals` | S | 本人近 30 个 UTC 自然日的使用后标错、询问和上下文 token 统计 |

本地代理的记忆工具不走 HTTP：设备客户端经已认证的设备连接发送 `call` 帧（`run_id`、工具名、参数），网关只在该设备上对应 invoke 活跃时执行（m02 §4.7）。

### 5.5 M4–M7

| 区域 | 端点 |
| --- | --- |
| 资料库 | `GET/POST /v1/library`、`GET/PATCH/DELETE /v1/library/{id}`、`POST /v1/library/{id}/restore`、`POST /v1/uploads`（init）、`GET/DELETE /v1/uploads/{id}`（进度与取消）、`PUT /v1/uploads/{id}/parts/{n}`、`POST /v1/uploads/{id}/complete`、`GET /v1/library/{id}/content`（Range，可选版本 ID）、`GET /v1/library/{id}/versions`、`POST /v1/library/{id}/versions/{v}/restore` |
| 设备文件 | `GET /v1/devices/{id}/files?path=&cursor=&limit=`、`GET …/files/stat?path=&hash=true`、`GET …/files/download?path=&inline=`、`GET …/files/content?path=&offset=&length=&version=`、`POST …/files/search`、`PUT …/files/content?path=&base_hash=`。写回需 `files.write`、`X-Mantle-Confirm: files.write` 和原文件 SHA-256。见[设备文件](development/m4-device-files.md)。 |
| 文档 | `POST /v1/documents`、`GET /v1/documents/{id}`、WS 频道 `document:<id>`、`POST /v1/documents/{id}/snapshot` |
| 评论 | `GET /v1/comments?target=`、`POST /v1/comments`、`PATCH /v1/comments/{id}`、`POST /v1/comments/{id}/resolve|accept|reject`、`DELETE /v1/comments/{id}?version=` |
| 办公文件 | `GET /v1/office` 查询能力、`POST /v1/library/{id}/office` 创建仅浏览器可发起的会话、`POST/GET …/office/preview` 请求并查询 PDF、`GET …/office/preview/content` 按版本读分段。见[选型与配置](development/m4-office-editor.md)。 |
| WOPI | `GET /wopi/files/{id}`、`GET/POST /wopi/files/{id}/contents`、`POST /wopi/files/{id}`（锁）；短期 `access_token` 绑定文件、用户、会话、打开记录和读写方式，回调另验编辑器签名 |
| 布局与模板 | `/v1/layouts[/{id}]`、`/v1/templates[/{id}]`、`POST /v1/templates/{id}/instantiate`、`GET /v1/template-instances`、`DELETE /v1/template-instances/{id}` |
| 动作日志 | [浏览器会话](development/m4-action-history.md)访问 `GET /v1/actions?scope=&actor=&cursor=&limit=`、`POST /v1/actions/{id}/undo`。敏感设置撤销需近期验证。开启 M4 后，直接调用设备命令需 `X-Mantle-Confirm: shell.exec` |
| 交接 | `POST /v1/handoffs`（`{refs, summary, next_step?, to_bot?|to_device?, layout?}`）→ 新任务或布局链接。`GET/DELETE /v1/handoffs/{id}` 打开或撤销设备交接 |
| 审批（M5） | `GET /v1/approvals?status=`、`POST /v1/approvals/reply`（会话登录、CSRF、一次性决定）、`POST /v1/approvals/{id}/approve|deny`（`{remember?}`，`remember` 需 S↑） |
| 触发器（M5） | `/v1/triggers[/{id}]`、`POST /v1/triggers/{id}/fire`、`GET /v1/triggers/{id}/fires`、`POST /v1/hooks/{trigger_id}/{secret}`（无会话；秘密常量时间比较；每触发器 60/分钟） |
| 工作流（M5） | `/v1/workflows[/{id}]`、`POST /v1/workflows/import` 预览、`POST /v1/workflows/import/confirm` 确认保存、`POST /v1/workflows/{id}/runs`、`GET /v1/workflow-runs/{id}`、`POST /v1/workflow-runs/{id}/cancel|signal` |
| 通知渠道（M5） | `/v1/notification-channels[/{id}]`、`POST …/{id}/verify`、`POST …/{id}/resend`、`POST …/activity`、`PUT …/schedule`，见[投递配置](development/m5-channels.md) |
| 设备网络（M6） | `POST /v1/devices/{id}/links`（经此设备添加）、`GET /v1/devices/graph`、`GET /v1/devices/{id}/agents`、`/v1/transfers[/{id}]`、`GET /v1/transfers/queue/recent`、`POST /v1/transfers/from-library`（自有设备、指定当前版本、确认写入，见 [m23](specs/modules/m23-file-transfer.md)）、`POST /v1/transfers/{id}/pause|resume|cancel`、`GET /v1/devices/{id}/proxy/{port}/{path}`（代理源，见 m11） |
| 插件（M7） | `GET /v1/plugins`（目录与已安装）、`POST /v1/plugins/install`（上传 `.mpk`，S↑）、`PATCH /v1/plugins/{id}`（启停、权限）、`DELETE /v1/plugins/{id}`、`/plugin-api/v1/*`（仅插件宿主经 Unix socket） |
| 导出与账户（M7） | `POST /v1/me/export`（S↑）、`GET /v1/me/exports/{id}`、`GET /v1/me/exports/{id}/download?token=`、`POST /v1/me/delete`（S↑，7 天冷静期） |
| 运维（M7，管理员） | `/admin/v1/backups/destinations[/{id}]`、`POST /admin/v1/backups/run`、`GET /admin/v1/backups/runs`、`POST /admin/v1/backups/runs/{id}/verify`、`GET /admin/v1/upgrade/plan` |
| MCP 与 ACP（M7） | `POST /v1/mcp`（Streamable HTTP，个人访问令牌）；工具：`memory.recall`、`records.query|put`、`tasks.create|update`、`messages.post`、`refs.open`；ACP 服务端在 `GET /v1/acp`（WebSocket，令牌认证） |

### 5.6 消息内容块

`messages.content` 是块数组，每块 `{"type": …}`：`text{text}`、`ref{ref_id, display}`、`attachment{library_item_id|blob}`、`tool_call{id, tool, args}`、`tool_result{call_id, ok, summary, data?, truncated}`、`choice{question_id, prompt, options:[{id,label}], answered?}`、`approval{approval_id}`、`notice{level, text}`、`code{language, text}`。服务端校验块类型与大小；客户端未知块显示为“不支持的内容”。

---

## 6. 实时协议、事件与作业

### 6.1 WebSocket（`GET /v1/ws`）

- 认证：Cookie 会话（握手时校验 `Origin` 等于 `MANTLE_PUBLIC_URL`）或 `Sec-WebSocket-Protocol: mantle.v1, bearer.<令牌>`。
- 帧（JSON）：客户端 `{"op":"subscribe","channels":[{"name":…, "cursor":…}]}`、`unsubscribe`、`ping`；服务端 `{"ch":…, "seq":…, "type":…, "data":…}`、`{"op":"error","code":…}`、`{"op":"resync","ch":…}`（游标太旧，客户端整体重新拉取）。
- 授权：订阅时按频道对象做与 HTTP 相同的读权限检查；授权失效（撤销、退出群组）时服务端发送 `{"op":"revoked","ch":…}` 并取消订阅。
- 背压：每连接出站队列 1,000 帧；进度类消息合并；队列满时对该频道发送 `resync`。
- 每用户最多 20 条连接，每连接最多 200 个频道。

| 频道 | 内容 | 里程碑 |
| --- | --- | --- |
| `devices` | 设备在线状态、库存变化 | M2（M1 的轮询改为推送） |
| `conversation:<id>` | `message.created`、`message.delta`、`message.completed`、`message.updated`、`summary.created` | M2，M4-12 在会话及文档频道附加易失的 `presence` 帧，`typing` 为活动状态。见[接口约定](development/m4-continuity.md) |
| `tasks:<bot_id>` | `task.*`、`run.*` | M2 |
| `notifications` | 个人 `notification.changed` 只提供用户标识和原因。客户端重读列表、未读数或设置 | M4 |
| `usage` | `window.updated`、`limit.reached` | M2 |
| `records:<scope>` | 记录变化 | M2 |
| `memory.review` | 候选新增与处理 | M3 |
| `document:<id>` | Yjs 同步与 awareness（二进制帧，Base64 包在 JSON 中） | M4 |
| `approvals` | 新审批与决定 | M5 |
| `triggers:<bot_id>` | 触发与结果 | M5 |
| `transfers` | [个人传输进度](development/m6-transfer-service.md#实时进度)。易失的 `transfer.progress` 提示仅供当前用户浏览器会话使用，收到后重读列表 | M6 |

已持久化的事件使用 `(xid, id)` 编码的不透明游标。流式事件保存消息 ID 和字符区间，网关只向通过会话读取权限检查的订阅者发送 `data.delta`。客户端可用事件游标恢复增量或读取持久化消息补齐。

### 6.2 事件目录（新增）

所有类型在 `substrate/event_types.py` 注册并带负载模型。属主规则：个人对象写入属主用户流；群组对象写入群组流（调用者需在 `group_write_ids` 中），群组的创建与成员变更写入操作者个人流。

| 领域 | 事件类型 |
| --- | --- |
| 群组 | `group.created`、`group.renamed`、`group.member_added`、`group.member_role_changed`、`group.member_removed` |
| 作用域与记录 | `scope.created`、`scope.updated`、`record.created`、`record.updated`、`record.deleted`、`record.linked`、`record.unlinked` |
| 记忆 | `memory.created`、`memory.updated`、`memory.retracted`、`memory.feedback`（M2 已有）；`memory.written`、`memory.undone`、`memory.question_opened`、`memory.question_answered`、`memory.maintained`、`episode.closed`（M3） |
| 模型 | `provider.created`、`provider.updated`、`provider.deleted`、`provider.status_changed`、`usage.limit_reached`、`usage.window_near` |
| 机器人与任务 | `bot.created`、`bot.updated`、`bot.paused`、`task.created`、`task.updated`、`task.status_changed`、`run.started`、`run.checkpoint`、`run.ended`、`run.lost`、`permission.decided` |
| 会话 | `conversation.created`、`message.created`、`message.edited`、`message.redacted`、`summary.created` |
| 导入 | `import.created`、`import.status_changed` |
| 文件与文档 | `library.item_created|updated|deleted`、`document.snapshot`、`comment.created|updated|resolved|deleted` |
| 收件箱 | `notification.changed`，仅个人通知频道，负载为 `user_id` 与 `reason`（`received`、`updated`、`settings`） |
| 自动化 | `approval.requested|decided|expired`、`trigger.created|updated|deleted|fired|settled|disabled`、`workflow.created|updated|deleted|run_started|step_changed|run_ended` |
| 设备网络 | `device.link_added|link_changed`、`agent.detected`、`agent.session_started|ended`、`transfer.started|completed|failed`、`outbox.fenced|adopted`、`guest.job` |
| 平台 | `plugin.installed|updated|removed`、`backup.completed|failed|verified`、`export.ready`、`account.deletion_scheduled`、`upgrade.completed` |

### 6.3 作业种类与定时器

| 种类 | 车道 | 触发 | 里程碑 |
| --- | --- | --- | --- |
| `memory.embed` | interactive | 记忆或情节写入（M3 起由本地嵌入工作进程执行） | M2 |
| `usage.rollup` | background | 每小时 :05 | M2 |
| `usage.poll_provider` | background | 有活动每 5 分钟，否则每小时 | M2 |
| `models.refresh_catalog` | background | 每日、手动 | M2 |
| `conversation.summarize` | background | 空闲 30 分钟、手动 | M2 |
| `notification.deliver` | interactive | 与源写入同事务入队，按用户投递或关闭。外部渠道同事务入队 | M4/M5 |
| `notification.send`、`notification.morning` | interactive、background | 渠道验证与外发，按用户时区汇总后安排下一次执行 | M5 |
| `episode.close` | background | 会话空闲 30 分钟、原生运行结束、ACP 会话结束或空闲 30 分钟、导入批次完成 | M3 |
| `memory.write` | background | 情节关闭（每情节一次） | M3 |
| `memory.schedule` | background | 每个 UTC 整点按页投递该小时到期的个人维护与询问过期作业。启动或漏过整点时补投当地当日已到期的作业 | M3 |
| `memory.nightly` | background | 每位活跃用户当地时间 03:00，未设置时区时按 UTC。按属主与当地日期去重，分页事务和进度见 [M3-09](development/m3-nightly-maintenance.md) | M3 |
| `memory.expire_questions` / `context.purge_traces` | background | 每日 | M3 |
| `import.parse` / `import.write` / `import.undo` | background | 导入流程 | M3 |
| `eval.run` | background | 个人集手动及每日 UTC 03:00。配置本地数据集后，每周一 UTC 03:00 运行 [LongMemEval 检索基线](development/m3-evaluation-baselines.md)，启动时补投最近一期 | M3 |
| `library.extract_text` / `library.preview` | background | 上传 | M4 |
| `library.gc_blobs` / `library.purge_trash` | background | 有待清理内容时按属主与 UTC 到期日合并排队 | M4 |
| `document.compact` | background | 每 200 条更新或 5 分钟 | M4 |
| `comment.suggest` | interactive | 用户在协同文档或当前资料库文本上明确指定机器人。只传引用、前后各 32 字符内的上下文及提问，按根评论去重 | M4 |
| `office.convert_pdf` | background | 首次请求预览时按文件版本去重，可在未启用 Collabora 时独立运行 | M4 |
| `attention.digest` | background | 早间与离开后返回 | M5 |
| `handoff.finished` | interactive | 要求回报的 Bot 交接任务完成或失败时同事务入队，唤醒发起方（[0015](specs/0015-group-collaboration.md)）；分工合作中取消、等设备或等额度时也入队，由牵头的汇总一次（[0022](specs/0022-teamwork.md)） | M8 |
| `trigger.tick` | interactive | 后台进程选主，空闲时每 0.5 s 查到期索引，允许误差 5 s | M5 |
| `workflow.wake` | interactive | 对应运行修订的 `wake_at`，包含最早的节点等待或全局停止检查 | M5-04 |
| `workflow.exhausted` | interactive | 领导锁 12 下回收已耗尽重试的唤醒，换新作业 ID 并清理对应修订 | M5-04 |
| `approval.expire` | background | 每分钟 | M5 |
| `device.recheck` | background | 进入设备等待时在同一事务排队，15 秒后按运行和纪元重查，退出等待即停止 | M5-02 |
| `transfer.cleanup` | background | 每日 | M6 |
| `backup.run` / `backup.verify` / `backup.prune` | background | 每日 03:00 / 每周 / 每日 | M7 |
| `export.build` / `account.delete` | background | 手动 / 冷静期满 | M7 |

### 6.4 单实例消费者与咨询锁键

| 消费者 | 锁键 `(473241, n)` |
| --- | --- |
| 事件分发器的持久消费者（触发器引擎、插件订阅） | `n = 10` |
| 触发器计时器 | `n = 11` |
| 工作流唤醒 | `n = 12` |
| 用量汇总 | `n = 13` |

（`n = 1` 原为事件追加锁，0022 之后不再使用，不复用。）

---

## 7. 核心流程

### 7.1 请求认证与主体（含群组，M2-01）

1. 网关解析 Cookie 会话或 Bearer 令牌（M1 已有），得到不含群组的主体。
2. `mantle.auth.memberships.attach(principal, store)`：读缓存 `membership:<user>`，未命中时调用 `public.mantle_memberships(user)`；`group_ids` = 全部群组，`group_write_ids` = 角色为 `owner`/`editor` 的群组。主体只能由 `mantle.auth` 重新签发。
3. 个人访问令牌同样附加群组；令牌授权（`scope_pattern`）在其上再做限制。
4. 成员关系变更后 `NOTIFY mantle_cache 'membership:<user>'`，并对该用户的 WebSocket 连接重新校验订阅。

### 7.2 聊天：发送到流式回复（M2）

```mermaid
sequenceDiagram
  participant C as Web
  participant G as 网关
  participant R as 路由器
  participant S as 监督器
  participant A as 运行时
  participant M as 模型网关
  C->>G: POST /conversations/{id}/messages（幂等键）
  G->>G: 同一事务写消息、事件、路由作业和幂等响应
  G-->>C: 201 消息（< 150 ms）
  G->>R: route(message)（后台任务）
  R-->>G: new_task | steer(run) | answer(question) | ask(candidates) | chat_only
  alt new_task
    G->>S: 创建 task(queued) → start
    S->>A: execute(run)
    A->>M: stream(请求)
    M-->>A: token / tool_call / usage
    A-->>C: WS message.delta（每 50 ms 或 32 token 合批）
    A->>A: 工具调用 → 权限判定 → 执行 → 结果
    A-->>C: WS message.completed、run.ended
  else steer
    G->>S: 保存 steering_messages
    S->>A: 下一个安全点注入
  end
```

- 路由作业由网关进程领取，路由标记与效果原子提交。运行由取得租约的网关进程执行。租约有效期 30 秒，每 10 秒续期。进程失联后，其他进程将过期运行标为 `lost` 并创建下一次尝试。M5 之前仅调用模型和底座工具。
- 运行在安全点读取转向和中断。暂停与取消通过 `mantle_events` 分发已提交的 `run.ended` 事件来停止活动流。状态和消息写入校验运行 ID 与租约纪元。
- `chat_only`：没有机器人被提及且会话不是机器人会话时（例如 M4 的群组闲聊），不启动运行。

### 7.3 工具调用与权限判定

```
工具调用 → JSON Schema 校验参数
         → ActionRequest{类别, 作用域, 设备, 金额, 污染来源, 是否不可逆}
         → 权限引擎（§9.2）→ allow | ask | deny
             ask  → approvals 行 + 通知 → 运行 waiting(on=approval)；决定后恢复
             deny → 工具结果 {ok:false, reason}（模型可见）
         → 执行（超时默认 60 s）→ 结果截断 8,000 token → tool_result 块 + 事件
```

M2 未接入权限引擎时，原生机器人的工具集合只包含 `read`、`record.write`、`memory.write` 类工具，其余工具不注册。

### 7.4 情节、写入与上下文编译（M3）

见 m02。实现要点：

1. 会话空闲、运行结束或本地代理会话结束 → `episode.close` 以属主租户上下文切分与摘要（档案 `summarize`，本地模型），写 `episodes`，入嵌入队列，追加 `episode.closed`。
2. `memory.write` 对每个情节做一次档案 `distill` 调用，得到对记忆的操作；按 m02 §4.2 的规则在同一事务中提交或生成询问，写 `memory_lineage` 与 `memory.written`。询问以选择块发到原会话（每天至多 3 条），回答经 `POST /v1/messages/{id}/choose` 进入 `memory_questions`。
3. 编译器只通过 `substrate` 契约读取，所有读取都在运行主体的租户事务中；生成稳定、召回、会话三块，`prefix_hash` 与条目写入 `context_traces`。
4. 本地代理会话（F-02 运行时）只取稳定块与召回块；同一 ACP 会话后续提示只发增量，已发 id 存于 `runs.checkpoint`。

### 7.5 触发器到任务（M5）

1. `trigger.tick`（选主）查询 `next_fire_at <= now` 的启用触发器（经 `public.mantle_due_triggers(p_now, p_limit)`，maintenance 持有，返回 `(owner_id, trigger_id)`）。每批按属主轮流选取，优先处理准点任务，最多并发 8 笔属主事务。
2. 以属主身份锁定定义并复查账号状态。命中原触发记录时复用结果。新触发在同一事务中按模板创建任务、写入带复合唯一约束的 `trigger_fires`、推进 `next_fire_at` 并追加 `trigger.fired`。任务先写入使触发记录的任务外键立即生效，事务失败则整体回滚。
3. 事件触发器由分发器的持久消费者驱动：读到事件 → 对订阅了该类型的触发器求 CEL 条件 → 同上。
4. 连续 5 次失败后停用并通知。`task.updated` 的终态只结算一次，过期配置的结果只更新对应触发记录。
5. 定时与事件分别使用 §6.4 的 11 和 10 号锁。事件通过 `admin.events_since` 读取，整批完成才推进 `admin.trigger_dispatch` 的事务与事件位置。缺席检测等待首次观察时仍在写入的事务结束后再查窗口，避免把未提交的事件误判为缺席。见[运行说明](development/m5-triggers.md)。

#### 任务唤醒（M5-06）

监督器领取运行租约后，在展开触发器或工作流的私有输入前构建[唤醒包](specs/modules/m18-wake-context.md)。读取权限必须为允许。会话任务还要核对机器人仍是成员。只统计同会话消息及未答问题，后台任务按明确的作用域统计。复用之前的结果时，触发器要求同一代定义，工作流要求同一次运行中的同一节点。机器人版本变化后不传递上次摘要。

同一激活只保存一次。写入时锁定任务和运行，核对租约、纪元与设备，更新 `runs.checkpoint.wake` 和 `runs.wake`。有活动会话才在同一事务写一条 `role=system`、`kind=wake` 的简短提示。后台任务不创建会话。模型收到的简报以不可信用户资料呈现，独立于稳定前缀。正文和上次结果合计最多占窗口的 10%。执行权限及剩余额度仍由工具和模型网关逐次判定。见[范围与验证](development/m5-wake.md)。

### 7.6 放置与设备作业（M5）

M5-02 的入口为 `PUT /v1/bots/{id}/placement` 和带 `device_job` 的 `POST /v1/tasks`，均要求本人近期验证。详见[接口与恢复语义](development/m5-placement.md)。设备运行只保存步骤游标。未确认的外部效果需要重新审批。跨网关通过已验证连接写入的功能标志选择持有连接的网关。

1. 运行需要设备能力时，放置引擎（m08 §4.2）选出设备 → `runs.device_id`、`lease_epoch += 1`。
2. 网关经设备连接发送 `invoke{op, args, run_id, lease_epoch}`；设备端执行（`compute.job` 在容器或子进程中，`shell.exec` 按本地策略）。
3. 进度与结果走 `progress`/`result` 帧（M6 起经设备 outbox）；服务器校验 `lease_epoch` 等于当前纪元，否则围栏（`outbox.fenced`）。
4. 设备离线超过租期 → `lost` → 按迁移类别重新放置；`device_bound` 的运行等待设备（`waiting(on=device)`）。

### 7.7 审批（M5）

审批卡片在收件箱、会话（`approval` 块）和外部渠道出现；三处任一决定即生效（`approvals` 行用 `WHERE status = 'pending'` 原子更新），M4 收件箱随 `notification.changed` 重新读取。M5 其余入口随 `approval.decided` 事件刷新。外部卡片只携带本站 `/approvals?focus=…` 的入口。未建立外部账号与 Mantle 会话等价的认证机制，先回本站复核该条请求，禁止在链接中作决定。自然语言回复经 `classify` 档案映射，置信度 < 0.9 时追问。

### 7.8 外部代理委派（M6）

见 m10。服务端组件：`runtime` 中的 `ExternalAgentBackend` 实现与原生工具循环相同的 `RunBackend` 协议，事件流经设备连接转发；权限请求转为 §7.3 的 `ActionRequest`（来源 `untrusted`，高风险一律询问）。

### 7.9 导入（M3）

见 [m28](specs/modules/m28-knowledge-import.md) 和[验证说明](development/m3-knowledge-import.md)。上传后由 `import.parse` 流式解析并脱敏，预览提供数量、20 个样本与预计时长。用户先选择映射与排除范围，可选实际写入最多 20 个会话再按同一范围继续。独立的 `import.write` 在事务外执行本地分析，随后在同一事务内写入最多 500 条消息及其情节、候选记忆和检查点。这样撤销后不会有独立的摘要或通用写入器作业重新创建同一批数据。只采用用户原话和平台保存的记忆，保持 `tentative`，不产生询问。撤销时 `import.undo` 按来源分批清理，并保留其他来源与用户后来的改写。

M3-11 的[旧库记忆核对](development/m3-octopus-migration.md)沿用 0041 的来源关联。只读导出器在旧服务核对手写证据，生成与文件对应的私有指纹报告。可编辑的报告只帮助本人找到条目。浏览器逐条确认后才用带版本的记忆编辑接口提交正文，用户确认结果在撤销原导入后保留。

### 7.10 备份、恢复、升级（M7）

见 m16、m15。备份作业以 `mantle_backup` 连接运行 `pg_dump -Fc`（worker 镜像包含 PostgreSQL 客户端），blob 增量上传，秘密目录以备份口令加密；恢复由 `mantle-admin restore` 在停机实例上执行；升级由 `mantle-admin upgrade` 编排维护模式、迁移、冒烟检查与回滚。

---

## 8. 模型网关要点（M2）

完整规格见 m27。实现结构：

| 组件 | 位置 | 说明 |
| --- | --- | --- |
| `ModelGateway` | `mantle.models.gateway` | `complete`、`stream`、`embed`；负责选择绑定、限额预扣、令牌桶、熔断、故障转移、用量记录 |
| 适配器 | `mantle.models.adapters.{openai_compat,openai,deepseek,opencode_go,anthropic}` | `httpx2` 异步客户端，连接池按账户；流式 SSE 解析器共用 |
| 凭证 | `mantle.models.credentials` | 信封加密：`user_data_keys` 的 DEK（AES-256-GCM，以 `data_key` 包装），AAD = `account_id`；解密结果只在调用期间存在于内存 |
| 路由 | `mantle.models.routing` | 档案 → 绑定列表；级联（实例 → 用户 → 项目 → 机器人 → 任务）；条件求值 |
| 熔断与令牌桶 | `mantle.models.health` | 进程内状态；多进程各自维护（不共享） |
| 用量 | `mantle.models.usage` | 每次调用写 `usage_records`（批量、异步，失败重试，最多丢失进程崩溃前 1 秒内的记录并在指标中计数） |
| 定价 | `mantle.models.pricing` | 价格与峰谷表为带生效日期的版本化数据（`src/mantle/models/data/prices/*.json`），按调用时间计价 |
| 本地嵌入（M3） | `mantle.models.embedding` + 工作进程 `mantle-embed` | Qwen3-Embedding-0.6B（ONNX Runtime，CPU）；`embed()` 经本地管道调用，用量按零费用记录 |
| 设备供应商（M3） | `mantle.models.adapters.device` | 把档案 `summarize`、`distill` 的 `complete` 发到 GPU 设备的 `model.complete` 操作（设备端 Ollama 或 llama.cpp）；不可达时作业等待 |
| 回放 | `mantle.models.replay`（已有骨架） | 规范化请求哈希 → 录制响应；CI 只用回放与 `sim/provider.py` |

限额预扣：调用前按最大输出估算费用。M2 网关在单进程内按用户串行检查 `usage_limits` 对应窗口和待结算预扣，再将已完成请求的实际费用写入数据库。多进程共享预扣须先实现数据库里的持久预留，并以咨询锁（键为限额 id）串行更新。

---

## 9. 安全模型（汇总）

### 9.1 动作类别与默认值（“询问高风险”预设）

| 类别 | 例子 | 默认 |
| --- | --- | --- |
| `read` | 检索记忆、读记录、读文件 | allow |
| `record.write` | 写记录 | allow |
| `memory.write` | 写记忆 | allow（自动记忆仍经蒸馏闸门） |
| `files.write` | 写设备文件、资料库 | ask |
| `device.exec` | `shell.exec` | ask |
| `device.admin` | `device.run` 带 `admin`（以 root 运行，0011 §1.4） | ask；任何预设都不放开，`deny` 规则才禁止 |
| `job.launch` | 提交设备作业 | allow（在限额内） |
| `job.move` | 迁移运行到其他设备 | allow |
| `trigger.create` | 创建触发器、工作流 | ask |
| `agent.elevate` | 外部代理提权请求 | ask |
| `external.send` | 发邮件、发消息到外部、Webhook | ask |
| `spend` | 超出限额的费用 | ask |
| `delete` | 删除任何对象 | ask |
| `share.outside_project` | 把内容发到项目外的作用域 | ask |
| `device.share` | 改设备授权 | deny（只能由用户在界面操作） |

### 9.2 判定顺序

1. 网关：认证、令牌授权（`scope_pattern × ops`）、限速。
2. 数据库：RLS 决定对象是否可见（不可见即 404）。
3. 权限引擎：规则（最具体者胜）→ 预设默认 → 叠加约束只收紧：污染（高风险强制 ask）→ 不可逆（至少 ask）→ 用量限额 → 夜间策略（`quiet` 时外发延后）。
4. 设备本地策略（最终裁决）。
5. 沙箱（插件、面板、代理工作区）。

每次判定写 `permission.decided`（类别、结果、规则、是否污染），供“为什么问我”的解释界面使用。

### 9.3 密钥与加密清单

| 材料 | 存放 | 用途 |
| --- | --- | --- |
| `password_pepper`、`token_hmac_key` | 秘密目录 | M1 已有 |
| `data_key`（含 `.vN`） | 秘密目录 | 包装每用户 DEK；登录前的 M1 加密数据 |
| 每用户 DEK | `user_data_keys`（包装后） | 供应商凭证、通知渠道凭证、插件配置秘密；M7 起可选加密消息、记忆、记录、blob |
| 设备 CA | 秘密目录 | M1 已有 |
| Webhook 秘密 | 只存 HMAC | 触发器入口 |
| 备份口令 | 不存服务器 | 加密备份中的秘密目录 |
| 插件包签名公钥 | 安装时显示指纹并存入 `plugin_installs.manifest` | 校验插件包 |

### 9.4 必须有测试证明被拒绝的路径（新增）

- 群组 editor 不能修改成员与角色；非成员看不到群组、成员、群组作用域下的任何对象。
- 实例供应商账户对不在 `allowed` 中的用户不可见、不可用；凭证不出现在任何响应、日志、事件、模型上下文。
- 机器人不能读取知识边界外的项目作用域（编译器与工具两条路径）。
- 污染会话中的高风险工具调用必须询问；审批卡显示污染来源。
- WebSocket 订阅在授权撤销后立即失效。
- 访客不能通过共享设备读取设备属主的文件，除非授权包含对应路径。
- 插件不能访问未声明的记录种类、网络域名或其他用户数据；面板 iframe 不能读取主站 Cookie。

---

## 10. Web 客户端

### 10.1 路由表（最终）

| 路由 | 页面 | 里程碑 |
| --- | --- | --- |
| `/login`、`/signup`、`/verify`、`/reset`、`/setup` | 身份 | M1 ✅ |
| `/settings/security`、`/settings/account` | 账户 | M1 ✅ |
| `/devices`、`/devices/:id`、`/invitations/:code` | 设备与共享 | M1 ✅ |
| `/admin/*` | 管理员 | M1 ✅ |
| `/` | 工作区壳：左侧机器人与会话列表，中间聊天，右侧机器人侧栏 | M2 |
| `/c/:conversationId` | 会话（深链） | M2 |
| `/bots/new`、`/bots/:id/settings` | 机器人向导与设置 | M2 |
| `/tasks` | 全部任务（筛选） | M2 |
| `/settings/providers`、`/settings/models`、`/usage` | 供应商、模型、用量 | M2 |
| `/groups`、`/groups/:id` | 群组与成员 | M2 |
| `/memory`、`/memory/review`、`/memory?view=weekly`、`/imports/:id` | 记忆、审阅、每周摘要、导入 | M3 |
| `/library?scope=…`、`/p/library?scope=…`、`/files/:deviceId`、`/p/files:<uuid>`、`/d/:documentId` | 资料库、设备文件、文档 | M4 |
| `/workspace?scope=…`、`/p/:panel?scope=…` | 分屏工作区与独立面板链接，权限及恢复规则见 [m07 §3.4](specs/modules/m07-workspace-ui.md#34-m4) | M4 |
| `/inbox` | 收件箱 | M4 |
| `/actions` | 按操作者与范围查询个人动作和撤销 | M4 |
| `/automations`、`/automations/triggers/:id`、`/automations/workflows`、`/automations/workflows/:id` | 自动化 | M5 |
| `/approvals` | 审批 | M5 |
| `/network` | 设备图、中继、传输 | M6 |
| `/plugins`、`/settings/export`、`/admin/backups` | 平台 | M7 |

### 10.2 结构

- 已有：`src/api`（OpenAPI 生成客户端、CSRF 刷新）、`src/features/*`、`src/ui`、`src/i18n`。
- 新增 `src/realtime/`：单例 WebSocket 客户端（重连指数退避 0.5–30 s、订阅表、每频道游标、`resync` 处理），把事件写入 TanStack Query 缓存（`queryClient.setQueryData`）；断线状态条。
- `src/features/layouts/` 管理 M4 布局树，`src/panels/` 实现 `PanelDefinition`、首方注册表和宿主。M2 保留原页面。M4-02 的文档面板先编辑已有 `note` 记录。M4-06 引入协同文档。见[面板 SDK](development/m4-panel-sdk.md)。
- 聊天：虚拟列表（`@tanstack/react-virtual`）；流式增量按 `(message_id, seq)` 重组；Markdown 渲染（`react-markdown` + `rehype-sanitize`，禁原始 HTML）与代码高亮（`shiki`，按需加载语言）；输入框 `@`/`#`/`/` 补全。
- `src/features/viewers/` 是资料库和设备文件共用的[只读查看器](development/m4-file-viewers.md)。宿主限定文件版本和读取范围，PDF 由独立沙箱中的 `pdfjs-dist` Worker 解析，沙箱绘制后只返回位图和页码信息。笔记本 HTML 在另一空权限沙箱中显示。
- [协同文档](development/m4-collaborative-documents.md)（M4-06）使用 `yjs`，分别与 CodeMirror 6（Markdown）和 ProseMirror（富文本）绑定。浏览器在 IndexedDB 保留本地更新，网关在 `document:<id>` 频道交换差量。`mantle.files.documents` 以 `pycrdt` 合并日志。只有展示所需的正文会写入资料库版本。
- [选区评论](development/m4-comments.md)（M4-07）保留引用及上下文。服务端验证 Yjs 两个端点所属的字符。普通文本可展示近似匹配。用户确认接受时只修改精确选区，复查当前修订。设备确认操作先提交写入意图，再连接设备，最后核对意图并保存收据。
- 插件面板（M7）：跨源 iframe（`sandbox="allow-scripts"`），`postMessage` 桥只暴露面板 SDK。
- 体积预算：初始壳 < 300 KB gzip（CI 检查）；聊天、文档、PDF、管理员各为独立分块。

---

## 11. 设备端

| 模块（`device/src/mantle_device/`） | 内容 | 里程碑 |
| --- | --- | --- |
| `connection.py`、`enrollment.py`、`inventory.py`、`storage.py`、`cli.py` | 已有 | M1 ✅ |
| `invoke.py` | `invoke` 分派、本地策略（`~/.config/mantle/policy.toml`：允许的能力、根目录、端口、`shell.exec` 规则） | M5 |
| `jobs.py` | `compute.job`：容器（Docker/Podman）优先，否则子进程；资源限制；日志分块；取消 | M5 |
| `files.py` | 文件服务（根目录限制、`O_NOFOLLOW`、分页、内容哈希） | M4 |
| `outbox.py` | SQLite outbox 与缓存（m12） | M6 |
| `transfer.py` | 分块传输、局域网临时端点 | M6 |
| `relay.py` | SSH 链路与隧道（使用本机 `ssh`，不接触密钥） | M6 |
| `agents/` | 适配器目录、ACP 客户端、CLI 包装、PTY 终端、本地 MCP 服务器 | M6 |
| `update.py` | 签名校验与自更新 | M7 |

协议 v4 的特性开关（`hello.features`）：`invoke`（M5）、`outbox`（M6）、`transfer`（M6）、`relay`（M6）、`agents`（M6）、`guest.v1`（M6）、`update`（M7）。服务器只对双方都声明的特性发送相应帧。

---

## 12. 测试与验收

- 分层、模拟器、端到端旅程、故障不变量见 [m30](specs/modules/m30-testing.md)。
- 每个新租户表：契约测试（fake 与 PostgreSQL 同一组用例）、隔离注册表条目、目录测试自动覆盖。
- 每个新 `public.mantle_*` 函数：调用者绑定测试（GUC 不是调用者时返回 `not_found`）、角色测试、并发测试（涉及计数与最后一个 owner 的函数）。
- 每个新端点：认证缺失、权限不足、跨租户、校验失败、成功；写端点的幂等重放。
- 每个 WS 频道：订阅授权、撤销后失效、游标补发、`resync`。
- 每个作业种类：幂等（同一负载执行两次结果相同）、失败重试、死信。
- 模型相关：只用 `sim/provider.py` 与录制回放；路由分类器与审批回复用标注集回归（m22、m09）。
- 里程碑退出门槛：路线图 §2；基准目标：m29。

---

## 13. 实施顺序

### 13.1 M2 关键路径

```
M2-01 群组 → M2-02 作用域 API → M2-03 记录 ─┬→ M2-05 引用与置顶
                                           └→ M2-13 机器人 → M2-14 任务与运行 ─┐
M2-04 记忆（依赖 M2-02、C-07）→ M2-07 中文全文                                    │
M2-06 分发水位 + WS 中枢（独立，可并行）                                            │
M2-08 供应商 → M2-09 适配器 → M2-10 用量 → M2-11 路由 → M2-12 用量卡片             │
                                       M2-15 运行时（依赖 M2-11、M2-14）←──────────┘
                                       M2-16 会话（依赖 M2-14）
                                       M2-17 监督器与路由器（依赖 M2-15、M2-16）
                                       M2-18 摘要；M2-19 Web；M2-20 退出验证
```

可并行的三条线：底座线（01→02→03→05、04→07）、模型线（08→12）、实时线（06）。机器人线在底座线 03 与模型线 11 之后汇合。

### 13.2 里程碑之间

M3 依赖 M2 的记忆、会话、运行；M4 依赖 M2 的引用与会话、M1 的设备；M5 依赖 M2 的运行与 M4 的通知收件箱（可先用 M2 的应用内通知）；M6 依赖 M5 的放置与审批；M7 依赖全部。M4 与 M5 可以由两条线并行推进。

### 13.3 每个工作项的提交方式

一个工作项一个分支与 PR（`m<里程碑>/<编号>-<描述>`）；PR 描述列出实现了本文件与对应规格的哪些节、偏离之处；CI 全绿后合并，合并时更新路线图状态。涉及迁移、RLS、认证、加密、设备协议、插件沙箱的 PR 合并前请求评审。

---

## 14. 待决策项与默认选择

不再阻塞开发：每项给出默认选择，工作项开始时可以用基准推翻，推翻须更新本文件。

| # | 问题 | 默认 | 决定时机 |
| --- | --- | --- | --- |
| Q1 | 中文分词 | 默认镜像使用 `mantle_search_text` 与 `mantle_search_query` 实现中日韩逐字短语检索。个人租户查询的标注召回与延迟支持这一选择。[三方基准](development/m2-cjk-search.md) | M2-07 已定 |
| Q2 | 嵌入模型 | Qwen3-Embedding-0.6B（1,024 维），服务器 CPU 本地运行；bge-m3 为对照，只在个人集上更高时替换；不使用托管嵌入 | M3-02 评估 |
| Q3 | 办公编辑器 | Collabora Online（WOPI），作为可选 Compose profile | M4-08 |
| Q4 | 插件运行时 | 首发只有 Python 宿主与 HTTP 插件；WASM 推迟到 1.0 之后 | M7-01 |
| Q5 | 群组会话中机器人的可见性 | 每个机器人只读取群组作用域与其属主授权给群组的项目 | M4 |
| Q6 | 运行执行位置 | 服务器进程内 asyncio 任务（只调用模型与底座工具），设备工作经放置引擎 | 已定 |
| Q7 | 移动端 | 只做 PWA，不做原生应用 | 已定 |

---

## 15. 对模块规格的修正

以下规格内容由本文件取代，修改对应规格时以此为准：

| 规格 | 修正 |
| --- | --- |
| m01 §2.2、§2.3 | 群组迁移 0018，记录 0019，记忆 0020；成员关系函数由 `mantle_maintenance` 持有，成员与群组只能经函数修改（§4.2） |
| m06 | 分页参数统一 `cursor`（D-6）；新增授权操作见 §5 |
| m13 §2 | 信任级别沿用三级枚举和 `provenance`（D-3）。`runs.tainted_by` 随 0028 建立，M3-01 复用该列 |
| m02、m13、m14、m28 | 已按 M3 重新设计更新（2026-12-10）；迁移 0037–0041b 见 §4.1 |
| m20 §2 | 会话相关表为 0029，使用 0023 的全文索引函数。会话存储位于 `mantle.substrate.conversations` |
| m22 §2 | 任务与运行为 0028，路由作业过滤与运行回收为 0030 |
| m25 §25.3、§25.4、§25.6 | 应用内通知使用 0041h，动作日志使用 0041i，模板为 0042，通知渠道为 0046 |
| m27 §2、§4.1 | 供应商、用量和路由的实际迁移为 0024、0025、0026。当前供应商凭证使用实例 `data_key` 加密，并绑定账户 ID |
| m29 §4 | 分发器使用事务号水位（D-2）；单实例消费者锁键见 §6.4 |
| m05、m09–m12、m16、m19、m23、m24 | 迁移编号按 §4.1 |
| 路线图 §6 | 由 §4.1 取代 |
