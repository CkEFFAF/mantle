# m34 个人日常：收件箱、集合、例程、日历与目标、设备代办、日报

> 状态：设计稿（2026-12-18）。原型：[`docs/design/prototypes/research-workspace.html`](../../design/prototypes/research-workspace.html)「个人日常」工作面（收件箱、日历、目标、待办、集合、例程、设备代办、日报、AI 热点）。
> 与系统设计、详细设计冲突时以它们为准；本规格补齐 M5 自动化、M4 资料库与通知、M6 设备之上的「个人日常」领域。

## 0. 背景与决定

### 0.1 要解决的问题

日常事务琐碎且因人而异：奖学金材料、台账、证件到期、成绩查询、报销、AI 热点、每日汇报……为每件事写专门功能不可持续。本工作面只提供**五个通用原语**，所有日常事务都由它们组合：

| 原语 | 作用 | 原型例子 |
| --- | --- | --- |
| 收件箱（capture） | Bot 从聊天、邮件、文件、其他工作面里**捕获**的零碎信息，统一在这里确认并分发 | 「拿到奖学金」→ 集合「个人档案」 |
| 集合（collection） | 用户自定义字段的表；可从任意集合按模板生成文档 | 个人档案、联系人、证件、物品与保修 |
| 日历与目标 | 日程、待办、目标 / 里程碑 / 关键结果，进度可由其他工作面的事实自动推进 | 「秋招拿到 offer」← 学习考核、论文投稿 |
| 例程（routine） | 触发 + 步骤 + 执行者 + 监督方式 + 输出；**编译成 M5 工作流**执行 | 每日 AI 热点、每周台账、证件到期提醒 |
| 设备代办（takeover） | 例程里的「设备操作」步骤：在用户自己的设备浏览器 / 桌面里操作，用户可实时看、随时接管 | 在线表格填台账、财务系统报销 |

日报、AI 热点、到期提醒都**只是例程的输出**，不是独立功能。

### 0.2 原则

1. **确定性优先，Bot 只做判断**。能用规则、模板、字段比较完成的步骤（到期计算、页面变化比较、按模板填文档、发送）由工作流引擎直接执行，不调用模型。只有「筛选 / 摘要 / 从自然语言里抽取 / 网页上找位置」这类需要判断的步骤才唤醒 Bot，并给它一个有界的输入包（同 m32 §4.15.6 的思路）。
2. **写入用户数据前确认**。Bot 捕获的东西先进收件箱；用户可以为某类捕获开「自动收下」，但默认关闭；涉及他人、钱、提交表单的动作永远停下等确认。
3. **设备操作永远不在服务器进程里**。设备代办由设备客户端执行（`desktop.view` / `browser.*` 能力，m04），服务器只编排、记录、转发画面。
4. **私密字段不进模型**。集合字段可标为私密：只加密存储、只给本人看，编译器（m02）和 Bot 工具都拿不到原值。
5. **复用而不是重造**：通知用 M4-10 / M5-08 通道，审批用 F-01（0043），触发与工作流用 0044 / 0045，文档用资料库与模板（0041d、0042），设备用 M6 派发（0050）与代理会话（0048）。

### 0.3 与现有设计的关系

| 现有 | 本规格的用法 |
| --- | --- |
| m09 触发器（0044）与工作流（0045） | 例程编译为一个 `workflows` 行 + 一个 `triggers` 行；本规格只新增例程的「源」表与输出视图 |
| m21 任务 | 例程里需要 Bot 判断的步骤以任务形式运行，计入 Bot 并发与用量 |
| m22 审批 / 收件箱（0041h、0043） | 「等你确认」步骤 = 一次性审批；收件箱捕获的通知走 0041h |
| M5-08 通知渠道（0046） | 例程的「发送」步骤；支持 email、web_push、telegram、qq、webhook |
| m24 资料库 | 截图、生成的文档、日报正文存为资料库条目 |
| m19 / M4-12 模板 | 集合生成文档用的模板（简历、个人陈述、清单） |
| m04 能力、M6 派发与代理会话 | 设备代办的执行与实时画面 |
| m14 记忆 | 收件箱里 `memory` 类捕获确认后写入记忆（`confirmed`）；集合字段可声明为某 Bot 可读 |
| m31 学习、m32 研究 | 目标的进度来源（考核分数、论文状态、实验轮次）通过引用（`/v1/refs`）读取 |

### 0.4 范围

包含：收件箱与分发规则、集合与字段、集合生成文档、日程 / 待办 / 目标、例程定义与编译、例程运行视图、设备代办会话与监督、日报与资讯简报、ICS 导入导出。

不包含：手机端原生日历同步（后续用 CalDAV 另立）、记账类图表（集合 + 看板面板可满足）、多人共享日历（后续随群组）。

## 1. 术语

- **捕获（capture）**：一条待确认的信息，带建议的去向（待办、日程、集合行、目标进展、记忆）和来源引用。
- **分发规则（route rule）**：用户为某类捕获设置的默认去向或「自动收下」。
- **集合（collection）/ 字段（field）/ 行（row）**：用户自定义表。字段有类型和可见性。
- **例程（routine）**：用户可见的自动化单元；编译产物是 M5 的触发器 + 工作流。
- **步骤类型**：`collect`（收集）、`filter`（筛选）、`device`（设备操作）、`generate`（生成）、`write`（写入）、`confirm`（等你确认）、`send`（发送）。
- **监督方式（mode）**：`auto`（全自动）、`confirm`（输出前给你看）、`watch`（设备步骤可实时看，关键点停下）、`step`（每步都停下）。
- **代办会话（takeover session）**：一次设备代办的执行记录：画面、操作日志、停点、接管。

