# 0011 Bot 模型：能力、记忆、设备与执行方式

> 日期：2026-12-19。所有者：「Bot 设计除了常规的工具、MCP、skill、记忆，还有设备 + 是否本地 Agent。」
>
> 本文件统一定义一个 Bot 由什么组成，**高于** 0007 §3（专职 Bot）与 §7.1（本地 Agent）、m08（Bot、放置与权限）、m10（外部代理）、m35 §2.2（连接器）中与之冲突的部分。三个工作面的专职 Bot、用户自建的 Bot 都用这同一个模型，没有第二种 Bot。

## 1. 一个 Bot 的组成

一个 Bot = **身份** + **能力**（工具、MCP、skill）+ **记忆** + **设备** + **执行方式** + 职能 + 权限。前五项是正交的：任何组合都成立，界面上 Bot 详情按这几块分页签。

| 部分 | 回答的问题 | 字段 / 数据 | 现状 |
| --- | --- | --- | --- |
| 身份 | 它是谁、属于哪个工作面、怎么说话 | `slug`、`name`、`avatar_color`、`instructions`、`scope_id`、`projects`（工作面 / 项目作用域）、`workspace_id`（W-01 后） | 已有（工作面字段待 W-01） |
| 工具 | 它能调用哪些 Mantle 内置工具 | `tools`（工具名列表，按工作面自动补 `WORKSPACE_TOOLS`） | 已有 |
| MCP | 它能调用哪些外部 MCP 服务器的工具 | `bot_connectors`（Bot ↔ m35 连接器，可再按工具收窄） | **新增**（连接器本身是 W-04） |
| skill | 它会哪些成套的做法 | `bot_skills`（Bot ↔ skill） | **新增** |
| 记忆 | 它记得什么、能读谁的记忆 | 私有作用域 `…/bot:<slug>`（自己的沉淀）+ 可读范围（m35 §2.3 `readers`） | 私有记忆已有；可读范围是 W-06 |
| 设备 | 它能在哪些设备上做事 | `home_device`、`allowed_devices`（放置，m08 §4.2） | 已有 |
| 执行方式 | 它的「大脑」在哪里运行 | `executor`（§4），现为 `runtime` | 已有 native / acp，需扩展 |
| 职能 | 它负责哪些固定工作 | `bot_duties`（0007 §3） | 已有（0072，`cafe30f`） |
| 权限 | 每类动作直接做、先问还是禁止 | `permission_mode`（m08 动作类别），连接器工具映射到动作类别 | 已有 |

## 2. 能力：工具、MCP、skill

三者都是「Bot 能做什么」，区别在来源与形态：

- **工具（tool）**：Mantle 自己实现的函数（`memory.recall`、`learning.section.write`、`research.ideas`、`daily.capture`…），服务端执行，参数有 Schema，按动作类别过权限。
- **MCP**：外部 MCP 服务器提供的工具（日历、邮箱、网页、GitHub…），经 m35 连接器接入。连接器是**用户级**对象（凭据只存一份，AES-GCM 加密）；Bot 通过 `bot_connectors` 选择用哪些连接器、哪些工具。每个工具映射到一个动作类别，所以权限、审批、用量限制直接生效。
- **skill**：一套**做法**，不是函数：一段说明（何时用、怎么做、注意什么）加可选的附件（模板、示例、脚本、参考资料）。例如「写面试向的章节」「复现论文表格」「整理周报」。skill 本身不执行任何东西；它告诉 Bot 用哪些工具、按什么步骤、产出什么格式。

### 2.1 skill 的数据与加载

- `skills`（用户级）：`id`、`owner_*`、`name`（≤40，slug）、`description`（≤300，**何时使用**，始终给 Bot 看）、`body`（Markdown ≤20000，用到时才加载）、`files`（资料库条目 id 列表，附件）、`source`（`user|builtin|imported`）、`version`、时间戳。内置 skill 随版本发布（`mantle.<domain>.skills`），用户可以复制后修改。
- `bot_skills`：`bot_id`、`skill_id`、`pinned bool`（总是加载正文）。
- 加载方式与执行方式无关（§4.3）：Bot 的上下文里始终有已挂载 skill 的「名称 + 何时使用」清单；需要时调用工具 `skill.load(name)` 取正文和附件链接，`skill.file(name, path)` 取附件内容。`pinned` 的 skill 正文直接进上下文。
- skill 可以引用工具和连接器名称；Bot 没有被授予的工具，skill 里写了也调不了（skill 不提升权限）。
- 专职 Bot 的品味沉淀进**记忆**（§3），稳定下来的做法可以由用户「另存为 skill」，让其他 Bot 复用。

