# m35 工作面、按工作面的设置、连接器、记忆共享与审计

> 状态：设计稿（2026-12-18）。原型：[`docs/design/prototypes/research-workspace.html`](../../design/prototypes/research-workspace.html) 的左侧工作面切换、「设置」（顶部按工作面分：全局 / 科研 / 学习 / 个人日常）、Bot 卡片与详情、自动化总览、连接器、记忆（层级、谱系、冲突、共享空间、审计）。
> 与系统设计、详细设计冲突时以它们为准。本规格把三个工作面（m31 学习、m32/m33 科研、m34 个人日常）串起来，并补齐记忆共享与审计。

## 0. 背景与决定

### 0.1 要解决的问题

1. **工作面**（科研、学习、个人日常）在原型里是第一层导航：每个工作面有自己的 Bot、面板、布局、通知去向、默认模型、记忆范围。现有后端只有作用域（`user:<id>/domain:research` 等）和项目，没有「工作面」这个可配置的对象。
2. **设置**要先按工作面划分：同一项设置（模型、通道、记忆、自动化）可以有全局值和工作面覆盖值。
3. **连接器（MCP 客户端）**：Bot 需要调用外部 MCP 服务器（日历、邮箱、网页、代码托管）。现有 `/v1/mcp` 只是 Mantle **作为** MCP 服务器；没有 Mantle 调用外部 MCP 的配置与权限。
4. **记忆共享与审计**：实验室、家庭等群组需要共享记忆空间（谁能提交、谁审批、什么不能共享、共享前脱敏）；用户需要看到「哪个 Bot / 哪个成员的 Bot 在什么时候读了、写了哪条记忆」，敏感记忆的读取要能逐次批准。

### 0.2 决定

- 工作面 = 一个 `domain` 作用域 + 一行 `workspaces` 配置。不新建权限边界：RLS 仍按属主，作用域仍是路径；工作面只决定默认值与界面分组。
- 设置解析顺序：**工作面覆盖 → 用户设置 → 实例默认**。只有列在 §4.2 的键可以按工作面覆盖。
- 连接器是用户级对象，按工作面启用；每个工具映射到一个现有动作类别（m08），所以权限引擎、审批、用量限制直接生效。
- 共享记忆空间 = 群组作用域（`group:<uuid>`）里的记忆 + 一套空间规则。成员的 Bot 只能**提议**写入，按规则自动进入、本人确认或管理员审批。
- 审计是仅追加的访问日志，记录记忆的读、召回、写、分享、提议、审批、查看敏感内容；每条只记 id 和决定，不记内容。

### 0.3 与现有设计的关系

| 现有 | 本规格的用法 |
| --- | --- |
| m01 作用域、群组（0018）、`scopes.settings` | 工作面挂在 `domain` 作用域上；共享空间就是群组作用域 |
| m08 Bot、放置与权限（0027、0043） | Bot 加入工作面；连接器工具映射动作类别；敏感记忆读取走审批 |
| m14 记忆（0020、0039） | 增加敏感度、可读 Bot、共享来源字段；分享与提议写谱系 `share` / `propose` |
| m02 上下文编译器 | 召回时按工作面默认范围、可读 Bot、敏感度过滤，并写审计 |
| m27 模型网关路由 | 工作面可覆盖路由档案 |
| M5-08 通知渠道 | 工作面可覆盖默认通道与免打扰时段 |
| m09 触发器 | 自动化总览按工作面聚合（不新建表） |
| admin 用户与邀请（已实现） | 不变；设置页只做入口 |

## 1. 术语

- **工作面（workspace）**：`research`、`learning`、`daily` 三个内置键，用户可再建自定义工作面（最多 8 个）。
- **工作面 Bot**：加入某工作面的 Bot；一个 Bot 可加入多个工作面，其中一个为「主工作面」。
- **连接器（connector）**：一个外部 MCP 服务器（远程 HTTP）或设备上的 MCP 服务器（stdio，经设备连接）。
- **共享空间（memory space）**：群组作用域及其规则。
- **敏感度（sensitivity）**：记忆的 `normal|personal|sensitive`。

## 2. 数据模型

全部遵守 AGENTS.md §4（`owner_*`、RLS、`protect_owner`、`GRANT`、以 `owner_id` 开头的索引、复合外键、`@tenant_query` 与跨租户用例、`version` 与 `if_version`）。路线图 §6 原预留的迁移 0076–0079 已被占用。W-01 实际使用 0083，W-02 复用工作面设置。W-06 使用 0085，W-07 使用 0088，W-08 使用 0089，W-04 使用 0090。原编号只作历史引用。

### 2.1 工作面（实际迁移 0083，原预留 0076）

**`workspaces`**：`id`、`owner_*`、`key`（`research|learning|daily|c-[a-z0-9-]{1,24}`）、`scope_id`（复合外键 → `scopes`，`…/domain:<key>`；创建工作面时服务创建该作用域）、`title`（≤20）、`icon`（≤24，白名单）、`idx int`、`hidden bool`、`settings jsonb`（只允许 §4.2 的键，服务端按 JSON Schema 校验，≤16 KB）、`version`、时间戳。唯一 `(owner_id, key)`。

**`workspace_bots`**：`owner_*`、`workspace_id`（复合外键）、`bot_id`（复合外键 → `bots`）、`primary bool`、`idx int`、`added_at`。主键 `(owner_id, workspace_id, bot_id)`。部分唯一索引：每个 Bot 最多一个 `primary = true`。

首次访问（或迁移回填）时为每个用户创建三个内置工作面；已有 Bot 按 `bots.role` 回填：`lab|experiment_runner|research|writing|code` → `research`，学习模板 → `learning`，其余 → `daily`。分支实际采用首次访问回填。已有本人 domain 项目优先，其次识别内置专职 Bot，最后按角色归类，避免把教材编写等 writing 角色误移到科研。多个已绑定的内置域按科研、学习、日常顺序选首个为主。回填后由用户调整。后续 bootstrap 只追加本次新建的专职 Bot，已移除的成员不重新加入。

#### W-01 实现约定（0083）