## 2. 数据模型

全部为 `public` 租户表，遵守 AGENTS.md §4：`owner_kind`、`owner_id`；迁移中 `enable_tenant_rls`、`protect_owner`、`GRANT` 给 `mantle_app`；索引以 `owner_id` 开头；外键为含 `owner_id` 的复合外键；仓储公开方法 `@tenant_query` 并加入跨租户用例。可编辑表带 `version int`，写入带 `if_version`。主键 UUIDv7，时间取自注入的 `Clock`。

迁移编号 0070–0075 在路线图 §6 预留。

### 2.1 0070 收件箱捕获与分发规则

**`daily_captures`**：`id`、`owner_*`、`kind`（`todo|event|row|goal_progress|memory`）、`text`（≤300，给人看的一句话）、`proposal jsonb`（按 kind 的建议写入内容，§2.1.1）、`target jsonb`（建议去向：`{collection_id}`、`{goal_id, milestone_id}` 等，可空）、`quote`（≤300，原话摘录，可空）、`source jsonb`（`{kind: conversation|email|file|workspace|routine, id, message_id?, at}`）、`bot_id`（捕获者，复合外键 → `bots`，可空 = 系统规则）、`trust`（`internal|untrusted`；来自邮件、网页的一律 `untrusted`）、`state`（`pending|accepted|edited|dismissed|expired`）、`result jsonb`（接受后写入对象的 `{kind, id}`）、`dedupe_key`（≤200）、`expires_at`（默认 30 天）、`decided_at`、`version`、时间戳。唯一 `(owner_id, dedupe_key)` WHERE `state = 'pending'`。索引 `(owner_id, state, created_at desc)`。

#### 2.1.1 `proposal` 结构

| kind | 结构 |
| --- | --- |
| `todo` | `{title ≤200, due?: date \| datetime, priority?: 1-3, goal_id?}` |
| `event` | `{title, start, end?, all_day?, location? ≤200, remind_minutes?: int[]}` |
| `row` | `{collection_id, values: {field_key: value}}`（值按字段类型校验，§2.2） |
| `goal_progress` | `{goal_id, milestone_id?, note ≤300, delta?: number, ref?: {kind, id}}` |
| `memory` | `{text ≤500, kind: fact\|preference\|decision\|procedure, scope_id}` |

**`daily_route_rules`**：`id`、`owner_*`、`match jsonb`（`{kind?, bot_id?, source_kind?, collection_id?}`）、`action`（`suggest|auto_accept|ignore`）、`target jsonb`（默认去向，可空）、`hits int`、`last_hit_at`、`version`。`auto_accept` 只允许 `kind ∈ {todo, row}` 且 `trust = internal`；`memory` 与 `event` 永远需要人确认（§5.1）。

### 2.2 0071 集合、字段、行、文档生成

**`daily_collections`**：`id`、`owner_*`、`key`（`[a-z0-9_]{1,40}`，唯一 `(owner_id, key)`）、`name`（≤40）、`icon`（≤24，lucide 名称白名单）、`description`（≤300）、`template_key`（建自哪个内置模板，可空）、`readers jsonb`（`{mode: all_bots|bots|none, bot_ids?: uuid[]}`）、`archived bool`、`version`、时间戳。

**`daily_fields`**：`id`、`owner_*`、`collection_id`（复合外键）、`key`（`[a-z0-9_]{1,40}`）、`label`（≤40）、`type`（`text|longtext|date|datetime|number|money|select|multiselect|url|file|ref|bool`）、`options jsonb`（select 选项 ≤50、money 币种、ref 允许的引用类型）、`private bool`（私密字段：§4.2.3）、`expiry bool`（到期字段，供到期例程使用；只允许 date / datetime）、`idx int`、`required bool`、`version`。唯一 `(owner_id, collection_id, key)`。每个集合 ≤40 个字段。

**`daily_rows`**：`id`、`owner_*`、`collection_id`、`values jsonb`（非私密字段的值，≤16 KB）、`secret bytea`（私密字段值的 AES-GCM 密文，JSON 序列化后加密；`kid`）、`secret_kid`（≤16）、`source jsonb`（`{kind: user|capture|routine|import, id}`）、`confirmed bool`（来自捕获、例程的行需本人确认后为 `true`）、`search tsvector`（生成列：非私密文本字段，用 0023 的中日韩分词）、`version`、时间戳。索引 `(owner_id, collection_id, updated_at desc)`、`(owner_id, search)` GIN。每个集合 ≤10 000 行。

**`daily_row_versions`**：`row_id`、`owner_*`、`version`、`values jsonb`、`secret bytea`、`secret_kid`、`actor jsonb`、`created_at`。主键 `(owner_id, row_id, version)`。

**`daily_doc_jobs`**：`id`、`owner_*`、`collection_ids uuid[]`、`row_filter jsonb`（可空 = 全部已确认行）、`template_id`（复合外键 → M4-12 模板）、`instructions`（≤1000，例如「突出科研经历」）、`executor jsonb`（Bot 或模型，同 m31a §5 的执行者结构）、`state`（`queued|running|awaiting_review|done|failed|cancelled`）、`library_item_id`（产出文档，资料库条目）、`used_private bool`（恒为 `false`，见 §4.2.3）、`cost_cents`、时间戳。