## 3. 记忆

- **自己的记忆**：每个 Bot 有私有作用域 `…/bot:<slug>`，存它干活、与你交流、被你采纳 / 修改 / 驳回时形成的 `preference` / `procedure` / `decision`（0007 §3.1 的「沉淀」）。夜间维护归纳。
- **能读的记忆**：除自己的外，按工作面默认范围与 m35 §2.3 的 `readers`、`sensitivity` 决定能读哪些用户 / 项目 / 共享空间记忆；敏感记忆读取走审批，所有读取写审计（W-08）。
- **怎么用**：上下文编译器（m02）在每次运行前按职能或话题召回相关记忆注入；运行中可调用 `memory.recall` 主动查。写入走记忆写入器（m14），Bot 不直接写别人的作用域。
- 记忆与执行方式无关：本地 Agent 同样拿到注入的记忆，也能经 MCP 调 `mantle.memory.recall`（§4.3）。

## 4. 设备与执行方式

这是两件不同的事，必须分开：

- **设备**（`home_device`、`allowed_devices`）= Bot **能在哪些设备上做事**：执行命令、读写文件、跑实验、浏览器操作。走设备作业与放置（m08 §4.2、M6-04），每次按动作类别和文件夹授权检查。
- **执行方式**（`executor`）= Bot 的**大脑在哪里运行**：谁来读上下文、想、决定调用什么工具。

### 4.1 执行方式

```json
{"kind": "native", "profile": "quality"}
{"kind": "local_agent", "device_id": "<uuid>", "agent": "claude-code|codex|opencode|…", "cwd": "~/work/notes", "fallback": "wait"}
```

- `native`：在服务器上由 m03 运行时驱动，模型经 m27 网关（按模型档案与预算）。
- `local_agent`：在用户的某台设备上由 ACP 驱动 Claude Code / Codex / OpenCode 等（已有 `runtime/external.py`，现字段名 `runtime.kind = "acp"`，迁移时兼容读取）。**用的是用户在那台设备上自己的 Agent 与订阅**，不经 m27 计费。
- `fallback`：本地 Agent 不可用（设备离线、Agent 未安装、额度用完）时的处理，只允许 `wait`（任务等待并提示，默认）或 `native`（明确切到服务器模型，界面标注会产生费用）。不得在用户不知情时自动切换。

### 4.2 设备与执行方式的组合

| 执行方式 | 设备 | 含义 |
| --- | --- | --- |
| native | 无 | 纯服务器 Bot：只用工具、MCP、记忆 |
| native | 有 | 服务器上思考，经设备作业在设备上执行命令 / 文件操作（每次过权限） |
| local_agent | = 执行设备 | 最常见：Agent 在那台设备上，直接在 `cwd` 里读写；Mantle 的工具、MCP、skill、记忆经设备侧 MCP 提供 |
| local_agent | 执行设备 + 其他设备 | Agent 在 A 设备思考，需要动 B 设备时调 `mantle.devices.*` 工具，走设备作业与授权 |

规则：有 `allowed_devices` 时，`local_agent.device_id` 必须在名单内。名单为空时只能使用 `home_device`。`cwd` 仍需该设备的 `agent` 类文件夹授权。普通会话和职能任务对等待和显式回退采用相同校验，越界即拒绝，不能转为付费执行。