- 浏览器会话限定，写入需 CSRF。GET 首次创建三个域和持久配置，保留原有列表字段；POST bootstrap 再补齐项目、专职 Bot 和群聊。响应增加 id、icon、idx、hidden、version、settings、bots 与三项总计。bots 每项返回 bot_id、primary、idx、pending（排队和等待任务）、running（运行中任务）、automations（启用的触发器和待执行自提醒）。更细的聚合见 W-03。
- 自定义 key 须符合 m01 路径，末尾仅字母数字。图标限定 research、learning、daily、folder、book、flask、calendar、code、star、briefcase、grid。title 为 1–20 个可打印字符，idx 在 0–10000 之间。最多 8 个自定义工作面。删除只去掉配置与成员，不删除作用域、项目或历史。保留相同 key 的原域，若原域或 hub 已归档则拒绝重建。
- POST /v1/workspaces 使用 key、title 及可选 icon、idx、hidden、settings。PATCH 和 PUT 请求体提交 if_version，DELETE 在查询参数提交 if_version。PATCH 的 settings 按键合并，已知可写键传 null 取消覆盖。PUT 的 bots 为有序 {bot_id, primary} 数组。移走主身份不默认授予另一面，改主面会同时提升旧主面的版本。跨账号对象返回 404，过期版本、重名或超限返回 409，内置删除和无效设置返回 422。
- 群聊只匹配当前 hub 下成员相同的活动会话。成员变化时保留旧群和历史，另开匹配的会话；空成员停用默认群聊。Studio 切换时按账号及工作面标识保存选择，刷新成员并在发送前复核收件人。自定义面默认空白布局，复用面板注册表。
- 成员身份、主工作面和界面选择均不授予项目访问权。自动附加的工具取持久成员和本人项目域的交集，未初始化账号沿用本人项目域。显式授权仍按 m08 检查。学习问答、改写、科研只读工具保留原角色、项目及指派限制，执行时复核成员。历史任务和同账号其他数据不因切换而隐藏。

### 2.2 0090 连接器（原定 0077）

0090 落地以下模型的 HTTPS 子集，支持无认证和 Bearer。工作面 ID 列表由 `connector_workspaces` 关联表存储，便于用两个同属主复合外键同时校验工作面与连接器，任一删除时自动解除关联。工具变更表按连接器、属主、变更 ID 定位。三表均启用租户 RLS 和属主防篡改。数据库不接受尚未支持的传输或认证类型。

**`connectors`**：`id`、`owner_*`、`name`（≤40）、`transport`（`http|device_stdio`）、`url`（`http` 时，必须 `https://`，可配置允许 `http://` 的内网地址仅限实例管理员开启）、`device_id`（`device_stdio` 时，复合外键）、`command_ref`（设备上已登记的 MCP 服务器名，≤64；服务端不保存命令行）、`auth_kind`（`none|bearer|oauth`）、`secret bytea`、`secret_kid`（令牌或 OAuth 刷新令牌，AES-GCM，`data_key`）、`tools jsonb`（发现的工具清单快照：名称、说明摘要 ≤200、输入 Schema 哈希）、`tool_policy jsonb`（每个工具：`{enabled, action_class, decision?: allow|ask|deny}`，§4.3）、`workspaces uuid[]`（启用的工作面，空 = 不启用）、`status`（`ok|auth_required|unreachable|disabled`）、`checked_at`、`version`、时间戳。唯一 `(owner_id, name)`。

**`connector_tool_changes`**：`id`、`owner_*`、`connector_id`、`at`、`added text[]`、`removed text[]`、`changed text[]`（输入 Schema 哈希变化）、`acknowledged bool`。工具清单变化后新工具默认停用，需用户确认。

### 2.3 记忆敏感度、可读范围与共享空间

原定 0078 已被实验记录占用。W-06 实际迁移为 0085，L-13 复用该读权限并在 0086 同步学习知识点。W-07 实际迁移 0088 增加 `shared_from`、共享空间规则、提议、分享谱系和群组召回策略。§2.4 的 W-08 审计顺延至 0089。

**`memory_items` 增加列**：

- `sensitivity`（`normal|personal|sensitive`，默认 `normal`；健康、证件、财务、位置、他人隐私类由写入器按规则标为 `sensitive`，用户可改）。
- `readers jsonb`（可空 = 按作用域默认；`{mode: all_bots|bots|none, bot_ids?: uuid[]}`）。
- `shared_from jsonb`（可空：从个人记忆分享到共享空间时记录 `{memory_id, user_id, redacted: bool}`；共享空间里的副本不回指个人记忆内容）。

谱系 `op` 的 CHECK 增加 `share`、`propose`、`approve`、`reject`。

**`memory_space_rules`**（属主为群组：`owner_kind='group'`，`owner_id = group_id`）：`group_id`、`submit`（`direct|self_confirm|admin_approval`，成员 Bot 的提议如何进入）、`admin_kinds text[]`（无论 `submit` 如何都需管理员审批的种类，默认 `{decision}`）、`forbidden_sensitivity text[]`（默认 `{sensitive}`，不能进入本空间）、`redact bool`（分享时去掉对话原文与来源消息，默认 `true`）、`reader_policy`（`members_bots|members_only`）、`version`。主键 `(owner_id, group_id)`。只有群组 `owner` 角色可修改。

**`memory_proposal_sources`** 归个人所有。以复合外键关联提议及本人原记忆或 Bot，保存提交时原记忆的版本。应用角色只能写入指定列，审批函数只核对关联，只有提议者能通过受限函数解析自己的来源编号。

**`memory_proposals`**（属主为群组）：`id`、`owner_*`、`group_id`、`user_id`、`source_kind`、`text`（≤500）、`kind`、`rules_version`、`approval`、`state`（`pending|approved|rejected|withdrawn|expired`）、`decided_by`、`decided_at`、`reason`（≤200）、`result_memory_id`（批准后共享空间里的新记忆）、`created_at`。索引 `(owner_id, state, created_at desc)`。

### 2.4 0089 记忆访问审计（原定 0079）

**`memory_access_log`**（仅追加，按月分区，保留 180 天，由维护作业删除过期分区）：`id`、`owner_*`（被访问记忆的属主：个人或群组）、`at`、`actor jsonb`（`{kind: user|bot|member_bot|system|token, id, user_id?}`）、`op`（`recall|read|write|edit|share|propose|approve|reject|reveal_sensitive|export|forget`）、`memory_ids uuid[]`（召回时为返回的记忆，≤32）、`scope_id`、`context jsonb`（`{kind: run|task|routine|conversation|import|maintenance, id}`）、`decision`（`allow|deny|ask|approved_once|approved_always`）、`reason`（≤120，固定短语，如 `sensitive_requires_approval`）。索引 `(owner_id, at desc)`、`(owner_id, actor->>'id', at desc)`、GIN `(memory_ids)`。