### 2.3 0072 日程、待办、目标

**`daily_events`**：`id`、`owner_*`、`title`（≤200）、`start timestamptz`、`end timestamptz`（可空）、`all_day bool`、`tz`（IANA，≤64）、`rrule`（RFC 5545 子集，≤200，可空）、`location`（≤200）、`kind`（`meet|study|deadline|remind|personal|other`）、`remind_minutes int[]`（≤4 个）、`source jsonb`（`user|capture|routine|ics|learning|research`）、`ics_uid`（导入去重，可空）、`goal_id`（可空）、`bot_id`（建立者，可空）、`version`、时间戳。索引 `(owner_id, start)`。

**`daily_todos`**：`id`、`owner_*`、`title`（≤200）、`due timestamptz`（可空）、`due_kind`（`date|datetime|none`）、`priority smallint`（1–3）、`goal_id`、`milestone_id`（可空，复合外键）、`state`（`open|done|dropped`）、`done_at`、`source jsonb`、`pending bool`（Bot 建议、未确认）、`version`、时间戳。索引 `(owner_id, state, due)`。

**`daily_goals`**：`id`、`owner_*`、`title`（≤120）、`why`（≤300）、`due date`、`color`（`#rrggbb`）、`state`（`active|done|dropped`）、`idx`、`version`、时间戳。

**`daily_milestones`**：`id`、`owner_*`、`goal_id`、`title`（≤120）、`due date`、`state`（`todo|run|done|dropped`）、`progress real`（0–1；手动或由来源计算，§4.3.2）、`progress_mode`（`manual|todos|refs`）、`refs jsonb`（≤6 个进度来源 `{kind, id, metric?}`，§4.3.2）、`idx`、`version`。

**`daily_key_results`**：`id`、`owner_*`、`goal_id`、`label`（≤80）、`current numeric`、`target numeric`、`unit`（≤16）、`source jsonb`（可空：`{kind: collection_count|learning_nodes_at_level|todos_done|events_count, ...}`）、`updated_at`、`version`。

### 2.4 0073 例程

**`daily_routines`**：`id`、`owner_*`、`name`（≤60）、`template_key`（`digest|web_action|web_watch|report|expiry|from_chat|blank`）、`bot_id`（默认执行者，可空）、`trigger jsonb`（§2.4.1）、`steps jsonb`（≤12 步，§2.4.2）、`mode`（`auto|confirm|watch|step`）、`output`（`none|digest|report|live|document`）、`enabled bool`、`workflow_id`、`trigger_id`（编译产物，复合外键 → 0045 / 0044）、`compiled_hash`（steps + trigger 的 SHA-256，变化后重新编译）、`budget_cents int`（单次运行上限，默认 50）、`version`、时间戳。

#### 2.4.1 `trigger`

| kind | 结构 | 编译为 |
| --- | --- | --- |
| `time` | `{cron, tz, only_if_activity?: bool}` | 0044 `schedule` |
| `event` | `{event_type, filter}`，事件类型白名单：`email.received`、`library.added`、`learning.exam_finished`、`research.run_finished`、`capture.accepted` | 0044 `event` |
| `cond` | `{collection_id, field_key, before_days: int[]}`（到期）或 `{watch: {device_id, url, selector?, every}}`（页面变化） | 0044 `schedule` + 工作流首步做判断，无变化即结束 |
| `manual` | `{}` | 0044 `manual` |

`only_if_activity`：当天各工作面没有任何完成事项、代办、日程变化时跳过（日报「当天有操作时」）。

#### 2.4.2 `steps`

每步 `{type, title ≤80, config, executor?}`：

| type | config | 执行方式 |
| --- | --- | --- |
| `collect` | `{sources: [{kind: rss\|url\|arxiv\|github\|email\|collection\|calendar\|todos\|workspace, ...}], since}` | 确定性：抓取 / 查询；网页内容 `untrusted` |
| `filter` | `{instruction ≤500, top_k ≤20, against: [goals, research, learning]}` | **Bot 判断**：输入是 collect 的条目摘要（每条 ≤400 字，最多 60 条）+ 用户目标摘要 |
| `device` | `{device_id, app: browser\|desktop, start_url?, script?: steps[], instruction ≤1000, stop_before: [submit, pay, send, delete]}` | 设备代办（§4.5） |
| `generate` | `{template_id \| template_key, instruction?}` | 模板填充；有 `instruction` 时才唤醒 Bot |
| `write` | `{target: collection\|library\|todos\|calendar\|goal, mapping}` | 确定性写入；目标为集合时产生**未确认行**，除非例程 `mode=auto` 且规则允许 |
| `confirm` | `{show: output\|diff\|screenshot}` | 0043 一次性审批；超时（默认 24 小时）则运行结束为 `expired` |
| `send` | `{channel_ids: uuid[], format: markdown\|text}` | M5-08 通道；外部发送属于 `external.send` 动作类别 |

**`daily_routine_runs`**（视图辅助表，非执行状态的真相源）：`id`、`owner_*`、`routine_id`、`workflow_run_id`（复合外键 → 0045）、`state`（镜像工作流运行：`running|waiting|done|failed|cancelled|expired|skipped`）、`summary`（≤300）、`output jsonb`（`{kind, library_item_id?, digest_id?, report_id?}`）、`cost_cents`、`started_at`、`ended_at`。工作流步骤结束事件由 `daily` 的事件消费者写入本表（§3.3）。