- 新建或改为本地代理时，若尚未设置主设备和名单，需要近期身份验证，通过后将选定的本人有效设备同时保存为主设备。旧入口 `runtime.kind=acp` 同样处理。其他租户的设备返回 404，已设置的放置范围不自动扩大。
- 保存执行方式或调整设备放置时，若本地代理设备不再符合上述条件，返回 422。换机可先将新旧设备都加入允许名单，切换代理后再移除旧设备。
- 兼容早期已存的 `acp` 配置，仅限没有主设备、名单为空且未存 `fallback` 的记录。仅允许在原指定设备上执行，离线等待，继续检查设备和目录授权。再次提交本地代理配置时按新规则绑定。

### 4.3 本地 Agent 怎样拿到工具、MCP、skill、记忆

所有能力都经**设备侧 MCP 服务器**（M6-02）提供给本地 Agent，与 native Bot 一一对应，不另写一套实现：

| 能力 | native Bot | 本地 Agent |
| --- | --- | --- |
| Mantle 工具 | 运行时直接调用 | MCP 工具 `mantle.<tool>`（同一个注入的可调用对象；目前只暴露 6 个，需要按 Bot 的 `tools` 动态暴露） |
| 外部 MCP（连接器） | 运行时经连接器调用 | MCP 工具 `mantle.connector.<name>.<tool>`，由服务器代理调用（凭据不下发到设备）。Agent 自己在设备上配置的 MCP 服务器不经过 Mantle，Mantle 不管也不审计 |
| skill | 清单进上下文，`skill.load` 取正文 | 同一清单写进任务开头的提示；`mantle.skill.load` / `mantle.skill.file` 取正文与附件。**不往用户的 `cwd` 写文件** |
| 记忆 | 编译器注入 + `memory.recall` | 编译器生成的上下文包作为任务开头的提示 + `mantle.memory.recall` |
| 权限 | 动作类别 + 审批 | 同样：每个 MCP 工具调用都过动作类别与审批；审批时 Agent 这一轮停下，在聊天里等待（M6-02 已有） |
| 职能任务的写回 | 领域服务校验后落库 | 同样：工具只在该任务租约内可用，作用域限定为本任务，写回经同一组确定性检查，结果都是草稿 |

## 5. 职能（专职 Bot）

沿用 0007 §3：`bot_duties`（同一用户同一职能只有一个 Bot）；职能定义（输入 / 输出 Schema、确定性检查、需要的工具与 skill）写在代码 `mantle.<domain>.duties`；职能任务无会话（只在「进行中」可见），结果经检查后由领域服务写回，用户反馈转成该 Bot 的记忆。

- 职能声明它**需要**的工具（例如 `learning.write` 需要 `learning.chapter`、`learning.section.write`）与推荐的内置 skill；给 Bot 分配职能时自动挂上这些工具和 skill。
- **执行方式不属于职能**：「教材编写」可以是 native，也可以是你工作站上的 Claude Code；换执行方式不影响职能、记忆和检查。
- 首次进入工作面一键创建专职 Bot 时，默认 `native`；如果用户有在线设备且装了 Agent，向导里可以直接选「用本机的 Claude Code / Codex」。

## 6. 数据变更（迁移从当时的下一个编号起）

- `bots.executor jsonb`：替代 `runtime`（迁移时把 `{"kind": "acp", ...}` 转成 `{"kind": "local_agent", ..., "fallback": "wait"}`；读取兼容旧值）。
- `skills`、`bot_skills`（§2.1）；内置 skill 不入库，按 `source=builtin` + 名称引用。
- `bot_connectors`：`bot_id`、`connector_id`、`tools text[]`（空 = 连接器里所有已启用工具），复合外键；依赖 W-04 的 `connectors`。
- `bot_duties`：`owner_*`、`bot_id`、`duty`，唯一 `(owner_id, duty)`；任务表加 `kind='duty'`、`duty`、`subject jsonb`、`input jsonb`、`output jsonb`。
- 记忆可读范围与敏感度按 W-06。

## 7. 接口

- `GET/PATCH /v1/bots/{id}`：增加 `executor`、`skills`、`connectors`、`duties` 字段（`PATCH` 带 `version`）。
- `GET/POST/PATCH/DELETE /v1/skills`、`POST /v1/skills/{id}/copy`（复制内置或他人分享的 skill）。
- `GET /v1/bots/{id}/capabilities`：把工具（含工作面补充）、连接器工具、skill、可读记忆范围、设备、执行方式解析成一张表，界面与调试用。
- `GET /v1/devices/{id}/agents`：设备上已安装的本地 Agent（来自设备能力广告，m10 适配器目录），供选择执行方式。
- 设备侧 MCP：按当前运行的 Bot 动态列出 `mantle.<tool>`、`mantle.connector.*`、`mantle.skill.*`；工具列表变化时通知客户端刷新。