应用角色只有 `INSERT` 与 `SELECT` 权限，没有 `UPDATE`、`DELETE`；分区删除由 `mantle_maintenance` 执行。

## 3. 接口

### 3.1 Python 契约

- `substrate/workspaces_protocol.py`：`Workspace`、`WorkspaceBot`、`WorkspaceStore`；错误 `NotFound`、`VersionConflict`、`LimitExceeded`、`InvalidSetting`。
- `substrate/connectors_protocol.py`：`Connector`、`ToolPolicy`、`ConnectorStore`、`McpClient` Protocol（`list_tools`、`call_tool`，由 `fabric` 实现：HTTP 直连或经设备连接）。
- `substrate/memory_protocol.py` 扩展：`Sensitivity`、`Readers`、`SpaceRules`、`Proposal`、`AccessEntry`、`MemorySpaceStore`、`MemoryAuditStore`。

服务：`context/workspaces.py`（设置解析，被编译器与网关使用）、`context/memory_share.py`、`context/memory_audit.py`、`fabric/connectors.py`。

### 3.2 HTTP 端点

| 方法与路径 | 说明 |
| --- | --- |
| `GET /v1/workspaces` | 当前用户的工作面，含 Bot 列表与计数（待处理、运行中、自动化数） |
| `POST /v1/workspaces`、`PATCH/DELETE /v1/workspaces/{id}` | 自定义工作面；内置三个只能隐藏不能删除 |
| `PUT /v1/workspaces/{id}/bots` | 整体设置该工作面的 Bot 与顺序（带 `version`） |
| `GET /v1/settings/effective?workspace=` | 解析后的设置与每个键的来源（`workspace|user|instance`） |
| `GET /v1/automation/overview?workspace=` | 按 Bot 聚合触发器：`schedule|remind|event` 计数、下次触发、最近结果、失败连续数；含例程（m34）与研究自动规则（m32 0069） |
| `GET/POST /v1/connectors`、`GET/PATCH/DELETE /v1/connectors/{id}` | 连接器；`secret` 只写不读 |
| `GET /v1/connectors/{id}/changes` | 目录变更及确认状态，只读本人连接器 |
| `POST /v1/connectors/{id}/refresh` | 重新发现工具，生成 `connector_tool_changes` |
| `POST /v1/connectors/{id}/test` | 连通性测试（`list_tools`），不调用任何工具 |
| `GET /v1/connectors/oauth/start?connector=`、`GET /v1/connectors/oauth/callback` | OAuth（PKCE，`state` 绑定会话，10 分钟） |
| `PATCH /v1/memory/{id}` | 已有端点，新增可改 `sensitivity`、`readers` |
| `POST /v1/memory/{id}/share` | 提交 `group_id`，可传 `redact`，默认为真。按空间规则发布或待审批 |
| `GET /v1/memory/spaces` | 我所在群组的共享空间：规则、条数、待审批数 |
| `GET/PUT /v1/memory/spaces/{group_id}/rules` | 规则；PUT 需群组 `owner` |
| `POST /v1/tasks` | 浏览器创建独立任务可传 `shared_project_id`，任务仍归本人所有 |
| `POST /v1/memory/spaces/{group_id}/proposals` | 手动提议只收 `kind` 和 `text`，身份从浏览器会话取得 |
| `GET /v1/memory/spaces/{group_id}/proposals?state=` | 提议列表（管理员看全部，成员看自己的） |
| `POST /v1/memory/proposals/{id}/{approve\|reject\|withdraw}` | 审批或撤回 |
| `GET /v1/memory/audit?actor=&op=&memory_id=&from=&to=&space=` | 审计；个人看自己的记忆，群组 `owner` 看共享空间的；游标分页 |
| `GET /v1/memory/access` | 本人记忆与授权，支持 workspace、q、kind、tier、cursor、limit |
| `GET /v1/memory/sensitive-grants` | 本人当前可处理的申请和有效授权，可按 memory_id 查 |
| `POST /v1/memory/{id}/sensitive-grants` | bot_id 和 mode 必填，mode 取 once、always、deny、revoke，可传 version 和 run_id，长期允许需二次验证 |

跨租户、无权访问的群组一律 404。

### 3.3 事件

产生：`workspace.changed`、`connector.changed`、`connector.tools_changed`、`memory.shared`、`memory.proposal.created`、`memory.proposal.decided`、`memory.sensitive_requested`、`memory.sensitive_decided`。负载不含记忆文本与工具参数。

### 3.4 机器人工具

- 连接器工具以 `connector.<connector_name>.<tool>` 暴露给所在工作面启用了该连接器的 Bot；调用经权限引擎（§4.3）。
- `memory.propose_shared`（`memory.write`）：Bot 向共享空间提议一条记忆；Bot 不能直接写入群组作用域。

## 4. 行为

### 4.1 工作面

1. 界面的工作面切换只改变默认值：新对话默认的 Bot、面板布局（M4-01 的布局作用域用工作面作用域）、新任务的作用域、通知去向、记忆写入默认作用域。
2. 工作面不是安全边界：同一用户在任何工作面都能看到自己的所有数据；Bot 的可见范围仍由 m08 的放置与权限决定。界面与 API 不得把「不在当前工作面」当作拒绝理由。
3. 隐藏工作面（如不用学习）只影响导航与默认值，不删除数据（m31 `learn_settings.hidden` 改为读取本表）。

### 4.2 设置解析

可按工作面覆盖的键（`workspaces.settings`）：

| 键 | 类型 | 说明 |
| --- | --- | --- |
| `routing.profile` | 路由档案名 | 该工作面 Bot 默认使用的模型档案（m27） |
| `notify.channels` | 通道 id 列表 | 该工作面产生的通知默认发往哪里 |
| `notify.quiet_hours` | `{start, end, tz}` | 免打扰；`urgent` 不受影响 |
| `memory.write_scope` | 作用域 id | Bot 在此工作面写记忆的默认作用域（须为本人或可写群组的作用域） |
| `memory.read_scopes` | 作用域 id 列表 | 召回默认包含的作用域（个人根总是包含） |
| `automation.paused` | bool | 暂停该工作面所有 Bot 的定时与事件触发（不影响手动） |
| `connectors.enabled` | 连接器 id 列表 | 等同 `connectors.workspaces`，以连接器表为准，这里只读展示 |
| `budget.daily_cents` | int | 工作面日预算；超出后该工作面的后台任务暂停（用量限制叠加，不放宽 m27 的任何上限） |