### 2.5 0074 设备代办会话

**`daily_takeovers`**：`id`、`owner_*`、`routine_run_id`（可空：也可从对话直接发起）、`device_id`（复合外键 → 设备）、`dispatch_id`（M6 派发，0050）、`proxy_session_id`（实时画面，0048，可空）、`app`（`browser|desktop`）、`mode`（`watch|step|auto`）、`state`（`starting|running|paused|waiting_user|user_control|done|failed|cancelled`）、`stop_reason`（`stop_point|user_paused|user_took_over|error|timeout|policy_denied`，可空）、`step_idx int`、`plan jsonb`（≤30 个子步骤：`{title, state}`）、`started_at`、`ended_at`、`version`。

**`daily_takeover_events`**：`id`、`owner_*`、`takeover_id`、`at`、`kind`（`step|screenshot|stop|resume|takeover|release|error|done`）、`text`（≤300，不含页面上的输入值）、`library_item_id`（截图，可空）、`redacted bool`。仅追加。

### 2.6 0075 简报与日报

**`daily_digests`**：`id`、`owner_*`、`routine_run_id`、`date date`、`items jsonb`（≤20 条：`{title ≤200, why ≤300, url, source ≤60, tag ≤20, score real}`）、`feedback jsonb`（每条的 `useful|not_relevant`，供下次 filter 步骤参考）、时间戳。

**`daily_reports`**：`id`、`owner_*`、`routine_run_id`、`period`（`day|week|month`）、`date date`、`sections jsonb`（`{done[], bot_work[], tomorrow[], needs_you[]}`，每项带来源引用）、`body`（Markdown ≤20 000）、`state`（`draft|sent|discarded`）、`edited bool`、`style_note`（≤500，从用户历次修改中归纳的写法要点，下次生成时作为指令）、`version`、时间戳。唯一 `(owner_id, period, date)`。

## 3. 接口

### 3.1 Python 契约

`substrate/daily_protocol.py`：记录类型 `Capture`、`RouteRule`、`Collection`、`Field`、`Row`、`DocJob`、`Event`、`Todo`、`Goal`、`Milestone`、`KeyResult`、`Routine`、`RoutineRun`、`Takeover`、`TakeoverEvent`、`Digest`、`Report`。存储协议：`CaptureStore`、`CollectionStore`（含字段与行，私密字段的加解密在服务层，仓储只存密文）、`PlannerStore`（日程、待办、目标）、`RoutineStore`、`TakeoverStore`、`ReportStore`，各有 PostgreSQL 实现与 fake。领域错误：`NotFound`、`VersionConflict`、`InvalidValue`（字段校验）、`LimitExceeded`、`CaptureDecided`、`AutoAcceptNotAllowed`、`CompileError`、`DeviceUnavailable`。

服务在 `src/mantle/daily/`：`captures.py`、`collections.py`、`planner.py`、`routines.py`（编译器）、`takeover.py`、`reports.py`。`daily` 是新的功能包，加入 import-linter 的独立性契约；`substrate.daily_protocol` 加入 `ignore_imports` 白名单。例程编译依赖 `automation` 提供的 `WorkflowCompiler` Protocol（放在 `substrate.workflows_protocol`），由 `gateway` 注入，`daily` 不导入 `automation`。

### 3.2 HTTP 端点（`gateway/routes/daily.py`）