## 8. 界面（Bot 详情页签）

身份 · 能力（工具 / MCP / skill 三个分组）· 记忆（自己的沉淀、能读的范围、最近召回）· 设备与执行（允许设备、执行方式：内置模型档案 / 某台设备上的某个 Agent，离线时等待还是改用服务器模型）· 职能 · 权限。书卡、协作记录、任务卡上的执行者标签统一显示「Bot · 执行方式」，如「教材编写 · Claude Code（我的工作站）」。

## 9. 安全

- 凭据（连接器令牌）只在服务器，不下发设备；本地 Agent 调外部 MCP 一律经服务器代理。
- skill 是用户内容：作为不可信文本进入上下文（m13 标记），不得提升权限；内置 skill 随版本审核发布。
- 本地 Agent 拿到的 Mantle 工具只限该 Bot 的 `tools` 与当前任务租约；职能任务的令牌作用域限定为该任务，24 小时过期。
- 执行方式变更、连接器授予、skill 挂载都写审计；`fallback: native` 的切换在任务记录里注明。

## 10. 工作项（并入交接文档 §3.1）

| 编号 | 内容 | 依赖 |
| --- | --- | --- |
| B-01 ✅ | `executor` 字段与迁移（兼容 `runtime`）、`fallback` 语义、`/v1/devices/{id}/agents` | — |
| B-02 ✅ | 职能（已由 0072 等提交完成）：`bot_duties`、任务表加列、职能注册、学习的生成 / 出题 / 改写 / 图解改为职能任务、反馈转记忆 | B-01 ✅ |
| B-03 ✅ | skill：`skills`、`bot_skills`、内置 skill、`skill.load` / `skill.file` 工具、上下文清单 | — |
| B-04 | 设备侧 MCP 按 Bot 动态暴露 Mantle 工具与 skill 工具；任务租约内的职能工具；与 native 路径同一组检查 | B-01、B-02、B-03 |
| B-05 | `bot_connectors` 与连接器工具代理（native 与本地 Agent 共用） | W-04 |
| B-06 | `/v1/bots/{id}/capabilities` 与 Bot 详情页签前端 | B-01–B-05 |

验收：用 `sim/` 的假 ACP 代理与假模型分别跑同一个职能（大纲 → 写一节 → 审校 → 出题），产出通过同一组检查、写回同样的草稿；本地 Agent 在任务外调用职能工具被拒；skill 不能让 Bot 调用未授予的工具；设备离线时 `fallback: wait` 的任务等待且不产生模型调用，`fallback: native` 的任务切换并在记录中注明。

## 11. B-01 兼容约定（0076）

- 持久化列由 `runtime` 改名为 `executor`，旧 `acp` 默认迁移为 `local_agent` 且离线等待，旧服务器默认档案为 `chat`。不改已有的 Bot 版本、设备放置、权限、历史密文。内部兼容读写旧表示，历史设置撤销按原加密格式核验。
- 新建和更新均接受 `executor`，GET 同时提供兼容的 `runtime`。PATCH 仍可传旧字段，不接受同时指定两套配置。新建时指定非默认执行方式会在同一事务写入一条设置变更，返回实际版本。执行设备必须是本人未撤销设备，引用其他账户的设备返回 404。已安装的代理复用现有 M6 的 `GET /v1/devices/{id}/agents`。
- 本地 Agent 降级必须显式开启，仅在首次发送前确认设备离线或实时清单明确缺失 Agent，且设备、目录及策略授权均满足时考虑。额度用尽尚无无歧义且保证未执行的设备信号，保守地不自动重放。无权限、拒绝、执行中断、状态不明均不得导致付费切换。实验员只读诊断继续限定在有预算上限的原生路径。
- 普通聊天只允许未执行过的首轮切换。若已有本地会话、执行检查点、设备作业、工作流或触发器，则不切换。设备允许名单非空时优先检查名单，否则要求绑定主设备。未登录、设备清单不完整、策略引擎不可用或需要询问均不切换。任务进度和运行检查点记载 `executor_fallback`，聊天提示可能计费。正常续接沿用已记录的执行方式。
- 职能任务在派发前记录执行方式，任务查询返回 `executor`。本地切到原生时 `reason` 为 `device_offline` 或 `agent_missing`，`billable: true` 仅表示可能产生费用。已提交到设备的工作不会自动切换。目录授权不足或设备状态不确定时禁止回退。