`GET /v1/settings/effective` 返回每个键的值和来源；用户级设置仍在原有端点（通知设置、路由等），实例默认由管理员设置。

#### W-02 实现约定

- GET /v1/settings/effective 只接受本人浏览器会话，无参数返回全局，workspace 可为本人工作面键或 UUID。返回 workspace、version 和 settings。每个键带 value、source（workspace / user / instance）和 available。通道只列本人已验证且启用的 ID，无地址、认证值或绑定详情。已失效的引用标作不可用，保留覆盖来源，便于用户清除。连接器从同一属主的工作面关联表只读解析，返回按 UUID 排序的关联 ID，不返回 URL、令牌或目录。失联和停用不删除绑定，绑定本身不授予执行权。账号已有 chat 档案、通知偏好或通道即标个人来源，其余沿用现行实例行为，未设写入目标和预算显示 null。
- Studio 沿用「概览与默认」的模型与记忆、通知与消耗两组设置行。只提交变动的键。重置单项用 null，空通道列表表示仅收件箱，预算 0 立即停止自动触发。已配置进阶范围在未改动时原样保留。
- 精确匹配本人工作面的域或下属项目，且 Bot 必须在该工作面。无上下文、本人根或 Bot 自己的 agent 路径使用主工作面。其他项目、陌生域、群组、其他 Bot 的 agent 路径都不借用主工作面。工作面隐藏只影响导航。原生 Bot 单独指定的执行器档案优先，未指定时预览、窗口预算与实际调用使用同一个工作面默认档案。ACP 和本地回退保留原有行为。自定义路由只接受本人已创建的档案名。
- 记忆写入设置需指向本人或可写群组的活跃作用域。Bot 隐式写入仍限本人下原本可写的范围，群组、个人根以及超出授权的路径拒绝隐式写。工具审批前绑定目标，恢复和执行前复核。未覆盖召回范围时沿用 m02；覆盖后默认召回和编译取原授权与指定子树的交集，另保留个人根本身。固定引用、用户手动访问、显式范围和历史不扩权。反馈与自动蒸馏的原始归属不变。
- 外发通知在入队和投递前核对来源与通道。已验证、已启用、优先级、Bot 通道规则仍有效，工作面只能收窄去向。免打扰采用有效时区和起止值，紧急通知仍可送达，保留 Bot 的额外夜间限制及手动稍后提醒。无法验证来源的通知不外发。
- TriggerEngine 在非手动触发事务中检查工作面暂停及预算，覆盖定时、缺席、事件与 Webhook。触发器面向 Bot，没有唯一工作面时采用全部成员面的限制。任一面不允许就记 skipped，不补发，不影响手动触发。预算按 UTC 当日已记录的成本估算，以美元分比较，同面命中成员或域只计一次。多面 Bot 的用量计入各所在面的限制。有显式预算而涉及未知价格或非美元用量时保守暂停。该检查不预留并发运行的未来费用，不放宽 m27 现有限额，不中断在途任务。用户已确认的科研一次性自提醒、科研服务器规则和训练止损保持原有独立执行规则。

#### W-03 自动化总览（复用现有表）

- `GET /v1/automation/overview` 仅接受本人浏览器会话，响应使用 `Cache-Control: no-store`。不传 `workspace` 返回账号全局快照，包含未分配 Bot。同一个触发器只计一次。传工作面 key 或 UUID 返回该工作面，空值、非法格式返回 422，不存在及跨账号 UUID 返回 404。首次直接打开内置工作面时沿用 W-01 的初始化逻辑。
- `workspace`、`key` 为所选面 ID 和键，账号全局时为 null。`summary` 和按成员顺序列出的 `bots`（每项另有 `bot_id`）包含 `schedule`、`remind`、`event` 三项启用数、最早的 `next_fire_at`、最近的 `last_fired_at` 及 `last_result`、单个定义中最大的 `failure_streak`。零条记录的成员也保留。每条的时间、结果、连续失败数和启用状态见 `items`。各项的失败次数不相加，最近结果与最高连续失败数可能来自不同项。显示计划时间，实际运行仍受 W-02 限制。已禁用项保留历史，不计入数量和下次时间。计划已到期时显示原时间，事件无时间则显示等待事件。
- `trigger` 取本人未删除的 Bot 触发器，按成员归属。定时归入 schedule，事件、缺席检查和 Webhook 归入 event，排除手动触发。若最近派发仍标记为排队，只采信与当前触发器版本、派发时间、任务及 Bot 匹配的终态。日常成员发往其日常项目群聊的定时触发器标作 `routine`，在日常面和全局各自只计一次。W-01 名册的旧计数保留原协议，含手动触发器，不能用来推算分项。
- `reminder` 只把已确认待派发的 Bot 自提醒计入 remind。另保留每个 Bot 最近一次已派发、失败或预算不足的结果。校验任务、Bot、项目和提醒 ID 后才读取任务状态，时间使用派发任务创建时间，未生成任务的失败记录只能取原计划时间。未确认和已取消提醒不展示。自提醒按项目所在域及当前 Bot 成员关系过滤。
- `research_rule` 由服务器执行，按项目所在域归入工作面 event，`bot_id` 为空。试运行不计入最近结果及失败次数。自提醒和规则按最近成功之后的失败记录统计，跳过和待审批不算失败。无工作面域的旧项目仅在全局列出。
- 通过 `automation_overview_protocol` 读取同一数据库快照，仅返回显示元数据。自提醒使用统一名称，不返回备注、指令、触发条件、回调内容或动作。Studio 沿用现有徽标和自动化面板，修改操作仍走原有管理入口。此项不新增科研写入、执行路径或数据库迁移。

### 4.3 连接器