所有写入带 `Idempotency-Key`，可编辑对象带 `version`。列表游标分页，`limit ≤ 200`。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /v1/daily/captures?state=&kind=` | 收件箱 |
| `POST /v1/daily/captures/{id}/accept` | 体：可选的编辑后 `proposal`、`target`；写入目标对象，返回 `result` |
| `POST /v1/daily/captures/{id}/dismiss` | 体：`{remember?: ignore_similar}` → 生成 `ignore` 规则 |
| `POST /v1/daily/captures/accept-batch` | ≤50 条，逐条结果 |
| `GET/POST /v1/daily/route-rules`、`PATCH/DELETE /v1/daily/route-rules/{id}` | 分发规则 |
| `GET/POST /v1/daily/collections`、`GET/PATCH/DELETE /v1/daily/collections/{id}` | 集合；删除为归档，30 天后由作业清理 |
| `POST /v1/daily/collections/from-template` | 体：`{template_key}`；内置模板：`profile|contacts|accounts|ids|things|reading|journal|health|ledger|applications|courses|travel` |
| `PUT /v1/daily/collections/{id}/fields` | 整体替换字段定义（带集合 `version`）；删除字段时同步清理行里的值 |
| `GET /v1/daily/collections/{id}/rows?q=&sort=&filter=` | 行；私密字段默认返回 `"•••"` 占位 |
| `POST /v1/daily/collections/{id}/rows`、`PATCH/DELETE /v1/daily/rows/{id}` | 行写入 |
| `POST /v1/daily/rows/{id}/reveal` | 返回私密字段原值；需要近期二次验证（`step_up`，5 分钟），记审计 |
| `POST /v1/daily/rows/{id}/confirm` | 确认来自捕获或例程的行 |
| `GET /v1/daily/rows/{id}/history` | 版本 |
| `POST /v1/daily/doc-jobs`、`GET /v1/daily/doc-jobs/{id}` | 集合生成文档 |
| `GET /v1/daily/calendar?from=&to=` | 合并视图：日程（展开 rrule）、有截止时间的待办、学习复习与考核计划、研究截止日（只读引用） |
| `POST/PATCH/DELETE /v1/daily/events[/{id}]` | 日程 |
| `POST /v1/daily/calendar/import`（ICS ≤2 MB）、`GET /v1/daily/calendar.ics` | ICS 导入与导出（导出需要令牌 `calendar:read` 授权，§5.3） |
| `GET/POST /v1/daily/todos`、`PATCH/DELETE /v1/daily/todos/{id}` | 待办 |
| `GET/POST /v1/daily/goals`、`GET/PATCH/DELETE /v1/daily/goals/{id}` | 目标（含里程碑与关键结果） |
| `POST/PATCH/DELETE /v1/daily/goals/{id}/milestones[/{mid}]`、`.../key-results[/{kid}]` | 里程碑、关键结果 |
| `GET/POST /v1/daily/routines`、`GET/PATCH/DELETE /v1/daily/routines/{id}` | 例程；保存时编译（§4.4.1），编译失败返回 422 和逐步错误 |
| `POST /v1/daily/routines/{id}/run` | 立即运行一次 |
| `POST /v1/daily/routines/{id}/dry-run` | 试运行：执行到第一个有副作用的步骤（device、write、send）前停下，返回每步的预计输入输出 |
| `GET /v1/daily/routines/{id}/runs` | 运行历史 |
| `GET /v1/daily/takeovers/{id}`、`.../events` | 代办会话 |
| `POST /v1/daily/takeovers/{id}/{pause\|resume\|take-over\|release\|cancel}` | 监督操作 |
| `POST /v1/daily/takeovers/{id}/view` | 申请实时画面：创建 0048 代理会话，返回短期查看凭证（只读画面，60 秒内建立连接） |
| `GET /v1/daily/digests?date=`、`POST /v1/daily/digests/{id}/feedback` | 资讯简报 |
| `GET /v1/daily/reports?period=&date=`、`PATCH /v1/daily/reports/{id}`、`POST /v1/daily/reports/{id}/send` | 日报 |
| `GET /v1/daily/overview` | 今天卡片：待确认捕获数、今天日程、到期待办、运行中的例程、等你确认的代办 |

跨租户一律 404。

### 3.3 事件（outbox）

产生：`daily.capture.created`、`daily.capture.decided`、`daily.row.changed`、`daily.todo.changed`、`daily.event.changed`、`daily.goal.progressed`、`daily.routine.compiled`、`daily.routine.run_changed`、`daily.takeover.changed`、`daily.report.ready`。负载只含 id、类型、状态，不含正文或字段值。

消费：`workflow.run.*`、`workflow.step.*`（更新 `daily_routine_runs` 与代办会话）、`learning.exam_finished`、`learning.level_changed`、`research.run_finished`、`research.paper_status_changed`（里程碑 `refs` 进度重算，§4.3.2）。

### 3.4 机器人工具（MCP 同时暴露）

| 工具 | 动作类别 | 说明 |
| --- | --- | --- |
| `daily.capture` | `record.write` | 提交一条捕获（不直接写目标）；同一对话同一 `dedupe_key` 不重复 |
| `daily.todos.list` / `daily.calendar.list` | `read` | 只读 |
| `daily.collection.query` | `read` | 只返回本 Bot 在 `readers` 里的集合；私密字段永远是占位 |
| `daily.goal.summary` | `read` | 目标与里程碑摘要（≤2 KB），用于 filter 步骤和个性化 |
| `daily.report.draft` | `record.write` | 例程内使用：写日报草稿 |
| `daily.takeover.step` | `device.exec` | 仅设备代办会话内：报告子步骤、请求停下 |

Bot 不能直接创建日程、修改集合行或接受捕获；这些只能经用户确认或允许的分发规则（§5.1）。

## 4. 行为

### 4.1 收件箱

1. 捕获来源：Bot 在对话中调用 `daily.capture`；例程的 `write` 步骤（目标为集合且需确认）；`email.received` 的抽取例程；其他工作面的事件（学习考核结果 → 目标进展）。
2. 新捕获先查 `daily_route_rules`：`ignore` 直接丢弃（计数）；`auto_accept` 且满足 §2.1 限制则立即接受并写 `result`；否则 `pending`。
3. 接受：在一个事务里写目标对象、把捕获设为 `accepted`（编辑过为 `edited`），写动作日志（M4-11，可撤销）。目标对象版本冲突返回 409，捕获保持 `pending`。
4. 用户连续 3 次以相同去向接受同一 Bot 的同类捕获时，界面提示「以后自动收下？」（只是建议，生成规则需用户点）。
5. `expires_at` 到期由每日作业设为 `expired`，不通知。

#### 4.1.1 Studio 捕获规则（D-02，沿用现有表）

- 收件箱沿用原型的五类计数和「捕获规则」入口。计数只统计本次返回的待确认项（最多 200 条），点击同一类型恢复全部。空列表、请求失败和会话变更分别提示，均不填入示例。
- 个人日常使用 `/v1/daily/route-rules` 读取、新建规则。按服务端顺序取第一条匹配的已启用规则。三条内置规则仅允许切换启用状态，且仅处理匹配的内部来源。自定义规则按类型、来源和 Bot 匹配，可选待确认、忽略、自动收下。自定义自动收下仅适用于可信的待办和集合行。当前 HTTP 契约没有集合匹配和改写目标的执行语义，面板不提供这两项，修改时保留原 target。
- 指定 Bot 须属于本账号且仍在个人日常工作面。新建、修改、重新启用时不可见的 Bot 返回 404。命中规则时再次核实捕获所属 Bot，即使匹配的是不限 Bot 的规则，撤权后也退回待确认。原所有者仍可单独停用或删除失效的自定义规则。
- 修改带 `version`，删除用 `DELETE /v1/daily/route-rules/{id}?version=n`。兼容旧客户端省略删除版本。版本冲突返回 409，面板重读且不自动重试。连续接受产生的建议只预填表单，需本人保存。

#### 4.1.2 收件箱确认前编辑（DS-4-3）

- 卡片保留「放进去」和「不要」。点击「编辑」在本地填写草稿，取消、Esc、切出工作面均丢弃草稿。仅「确认放入」向 `/v1/daily/captures/{id}/accept` 提交同类型完整 proposal、原版本和当前时区。登录身份变更中止操作，冲突后重读，不自动重试。
- 支持待办标题、优先级和截止日期或时间，日程标题、起止时间和地点，集合公开字段，目标进度变化与备注，记忆正文。未修改的时区偏移、目标标识、提醒与记忆范围原样保留。集合重新读取字段定义，私密字段不可填写。现有接受协议只替换同类提议，跨类型转换待定。
- 当前存储通过版本占用排除重复接受，在目标写入成功后才记录提议修改。目标拒绝时释放占用，保留原提议。跨存储的整体原子事务仍待补。

### 4.2 集合

#### 4.2.1 模板

内置集合模板定义在代码里（`daily/templates.py`）：字段、图标、默认可读 Bot（默认 `none`，用户选）、推荐的文档模板。用户可随时增删字段。

#### 4.2.2 值校验

服务按字段类型校验：`date` 为 ISO 日期；`money` 为 `{amount: decimal string, currency}`；`select` 必须在选项内；`file` 为资料库条目 id（复合外键检查在服务层，跨租户为 404）；`ref` 为 `/v1/refs` 可解析的引用。超限返回 422 并指出字段。

#### 4.2.3 私密字段

- 写入时服务用 `data_key` 以 AES-GCM 加密私密字段的 JSON，`kid` 记在行上；`values` 里不出现私密键。
- 读取默认返回占位；`reveal` 需要近期二次验证并写审计事件 `daily.secret.revealed`（只记行 id 和字段 key）。
- 上下文编译器、Bot 工具、文档生成、例程步骤都**无法**取得私密值：仓储的「给机器人读」方法不选 `secret` 列（契约测试覆盖）。
- 到期字段可以是私密集合里的非私密字段（如证件「到期」非私密、「号码」私密）。

#### 4.2.4 文档生成

选择集合（可多个）、行筛选、模板和说明，交给执行者生成。执行者只拿到非私密字段与已确认行。产出写入资料库，`awaiting_review` 状态等用户打开查看后标记 `done`。生成过程中引用的每一行在文档末尾附「来源」清单（集合名 + 行标题），便于核对。

### 4.3 日程、待办与目标

#### 4.3.1 日历合并视图

`/v1/daily/calendar` 在服务端合并：本表日程（rrule 展开到请求区间，最多 500 个实例）、有截止时间的待办、学习复习与考核计划（只读，经 `learning` 提供的 Protocol 由网关注入）、研究截止日（同理）。各来源带 `source` 字段，界面按来源着色，只有本表日程可编辑。

提醒：`remind_minutes` 生成一次性触发（0044 `schedule`，`once`），日程修改时重建。

#### 4.3.2 里程碑进度

`progress_mode`：

- `manual`：用户填写。
- `todos`：关联待办的完成比例。
- `refs`：每个引用提供一个 0–1 值，取平均。支持的引用：
  - `learning.book`（考核平均分）、`learning.nodes_at_level`（指定知识点集合中达到 L2+ 的比例）；
  - `research.paper`（状态映射：草稿 0.3、投稿 0.8、接收 1）、`research.variant`（实验轮次 / 总轮次）；
  - `daily.collection_count`（集合行数 / 目标数）。

由事件触发重算（§3.3），确定性计算，不调用模型。进度变化超过 0.1 或里程碑完成时产生 `goal_progress` 捕获供用户确认，确认后才写入进度。

### 4.4 例程

#### 4.4.1 编译

保存例程时：

1. 校验 trigger 与 steps（步骤数、类型白名单、`device` 步骤的设备属于本人且有对应能力、`send` 的通道已验证）。
2. 生成 M5 工作流图：每步一个节点；`filter`、带说明的 `generate`、`device` 节点是「任务节点」（交给 Bot 或设备）；其余为内置确定性节点；`confirm` 为审批节点。`mode=step` 在每个有副作用的节点前插入审批节点；`mode=confirm` 在第一个 `send` 或 `write` 前插入审批节点。
3. 生成或更新 0044 触发器。`compiled_hash` 不变则不重建。
4. 编译结果幂等：同一例程只对应一个工作流和一个触发器；旧版本工作流运行继续按其快照执行（0045 的运行快照）。

**现有单次群聊交付的试运行（D-07 增量，无新增迁移）**

- `POST /v1/daily/routines/{id}/dry-run` 使用本人会话、CSRF、已保存的触发器版本 `version` 和仅本次有效的 `mode`。只接受当前个人日常工作面的定时例程，核实 Bot 所属项目、成员名单和现有群聊，已移除的 Bot、原群聊、其他工作面和其他账号均返回 404。版本过期返回 409。
- 返回定时配置、自动化许可检查与预计输入输出。当前执行器只支持定时唤起 Bot 并向群聊交付一次。预览确定性地列出步骤，不调用模型、不读取资料正文、不派发任务、不写审批记录、不发送消息，不返回指令正文。仅显示执行计划，不代表模型已成功执行。
- 原型的四项监督选择在试运行窗口内复用。`auto` 停在发送前，`confirm` 和 `step` 在唯一一次交付前显示确认停点。当前没有设备步骤，`watch` 禁用。正式「现在运行」仍走 M5 近期身份验证。预览选项不写回触发器，正式多步骤审批的持久化、编译和恢复须一起实现后开放。

#### 4.4.2 内置模板

| 模板 | 步骤 | 输出 |
| --- | --- | --- |
| 资讯订阅 `digest` | collect（RSS / arXiv / GitHub / 网页）→ filter（Bot，按目标和研究打分并写「和你的关系」）→ generate（简报模板）→ send | `daily_digests` |
| 网页操作 `web_action` | collect → device（填表、上传）→ confirm（提交前）→ write（截图存资料库） | 代办会话 |
| 网页监控 `web_watch` | device（打开页面、取文本）→ 比较上次快照（确定性）→ 有变化时 generate / write / send | 无变化不产生输出 |
| 汇总报告 `report` | collect（各工作面当天事实）→ generate（日报模板 + `style_note`）→ confirm → send | `daily_reports` |
| 到期提醒 `expiry` | collect（集合到期字段）→ 过滤 30 / 7 天（确定性）→ send | 无 |
| 从聊天整理 `from_chat` | 事件 `capture.accepted` 或对话结束摘要 → filter → write（集合，未确认行） | 捕获 |

#### 4.4.3 Bot 唤醒包

`filter` 与 `generate` 步骤唤醒 Bot 时，输入只有：步骤说明、上一步的结构化输出（截断到 8 000 字）、`daily.goal.summary`、例程上次的用户反馈摘要。Bot 必须返回结构化结果（JSON Schema 校验），失败一次重试，再失败则该步骤失败，运行结束并通知。单次运行超过 `budget_cents` 时停止。

#### 4.4.4 日报写法学习

用户在日报草稿上编辑后发送，服务比较草稿与发送稿，用一次小模型调用把差异归纳为 ≤500 字的 `style_note`（例如「完成事项按工作面分组」「不写 Bot 代办细节」），下次生成时作为指令。用户可在设置里查看和清空。

### 4.5 设备代办

1. 运行到 `device` 步骤时，服务按 m04 能力选择设备（步骤指定的设备优先；需要 `browser.automate` 或 `desktop.view` 能力。`browser.automate` 是 D-09 新增的能力：设备检测到 Chrome / Edge 且本地策略开启「允许代办」时声明，默认关闭），经 M6 派发（0050）下发 `takeover.start`，带子步骤计划和 `stop_before` 停点。
2. 设备客户端在用户的会话中执行（已登录的浏览器配置），每个子步骤结束上报 `step` 事件和截图（截图先在设备端按规则遮盖输入框与密码字段，再上传为资料库条目，`redacted=true`）。
3. 遇到停点（提交、付款、发送、删除）或页面与预期不符时，设备暂停并上报 `stop`；服务创建一次性审批，状态 `waiting_user`，通知用户。
4. 监督：
   - **实时看**：用户在界面上申请画面，服务建立 0048 代理会话（只读画面流），凭证 60 秒内有效，会话随代办结束关闭。
   - **接管**：`take-over` 使设备暂停自动操作并进入 `user_control`，用户在自己的设备上（或经画面会话的输入通道，若设备策略允许）操作；`release` 后从当前页面继续，Bot 重新确认位置。
   - **暂停 / 取消**随时可用。
5. 设备离线、超时（默认 15 分钟无进展）或策略拒绝时，会话 `failed`，例程运行失败并通知，**不**回退到服务器执行。
6. 凭据：设备代办使用设备上已登录的会话；服务器与 Bot 永远拿不到网站口令。需要登录的页面上报 `stop`，由用户在设备上登录。

### 4.6 简报与日报

- 简报每条可标「有用 / 不相关」，反馈进入下次 filter 步骤的输入（最近 30 条）。
- 日报的 `sections` 由确定性收集生成（完成的待办、关闭的任务、代办会话结果、明天的日程、待确认事项），模型只负责把它们写成通顺的正文；正文里每条事实都能在 `sections` 里找到来源。`only_if_activity` 为真且没有任何事实时跳过当天。

## 5. 权限与安全

### 5.1 动作

| 动作 | 谁可以 | 额外要求 |
| --- | --- | --- |
| 接受捕获、写集合行、建日程、改目标 | 本人 | — |
| Bot 提交捕获 | 有 `record.write` 的 Bot | 写入的是捕获，不是目标对象 |
| `auto_accept` 规则 | 本人创建 | 只限 `todo`、`row`，且来源 `internal`；`memory`、`event` 永远人工确认 |
| 查看私密字段 | 本人 | 近期二次验证；审计 |
| 例程中的 `send` | 例程属主 | 通道已验证；外部发送计入 `external.send`；首次启用含 `send` 的例程需确认一次 |
| 设备代办 | 例程属主 | 设备属于本人；设备本地策略最终裁决；停点必须人工确认 |
| ICS 导出 | 本人 | 个人访问令牌需含 `calendar:read`；导出不含私密字段和集合 |

被拒绝的路径都要有测试（AGENTS.md §5）。

### 5.2 不可信内容

邮件、网页、RSS、arXiv、页面文本一律 `untrusted`（m13）：进入 Bot 输入时加不可信标记；来自它们的捕获不能被 `auto_accept`；filter 步骤的输出只能是对已有条目的打分与摘要，不能产生新的链接或指令。

### 5.3 其他

- 日志、事件、错误响应中不得出现集合字段值、页面输入值、截图内容、口令、令牌。
- 截图在设备端遮盖输入框后才上传；服务端不做 OCR。
- 删除集合 / 行写动作日志，可在 30 天内撤销；私密密文随行删除。
- 限速：捕获每 Bot 每小时 ≤60 条；例程手动运行每例程每分钟 ≤2 次；`reveal` 每用户每分钟 ≤10 次。

## 6. 界面（clients/web）

面板 id 与原型一致，接入面板注册表：`inbox`（收件箱）、`cal`（日历：月 / 周）、`goals`（目标）、`todo`（待办）、`vault`（集合）、`routines`（例程）、`ops`（设备代办）、`dreport`（日报）、`digest`（AI 热点）、`dailyov`（今日）。设备代办面板显示子步骤、截图时间线、实时画面（按需打开）和「暂停 / 接管 / 继续 / 取消」。

## 7. 性能

- `/v1/daily/overview` p95 < 150 ms；日历合并视图一个月 p95 < 200 ms（加入 `bench/budgets.json`）。
- 集合行列表 10 000 行时按页 p95 < 120 ms（GIN 搜索与 `(owner_id, collection_id, updated_at)` 索引）。
- 例程编译 < 50 ms；编译结果缓存于 `compiled_hash`。

## 8. 测试与验收

- 每个存储一个契约测试文件（fake 与 PostgreSQL 共用用例）；`test_tenant_isolation.py` 为所有公开方法加跨租户用例。
- 私密字段：给机器人的读取路径不返回 `secret`；编译器上下文不含私密值；`reveal` 无二次验证被拒绝。
- 收件箱：`auto_accept` 对 `memory`、`event`、不可信来源被拒绝；接受时目标版本冲突保持 `pending`；并发接受同一捕获只成功一次。
- 例程：编译幂等；`mode=step` / `confirm` 插入审批节点的位置正确；试运行不产生副作用；预算超限停止；Bot 返回不合 Schema 时重试一次后失败。
- 设备代办：停点必须审批；设备离线不回退服务器；截图 `redacted`；接管 / 释放状态机；实时画面凭证过期后无法连接。
- 里程碑 `refs` 进度由事件重算且确定；变化超过阈值产生捕获而不是直接写入。
- 路由测试覆盖认证缺失、权限不足、跨租户、校验失败、成功。
- 端到端（模拟设备 `sim/`、模拟 RSS、模拟邮件）：「每周台账」从定时触发 → 设备填表 → 停在提交 → 用户确认 → 截图入资料库 → 日报包含这条。

## 9. 工作项

见路线图「MD 个人日常」：

| 编号 | 内容 | 依赖 |
| --- | --- | --- |
| D-01 | `mantle.daily` 包骨架、契约与 fake、import-linter 契约 | — |
| D-02 | 收件箱捕获与分发规则（0070）、`daily.capture` 工具、收件箱面板 | D-01 |
| D-03 | 集合、字段、行、私密字段加密与 reveal（0071）、集合面板 | D-01 |
| D-04 | 集合模板与文档生成（0071） | D-03、M4-12 |
| D-05 | 日程、待办、目标、里程碑、关键结果（0072）、ICS 导入导出 | D-01 |
| D-06 | 日历合并视图、提醒触发、里程碑 `refs` 进度 | D-05、L-10/L-11、R-02（缺失时该来源不显示） |
| D-07 | 例程定义与编译到 M5（0073）、试运行、运行视图 | D-01、M5-03/04 |
| D-08 | 内置例程模板：资讯订阅、汇总报告、到期提醒、从聊天整理 | D-07、D-03 |
| D-09 | 设备代办会话（0074）：派发、停点、截图遮盖、接管；设备客户端 `takeover.*` | D-07、M6-04、M6-01 |
| D-10 | 实时画面（0048 代理会话的只读画面流） | D-09 |
| D-11 | 简报与日报（0075）、写法学习 | D-08 |
| D-12 | 今日总览、手机端收件箱与待办 | D-02、D-05 |

## 10. 待定

- 手机端日历同步走 CalDAV 还是只提供 ICS 订阅：先做 ICS（D-05），CalDAV 视需求另立。
- 实时画面的传输：先复用 0048 代理会话传 JPEG 帧（≤5 fps）；若延迟不够再评估 WebRTC。
- 共享集合（家庭、实验室）：随 m35 的共享空间规则扩展，本期只做个人集合。
