# m01 个人底座：作用域、记录、记忆、事件

里程碑：M1（事件）、M2（其余） · 包：`mantle.substrate`（全部） · 依赖：`core` · 技术设计：[模块 1](../../mantle/design/technical-design.md#module-1-personal-substrate)、[租户](../../mantle/design/technical-design.md#scope-levels-and-multi-user-tenancy)、[核心数据模型](../../mantle/design/technical-design.md#core-data-models)

## 1. 范围

底座是唯一的持久层。本规格定义作用域、群组、类型化记录、记忆条目（存储与检索；生命周期规则在 m14）、事件日志与 outbox、作用域导出的数据形态（导出流程在 m16）。

| 版本 | 内容 |
| --- | --- |
| M1 | 事件表、事件追加、事件类型注册、审计查询 |
| M2 | 群组与成员、作用域树 API、记录与模式、链接、版本、记忆条目与嵌入、检索、事件订阅 |
| M3 | 记忆谱系、整理、审阅支持（m14） |

## 2. 数据模型

所有表为 `public` 租户表（系统设计 §4.2 的全部规则适用）。

### 2.1 事件（0005）

```sql
events (
  id bigint GENERATED ALWAYS AS IDENTITY,
  ts timestamptz NOT NULL,
  owner_kind owner_kind NOT NULL, owner_id uuid NOT NULL,
  scope_id text,                 -- 可空：账户级事件
  actor jsonb NOT NULL,          -- {"kind": "user|bot|device|system|plugin|app", "id": "...", "via": "session|pat|..."}
  type text NOT NULL,
  payload jsonb NOT NULL,        -- 已脱敏
  trust trust_level NOT NULL DEFAULT 'internal',
  request_id uuid,
  PRIMARY KEY (id, ts)
) PARTITION BY RANGE (ts);
-- 索引: (owner_id, scope_id, id)；(owner_id, type, id)；BRIN(ts)
event_cursors (consumer text PRIMARY KEY, last_event_id bigint NOT NULL, updated_at timestamptz)
```

- 分区按 UTC 月份。迁移创建当月与下月；worker 维护未来分区属于 C-07。父表和分区均显式启用并强制 RLS。应用只通过父表读写，分区不给应用直接权限。目录检查同时覆盖父表和分区。
- 事件为追加记录，应用可以查询和追加有权限的行。全局事件由维护流程写入；个人和群组追加分别要求本人和群组写授权。`scope_id` 非空时必须使用事件的属主前缀，路径段采用已知作用域类型和 `[a-z0-9-]{1,64}` 的 slug，同时接受旧数据中的裸 slug 段。它保留历史引用，删除作用域后仍可审计。
- `event_cursors` 是系统表（不是租户数据），放在 `admin` 模式，经 `SECURITY DEFINER` 函数 `admin.advance_cursor(consumer, last_id)`、`admin.cursor(consumer)` 访问；目录测试的函数白名单同步更新。上面 DDL 中的 `event_cursors` 因此建在 `admin` 模式。
- `admin.cursor` 对不存在的消费者返回 0。消费者名限定为 1–128 个 ASCII 字符，以字母或数字开头，其余可用字母、数字、`_`、`.`、`:`、`-`。推进游标只允许非负值并取已有和新位置中的较大值。事件读取走租户事务；内部 `admin.events_after(p_after bigint, p_limit int)` 从指定 id 之后按 id 顺序最多返回 200 条，只返回 `id, owner_kind, owner_id, scope_id, type`。分发器按授权的租户事务读取负载。

### 2.2 群组（0012）

- `groups (id, owner_kind='group', owner_id = id, name, created_by)`：群组自身的属主就是它自己。
- `group_members (group_id, owner_kind='group', owner_id = group_id, user_id, role owner|editor|viewer, added_by, created_at)`，主键 `(group_id, user_id)`。
- 成员关系查询发生在构造 `Principal` 时：`SECURITY DEFINER` 函数 `public.mantle_memberships(p_user uuid)` 返回 `(group_id, role)`，只授予 `mantle_app`。

### 2.3 记录（0013）

```sql
record_schemas (type text, version int, json_schema jsonb, summary_template text, plugin text,
                scope_kinds text[], PRIMARY KEY (type, version))      -- admin 模式，全局
records (id uuid PK, owner_*, scope_id text, type text, schema_version int, body jsonb,
         version int NOT NULL DEFAULT 1, created_by jsonb, updated_by jsonb, created_at, updated_at)
record_versions (record_id, owner_*, version, body, actor jsonb, created_at, PK(record_id, version))
record_links (owner_*, src_id, rel, dst_id, created_at, PK(src_id, rel, dst_id))
```

- `records.scope_id` 外键 `(scope_id, owner_kind, owner_id) → scopes`。
- `record_schemas` 放 `admin` 模式（全局、由插件注册），应用经函数读取；schema 校验在服务层用 `jsonschema`（M2 引入依赖）。
- 链接两端必须同属主；跨属主引用一律用 m25 的 `Ref`。
- 热字段：插件可声明需要索引的 JSON 路径，迁移生成表达式索引（M7）。

### 2.4 记忆（0014）

```sql
memory_items (id uuid PK, owner_*, scope_id text, kind text, text text, state text,
  trust trust_level, confidence real CHECK (0..1), valid_from, valid_to,
  supersedes_id uuid, sources jsonb,            -- [Ref id, ...]
  import_job_id uuid, created_by jsonb, last_used_at, use_count int, last_confirmed_at,
  tsv tsvector GENERATED ALWAYS AS (...) STORED, created_at, updated_at)
memory_embeddings (item_id uuid PK, owner_*, model text, dims int, embedding vector, created_at)
```

- `kind` ∈ m14 的记忆种类；`state` ∈ `candidate|active|superseded|expired|retracted|archived`。
- 嵌入维度在 M3 选定模型后固定；M2 先建 `vector(1024)` 与 HNSW 索引（`vector_cosine_ops`），换模型通过新列迁移。
- 记忆条目从不就地改文本：修订创建新条目并把旧条目置为 `superseded`。

### 2.5 作用域（已有 0001）

`scopes.kind` ∈ `user|group|global|domain|project|task|agent|device|session`；`settings` jsonb 存作用域级配置（编译器预算覆盖、摘要设置等，各模块规格定义键名）。

## 3. 接口

`substrate/<domain>_protocol.py` 中的契约（全部方法第一个参数为 `TenantContext`，返回不可变记录）：

```python
class EventLog(Protocol):
    async def append(self, ctx, event: EventDraft) -> Event                 # 在调用方事务中，见 §4.1
    async def list(self, ctx, *, scope_id: str | None, types: set[str] | None,
                   after: int | None, limit: int) -> list[Event]

class Scopes(Protocol):
    async def get(self, ctx, scope_id) -> Scope | None
    async def children(self, ctx, scope_id, *, limit, after) -> list[Scope]
    async def ancestors(self, ctx, scope_id) -> list[Scope]               # 由近到远
    async def create(self, ctx, draft: ScopeDraft) -> Scope              # id 由服务端生成路径
    async def update(self, ctx, scope_id, patch, *, if_version) -> Scope

class Records(Protocol):
    async def put(self, ctx, draft: RecordDraft, *, if_version: int | None) -> Record
    async def get(self, ctx, record_id) -> Record | None
    async def query(self, ctx, q: RecordQuery) -> Page[Record]           # 按 scope、type、更新时间、JSON 路径相等过滤
    async def history(self, ctx, record_id, *, limit) -> list[RecordVersion]
    async def link(self, ctx, src, rel, dst) -> None
    async def links(self, ctx, record_id, *, direction) -> list[RecordLink]

class Memory(Protocol):
    async def write(self, ctx, draft: MemoryDraft) -> MemoryItem
    async def supersede(self, ctx, old_id, draft) -> MemoryItem
    async def set_state(self, ctx, item_id, state, *, reason) -> None
    async def search(self, ctx, req: MemorySearch) -> list[MemoryHit]    # 全文 + 向量候选，评分在 m02
    async def touch(self, ctx, item_ids: list[UUID]) -> None             # 使用计数，异步批量
```

HTTP（M2）：`/v1/scopes`、`/v1/scopes/{id}`、`/v1/records`（查询用 `POST /v1/records/query`）、`/v1/records/{id}`、`/v1/records/{id}/history`、`/v1/records/{id}/links`、`/v1/memory`、`/v1/memory/recall`、`/v1/memory/{id}`、`/v1/memory/{id}/retract`、`/v1/events?scope=&types=&after=`、`/v1/groups`、`/v1/groups/{id}/members`。请求响应以 [API 参考](../../mantle/design/api-reference.md#substrate) 为准。

## 4. 行为

### 4.1 事件追加

- 伴随业务写入的 `append` 使用 `Database.unit_of_work(ctx)` 提供的连接包装，并将其传给仓储的 `uow` 参数。同一工作单元只能用于其绑定的数据库和租户，生命周期结束后失效。独立的追加可自开事务。
- 分区父表的语句触发器在分配事件 id 前取得事务级写锁，直到提交或回滚才释放。消费者由此可以安全地按已提交事件 id 推进游标。业务应在事务尾部追加事件，缩短跨租户写锁的持有时间。
- 事件类型必须在 `substrate/event_types.py` 的注册表中，使用 JSON Schema 字段白名单。首批为 m26 §3.3 审计事件。负载采用 UUID 标识、固定结果和允许的安全元数据，例如 IPv4 `/24` 或 IPv6 `/48` 前缀以及用户代理 SHA-256 摘要。`access.denied` 记录 m06 定义的基础操作名和固定拒绝原因。已知敏感字段先按与日志共享的规则丢弃，其余未知字段和不符合类型的值拒绝写入。外层作用域和请求标识有独立字段。
- 同一事务通过 `NOTIFY mantle_events` 发送事件 id。回滚时事件行和通知一起撤销。通知是唤醒信号，事件表用于重放。分发器和订阅 API 在 M2-06 实施。

### 4.2 作用域与记录

- 作用域 id 由服务端生成：`<父 id>/<kind>:<slug>`，slug 为 `[a-z0-9-]{1,64}`，冲突时加 `-2`、`-3`。
- 创建项目作用域同时创建对应的 `project` 记录，二者在同一事务。作用域保留路径 ID，记录使用 UUIDv7，通过 `scope_id` 唯一关联。项目标题与归档状态由作用域更新时同步。
- 记录写入：校验 schema 与 `scope_kinds`；`if_version` 不匹配 → `version_conflict` 并在 `details.current` 返回当前版本号；每次写入追加 `record_versions` 与 `record.changed` 事件。
- 删除记录：硬删除记录、版本、出入链接，写 `record.deleted` 事件。删除前内容随 M4-11 的动作日志接入（m25.4）。

### 4.3 记忆检索

- 候选：全文（`tsv @@ websearch_to_tsquery`，中文分词配置在 M2-07 决定）取前 50；向量（HNSW，`ef_search` 40，迭代扫描开启）取前 50；合并去重。
- 只返回 `state = 'active'`（审阅界面可显式包含其他状态）。
- 作用域过滤：调用方给出读取顺序上的作用域列表（m02），查询 `scope_id = ANY($1)`。
- 嵌入在写入后由作业队列异步计算；未嵌入的条目只参与全文检索。

## 5. 权限与安全

- 读：RLS + 服务层检查作用域是否在主体的读取集合内（群组作用域需要成员关系）。
- 写：个人作用域需为属主；群组作用域需 `editor` 或 `owner`（`group_write_ids`）。
- 机器人写入的动作类别：`record.write`、`memory.write`（m08）。
- 事件负载不含秘密；审计查询只返回调用者自己的事件。

## 6. 性能

记忆检索 p95 < 80 ms（每用户 10 万条）；记录读 p95 < 50 ms、写 < 100 ms；事件追加不增加写请求 5 ms 以上。

## 7. 测试与验收

- 每个契约的 fake/PostgreSQL 契约测试；每个仓储方法注册并有跨租户用例。
- 事件：业务回滚则事件不存在；未注册类型被拒；负载中的敏感字段被屏蔽；分区存在性；`admin.events_after` 不返回负载。
- 作用域：路径生成、slug 冲突、父子同属主、跨属主父作用域被拒。
- 记录：schema 校验、乐观并发、历史、链接同属主。
- 记忆：只读 active、全文与向量合并、未嵌入条目可被全文检索、10 万条规模的检索基准。

## 8. 工作项

A-02、M2-01 至 M2-07。