1. 添加：用户给出 URL 与认证方式，服务调用 `list_tools`，保存工具快照；所有工具默认 `enabled = false`。
2. 动作类别映射：每个工具必须映射到一个动作类别后才能启用。服务按工具名与说明给出建议（`read` / `record.write` / `external.send` / `files.write` / `spend` / `delete`），用户确认；无法判断时默认 `external.send` 并且 `decision = ask`。
3. 调用：Bot 调用时，权限引擎按映射的动作类别 × Bot 权限模式 × 污染规则判定；结果 `ask` 时走 0043 审批。工具返回内容一律 `untrusted`（m13），截断到 32 KB。
4. 工具清单变化（新增、删除、输入 Schema 变化）时生成 `connector_tool_changes`：变化的工具自动停用，通知用户确认。
5. `device_stdio` 连接器经设备连接调用（m10 设备侧 MCP 的反向用法），服务器不执行任何外部命令；设备离线时调用失败。
6. 令牌与 OAuth 刷新令牌只加密存储；日志、事件、错误不含 URL 查询串与认证头。

#### 0090 接入范围

- 配置仅允许本人浏览器会话，写请求校验 CSRF。跨用户读写或引用工作面返回 404，创建前先核对工作面归属。仅接受公网 HTTPS 443，禁止重定向、用户信息、查询参数、片段和代理。凭据只通过专用字段提供。禁止在 URL 路径放凭据。路径会向所有者显示。验证每个 DNS 答案后固定连接到首个合格地址，TLS 仍按原始主机名验证，不提供实例级内网例外。
- 添加时运行初始化与分页发现，失败不保存。目录最多 200 个工具、快照最多 64 KiB，发现响应累计最多 512 KiB。发现时不解析远程 Schema 引用，名称和说明回显 Bearer 或会话 ID 时拒绝整个目录。刷新失败保留上次快照并写失败状态，测试连接只返回状态、时间、数量，不执行工具。
- 修改、测试和刷新时提交当前 `version`，删除时用同名查询参数。版本过期返回 409。地址不可修改，避免旧令牌误发往另一个端点。密文认证数据绑定连接器 ID、属主和不可变地址。替换凭据会清除原有工具授权，须刷新后重新确认。
- 启用时必须提交 `acknowledge_changes=true` 和 `tool_reviews`，逐项匹配名称、输入 Schema 哈希与所选动作类别。新增和输入变化的工具停用，移除的工具删除原有策略。仅对输入未变的同名工具保留策略。同事务写入 `connector.changed`、`connector.tools_changed`，事件只带标识符、版本、操作和数量。工具说明始终视为不可信文字。
- 开启收件箱时，刷新产生的工具变更与通知作业在同一事务中提交。作业仅保存来源和变更 ID，送达前按当前租户复核变更仍在且未经确认。已删除、已确认或其他用户的变更不投递。个人收件箱使用固定提示，遵守免打扰和摘要设置，禁止通过外发通道发送配置通知。
- 本次开放发现、复核及关联。OAuth、Bot 调用权限链与审批、设备 stdio 仍待接入。未配置的执行通道一律不可调用。

#### W-04 远程调用传输（2026-12-21）

- 服务器内部的 `call_connector_tool` 接收上层批准的工具快照、参数、凭据和必填的授权复核回调。先序列化请求，在同一会话内重新分页发现工具，精确核对名称、说明摘要与输入 Schema 哈希。紧邻调用前再次复核授权，拒绝或取消时不能发送工具请求。传输层不独立发放权限，不提供浏览器直调接口。
- 对待发送的实际序列化参数，按同一会话内与已批准哈希一致的 Schema 做本地校验。允许 Draft 7 和 2020-12 的基本类型、对象（每层最多 64 个声明属性）、同构数组、长度与数值上下界、标量常量或枚举（最多 32 项）。拒绝引用、正则、组合、格式和未知约束，不解析其他网络资源。超出子集的工具可以展示在目录中，调用会在授权回调之前失败。
- 单次 `tools/call` 的请求上限 64 KiB，含发现与调用的时限 30 秒。网络失败可能发生在远端已执行之后，禁止自动重发。会话清理失败也不再调用。只接收合计至多 32 KiB 的 UTF-8 纯文本，明确标为不可信。因截断可能改变操作结果的含义，超限拒绝整个结果。工具出错、非文本、凭据回显等只返回固定错误码。日志不记录参数或远端回复。
- 目录查询与工具执行分离。此阶段仅在离线替身中使用传输，正式运行入口必须另通过 Bot 绑定、工作面、项目、权限、预算、审批和污染检查。

#### B-05 工具审批前置检查（2026-12-21）

- 绑定按 [0011 §7.1](../0011-bot-model.md) 解析。每次调用使用 m08 的实时权限判定，连接器额外策略只能收紧，拒绝优先于询问，询问优先于允许。预算、输入污染和来源设备始终计入判定。未复核授权或任务租约时不能发出请求。
- 审批以一次操作为限。绑定属主、Bot 及版本、任务、运行、尝试次数、租约、工作面、连接器及版本、授权 ID、已审核工具快照、动作、参数摘要和风险上下文。审批不携带远端工具描述、参数明文、结果或可记为长期允许的范围。仅接受由当前审批直接唤醒的下一次运行租约，回调原子消费指定批准，发出前复核参数与实时状态。拒绝后不得重用。
- `gateway/connector_calls.py` 已将授权解析、任务与租约、外部预算回调、单次审批与 HTTPS 传输接在一起。请求参数在第一次异步操作前冻结，审批未通过时不读凭据、不发起发现。工具结果进入 ToolResult，信任级别为 untrusted，来源为连接器 ID。公网传输完成 DNS 固定和 TLS 验证才执行最终授权回调，早于 HTTP/1 请求头写出。回调未执行或失败时不交付工具请求正文。远端效果不明时不自动重发。
- 审批只显示连接器 ID、工具指纹和可用的可信估价。来源保留受控标识，自由片段只显示摘要。有适用支出额度时，缺可信美元估价或当日累计的支出请求拒绝。无额度时保留 m08 的单次询问。调用层必须提供当前预算判定。

#### 原生 Bot 调度补充（2026-12-22，沿用 0094）

- 仅在原生 Bot 的服务器运行中按本次工作面、任务和授权生成工具目录。按服务端用量账本复核个人、项目和 Bot 限额，自动化与工作流另查执行资格和预算。阻断限额的周期无法确定，或支出工具缺少适用的金额上限检查所需报价时拒绝。连接器不能自报豁免。
- 待审请求参数复用既有审批密封存储，最长等待十分钟，实例设置更短时从其设置。检查点仅保留工具别名、审批 ID 和执行状态。仅匹配该审批的唤醒可在发现前原子取出一次，随后仍须验证授权、租约和用量。运行中断且结果未知时终止，换执行器也不得重放。
- 即使是短回复也交给隔离阅读器提取事实，保留连接器来源及不可信标记。事件与错误只含受限状态，避免原文、参数和远端异常外泄。离线模拟已覆盖原生调度，真实端点待验收。
- 普通 ACP 经已授权的设备会话使用同一代理，审批和设备重领约束见 [0011 §7.2](../0011-bot-model.md)。外部服务凭据始终留在服务器。设备职能的授权边界仍独立，W-05 设备 stdio 另行验收。