## 12. B-03 技能挂载与读取（0077）

- `skills` 存本人内容，`skill_files` 按顺序引用本人资料库文件，`bot_skills` 仅存挂载关系。随版本交付的 `mantle-learning`、`mantle-research`、`mantle-daily` 以名称引用，保留 `mantle-` 前缀。浏览器会话可用 `/v1/skills` 增查，`/v1/skills/{UUID 或内置名称}` 查改删（修改带 version，删除用 ?version），`POST /v1/skills/{标识}/copy` 以新名称复制到个人。当前没有个人技能分享授权协议，其他人的标识一律 404。导入只收请求内 Markdown 与最多 16 个有效本人文件 ID，不取外部 URL。
- `PATCH /v1/bots/{id}` 需要 Bot 版本。省略 skills 保留挂载，空数组解除全部。每项选填 skill_id 或 builtin 其中一项，pinned 默认 false。按提交顺序显示，禁止重复。每个 Bot 最多 16 项、最多置顶 2 项，控制隐式上下文开销。响应只含引用。变更与 Bot 版本、审计同事务提交。撤销需再次验证身份、版本和所有权。已挂载的个人技能需先解绑才能改删，解绑后编辑过的内容不能通过旧操作重新挂载。
- 原生聊天只有在权限引擎启用、当前 Bot、任务和运行租约均有效且允许读取时才注入清单。技能、置顶正文和附件皆按不可信内容处理，工具调用参数和结果不回显到事件。附件 path 必须是已挂载技能引用的资料库条目 UUID。只读本人有效范围内的本地 UTF-8 纯文本，限 32,000 字节并核验摘要。对象存储、非文本附件暂不开放。文件不可用时仍可解绑。
- 职能分配按当前任务自动提供该领域内置指导，在任务输入中单独标记，计入原有预算。学习与科研不会互相取用，解除职能后不留下永久挂载。个人技能及附件暂不自动进入职能数据包。科研诊断仍只接收脱敏统计和固定指导，不带实验执行工具。

## 13. B-04 普通 ACP 的可用范围

- 在原 M6 工具和审批流程之外，普通 ACP 通过同一技能服务读取 `mantle.skill.load` 和 `mantle.skill.file`。新增只读工具受 Bot 显式授权及当前范围限制，首批包括记录、引用、学习和日常查询。工具可见性不替代实际调用的权限检查，未接入的工具不自动开放。
- 新工具只在本次设备调用期间有效。以所有者、运行、租约代次和设备定位调用，前后核对 Bot 版本、授权、任务及当前租约。撤销后禁止回传结果。执行受限的非 ACP 适配器不获得新增工具。
- 设备 MCP 在完成初始化及首次列举后，每 15 秒检查本会话目录，变化时只发 `notifications/tools/list_changed`。探测使用独立连接，目录请求限 3 秒，工具调用沿用原超时。目录缓存不用于授权。

### B-04 普通 ACP 调用的兼容边界

- 已绑定设备的会话按实时工具清单和操作名分别复核。科研工具限本次项目的五项查询，普通 ACP 没有候选写权限。技能和动态只读工具要求有效设备调用、授权、Bot 版本和运行租约，关闭调用即失效。
- 老版未配置设备放置、权限引擎、技能和交互目录的 ACP，只在已有 `memory.recall` 时保留对 Bot 自身范围的记忆兼容入口。外部观察只写不可信、待确认记忆，明确用户请求仍校验原始消息。该兼容行为不授予共享项目写入或任意设备复制。