#### W-05 设备连接器（实际迁移 0095）

- `POST /v1/connectors` 选择 `device_stdio` 时提交 `device_id`、`command_ref`、名称和工作面。服务名以 ASCII 字母或数字开头，后续允许字母、数字、点、下划线和连字符，最多 64 字符。认证固定为 `none`。禁止 URL、密钥、命令行、路径和环境变量。设备与连接器须同一用户，复合外键兜底。本人以外、共享设备及已撤销设备不能用于发现，返回 404。更换设备或服务名须另建连接器并重新授权。
- 规格未定义设备本地登记方式。仅设备操作者能在设备客户端的启动环境设置 `MANTLE_MCP_STDIO`，值为 JSON 对象，如 `{"papers":["/opt/papers/bin/papers-mcp","--stdio"]}`。值为绝对可执行文件路径和固定参数的数组，Windows 仅支持本机 .exe。仅登记信任的服务，程序以设备用户权限运行，工作目录为程序所在目录，不经 Shell，不继承 Mantle 环境和凭据。不要在参数中写密钥。修改配置后重启设备客户端，未配置默认关闭，不授权文件夹或通用命令执行。
- 设备在 v4 上协商 `invoke.v1` 与 `connector.stdio.v1`。发现使用 `connector.open`，设备初始化、翻页读取目录并退出。调用先获审批，再通过 `hold=true` 保留同一进程。服务端校验工具名、说明、输入模式和参数。仅在同一连接上完成发送前复核才允许 `connector.call` 传入工具参数。每次只允许调用一次，失败时尝试 `connector.close`，断连时取消。每设备最多四个并发会话，等待指令最多 15 秒，设备进程会话总时限 40 秒。
- 设备每次发现最多 16 页、200 个工具，总响应和单次调用响应各限 512 KiB。仅接受按行 UTF-8 JSON-RPC、受支持的 MCP 版本与纯文本结果。服务端沿用 HTTP 的 64 KiB 目录快照与请求上限、32 KiB 纯文本结果上限、隔离阅读器和单次审批。未支持的响应、离线、撤权、替换连接和未知结果均停止，禁止改由云端执行或自动重试。
- 升级保留既有 HTTPS 连接器及授权。降级前必须先由所有者移除设备连接器，否则数据库拒绝降级，避免静默丢失授权。
- Studio 在「设置 → 连接器 → 添加连接器」中选择「设备 stdio」，按需读取本人的在线设备。服务名手动填写，禁止远程枚举本机程序。切换到设备时清空认证字段，发现失败后保留名称、服务名和工作面，重新核对设备是否仍在线。启用单个工具后，在 Bot 卡片的「能力与权限」中授权。工作面或设备范围变更后仍可撤销。

### 4.4 记忆敏感度与可读范围

1. 召回（m02 编译器与 `/v1/memory/recall`）在评分前过滤：
   - `readers.mode = none`，或 `bots` 不含当前 Bot → 不返回；
   - `sensitivity = sensitive` → 若当前 Bot 对该记忆没有 `always` 授权，则不返回内容，只在上下文里放「有一条敏感记忆可能相关（需要批准）」的占位，并产生 `memory.sensitive_requested` 事件与一次性审批（每次运行最多 1 次合并请求）；批准后本次运行可用（`approved_once`）。
2. 用户在面板中查看自己的记忆不受敏感度限制；在共享空间中他人的敏感记忆按 `forbidden_sensitivity` 本就不会存在。
3. 写入器对敏感类别的判定用固定规则（关键词与种类白名单，见 `context/sensitivity.py`），不调用模型；用户修改后以用户为准。

#### W-06 实现边界（0085）

- `core/sensitivity.py` 由写入器、迁移和 `context/sensitivity.py` 共用。逐项检查正文和摘要，任何一项匹配即为 `sensitive`。采用固定中英文短语和健康、证件、财务、位置、他人隐私五类标签白名单。分类前去除零宽字符与变体选择符，执行 NFKC 规范化和大小写折叠。纯数字及未列入白名单的文本不自动推断，技术用语如 health check 和位置编码本身不触发。规则输出只含敏感度，不记录输入，不调用模型。
- 升级时分批检查历史正文和摘要。规则无法覆盖所有隐私表达，用户可以调整普通记忆。读者设置只缩小原有范围。缺省沿用作用域，all_bots 仍须通过范围和权限检查，bots 仅允许指定 Bot，none 只留给本人。personal 与 normal 遵守同样的 Bot 范围限制，sensitive 另需批准。独立加密记忆的权限沿用原约束。
- Studio 沿用设置里的「浏览」「待处理」。未选工作面时展示本人的记忆，指定本人工作面 key 或 UUID 后限该作用域和所属 Bot 的记忆。授权列表仅在浏览器会话中提供，最多 500 项，待处理优先。写请求校验 CSRF，跨账号访问指定对象返回 404。预览允许用户指定 bot_id 模拟其召回，不接受客户端传入运行身份，也不产生审批。外部令牌不能模拟 Bot 或更改授权，排除敏感、指定读者和学习知识记忆。
- 编译与召回在排序和限条数之前检查读取条件。固定引用、画像、派生的历史摘要以及重试时的旧召回结果也须复核。授权按本人、记忆、版本及 Bot 绑定。敏感内容在获批前只出现匿名提示，实际运行最多合并申请一次，每次最多 32 条。事件只含标识、计数或决定，不含记忆和搜索词。预览和没有聊天运行身份的职能任务不得借用单次授权。
- once 和 deny 必须对应唯一有效的待批运行，存在歧义时须提供 run_id。always 需要近期验证，未指定运行时可独立授权当前版本。revoke 对该记忆与 Bot 取消授权和申请。修改记忆或范围使旧批准失效。运行不会因为出现提示而强制暂停，批准在后续召回或重编译时生效，单次授权在运行结束时失效。已传送给模型或设备的文本无法追回。
- 学习知识记忆由 m31 §4.13 维护。用户可撤下或禁止 Bot 读取，通用接口不能伪造知识点。主动讲解与自动上下文仅采用已核实且可读的关系，敏感标签不自动拼入。旧版本无法表达新的权限，降级应停服并恢复匹配快照，不可用旧进程直接读取新库。

### 4.5 共享空间

1. **分享**（用户从个人记忆分享到群组）：检查 `forbidden_sensitivity`；`redact = true` 时只复制记忆文本（并去掉其中出现的人名、联系方式等按规则可识别的片段），不复制来源消息；在群组作用域创建新记忆（`tier` 保持，`trust` 为 `internal`），写 `share` 谱系与审计。
2. **提议**（成员的 Bot 调用 `memory.propose_shared`，或成员手动提议）：按 `submit` 与 `admin_kinds`：
   - `direct` 且种类不在 `admin_kinds` 时用户可直接发布，Bot 提议至少需要本人确认。
   - `self_confirm`：给提议者本人一次确认，确认后创建；
   - `admin_approval` 或种类在 `admin_kinds`：进入 `memory_proposals` 等群组 `owner` 审批。
3. 冲突：新共享记忆与成员个人记忆冲突时，按 m14 的 `memory_questions` 询问该成员，不自动覆盖个人记忆。
4. 退出群组：成员已分享的记忆留在群组（属主是群组）；`shared_from.user_id` 置空。
5. 提议 30 天未处理设为 `expired`。

#### W-07 实现边界（0088）

- W-09 的分享确认框使用 `POST /v1/memory/{id}/share/preview`（仅传 `group_id`）。每次切换目标都重算脱敏正文和审批方式，只返回 `group_id, text, approval, source_version, rules_version`。预览不创建提议或副本。确认时向原 `/share` 同时传入两个版本，服务端按同一脱敏策略重算并在写事务中复核。任一版本不符则拒绝提交，需要重新预览，防止确认时变成未经预览的正文或直接发布。仅提供一个版本返回 422。旧调用方省略两个版本时保留原有规则。无需新迁移。
- 共享接口仅接受浏览器会话，写请求校验 CSRF。跨租户和已离开群组的请求返回 404。只有现任 `owner` 和 `editor` 能分享或提议。管理员可查看全部提议，普通成员只看本人的提议，原记忆编号对其他人一律隐藏。默认规则为管理员审批、只限成员阅读、开启脱敏、禁止敏感记忆，默认要求管理员批准 `decision`。仅群组所有者能按版本更改规则，过期版本返回 409。
- 手动和 Bot 提议始终脱敏。分享个人记忆时，只有用户明确关闭且群组规则允许才保留姓名或联系方式。始终清除能识别的凭据。只复制有效正文，不复制摘要、原对话或原出处。禁止敏感记忆和学习投影 `knowledge`，规则不能放宽此限制。识别仅覆盖本地规则，提交前仍须检查正文。
- 0028 的任务与作用域受同属主复合外键保护，不能将个人任务的 `scope_id` 绑定到群组。仅在浏览器新建独立任务时，可以显式传入 `shared_project_id`。服务端验证当前成员、活动项目和原生 Bot 分配，将项目标识写进不可变的 `created_by`，不与个人作用域、父任务或设备任务组合。任务描述、进度和工具参数都不能指定共享目标。省略该字段的请求和旧幂等键保持兼容。读取只投影当前群组的查看者权限，提交另行核实写成员资格。
- 使用 Bot 更新接口的 `propose_shared` 布尔开关单独授权，变更需二次验证。仅原生 Bot 运行时在启用权限引擎且通过 `memory.write` 检查后可提议。目标来自本次任务已绑定的 `group:<uuid>/project:<slug>`。模型只能给出种类和文本。拒绝不可信输入、受污染运行和外部代理。提交事务内复核当前 Bot、任务、租约与写成员资格。即使规则为直接发布，Bot 提议也须人确认，避免工具替人决定共享内容。
- 规则、来源或提交者资格有变化时，旧提议不能发布。审批与新副本、谱系和事件同事务，重复决定返回 409。个人分享直接发布时记 `share`，手动直接发布记 `propose`，批准发布记 `approve`。拒绝和撤回没有结果记忆，保留提议状态和决定事件，不伪造记忆谱系。到期时列表和审批均重新检查 30 天时限。退出群组时撤下待处理提议并解除个人来源绑定，已发布副本仍归群组。
- 通用 HTTP、MCP 和 Bot 的 `memory.remember` 不能绕过共享规则直接写群组或其子项目。已有群组记忆仍可读、可按权限撤回。通用谱系撤销只恢复本人记忆，禁止用旧快照重新发布群组内容。读权限按当前成员和 `reader_policy` 检查。只有 `members_bots` 允许符合条件的成员 Bot 读取。原生 Bot 在已分配的当前群组项目中，仅为记忆读取附加精确群组根，沿用读取权限和工作面限制，不扩展其他项目和工具范围。
- §4.5 第 3 项的自动冲突询问待定。现有 m14 询问必须关联有效情节，共享副本没有该成员的个人情节，且未定义跨成员冲突判据。保持两份内容独立，不扫描其他成员的私有记忆，不生成虚假情节。访问审计见 §4.6，Studio 共享管理随 W-09 跟进。

### 4.6 审计

1. 写入点：召回（一次召回写一行，含返回的记忆 id）、读取详情、写入与编辑、分享、提议与审批、敏感内容批准、导出、遗忘。上下文编译器召回在同一事务内追加日志；日志写入失败不阻止召回但计数告警（审计是旁路，不应让对话失败；但敏感记忆的批准与读取必须同事务写成功，否则拒绝）。
2. 查询：个人看属主为自己的记忆的日志；群组 `owner` 看属主为群组的日志；成员看自己作为 actor 的群组日志。
3. 界面支持按 Bot、成员、操作、记忆过滤；从审计行可跳到记忆详情与运行（若可见）。
4. 导出：`GET /v1/memory/audit?format=csv`，只含 id、时间、操作、决定，不含记忆文本。

#### 0089 的实现与边界

- `memory_access_log_protocol.py` 定义独立的访问记录契约。历史事件与使用轨迹查询保持兼容。浏览器会话传 `view=access` 或访问筛选参数时查询新表，不能混用旧的范围和历史筛选。时间区间左闭右开，限定最近 180 天，按 `(at,id)` 倒序分页，每页 1–100 条。CSV 的四列固定为 `id,at,op,decision`，下一页游标在 `X-Mantle-Next-Cursor`。每次导出与个人导出记录同事务，响应不缓存。
- `space=me` 或本人 `user:<uuid>` 查询个人记录。群组可传 `group:<uuid>` 或群组 UUID，查询与数据库策略均复核当前成员。普通成员只看自己的操作，群主可查看群组记录。越权范围返回 404。旧数据中未登记为正式群组的既有根仅兼容已经获准的操作写入审计，不据此授予查询权。
- 一次召回按记忆属主拆分，每行最多 32 个 ID。无结果时仅记个人空召回。群组记录不带个人运行 ID、个人源记忆 ID。操作原因限定为固定值。编译候选、可见性复核、学习知识投影分别标为 `compiler_candidates`、`visibility_check`、`learning_projection`。这些记录说明相应阶段读到了哪些记忆，不能据此断定模型最终使用。导入及撤销按实际变更记录，重复合并不重复记新增。
- 普通召回写日志失败时回滚到保存点，计入 `mantle_memory_recall_audit_failures_total`。涉及敏感内容、详情、审批、分享、导出和写操作时，审计失败中止事务，返回 503。成员资格失效仍拒绝访问。维护角色按月管理分区、清理边界月中过期行，应用角色只能请求固定的维护作业，不能直接旋转分区。

## 5. 权限与安全

| 动作 | 要求 |
| --- | --- |
| 修改共享空间规则、审批提议 | 群组 `owner` |
| 分享个人记忆到群组 | 群组成员（`editor` 以上）；敏感度检查 |
| Bot 提议共享记忆 | Bot 有 `memory.write`；Bot 属主是群组成员 |
| 敏感记忆 `always` 授权 | 本人，近期二次验证 |
| 启用连接器工具 | 本人；工具已映射动作类别 |
| 允许 `http://` 连接器 | 实例管理员开启实例设置后才可用 |
| 查看审计 | 见 §4.6.2 |

- 被拒绝的路径都要有测试。
- 日志与事件不含记忆文本、连接器令牌、工具参数和返回值。
- 审计表的应用角色无更新、删除权限（迁移测试检查）。

## 6. 界面（clients/web）

- 左侧工作面切换使用 `GET /v1/workspaces`；顶栏工作面名、Bot 头像旁的自动化徽标（定时 / 提醒 / 事件计数）使用 `/v1/automation/overview`，切换范围或账号时丢弃旧请求的迟到结果。
- 设置：顶部范围标签「全局 / 科研 / 学习 / 个人日常」；左侧分组：Bot、自动化、连接器、通道、模型、用量、记忆、资料库、账户、管理（管理员）。每行显示值与来源（「继承自全局」/「本工作面覆盖」）。
- 记忆：浏览（三栏：范围 / 列表 / 详情含谱系与审计）、待确认（冲突询问与提议）、共享空间（成员、规则、提议）、维护记录、审计。
- Studio W-09 在「全局 → 记忆」显示共享空间。单个工作面的筛选不代表群组授权，不从工作面推断群组。创建空间只创建本人的群组，不添加成员。共享空间从当前群组成员、规则、待处理提议和已发布记忆读取，按角色显示批准、拒绝及本人撤回待审提议。管理员按版本修改提交方式、可读范围和强制脱敏，原样保留管理员审批类别和禁用敏感度。统计只显示实际计数。原型中的成员邀请需对方接受，现有群组添加接口会直接授予成员身份，待邀请契约明确后接入。已发布副本归群组，不提供撤回已发布副本操作。

## 7. 性能

- 召回过滤与审计追加后，`/v1/memory/recall` p95 增加 ≤10 ms（`bench/budgets.json` 新增「召回 + 审计」）。
- `/v1/automation/overview` p95 < 120 ms（单查询聚合，按 `(owner_id, bot_id)` 索引）。
- 审计查询 30 天范围 p95 < 200 ms。

## 8. 测试与验收

- 工作面：内置三个不可删除；回填幂等；工作面不改变可见范围（同一 Bot 在其他工作面的数据仍按 m08 判定）。
- 设置解析：来源标记正确；不可覆盖的键被拒绝（422）；`memory.write_scope` 指向不可写作用域被拒绝。
- 连接器：新工具默认停用；未映射动作类别不能启用；工具清单变化自动停用；`device_stdio` 设备离线失败且不在服务器执行；令牌不出现在任何响应与日志。
- 敏感记忆：无授权时上下文只有占位；`approved_once` 只对本次运行有效；`always` 需二次验证。
- 共享：`forbidden_sensitivity` 拒绝；`redact` 去掉来源消息；三种 `submit` 路径与 `admin_kinds`；非 `owner` 审批被拒绝；退出群组后记忆保留。
- 审计：每个写入点都有日志；敏感读取在审计写失败时被拒绝；应用角色不能更新或删除；跨租户查询 404。
- 路由测试覆盖认证缺失、权限不足、跨租户、校验失败、成功。

## 9. 工作项

见路线图「MW 工作面、设置与记忆共享」：

| 编号 | 内容 | 依赖 |
| --- | --- | --- |
| W-01 | 工作面与工作面 Bot（实际迁移 0083）、回填、`/v1/workspaces` | — |
| W-02 | 设置解析 `/v1/settings/effective` 与各模块读取工作面覆盖（路由、通知、记忆默认范围、自动化暂停、预算） | W-01 |
| W-03 | 自动化总览 `/v1/automation/overview`（触发器、例程、研究自动规则） | W-01、D-07、R-17（缺失时对应部分为空） |
| W-04 | 连接器（0090）：HTTP、OAuth、工具发现、动作类别映射、权限引擎接入 | W-01 |
| W-05 | 设备侧 stdio 连接器（0095，隔离验证，实机待验收） | W-04、M6-02 |
| W-06 | 记忆敏感度与可读 Bot（0085）、编译器过滤与敏感批准 | — |
| W-07 | 共享空间规则、分享与提议（0088，跨成员冲突询问待定） | W-06 |
| W-08 | 记忆访问审计（0089）、审计查询与导出 | W-06 |
| W-09 | 前端：设置按工作面、Bot 卡片与详情、连接器、记忆五个页签 | W-01–W-08 |

## 10. 待定

- 自定义工作面是否可以有自己的面板集合：本期只用内置面板注册表，按工作面推荐面板。
- 群组之间是否可以互相引用共享记忆：本期不支持。
