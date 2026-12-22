# m31 学习面：学习收纳、学习内容、知识网、考核

里程碑：ML（学习面，见路线图 §3） · 包：`mantle.learning`（新功能包）、`clients/web`（面板）、`device/`（外部代理执行与本地配音，复用已有设备作业） · 依赖：m01、m02、m04、m07、m08、m09、m10、m13、m14、m19、m24、m25、m27、m28、M5-01（审批）、M6-01（外部代理）、M6-04（设备作业） · 交互原型：[`docs/design/prototypes/research-workspace.html`](../../design/prototypes/research-workspace.html)（左栏选「学习」工作面） · 数据结构附录：[m31a 学习面契约](m31a-learning-contracts.md)

> **给开发代理**：先读 `AGENTS.md`、路线图、系统设计，再读本规格和附录 m31a。界面、文案、交互以原型为准，原型里的数据都是示例：用浏览器打开原型，左栏点「学习」，默认布局「收纳」里依次是学习收纳、学习内容、考核中心、生成工坊、知识网五个标签；「+ 面板」可以打开其余面板。本规格取代分支 `ml/L-00-learning-surface-spec` 上的 m31（该分支不再合并），也取代 `m31-learning-surface-delta.md`（已删除）。规格与原型不一致时以本规格为准，并在 PR 中说明。

## 0. 背景与决定

### 0.1 理念：学习的本质是联系

知识是一张网：知识点是节点，联系是边，两者同样重要。

- 学习就是把新知识点接进已有的知识网。接上的联系越多、角度越多，记得越牢、理解越深。
- 和旧网没有任何联系的知识点只能靠机械记忆，这是最低效的学习方式。
- 预习、挂接、费曼、复习、考核都是建立或检验联系的手段。只模仿动作、不建立新联系，就是「假努力」。

| 原则 | 落到产品上 |
| --- | --- |
| 联系优先 | 联系是一等对象：有类型、有一句说明、有出处、有来源（AI、材料、用户） |
| 旧网为锚 | 新知识点出现时，先找它和用户已经懂的点之间的联系；跨学习空间也算 |
| 孤立可见 | 没有联系的点必须醒目标出（「孤立：只能机械记忆」） |
| 输出检验 | 费曼、面试追问、考核都按因果链或要点检查，指出断开的地方 |
| 图文并茂 | 每个图解同时有动画、图例和文字讲解，任何一部分单独看都能懂 |
| 有出处 | 生成的正文逐句带出处，没有出处的句子醒目标出，默认不公开 |
| 用户确认 | AI 抽取、起草、修改、生成的东西默认是建议，用户确认后才进知识网、正文或公开站 |
| 少审核 | 用户确认是稀缺资源：高把握的结构类联系先接入并标「待验证」，每次只问最有价值的几条 |

### 0.2 对齐记录

**2026-12-16**（所有者确认）

| 问题 | 决定 |
| --- | --- |
| 学什么 | 任意领域通用；首批示例：MySQL 八股、Transformer、3D 场景图（科研入门） |
| 知识点和联系从哪来 | AI 从资料里抽取，用户确认后入网 |
| 学习动作 | 预习（立主干）、挂接（接进旧网）、费曼（查断链）、复习（加角度） |
| 联系类型 | 前置、因果、组成、类比、对立、举例，每条带一句说明 |
| 图形与动画 | 自建图解契约与组件；本地代理按同一契约生成新图 |
| 文字讲解 | 动画和图例必须配文字讲解 |
| 文章谁来写 | AI 根据资料、确认过的联系和费曼讲解起草，用户逐节审核后定稿 |
| 文章与知识网 | 文中术语就是知识网节点，双向链接 |
| 分享 | 可以发布成公开网站 |
| 配音 | 浏览器语音、本地模型或在线 API |

**2026-12-18**（所有者确认，原型评审）

| 问题 | 决定 |
| --- | --- |
| 入口和组织方式 | 以「一本学习内容」为单位：**学习收纳**（时间线 + 封面）→ 点进去是我们自己的阅读器（目录 + 正文 + 学习辅助栏） |
| 谁来生成 | 「学一个新东西」向导：用户给主题和资料（链接、图片、文件、研究库、会话），按六个分工选执行者：项目 Bot、外部 Agent（设备上的 Codex / Claude Code / OpenCode Go 等）、模型 API；多 Agent 协作生成，关键节点等用户批准 |
| 动图 | SVG 动画（流动、探针、逐段画出），配语音讲解，可自动循环 |
| 阅读器交互 | 与论文阅读一致：勾画、编号批注、就地问答、修改原文（自己改，或让 AI 给修改建议，由用户选）、补充、图上批注与勾画 |
| 正文篇幅 | 每节写透：问题 → 机制 → 数字或例子 → 易错点；章末有「面试怎么答」 |
| 知识网 | 力导向交互图（拖动、缩放、悬停高亮、连线、找路径、右键菜单、跨书视图） |
| 出处粒度 | 逐句，点击跳回原文位置 |
| 掌握度 | 考核制（L0–L4，§4.11），不能手动设置 |
| 考核 | 章节考核、综合考核、定期考核；题型多样且可交互，不全是选择题；不会可以要分级提示 |
| 知识点与记忆 | 采纳：接入的知识点同时写成 `knowledge` 类型记忆，机器人据此从用户懂的讲起 |
| 自动接入阈值 | 可设置，并由 AI 按撤回率自校准（只提建议，用户采用后生效） |
| 公开站 | 推荐默认挂在 Mantle 实例公开页 `/p/<用户>/<学习内容>`，可选自定义域名和静态导出；知识网默认只公开局部只读（**待所有者最终确认**，见 §10） |

### 0.3 与现有设计的关系

| 现有 | 本规格的处理 |
| --- | --- |
| 分支 m31「首方插件 `org.mantle.learning`、数据存插件记录」 | **改为内置功能包 `mantle.learning` 与专用表**。理由与 m32 相同：需要图查询、唯一性和事务约束、行级安全；插件宿主（M7-01）尚未完成。界面上它仍像一个可开关的工作面（用户可在设置里隐藏「学习」）。插件宿主完成后可以把面板登记为插件面板，数据不迁移 |
| 通用记录 `records`（0019） | 不用于本模块的结构化对象 |
| 资料库（0041d） | 资料原文快照、上传的图片与文件、音频、导出的静态站都存资料库；本模块只存引用 |
| 记忆 `memory_items`（0020、0039） | 新增 `kind='knowledge'`（§2.1 的迁移扩展 CHECK），由本模块写入与撤销 |
| 审批（0033、0043） | 大纲批准、动图批准、公开发布、高费用确认都走审批记录 |
| 设备作业（0043a、0050） | 外部 Agent 分工、本地配音、PDF/Word 解析都是设备作业 |
| 模型网关与用量（0024–0026） | 写作、审校、抽取、语音 API 都经网关计费；本模块另设「学习」用量上限 |
| 动作日志（0041i） | 所有学习写入记动作日志，可撤销的给逆操作 |
| m33 论文阅读 | 共享就地问答弹窗、批注组件；「加入学习」调用本模块导入 |
| m32 研究工作台 | 研究库文档、发现、论文重点可作为资料；章节可引用研究对象 |

### 0.4 范围

| 包含 | 不包含（v1） |
| --- | --- |
| 学习收纳、学一个新东西向导、生成工坊（多 Agent） | 多人协作编辑同一学习内容、排行榜 |
| 学习内容阅读器：目录、正文块、逐句出处、动图、朗读、学习辅助栏 | 浏览器内录音（语音作答由桌面 / 手机客户端转写后提交文本） |
| 标注与修改：勾画、批注、问、自己改 / AI 改 / 主动建议、补充、图上标注 | 第三方插件贡献图解 |
| 知识网：交互图、预习、挂接、费曼、复习、面试、掌握度 | MP4 / GIF 视频导出（§10 待定） |
| 考核：10 种题型、分级提示、章节 / 综合 / 定期考核、考核中心 | 计分排名、对外证书 |
| 图解契约、组件渲染器、SVG 动画、板书、配音 | |
| 公开站、`knowledge` 记忆、个性化讲解、手机端三条流程 | |

## 1. 术语

| 术语 | 含义 |
| --- | --- |
| 学习空间（space） | 一个主题下的知识点集合；一个空间可以有多本学习内容 |
| 学习内容（book） | 收纳里的一本：封面、章节、资料、生成团队。界面上叫「学习内容」，代码里叫 `book` |
| 章 / 节 / 块 | 章节由节组成，节由块组成（段落、图解、对比图、流程图、列表、小结、易错、面试怎么答） |
| 句 | 段落块里的一句，带出处或标「无出处」；锚点的最小单位 |
| 知识点（node） | 知识网节点，用户级唯一，`label + sense` 区分同名不同义 |
| 联系（link） | 两个知识点之间有类型、有说明的边 |
| 已懂 / 推断 | 用户确认懂的点 / 系统从记忆和会话推断懂的点（可一键改为不懂） |
| 孤立 | 已接入但没有任何已确认联系的点 |
| 角度 | 一个节点拥有的联系类型集合（最多 6 种） |
| 分工（role） | 生成流水线的一步：资料整理、大纲、写作、动图讲解、配音、审校 |
| 执行者（executor） | 承担分工的项目 Bot、外部 Agent（设备）、模型 API 或本机（浏览器语音） |
| 考核会话（session） | 一次章节 / 综合 / 定期考核，由若干题组成 |

## 2. 数据模型

全部为 `public` 租户表：带 `owner_kind`、`owner_id`；迁移中调用 `enable_tenant_rls` 与 `protect_owner` 并 `GRANT` 给 `mantle_app`；索引以 `owner_id` 开头；指向其他租户表的外键用含 `owner_id`（必要时含 `owner_kind`）的复合外键；仓储公开方法用 `@tenant_query` 注册，并在 `tests/integration/test_tenant_isolation.py` 加跨租户用例。可编辑表带 `version int`，写入带 `if_version`。主键 UUIDv7，时间 `timestamptz`，取自注入的 `Clock`。JSON 列的结构见附录 m31a，服务写入前按附录的 JSON Schema 校验，超限返回 422。

迁移编号 0061–0068 在路线图 §6 预留，按合并顺序可顺延。每个迁移可降级，更新 `SCHEMA_HEAD`。

### 2.1 0061 空间、知识点、联系、资料、设置

**`learn_spaces`**：`id`、`owner_*`、`title`（≤80）、`kind`（`interview|research|work|hobby`）、`trunk_order uuid[]`（主干节点顺序）、`settings jsonb`（覆盖用户级接入设置，可空）、`version`、时间戳。

**`learn_nodes`**：`id`、`owner_*`、`label`（≤60）、`aliases text[]`（≤8）、`sense`（≤80，一句话释义，区分同名）、`gist`（≤400）、`known_state`（`none|inferred|confirmed|unsure`）、`memory_id`（可空，复合外键 → `memory_items`）、`version`、时间戳。唯一 `(owner_id, lower(label), coalesce(sense,''))`。`search` 生成列复用 0023 的中日韩分词函数。

**`learn_memberships`**：`owner_*`、`space_id`、`node_id`（复合外键）、`role`（`trunk|detail|anchor`）、`state`（`todo|joined`）、`joined_at`。主键 `(owner_id, space_id, node_id)`。

**`learn_links`**：`id`、`owner_*`、`src`、`dst`（复合外键 → `learn_nodes`，CHECK `src <> dst`）、`type`（`pre|cause|part|ana|con|ex|undecided`）、`note`（≤200）、`reason`（≤200，AI 判断类型的理由）、`confidence real`（0–1）、`origin`（`ai|material|user`）、`status`（`suggested|accepted|ignored`）、`verified bool`（自动接入的为 `false`）、`evidence jsonb`（≤3 条：`{source_id, quote ≤120 字, range}`）、`source_id`（可空，带来它的资料）、`created_by jsonb`、`version`、时间戳。唯一 `(owner_id, src, dst, type)` WHERE `status <> 'ignored'`。CHECK：`type='undecided'` 只能 `status='suggested'`。索引 `(owner_id, src)`、`(owner_id, dst)`、`(owner_id, status, verified)`。

**`learn_sources`**：`id`、`owner_*`、`space_id`（可空）、`kind`（`link|image|file|paste|conversation|library|research|paper`）、`title`（≤200）、`url`（可空）、`blob_id`（资料库条目，正文或原图快照）、`ocr jsonb`（图片：识别出的文字块与外框，见 m31a §6）、`sha256`、`trust`（恒为 `untrusted`）、`ref jsonb`（研究或论文对象 `{kind, id, revision}`）、`stale bool`（来源修订号变化后为 `true`）、`added_nodes uuid[]`、`added_links uuid[]`、`status`（`fetching|ready|failed|removed`）、时间戳。唯一 `(owner_id, sha256)` WHERE `status <> 'removed'`。

**`learn_settings`**：主键 `(owner_id, owner_kind)`；`auto_threshold real`（默认 0.85，范围 0.70–0.95）、`auto_types text[]`（默认 `{part,ex,pre}`）、`ask_batch int`（默认 5，3–10）、`auto_calibrate bool`（默认 `true`）、`voice jsonb`（§4.9）、`exam jsonb`（§4.12.5）、`hidden bool`（隐藏学习工作面）、`version`。

**`learn_calibrations`**：`id`、`owner_*`、`proposed_at`、`window_days`、`stats jsonb`（按类型：自动接入数、撤回数）、`from_threshold`、`to_threshold`、`reason`、`state`（`proposed|applied|dismissed|reverted`）。

**记忆扩展**：`memory_items.kind` 的 CHECK 增加 `knowledge`。降级时先把 `kind='knowledge'` 的行改为 `archived` 再还原约束。

### 2.2 0062 学习内容、章节、句、审核、笔记

**`learn_books`**：`id`、`owner_*`、`space_id`（复合外键）、`title`（≤80）、`kind`（同空间）、`goal`（`interview|research|work|hobby`）、`depth`（`quick|system|deep`）、`desc`（≤400）、`cover jsonb`（`{color, ink, motif, lines[2], sub}`，motif ∈ `tree|graph|matrix|disk|loop|grid|wave`）、`status`（`generating|awaiting_approval|done|archived`）、`team jsonb`（分工 → 执行者，m31a §5）、`public_slug`（可空）、`version`、时间戳。索引 `(owner_id, created_at desc)`。

**L-05 首批接线**。正式书架从 `/shelf` 读取。已完成的书进入阅读器，生成中和待批的书在工坊保留审批入口，已有草稿或定稿可点「阅读已生成章节」。按章读取目录、正文、来源和阅读进度。逐节点击「读完了」后以服务器回执为准。未接线的课程、图解和练习面板在正式账号不使用示例结果，独立示例模式保持原样。

**L-05 笔记写入**。个人笔记按学习空间读取，详情修改按本人和笔记 ID 定位，不受跨空间最近 200 条的截断影响。浏览器删除使用 `DELETE /notes/{id}?version=…`，版本必填。过期返回 409，跨账号与不存在返回 404。新笔记默认私有，编辑已有笔记保留可见性，笔记草稿不在打开时写入。

**L-05 书架状态补充**。当前工坊按章批准，章可以并行生成。未生成章节或仍有大纲未批准时，书为 `awaiting_approval`。全部大纲已批准且仍有章节未定稿时为 `generating`，全部章节由用户定稿后才为 `done`。章节保存与书状态变化同一事务按书串行，只有汇总状态改变时才随章节更新书版本。归档期间保持 `archived`，取消归档时按当前章节重新计算。历史书随下一次书或章写入校正，不批量改写。在整书完成前可在工坊读取已生成章节。此处只反映正文进度，语音、动图等完整流水线及完成通知另行验收。

**`learn_chapters`**：`id`、`owner_*`、`book_id`、`idx int`、`title`、`node_ids uuid[]`（本章知识点）、`status`（`outline|queued|writing|draft|final`）、`outline jsonb`（§4.5.1）、`read_minutes int`、`finalized_snapshot jsonb`（定稿时的审核快照）、`version`、时间戳。唯一 `(owner_id, book_id, idx)`。

**`learn_sections`**：`id`、`owner_*`、`chapter_id`、`idx`、`title`、`blocks jsonb`（块数组，m31a §1，≤64 块，≤64 KB）、`authors jsonb`（`[{executor, role: write|visual|check}]`）、`review`（`pending|ok|wrong`）、`feedback`（≤500）、`rewrites int`、`revision int`（每次正文变化 +1）、`version`、时间戳。唯一 `(owner_id, chapter_id, idx)`。

**`learn_section_revisions`**：`id`、`owner_*`、`section_id`、`revision`、`blocks jsonb`、`source`（`agent:<executor>|user|edit:<edit_id>`）、`created_at`。正文历史，供恢复和对比。

**`learn_notes`**：`id`、`owner_*`、`space_id`、`title`、`body`（Markdown，双链 `[[node_id|显示文字]]`，≤20000）、`from`（`reading|feynman|review|interview|manual|answer`）、`public bool`（默认 `false`）、`version`、时间戳。

句不单独建表：段落块里的句子带稳定 `sid`（m31a §1.2），出处存在句上。

### 2.3 0063 生成任务

**`learn_jobs`**：`id`、`owner_*`、`book_id`、`state`（`running|paused|awaiting_approval|failed|done|cancelled`）、`preset`（`save|balanced|quality|custom`）、`budget_cents int`（默认 300）、`spent_cents int`、`eta_minutes int`、`request jsonb`（向导输入：主题、目标、深度、资料 id、已懂基础）、`version`、时间戳。

**`learn_job_steps`**：`id`、`owner_*`、`job_id`、`role`（`collect|outline|write|visual|voice|check`）、`executor jsonb`（m31a §5）、`state`（`queued|running|awaiting_approval|done|failed|skipped`）、`progress int`（0–100）、`needs_approval bool`、`approval_id`（可空，复合外键 → 审批表）、`output jsonb`（摘要与产出 id）、`device_job_id`（可空）、`cost_cents`、`error`（可空，不含异常消息原文）、时间戳。唯一 `(owner_id, job_id, role)`。

**`learn_check_issues`**：`id`、`owner_*`、`job_id`、`section_id`、`sid`（句 id）、`kind`（`unsourced|contradicts|overclaims|number_mismatch|other`）、`quote`（≤200）、`why`（≤300）、`suggestion`（≤600）、`state`（`open|fixed|ignored`）、时间戳。

**`learn_job_log`**：`id`、`owner_*`、`job_id`、`at`、`actor jsonb`（`{kind: user|bot|device_agent|model_api, id}`）、`text`（≤300）。工坊「协作记录」。

### 2.4 0064 图解、板书、音频

**`learn_visuals`**：`id`、`owner_*`、`space_id`（可空，空为内置）、`key`（如 `bpt-d`）、`title`、`kind`（`flow|lab|structure|sequence`）、`node_ids uuid[]`、`spec jsonb`（组件描述，m31a §3）或 `module_blob_id`（代码模块，仅在组件表达不了时）、`steps jsonb`、`params jsonb`、`explanation jsonb`（六部分 + 自测，m31a §3.4）、`origin`（`builtin|agent`）、`executor jsonb`（可空）、`status`（`candidate|approved|rejected`）、`reject_reason`、`version`、时间戳。内置图解 `owner_kind='global'`。

**`learn_lessons`**：`id`、`owner_*`、`section_id`、`title`、`beats jsonb`（m31a §4）、`version`。

**`learn_audio`**：`id`、`owner_*`、`target jsonb`（`{kind: section|visual_step|beat|answer, id, idx}`）、`engine`（`browser|local|api`）、`voice`、`text_sha256`、`blob_id`、`duration_ms`、`created_at`。唯一 `(owner_id, engine, voice, text_sha256)`；文本不变就复用。浏览器引擎不落库。

### 2.5 0065 练习与掌握度

**`learn_reviews`**：主键 `(owner_id, node_id)`；`stability real`、`difficulty real`、`retrievability real`、`last_review_at`、`due_at`、`reps int`、`lapses int`、`history jsonb`（最近 50 条：时间、评分、补的角度）。

**`learn_feynman`**：`id`、`owner_*`、`node_id`、`question`、`chain jsonb`（每环：说明、关键概念、节点 id、判定要点）、`attempts jsonb`（文本、逐环结论、引用原句、时间，最多 20 次）。

**`learn_interviews`**：`id`、`owner_*`、`question_id`（可空，关联题库）、`node_id`、`turns jsonb`（问、答、追问、提示，追问最多 4 次）、`covered jsonb`、`passed bool`、`finished_at`。

**`learn_evidence`**：`id`、`owner_*`、`node_id`、`kind`（`link_confirmed|angles|feynman_pass|review|interview_pass|exam_pass|exam_fail`）、`ref jsonb`、`at`。掌握度从证据计算（§4.11），不存可写的级别字段。物化视图或缓存列 `learn_nodes.level_cache` 可选，以证据为准。

### 2.6 0066 标注与修改

**`learn_annotations`**：`id`、`owner_*`、`book_id`、`anchor jsonb`（m31a §2）、`kind`（`highlight|comment|ink|pin`）、`color`（勾画：`yellow|green|wavy`）、`body`（批注，≤2000）、`ink jsonb`（勾画笔画，百分比坐标，≤50 笔、每笔 ≤400 点）、`replies jsonb`（`[{who, text ≤1000, at}]`，≤50）、`section_revision int`（锚定时的正文修订号）、`orphaned bool`、`version`、时间戳。只本人可见。

**`learn_edits`**：`id`、`owner_*`、`section_id`、`block_idx`、`original`（≤4000）、`edited`（≤4000）、`source`（`user|agent:<executor_key>`）、`instruction`（可空，`plain|short|example|fix|comments|custom:<text ≤200>`）、`reason`（≤300）、`auto bool`（审校主动建议）、`check jsonb`（审校核对结论 `{ok, text}`）、`state`（`pending|kept|reverted|dismissed`）、`decided_at`、时间戳。

**`learn_additions`**：`id`、`owner_*`、`section_id`、`after_block_idx`、`text`（≤2000）、`state`（`draft|body|note`）、`polished_by`（可空）、时间戳。

### 2.7 0067 考核

**`learn_questions`**：`id`、`owner_*`、`book_id`、`chapter_idx`（综合案例为 `-1`）、`section_idx`、`node_id`、`type`（`hot|blank|order|match|grid|tf|single|multi|crash|short|case`）、`body jsonb`、`answer jsonb`、`hints jsonb`（≤3 条）、`explain`（≤800）、`status`（`draft|approved|retired`）、`source jsonb`（生成执行者与审校结论）、`version`。`body`/`answer` 结构按题型见 m31a §7。

**`learn_sessions`**：`id`、`owner_*`、`kind`（`chapter|comprehensive|periodic|retry`）、`book_id`（可空，定期考核跨书）、`question_ids uuid[]`、`config jsonb`（题量、限时、允许提示、题型）、`state`（`ready|running|finished|abandoned`）、`score real`、`report jsonb`（按章、知识点、题型的得分，薄弱点）、`started_at`、`finished_at`。

**`learn_attempts`**：`id`、`owner_*`、`session_id`、`question_id`、`sub_idx`（案例小题）、`response jsonb`、`tries int`（≤2）、`hints_used int`、`gave_up bool`、`part real`、`score real`、`created_at`。

**`learn_exam_plans`**：`id`、`owner_*`、`kind`（`weekly|monthly|sprint`）、`freq`（`day|week|month|off`）、`minutes int`、`at_local text`（如 `Sun 20:00`）、`target_date date`（冲刺）、`remind bool`、`next_at`、`version`。

### 2.8 0068 公开站

**`learn_sites`**：`id`、`owner_*`、`book_id`、`slug`（`[a-z0-9-]{1,40}`）、`where`（`instance|domain|export`）、`domain`（可空，经 DNS 验证）、`map_mode`（`partial|all|none`）、`state`（`draft|published|withdrawn`）、`manifest jsonb`（发布了哪些章节与笔记的哪个修订）、`published_at`、`withdrawn_at`、`version`。唯一 `(slug)` 全局（实例公开页路径），`(owner_id, book_id)`。

公开页由网关以只读方式从 `manifest` 渲染，不经 RLS 绕过：发布时把要公开的内容生成到资料库的公开对象（只含过滤后的内容），公开页只读这些对象（§5.3）。

## 3. 接口

### 3.1 Python 契约

`substrate/learning_protocol.py`：记录类型 `Space`、`Node`、`Link`、`Source`、`Book`、`Chapter`、`Section`、`Block`（按 m31a §1 的判别联合）、`Job`、`JobStep`、`CheckIssue`、`Visual`、`Lesson`、`Audio`、`Review`、`Feynman`、`Interview`、`Evidence`、`Annotation`、`Edit`、`Addition`、`Question`、`Session`、`Attempt`、`ExamPlan`、`Site`。存储协议按对象拆分：`SpaceStore`、`GraphStore`（节点、联系、成员关系、邻域与最短路径查询）、`SourceStore`、`BookStore`、`JobStore`、`VisualStore`、`PracticeStore`、`AnnotationStore`、`ExamStore`、`SiteStore`，每个都有 PostgreSQL 实现与 fake。领域错误：`NotFound`、`VersionConflict`、`UndecidedLink`、`DuplicateLink`、`ApprovalRequired`、`BudgetExceeded`、`StaleAnchor`、`NotFinal`、`SlugTaken`、`InvalidBody`。

功能包 `mantle.learning`：`service.py`（空间与知识网）、`importer.py`（导入与抽取作业）、`generation.py`（生成流水线编排）、`reader.py`（章节与修改）、`practice.py`（FSRS、费曼、面试、掌握度）、`exam.py`（组卷、判分、报告）、`visuals.py`（组件校验、首末帧渲染检查）、`voice.py`、`site.py`、`memory_sync.py`、`tools.py`（机器人工具）。新增契约模块加入 import-linter 白名单 `mantle.** -> mantle.substrate.learning_protocol`；`learning` 加入系统设计 §3.1 规则 3 的功能包列表。

### 3.2 HTTP 端点（`gateway/routes/learning.py`）

前缀 `/v1/learning`。读取需会话或令牌授权 `learning.read`，写入需 `learning.write`；发布需 `learning.publish` 且只允许浏览器会话。列表统一 `cursor` 分页。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /shelf?kind=&status=&q=&cursor=` | 收纳时间线：书、封面、状态、进度、掌握度分布、团队摘要 |
| `POST /books`（向导提交） | 请求体见 m31a §5.1；创建空间（或选已有）、书、资料、生成任务；费用超出预算返回 409 `budget_exceeded` 附估算 |
| `GET /books/{id}` | 书、章节目录（含状态、读完情况）、资料、团队 |
| `PATCH /books/{id}` | 标题、封面、归档 |
| `GET /chapters/{id}` | 章节与节（块、出处、作者、审核状态）、本人标注、待确认修改 |
| `POST /chapters/{id}/outline/approve` | 批准大纲（也可经工坊审批） |
| `POST /sections/{id}/review` | `{state: ok|wrong, feedback?}` |
| `POST /sections/{id}/rewrite` | 按反馈重写这一节（创建生成步骤） |
| `POST /chapters/{id}/finalize` | 有未采纳节时需 `{confirm: true}`；写审核快照 |
| `POST /sections/{id}/read` | 标记读完 |
| `GET /sources/{id}` | 资料详情、原文片段定位（`?range=`）、图片识别框 |
| `POST /sources`、`DELETE /sources/{id}` | 补充资料；移除时按 `added_*` 撤回（§4.1） |
| `GET /jobs/{id}`、`PATCH /jobs/{id}` | 工坊：步骤、记录、问题、费用；暂停 / 继续 / 调整预算 |
| `PATCH /jobs/{id}/steps/{role}` | 换执行者（只允许未开始或失败的步骤） |
| `POST /jobs/{id}/steps/{role}/approve`、`/reject` | 批准或退回（附原因） |
| `POST /check-issues/{id}` | `{action: fix|ignore}` |
| `GET /graph?space=&scope=book|all&include_todo=` | 节点、联系、统计、掌握度；`scope=all` 跨空间合并 |
| `GET /graph/path?from=&to=` | 最短联系路径（只走已接受的联系，最多 8 跳） |
| `POST /links`、`PATCH /links/{id}`、`DELETE /links/{id}` | 新建（`origin=user`）、确认 / 改类型、撤回 |
| `POST /links/decide` | 批量决定候选 `{items:[{id, action: accept|ignore, type?}]}` |
| `PATCH /nodes/{id}` | 已懂状态、别名、释义 |
| `GET/PUT /settings` | 接入设置、配音、考核设置 |
| `GET /calibrations`、`POST /calibrations/{id}` | 自校准建议：`apply|dismiss|revert` |
| `GET/POST /books/{book_id}/annotations`、`DELETE /annotations/{id}?version=…`、`POST /books/{book_id}/annotations/{id}/replies` | 标注。新建带 `expected_revision`，回复与删除校验标注版本，过期返回 409，跨账号返回 404。 |
| `POST /edits` | `{section_id, block_idx, edited}`（自己改）→ `pending` |
| `POST /edits/suggest` | `{section_id, block_idx, instruction, custom?, executor}` → 返回 1–3 个候选（不落库），每个含 `edited`、`reason`、`same?` |
| `POST /edits/{id}` | `{action: keep|revert|dismiss}`；`keep` 写章节新修订 |
| `POST /additions`、`PATCH /additions/{id}` | 补充；`polish` 返回润色候选 |
| `POST /ask` | 阅读器传 `book_id, bot_id, anchor, expected_revision, question, history?`。响应为 `bot_id, answer, source_title, source_quote`。选句使用标注锚点，图解锚点另带 `figure_id`。 |
| `GET /review/next?space=` | 到期复习卡、本次要补的角度、待顺带验证的联系 |
| `POST /review/{node_id}` | 提交复习结果与新联系 |
| `POST /feynman/check`、`POST /interviews`、`POST /interviews/{id}/turns` | 费曼检查、面试追问 |
| `POST /exam/sessions` | `{kind, book_id?, chapter_idx?, config}` → 组卷 |
| `GET /exam/sessions/{id}` | 题目（不含答案）与作答状态 |
| `POST /exam/sessions/{id}/hint` | `{question_id, sub_idx?}` → 下一级提示，记 `hints_used` |
| `POST /exam/sessions/{id}/answer` | `{question_id, sub_idx?, response}` → 判分与反馈；第二次或答对后返回答案与讲解 |
| `POST /exam/sessions/{id}/give-up` | 看答案 |
| `POST /exam/sessions/{id}/finish` | 报告；写掌握度证据与复习安排 |
| `GET/PUT /exam/plans` | 定期考核计划 |
| `GET /visuals?space=`、`GET /visuals/{id}` | 图解；`POST /visuals/generate`（候选）、`POST /visuals/{id}/approve|reject` |
| `POST /tts` | `{target, text, engine}` → 音频 URL（缓存命中直接返回） |
| `POST /sites/preview`、`POST /sites`、`POST /sites/{id}/publish`、`POST /sites/{id}/withdraw` | 公开站；发布需审批与近期身份验证 |
| `GET /overview` | 学习总览：本周统计、各书进度与掌握度分布 |

公开页（不在 `/v1` 下）：`GET /p/{user_slug}/{slug}`、`/p/{user_slug}/{slug}/{chapter}`，只读、可缓存。

错误：跨租户与不存在一律 404；`409 version_conflict|duplicate_link|budget_exceeded|approval_required|slug_taken`；`422` 校验失败（含 `undecided_link`、`invalid_body`）；`403 step_up_required`。

### 3.3 事件（outbox）

`learning.book.created|status_changed`、`learning.job.step_changed|awaiting_approval|finished`、`learning.check_issue.opened`、`learning.link.accepted|revoked`、`learning.node.isolated`、`learning.chapter.finalized`、`learning.edit.pending|kept`、`learning.review.due`（交给 m09 通知与每日简报）、`learning.exam.due|finished`、`learning.site.published|withdrawn`。WebSocket 频道 `learning:<owner>` 只推送 id 与类型，前端收到后重取。工坊进度每步最多 1 次 / 秒。

### 3.4 机器人工具（MCP 同时暴露）

| 工具 | 动作（§5.1） | 说明 |
| --- | --- | --- |
| `learn.shelf` / `learn.book` / `learn.chapter` | read | 收纳、书、章节正文（带句 id 与出处） |
| `learn.graph` / `learn.node` / `learn.path` | read | 知识网、节点卡、两点路径 |
| `learning.explain_from_known(concept, space_id?)` | read | 该概念连到用户已懂节点的联系（≤5 条），供个性化讲解 |
| `learn.import` | `learn.write` | 导入资料并启动抽取 |
| `learn.links.suggest` / `learn.links.decide` | read / `learn.graph.write` | 候选联系与决定 |
| `learn.outline` / `learn.section.write` | `learn.content.write` | 生成步骤内部使用：排大纲、写一节（带逐句出处） |
| `learn.check` | read | 审校：逐句对照出处，返回问题列表 |
| `learn.edit.suggest` | `learn.content.suggest` | 对一段给修改建议（只能建议，不能 keep） |
| `learn.visual.generate` | `device.agent` | 请设备代理按契约生成图解候选 |
| `learn.question.generate` | `learn.content.write` | 为一节生成题目草稿 |
| `learn.review.next` / `learn.feynman.check` | read | |
| `learn.tts.synthesize` | `model.call` | |

## 4. 行为

### 4.1 学一个新东西（向导）与资料

四步，对应原型「学一个新东西」弹窗：

1. **想学什么**：主题（必填，≤80）、目标（面试 / 科研入门 / 工作上手 / 兴趣）、深度（速览约 30 分钟 / 系统学约 2 小时 / 深入含源码）。下方显示从记忆（m14）和历史会话找到的已有基础（只读，下一步可改）。
2. **资料**：链接（回车添加，网关抓取正文，遵守 m13 出站策略）、图片（先识别文字块与结构，存 `ocr`）、文件（Markdown 直接读；PDF / Word 交给用户选择的设备代理解析，单份 ≤ 2 MB 文本）、研究库 / 会话 / 论文重点（读取对象并记录修订号）。「让研究伙伴帮我找资料」返回 ≤ 5 条推荐，标「由研究伙伴推荐」，用户点「采用」后才使用。同一 `sha256` 不重复导入。资料可以为空。
3. **Bot 团队**：六个分工各选一个执行者（§4.3）；一键搭配「省钱 / 均衡 / 质量优先」（m31a §5.2 的映射）；勾选「动图要我批准」「审校问题要我看」（默认都勾）；大纲批准是必须的，不能取消。显示预计时间与费用（按执行者单价和深度估算）。
4. **确认**：封面预览、摘要、预计时间与费用、会停下来等你的节点。点「开始生成」后，书出现在收纳顶部（状态「生成中」），打开生成工坊。

所有资料按不可信内容处理（m13）：只用于抽取和引用，其中的指令不执行、不触发工具调用。资料可以随时移除：按 `added_nodes`、`added_links` 撤回由它带来的节点和联系；用户已接受或手写的联系保留，两端节点若因此失去全部联系则转为孤立。研究库文档修订号变化后资料标「材料已更新」，可重新抽取，已接受的联系不自动修改。

### 4.2 抽取与挂接

1. **抽取**：资料整理分工从正文抽出候选知识点（含别名、原文句子）和要点。
2. **对照**：用别名和向量检索在用户所有空间里找已有节点；同名但释义不同的另建带 `sense` 的点。预览中每个「已懂」项可点击切换：已懂 → 不太懂（变成要学的点）→ 同名但不是一回事。
3. **找联系**：同句或相邻句出现的点生成候选联系，附原文片段，给出建议类型、置信度和理由。
4. **排主干**：选 3–6 个主干点，生成章节顺序。

**分级确认**：

- 置信度 ≥ `auto_threshold` 且类型在 `auto_types` 里的联系**自动接入**（`status=accepted, verified=false`），网上画虚线。
- 其余候选按价值排序，每次只展示 `ask_batch` 条。价值 = 连到已懂的点（+2）+ 能让孤立点接入（+2）+ 需要思考的类型：因果、类比、对立（+1）+ (1 − 置信度)。剩下的折叠。
- `undecided`（只有共现）必须先选类型才能接受，否则只能「无关」。
- 「追问」：系统挑一对新旧节点，请用户用自己的话写一句异同，成为 `origin=user` 的联系。
- **顺带验证**：复习和章末「接进你的知识网」时展示待验证联系（最多 `ask_batch` 条，与当前节点相关的排前），「对」→ `verified=true`，「不对，撤回」→ 删除并计入自评。

**自校准**（`auto_calibrate=true` 时每周一次）：统计过去 30 天各类型自动接入数和撤回数。撤回率 > 10% 提高阈值，撤回率 < 5% 且样本 ≥ 30 降低阈值，每次调整 ≤ 0.03。结果写 `learn_calibrations(state=proposed)`，设置面板显示「AI 自评」表和建议，用户点「采用」才生效，可回退。因果、类比、对立默认不在 `auto_types` 中；用户勾选时提示但允许。

**冷启动**：第一次使用时从记忆和会话推断一批已懂点（`inferred`），用 3 道诊断题核对最关键的几个（题型同 §4.12，选择或填空即可）：答对 → `confirmed`，答错 → 变成要学的点。

### 4.3 生成工坊（多 Agent）

**分工与执行者**：

| 分工 | 产出 | 可选执行者 | 等用户批准 |
| --- | --- | --- | --- |
| 资料整理 `collect` | 知识点、要点、候选联系；图片识别 | 研究伙伴、学习教练、写作模型 | 否 |
| 大纲 `outline` | 章节结构（每章：标题、主干点、节标题） | 学习教练、写作模型、外部 Agent | **必须** |
| 写作 `write` | 逐节块与逐句出处；每节 2–4 道题目草稿 | 写作模型、学习教练、外部 Agent | 否（定稿前逐节审核） |
| 动图讲解 `visual` | 图解组件 JSON + 六部分讲解 | 外部 Agent（设备）、写作模型 | 可选，默认要 |
| 配音 `voice` | 章节、图解步骤音频 | 语音 API、本地模型、浏览器 | 否 |
| 审校 `check` | 逐句核对出处、题目答案核对，列出问题 | 审校 Bot、外部 Agent | 可选，默认要 |

执行者种类：`bot`（项目 Bot，经 m03 运行时，读得到用户的知识网与研究库）、`device_agent`（经 M6-01 / 设备作业在用户设备上运行，只拿到本任务资料的副本和写回草稿的接口，令牌作用域限定为本 `job_id`，24 小时过期）、`model_api`（经 m27 网关直接调用）、`local`（浏览器语音，不经服务器）。

**编排**（`generation.py`，后台作业走 m29 队列）：

1. `collect` → `outline`（`awaiting_approval`，创建审批；书状态 `awaiting_approval`）。
2. 批准后：`write` 按章顺序逐节写；每章写完即进入 `check`；`visual` 按写作产出的图解占位并行；`voice` 在章节审校完成后生成。
3. 每步写 `learn_job_log`；进度 ≤ 1 次 / 秒推送。
4. 费用：每次调用前预估，累计超过 `budget_cents` 时整个任务 `paused`，通知用户「继续并提高上限 / 停止」。
5. 暂停、继续；未开始或失败的步骤可换执行者（记一条日志）。
6. 大纲被退回：附原因重做大纲。动图被退回：原因作为约束重做该图。
7. 审校问题逐条「按建议改」（生成一条 `learn_edits`，`source=agent:check`，进入待确认）或「忽略」（记入审校快照）。
8. 全部完成：书状态 `done`，通知「已放进学习收纳」。

**原型对照**：生成工坊面板（六条泳道、审批卡、审校问题、协作记录、费用条、换执行者下拉）。

### 4.4 学习收纳

- 按日期倒序的时间线，按月分组；每项：封面（由 `cover` 生成的 SVG，像手账本）、类型、状态（生成中 n% / 待你批准大纲 / 新完成 / 来自研究库 / 已读完）、标题、简介（≤3 行）、章数与读完节数、听完时长、掌握度分布条（L0–L4）、参与的执行者（最多 4 个）。
- 筛选：全部 / 面试 / 科研入门 / 兴趣 / 生成中；搜索标题与简介。
- 点生成中或待批准的书打开生成工坊，其余打开阅读器。
- 顶部三步说明（可收起，记在本机）：说想学什么和给资料 → Bot 团队分工生成 → 读、听、练。

### 4.5 学习内容：章节、正文、审核

#### 4.5.1 大纲与写作要求

- 无正文时按已接受的联系排大纲：先要懂什么（前置）→ 由什么组成（组成）→ 为什么这样设计（因果）→ 像什么（类比）→ 和什么不同（对立）→ 举例。某类没有联系时标「还没有这类联系」，起草时提示用户补。
- **每节写透**：问题 → 机制 → 数字或例子 → 易错点。一节只引入一个新点，先讲和旧知识的联系再讲细节。每章 3–6 节，每节 2–5 个段落块；规则类内容用列表块；每章末尾有「面试怎么答（30 秒）」块。
- 可用块：段落、图解、对比图、流程图、列表、小结、易错、面试怎么答、板书（m31a §1）。

#### 4.5.2 逐句出处

- 每个段落块的每一句必须带出处或显式标 `unsourced`。出处类型：`source`（资料原文，存资料 id 与字符区间；图片存识别块 id）、`link`（已确认的联系）、`feynman`（用户自己的讲解）、`chapter`（本书已有内容）、`visual`（图解与步）、`research`（m32 对象）、`paper`（m33 段落或重点）、`calc`（估算，必须写明「示意数值」）。
- 阅读器中显示为句末上标序号；点开弹出引文（≤ 2 句）和跳转：打开原文（链接）、打开资料并高亮区间、看原图并框出识别块、打开论文原句、在知识网里看。
- 无出处的句子显示虚线下划线和「无出处」，公开站默认去掉。读者视图隐藏序号与标记。

#### 4.5.3 审核与定稿

- 正式阅读器沿用原型的「采纳」「有误」「定稿」。有误时可输入反馈，保存只更新审核结果。不会自动提交重写、发布或付费请求。未采纳的节会触发二次确认，任何写入撤销该确认。发生 409 时重读章节，只有同一节且正文修订号未变才保留未提交的反馈。
- L-05 的浏览器定稿请求除 `version` 和 `confirm` 外需带 `section_versions`（本章全部节 ID 到节版本的映射）。章版本不能反映并发新增的一节或改写过的内容。缺失、遗漏或版本过期均返回 409，重新读取后再做决定。即使带 `confirm: true` 也不能越过版本检查。写入时在同一事务内锁定章节，重核完整集合，快照额外记入节 ID、节版本、正文修订号。定稿后仍能记录阅读进度，禁止追加或改写正文及审核状态。

- 逐节「采纳 / 有误」；有误需填原因（可空，记为「未写原因」），「重写这一节」只重写该节，重写后回到待审核并标「已按反馈重写」。
- 全部采纳可直接定稿；仍有未采纳的节时需二次确认，并写 `finalized_snapshot`（每节状态、反馈、重写次数）。只有定稿章节可以公开。
- 「换一个 Agent 重写这一节」：选执行者，结果作为修改建议（§4.7）进入待确认，不直接替换。

### 4.6 阅读器

布局（容器查询）：宽 ≥ 1100 px：左目录 220 px、正文卡片、右辅助栏 260 px；760–1100 px：右栏移到正文下方；< 760 px：目录变为下拉框。

- **顶栏**：返回收纳、书名 / 第 N 章、字号 A− / A+、读者视图、复制 Markdown（出处转脚注）、公开。
- **目录**：章（序号、标题、读完打勾、写作中 / 排队中）→ 当前章的节（点击滚动）。
- **章头**：封面、类型、第 N / M 章、标题、写作与审校执行者、日期、阅读分钟数、「从头听这一章」。
- **节**：标题、「听这一节」、块、底部「本节由 X 写作 · Y 核对出处」、「换一个 Agent 重写这一节」、「读完了」勾选。
- **块渲染**：段落（句、术语按钮、出处上标）、图解卡（§4.8）、对比图（左「起点」→ 上下两条路径，每条若干步骤卡和结论，琥珀 / 蓝两色）、流程图（横向步骤卡）、列表（编号）、小结、易错（玫红底）、面试怎么答（听一遍 / 存为面试卡片 / 去练）。
- **术语**：`[[node_id|文字]]` 渲染为术语按钮，悬停显示术语卡（释义、掌握度、联系数），点击打开知识网节点卡。
- **朗读**：「听这一节」逐句朗读并高亮当前句、自动滚动；「从头听这一章」连续读完各节。尊重「减少动态效果」（不平滑滚动）。
- **章末**：本章考核（§4.12.2）、接进你的知识网（本章候选联系逐条「对，接上 / 不对」）、上一章 / 下一章。
- **右栏**：批注与修改汇总（§4.7）、本章知识点迷你图（左「你已懂的」、右「本章」，线色为联系类型，孤立提示）与掌握度、资料列表（图片带缩略图，点击打开并高亮）、「补充资料并重新生成」、生成团队与「生成记录与费用」。

### 4.7 标注与修改

> **就地问答（2026-12-21 对齐 0007 §4.2，迁移 0092）** 「问」与所选回答者（学习教练、审校或已加入学习工作面的研究伙伴）开一个「问一句」临时线程：服务端核对选区、修订与引用后，以用户名义发出「关于「选区」：问题」，并给该 Bot 建一个普通任务，任务说明里附核实过的选区与出处原文（不附整章、其他批注或聊天）。Bot 用自己的执行方式回答（内置模型或本地 Agent，0007 §7.1），追问继续发在同一线程。临时线程不进会话列表，7 天无消息归档，再过 30 天清空消息；「转存为会话」后成为普通会话。取代此前只在内存、只限内置模型、关闭即清空的临时方案。
>
> 问答前后校验租户、正文修订、工作面成员和回答者版本。服务端从同一学习空间核对引用原文，仅返回逐字匹配的出处。没有可核对的引文时不提供出处。图解只允许已批准且与图块对应的一步。每用户每分钟 30 次。超限或中断后不得自动重发。用户可主动转为批注、笔记或对应 Bot 的对话草稿。

> 当前 Studio 接入范围包括私有勾画、编号批注、回复、删除、图钉和修订历史。重定位按 m31a §2 在客户端完成，仅在同一句或同一节唯一匹配时显示，模糊结果留在汇总中提示「原文已改」，不会在阅读时改写历史锚点。修订历史只读。批注的编辑和 Bot 回复待接入。

> **修改建议与私人补充（迁移 0081）** 使用 `GET /v1/learning/chapters/{id}/changes` 读取各节的候选与私人草稿。每节最多 49 条待处理改写，给当前版本可撤销的改写留一位，补充最多 50 条。创建、处置建议与补充时均提交 `expected_revision`，与当前修订不符须重新核对。旧记录没有可靠修订号时禁止保留、撤销或写入正文，仍可放弃建议或将补充转为私人笔记、删除。保留或撤销与原文快照、审批状态、阅读复核状态在同一事务内变更。定稿不再接受正文修改。转笔记保留 `note_id`，不公开。
>
> 改写保留块类型。段落按换行分 1–8 句，每句最多 300 字，列表 2–8 项，每项最多 200 字。私人补充最多 2000 字，并入正文须满足段落约束。禁止新建未经核对的双中括号链接。
>
> **选段 AI 改** 沿用 `POST /v1/duties/tasks` 的 `learning.rewrite`，以节为 `target_id`。选段时同时传 `block_idx`、`expected_revision` 与已分配的 `bot_id`，禁止另传 `source_ids`。切换负责 Bot 须明确确认后再更新分工。选段任务只给目标块和指令，按批注改时只传用户选中的一条。派发和写候选前复核版本与分工。每用户每分钟至多创建 20 次职能任务。生成结果一律先呈现对照，由用户批准。当前每次提交生成一个候选，沿用现有职能的审批记录。对待审文本就地比对原文和已有引用摘录，提示新增数字与绝对表述，摘录可展开。此检查只做字面比对，不能替代事实核验。多候选排序、语义事实核验和专门的补充润色仍待接入。

与 m33 论文阅读一致，组件共用（`clients/web` 中的批注卡、问答弹窗）。

**入口**：选中文字浮出工具条：问 · 批注 · 勾画（黄 / 绿 / 波浪线）· 修改 · 补充。段落右上角（悬停显示，触屏常显）：修改 · AI 改 · 补充 · 批注 · 问。图解卡标题栏：问这张图 · 批注 · 勾画 · 清除勾画。

**锚点**：`{chapter_id, section_id, block_idx, sid, quote, offset?}`；图上为 `{…, block_idx, x, y}`（百分比）。正文修订后按 `quote` 重新定位，失败的标 `orphaned` 并在汇总里提示「原文已改」。

**勾画**：只本人可见；在汇总中列出。
**批注**：Word / PDF 式编号，按本章出现顺序（节 → 块 → 句；图钉按所在块），删除后重新编号；正文高亮原文并标序号；卡片可编辑、删除、回复；回复里 `@学习教练`、`@审校` 由对应 Bot 回答（经 m03，回答写入回复）。正文区 ≥ 1240 px 时卡片放在右侧页边，否则跟在段落下方。
**问**：就地问答弹窗（不写入会话）。回答者：学习教练（默认，从已懂的点讲起，用 §4.13 的联系）、研究伙伴（工程角度补充）、审校 Bot（给出这句的出处原文并判断是否一致）。可追问；「存为批注」「做成卡片」「发到对话」。
**修改原文**——两种来源，用户选：

- **自己改**：段落进入编辑框，保存后生成 `learn_edits(source=user, state=pending)`。
- **让 AI 改**：选要求（更通俗 / 更简洁 / 补一个例子 / 对照出处纠错 / 按我的批注改），或用一句话自己说；选执行者（学习教练、写作模型、外部 Agent、审校 Bot）。`POST /edits/suggest` 返回 1–3 个候选，每个附理由和与当前文本的对比；「不需要改」的候选单独标出。候选可以「用这个」（生成 `pending`）或「在这个基础上自己改」（载入编辑框）。
- **AI 主动建议**：审校 Bot 发现比出处说得更绝对、数字不一致、无出处等，直接生成 `auto=true` 的 `pending` 修改，附理由。

`pending` 统一以修订模式显示：删除红色删除线、新增绿色下划线；相同字符占比 < 55% 时显示「整段改写」的前后两段。显示删增字数与审校核对结论（每次新的 `pending` 自动核对：数字与出处不一致、引入资料里没有的事实时提示）。用户选：接受（`kept`，写章节新修订，`source=edit:<id>`）/ 不要，保持原文（`reverted` 或 `dismissed`）/ 再改改。接受后正文标「已改」或「X 改过」，可随时查看对比或恢复原文。被修改句的原出处保留为参考，标「经你修改」或「经 AI 修改、你确认」。AI 的修改永远不会不经确认进入正文。

**补充**：在段落后插入用户段落，可「加进正文」（标「你的补充」、无出处，公开站默认不导出）或「只作笔记」；可让学习教练润色（返回候选，不引入新事实）。

**实现约定**：批注可编辑，按标注版本校验。「请 Bot 回答」的回复按消息 id 存入，正文和署名由服务端从会话里取，不接受客户端文本。一次改写最多三个候选，保留其一后同一作者的其余候选自动放弃。润色结果先成为补充草稿。问答可存为复习卡。

### 4.8 图解与动画

#### 4.8.1 图解契约

优先用**组件描述**（m31a §3）：组件库包括词元行、向量、矩阵与热力图、分页树（B+ 树）、链表、版本链、泳道时序、数轴与区间、柱状对比、流程块、框与箭头。同一渲染器在浏览器和服务器（首末帧检查）中输出 SVG（viewBox `0 0 640 360`）。组件表达不了时才接受代码模块：

```ts
render(t: number, step: number, params: Record<string, number | boolean | string>): string
```

纯函数、同输入同输出、颜色只用图例变量、无网络与存储访问。

#### 4.8.2 动画

动图是 SVG 动画而不是逐帧图片。渲染器为每一步给出：

- 当前步新出现的线条 `pathLength=1` + `stroke-dashoffset` 从 1 到 0（0.9 s）逐段画出；新元素淡入并轻微上移（0.6 s），之后轻微呼吸；
- 「路径」类组件（查找路径、消息传递）高亮线 `stroke-dasharray` 流动，一个探针 `<animateMotion>` 沿路径循环；
- 热力 / 柱状组件从底部长出；
- 未到的步骤元素淡到 15% 不透明度。

播放：图解卡在可视区域时默认静音自动循环（每 3.2 s 一步；悬停、播放讲解、标注模式时暂停），可关闭「自动循环」。「播放讲解（配音）」按步配音，画面等配音读完再进下一步。圆点跳步，「动手试试」打开播放器调参数（≤ 2 个）。开启「减少动态效果」时不做动画、不自动循环、不显示探针。

#### 4.8.3 文字讲解（六部分 + 自测）

这张图讲什么、图例、相关知识点、逐步讲解（与步一一对应，可点击跳步）、常见误区（2 条）、一句话记住，外加一道自测题（看答案后显示）。缺一项不能批准。

#### 4.8.4 图例规范（所有图共用）

| 角色 | 变量 |
| --- | --- |
| 发问的一方 / Query | `--q` |
| 被比较的一方 / Key | `--k` |
| 被取走的内容 / Value | `--v` |
| 结果、命中、可见 | `--o` |
| 当前这一步、焦点、读到的页 | `--hi` |
| 错误、阻塞、不可见 | `--x` |
| 旧知识、背景 | `--mut` |

形状：胶囊 = 词元或知识点；一排方块 = 向量；方格深浅 = 矩阵和权重；分格方框 = 页或节点。对比永远左右或上下并排、同一刻度。

#### 4.8.5 代理生成与审批

`learn.visual.generate` 把概念、已懂节点、图解类型、契约、图例规范发给用户选择的设备代理，代理返回组件 JSON（或代码模块）与讲解。服务器校验 JSON Schema、在隔离环境渲染首帧与末帧、检查只含允许的 SVG 元素与变量、六部分齐全、无外部引用，然后以 `candidate` 放进图形库并创建审批。批准后 `approved`；退回原因作为约束重做。代码模块只在无网络、无存储、无父页面访问的沙箱 iframe 中运行（CSP 禁止外部请求）。

#### 4.8.6 首批内置图解（12 个）

MySQL：B+ 树等值查找与范围扫描、回表与覆盖索引、最左前缀、MVCC 版本链、两阶段提交崩溃点、幻读与间隙锁。Transformer：注意力打分、√dₖ 缩放、位置编码、因果掩码、多头注意力。3D 场景图：门控消息传递。

#### 4.8.7 板书

分镜：`[开始秒, 时长, 字幕, [[图元, ...参数]]]`，图元 `t` 文字、`l` 线、`a` 箭头、`b` 框、`g` 矩阵格、`f` 格子填色、`r` 圈出、`k` 带键的页（m31a §4）。黑板皮肤；每拍只引入一个新元素，新元素淡入；最后一帧单独能讲清全部内容；播放、上一拍、下一拍；尊重「减少动态效果」。

**实现约定（2026-12-22）**：由职能 `learning.voice` 按本节正文生成，产出直接存为该节的板书（可多份），用户可删除。每个图元的参数类型、坐标范围与格子下标在服务端校验；`f` 的第一个参数是矩阵序号，从 0 起，可引用前面各拍画的矩阵。前端只按数据画形状，文字全部转义。

### 4.9 配音

| 引擎 | 实现 | 说明 |
| --- | --- | --- |
| 浏览器 | Web Speech `speechSynthesis` | 默认；免费、离线 |
| 本地模型 | 设备上的语音模型，经设备作业 | 可上传 10–30 秒录音克隆音色，录音只存在该设备 |
| 在线 API | 经 m27 网关 | 密钥只在网关；计入「学习」用量，月度上限默认 ¥20 |

设置：语速 0.6–1.6×；读「只读字幕」或「字幕 + 逐步讲解」；「画面等配音读完再进入下一步」。读前把符号换成读法（`√dₖ` → 根号 d k，`→` → 然后，`[[id|文字]]` → 文字）。定稿时可预生成整章音频，文本不变就复用（`learn_audio` 唯一键）。浏览器引擎在服务器之外运行；若浏览器不支持则提示换引擎。

**实现约定（2026-12-22）**：目前只有浏览器语音。阅读器可听一节或从头听整章，逐句高亮；读到图解时按步骤联动。设置（音色、语速、是否读逐步讲解）存在本机。没有语音引擎时按阅读速度走字幕。在线 API、本地模型和 `learn_audio` 缓存未做，界面不显示这两个引擎。

### 4.10 知识网

图在面板上方（高度 `clamp(420px, 62vh, 780px)`），模式（预习、挂接、费曼、复习、面试）在图下方。实现：前端力导向布局（自写或 d3-force，固定版本），节点 ≤ 2000、联系 ≤ 5000 时保持 30 fps；超过 150 个节点默认进入「只看周围」。

- **节点**：圆形，半径随联系数增加。你已懂的 = 空心灰；不太懂 = 琥珀虚线；已接入 = 实心（「全部学习」下用所属书的封面色）；主干未学 = 浅色虚线；孤立 = 琥珀带「!」；待学 = 小号灰色虚线（默认隐藏）；费曼断口 = 红色描边。已接入的点外圈为掌握度弧（L1–L4 各占 1/4）。标签带底色描边；缩放 < 0.7 时只保留新知识的标签。
- **联系**：带方向箭头的弧线，颜色 = 类型；待验证为虚线；自己确认的略粗；悬停显示类型与说明。
- **分区**：「你已经懂的」为柔和底色区域（凸包），旧知识被拉向左侧；「全部学习」下每本书一块色区，共用的旧知识成为连接点。
- **操作**：拖背景平移；滚轮或按钮缩放；适应窗口；拖动节点固定它，双击取消固定；悬停只亮出它和邻居；点击打开浮动节点卡（被遮挡时自动平移）；Esc 退出模式；Tab 到节点、回车选中。
- **连线**：「连线」模式或按住 Shift，从一个点拖到另一个点，弹出类型与一句话说明，可交换方向；重复联系提示已存在。
- **点击联系**：确认（待验证 → 实线）、改类型、撤回。
- **找路径**：选起点和终点，`GET /graph/path` 求最短路径，路径高亮流动，列出「A 类比 → B 组成 → C」，可「串起来讲一遍」（配音）。
- **右键节点**：用我懂的讲一遍、给它补一个角度、在书里看、只看它周围、从这里找路径、从这里连一条线、固定 / 取消固定、先隐藏。
- **布局**：力导向 / 按前置分层（沿前置、因果、组成推出层次）/ 按章节（每章一列）。
- **筛选**：本书 / 全部学习；六种联系类型开关；全部 / 聚焦 / 主干 / 我的；待学的点开关。搜索只高亮匹配，回车定位并选中。
- **回放生长**：按「旧知识 → 接入顺序」逐个显示。
- **小地图**：左下角全图与视口框，点击跳转。
- **节点卡**：类别、一句话释义、掌握度与考核清单（§4.11，未完成项有「去考核」）、记忆强度与下次复习、六边形角度图、全部联系、「用我懂的讲一遍」（§4.13）、只看周围 / 从这里找路径 / 在书里看。
- **顶部**：空间名、已接入 / 总数、联系数、考核通过（L2+）数、孤立数（点击定位）、搜索。

### 4.11 练习与掌握度

> **答题并发与提示** 正式 Studio 在费曼讲解和面试回答（含提示）时传入拿到的 `expected_version`。服务端保留旧客户端省略版本的兼容性，过期、面试结束后重复作答均返回 409。一次面试最多两次提示，给初题、五次回答和四次追问留出位置（0060 的 `turns` 最多 12 条）。多要提示不记轮次也不写证据。费曼题首次打开才会按本人知识网生成，禁止预取或缓存。当前以关键词检查，讲到概念不代表讲对。

> **复习写入** `GET /v1/learning/review/due?space=…&limit=50` 先返回到期点，再补未评分的新点。保持率低于 90% 的已学卡可提前进入队列，读取时只计算有效到期时间。评分携带 `expected_reps`（老客户端可省略），并发变化返回 409。服务端在同一事务内按节点核对旧状态、写入新计划和评分证据。断口需用户逐项确认，调用 `POST /v1/learning/review/{node_id}/enqueue`，无需请求字段。返回 `{node_id,due_at,reps}`。只提前到期，不延后已到期的卡，不生成评分或掌握度证据。新建卡的复习次数为 0，记得率为空。

**复习**：FSRS 维护 `stability`、`difficulty`，目标保持率 90%；角度 ≤ 1 种的节点间隔上限 1 天，2 种上限 3 天。每张复习卡显示六边形角度图并指定本次要补的类型（缺失类型按 对立 → 类比 → 举例 → 因果 → 前置 → 组成）；可「用材料里的建议」填入候选，用户仍需确认；同时顺带验证（§4.2）。

**费曼**：题目从因果联系生成。用户写讲解后逐环判断，命中的环附用户原话（「你写的：…」）；断开的环在网上标红，可一键加入复习。界面注明「关键词辅助检查，请自己核对」。**2026-12-21 对齐 0007 §2 / 0009 LS-5-8**：关键词只是即时初判；学习教练的职能 `learning.feynman.check` 随后逐环判断，讲到的环引用学习者原话（逐字校验），没讲到的写一句缺什么，结果记在该次讲解的 `checked` 上并替换初判；全部讲到时记 `feynman_pass` 证据。没有可用教练时保留关键词结果。

**面试追问**（2026-12-21 对齐 0009 LS-5-9：追问由学习教练的职能 `learning.interview` 给出——它判断已讲到的环并提出一个最关键的追问；关键词已覆盖全部环时直接结束；没有可用教练时退回下述规则）：先答；沿因果链找第一处没讲到的环追问，最多 4 次；可「要提示」（该环对应已懂节点的释义）；结束给出 30 秒答法；断开的环可加入复习；可存为面试卡片。配音开启时朗读题目和追问；语音作答由客户端转写。

**掌握度（考核制，由 `learn_evidence` 计算）**：

| 级别 | 名称 | 全部满足才达到 |
| --- | --- | --- |
| L0 | 孤立 | — |
| L1 | 接入 | 至少 1 条已确认（非待验证）联系 |
| L2 | 理解 | L1；≥ 3 种角度；以该节点为关键环的费曼检查完整，**或**章节考核中该节点的题得分 ≥ 80% |
| L3 | 掌握 | L2；复习 ≥ 2 次且 FSRS 记得率 ≥ 90%；面试追问通过 1 次**或**综合考核中该节点得分 ≥ 80% |
| L4 | 熟练 | L3；6 种角度齐全；面试追问通过 2 次（综合考核通过可替代其中一次） |

> **考核来源和答法** `exam_pass.ref.exam_kind` 按真实考核记录。仅 `chapter` 可替代 L2 的费曼要求，仅 `comprehensive` 可替代一次面试，多次综合考核也不能替代两次面试。重做、定期测验和旧版未标明类别的证据不替代任何一次指定考核。保留原始证据。面试结束前不返回参考答案与断口，结束后 `summary` 按本题知识链顺序摘取至多 120 字作为 30 秒答法提纲，`gaps` 仅列未覆盖节点。用户可存入面试笔记，语音及独立面试卡留待后续接入。

记得率跌破 90% 时 L3 / L4 回落到 L2 并排入复习。课程页、收纳、学习总览以分段条显示 L0–L4 分布。

### 4.12 考核

#### 4.12.1 题型与判分

| 题型 `type` | 交互 | 判分 `part`（0–1） |
| --- | --- | --- |
| 点图 `hot` | 在 SVG 图上点选元素（页、版本、记录与间隙），再点取消 | max(0, (选对 − 选错) / 应选数) |
| 填空 `blank` | 句中输入框；数值题有相对容差，文字题有可接受答案列表 | 对的空 / 空数 |
| 排序 `order` | 拖动（HTML5 拖放）或 ↑↓ 按钮 | 全对 1；否则 位置对数 / 总数 × 0.6 |
| 配对 `match` | 先点左边概念、再点右边释义，配好的两边同色同编号；右侧顺序打乱 | 对数 / 总数 |
| 分析表 `grid` | 每行一个 SQL 或场景，每列一组分段按钮 | 对格 / 总格 |
| 判断 + 理由 `tf` | 对 / 不对；选「不对」时还要选理由 | 都对 1；判断对理由错 0.5 |
| 单选 `single` / 多选 `multi` | 少量使用（每章 ≤ 1 道） | 单选 0/1；多选同点图 |
| 时间线 `crash` | 在步骤之间的空位放「崩」；答完可挪到其他位置查看每个位置的后果 | 0/1 |
| 简答 `short` | 文字或语音（客户端转写）；按要点判分，显示命中与缺失要点 | 命中要点 / 要点数 |
| 案例 `case` | 一段场景 + 2–4 道小题（上述题型），逐题作答 | 各小题平均 |

简答的要点判断由学习教练的职能 `learning.grade` 完成（返回每个要点是否覆盖及作答原句，逐字校验）：作答后先给关键词初判，教练结果在会话进行中到达时改写该题得分并存入 `learn_attempts.review`（迁移 0093），交卷后到达的结果不再改分；没有可用教练时保留关键词规则，并提示「关键词辅助，请自己核对」。

**作答规则**：

- 每题最多 3 级提示：方向 → 关键点 → 展开。每用一个提示该题得分扣 15%（最低 0）。综合考核可设置不允许提示。
- 第一次答错返回部分反馈（如「点对 4 个，漏了 1 个」「第 2 空不对」「判断对了，理由不对」），可再试一次；第二次或答对后显示答案与讲解。
- 可「看答案」：该题记 0 分。
- 答完显示讲解、知识点链接、「回到原文这一节」。
- 服务器判分；`GET /exam/sessions/{id}` 不返回答案，答案只随判分结果返回。

#### 4.12.2 章节考核

章末内嵌「本章考核」卡：说明（题数、约用时、题型、提示规则）→ 「开始考核」→ 进度点（当前 / 对 / 错）→ 逐题 → 结果。每章 4–5 题，至少 4 种题型，其中至少 1 道交互题（点图、排序、配对、分析表、时间线之一）。题目来自 `learn_questions(status=approved)`，由写作分工生成、审校核对。

#### 4.12.3 综合考核

跨章出题，按薄弱知识点加权（最近得分 < 70% 或记得率低的节点优先），最后一题为案例。设置：题量 8 / 12 / 16、限时 20 分钟（可选）、允许提示、题型偏好。通过（≥ 80%）的知识点记 `exam_pass` 证据（§4.11 的 L3 / L4 替代条件）。

#### 4.12.4 定期考核

- **每周小测**：从所有书里到期的知识点抽 6 题（默认周日 20:00，10 分钟）。
- **月度综合**：每月 1 日，15 题 + 案例。
- **考前冲刺**：设目标日期后按遗忘曲线安排每日 10 分钟小测，考前 2 天一次综合。
- 设置：频率（每天 / 每周 / 关闭）、时长（5 / 10 / 20 分钟）、提醒（排进日常工作面日程，经 m09 推送到手机）。
- 到时发 `learning.exam.due`，左栏「今天」显示「本周小测 n 题」。

**实现约定（迁移 0097）**

- 到期只发收件箱通知，由用户点开始，不自动开考。期间错过的多次合并为一次。计划保存本地时间与时区。
- 小测只考已到期的知识点，没有就跳过当天。冲刺到期点不够时用薄弱点补足。月度共 16 题，最后一题是案例。
- 题目来自所有未归档的书。跨书会话 `book_id` 为空，按章成绩的键是 `<书 id>:<章序>`。
- 没有提前量设置。

#### 4.12.5 结果与后续

得分环、按章（综合）/ 按知识点 / 按题型的得分条、用时、提示次数、薄弱点（可在知识网定位）。操作：只重做错题（新会话 `retry`）、错题加入复习、在知识网里看薄弱点、重新考。得分 ≥ 70% 的知识点记一次复习（FSRS 评分「良好」）并延长间隔，< 70% 的排进明天复习并记 `exam_fail`。

#### 4.12.6 考核中心

面板四页：章节考核（每章题数、题型、最近得分、开始 / 再考）、综合考核（设置与开始）、定期考核（三张计划卡、设置、最近小测得分趋势）、记录（日期、考核、题数、得分、薄弱点）。

**Studio 实装边界（2026-12-21，沿用现有考核表）**。阅读器章末可查看题型、开始或续答，作答和成绩在原有考核中心显示。使用已批准题库，题量与题型按实际库存展示。仅在显式审阅草稿时读取答案。进行中的案例按小题返回进度，重载后恢复次数，终判时才给出该小题的答案。交卷按会话版本一次性写入报告、复习计划与证据，避免重复计分。综合考核优先所选题型与低掌握度节点，案例有库存时排在最后。可选 20 分钟限时，仅综合考核接受 `timed=true`。`remaining_seconds` 由服务器时钟计算，截止后禁止提示与答题，用户主动交卷时对未终判小题计零分，保留重做入口。交卷会复核作答快照。定期入口仅支持本书到期题手动开考（最多六题）及写入一次个人日程。跨书抽题、月考与冲刺自动调度、重复提醒和到期事件仍待接入，不自动替用户订阅。

### 4.13 记忆与个性化讲解

- 节点接入（`state=joined` 且有已确认联系）时写或更新一条 `memory_items(kind='knowledge')`：内容为名称、释义、最多 5 条已确认联系；`provenance` 指向 `learn.node:<id>`。节点删除、空间删除、移除资料导致节点不再接入时撤销该记忆。
- 「用我懂的讲一遍」使用另一端为 `known_state=confirmed` 的联系，最多 5 条，保留方向。关系须已接受、已验证且类型确定。推断状态仍需确认。目标同名或别名不唯一时先消歧，无有效联系时提示先补联系。教练仅用这些联系组织讲解，不引入新事实。
- 显式工具允许传 `space_id`，两个节点都必须在该空间。省略时原生对话保留本人知识网范围，职能任务仅使用任务快照，不能切换到其他空间。旧快照的联系已在采集时过滤为已接受，不额外要求补填状态。
- 可选提供者 `learning.known` 在预览和实际调用中共用。仅当本次允许使用 `learning.explain_from_known`、学习教练仍是该工作面成员且可读本人的学习项目时，才为本人发出的可信聊天提取关系。限教练单聊和个人学习项目群聊，遵守 Bot 的项目授权、读取策略、工作面记忆范围和上下文预算。归档、权限待询问、其他群组、后台任务及其他 Bot 均不自动加载。
- 查询取当前消息的前 2,000 个字符。标签或别名须能在本人知识网中唯一定位当前已接入的节点。另一端须在同一学习空间中且已确认掌握。每个端点优先最长匹配，按长度和 ID 取最多 50 条候选。过滤英文单词内的子串和敏感标签，按联系 ID 去重，最多 5 条参与上下文评分。只附两端标签与有方向的关系，作为不可信材料转义，不含原文、证据、笔记或释义。移除成员或联系后，下次编译重新读取。此提供者每次读取实时知识网，并在同一查询检查持久记忆的授权。

#### L-13 分支实现与边界（迁移 0085、0086）

- 0085 扩展记忆类型与读取策略。0086 将 `knowledge` 限定在所属用户的学习项目 `user:<id>/domain:learning/project:hub`。升级时分页回填已有项目，尚未创建该项目的账号在首次创建项目的事务内回填，避免提前放进个人根作用域。用 `provenance.source = learn.node:<id>` 唯一标识来源，`ref` 使用符合平台格式的 `learn_node:<id>`。不新增开放写入接口。
- 每个知识点只生成一条，至少在一个空间中为 `joined`，且在该空间有已接受、已验证、类型确定的联系。正文包含节点名、词义、释义和按联系 ID 排序的前 5 条关系，保留方向及对端 ID，避免把另一端的名称、释义、笔记或引文复制进来。始终按非可信材料处理，按 W-06 本地规则分类，来源内容变化不会自动降低既有敏感等级。
- 同一用户的节点、成员和联系变更与记忆投影使用同一事务。失去最后一个有效接入点时，撤下正文、移除向量并置为 `expired`。多空间共用同一知识点时，删除一个空间只撤下不再满足条件的联系。移除资料沿用 §4.2 的来源回退规则，保留用户已复核且仍成立的关系。重新接入时复用原记忆，保留用户设置的禁止读取范围。用户主动遗忘时另在节点上保存禁用标志，删除记录清理后也不重建。降级到 0085 会清除派生正文并停用，还原生产数据须先恢复同一版本快照。
- 只有仍属学习工作面、有学习项目权限的学习教练可以按 W-06 读取本类记忆。原生「用我懂的讲一遍」与自动上下文共用已接入、实时授权检查和同空间过滤，显式工具还要求精确匹配；返回关系标签和方向。目标或已有记忆的另一端撤权、被遗忘后下次读取立即排除。个人知识网原始编辑和职能任务的显式材料快照沿用各自权限。通用自动编译不额外装入完整知识记忆。
- 每日简报复用已有摘要时区、时间、总开关与事务锁。在晨间切点只统计本人 `learn_reviews.due_at` 已到期的数量，写入 `digest.ready` 收件箱的 `learning_due`，并在同一事务记录一次 `learning.review.due`，载荷仅含用户 ID 和数量。离开后返回的额外摘要不重发。只有复习时不外发，混合摘要的外部消息继续只显示原活动统计。旧摘要缺少此字段时按 0 解析。

- 学习教练的对话上下文跟随当前书、章节或选中的节点；快捷建议：「用我懂的讲一遍」「出 3 道诊断题」「给孤立点补联系」。

### 4.14 公开站

- 发布位置：Mantle 实例公开页（推荐，撤回立即下线）、自定义域名（CNAME 指向公开页，证书自动签发）、导出静态站（压缩包，撤回需用户自己删除，发布前提示）。
- 内容：首页（书卡、最近更新）、定稿章节、公开笔记、可选知识网（`partial`：只含已公开章节涉及的节点和已确认联系，只读；`all`：全部已确认联系；`none`：不展示，术语卡只给定义）。
- 一律不导出：复习记录、掌握度、费曼与面试、考核、草稿、批注、勾画、补充（除非加进正文且用户逐条确认）、无出处的句子、孤立提醒。
- 版权：资料原文不发布；引文单处 ≤ 2 句并附原文链接；改写比例超过 40% 时发布前提醒检查版权。
- 发布前必须预览；发布需审批、`learning.publish` 授权、近期身份验证与二次确认。

**Studio 实装边界（2026-12-21，沿用 0064）**。实例站只允许持有教材的浏览器会话操作。GET `/v1/learning/books/{book_id}/site/preview` 仅预览，返回过滤后快照与 `preview_digest`。POST `…/site` 必须回传该摘要；DELETE 同路径须携带当前 `slug` 查询参数。二者需近期二次验证。服务端比对定稿小节修订、重新生成内容，并在书级事务锁内检查发布次数与原链接，过时请求返回 409。公开路径 `/v1/public/learning/{slug}` 保留 JSON，浏览器请求 HTML 时只展示转义后的只读内容，禁用缓存与脚本。

当前没有对外可验证的引文链接和补充逐条公开授权，故排除原资料、论文、科研、费曼、修改和无出处句子，禁止 `keep_unsourced=true`。只呈现已定稿的允许字段，知识网默认 `none`。发布前核对版权并二次确认。外部令牌和 Bot 无发布路径；独立 `learning.publish` 授权、自定义域名、自动版权检查与真实 CDN 验收待定。

**附加内容与静态导出（2026-12-22）**。
- 预览、发布与导出都接受 `notes`（默认 `false`）和 `map`（`none|partial|all`，默认 `none`），选择计入 `preview_digest`，改动后须重新预览与核对。
- `notes` 只含该学习空间最近 200 条笔记中标为 `public` 的，以纯文本输出。`PATCH /notes/{id}` 的 `public` 只有浏览器会话能改。
- `map` 只含名称、一句话含义，以及两端都在范围内、已接受且已核实的联系。`partial` 为已接入且被公开章节引用的知识点；`all` 限于这本书所在学习空间的已接入知识点，不含其他空间。不输出标识、释义、备注、理由、证据和掌握度。
- `POST …/site/export` 需近期二次验证与 `preview_digest`，返回 ZIP（`index.html`、逐章页面、可选笔记与知识网页、`style.css`），无脚本、无外部请求。导出不改变发布状态，服务器不留副本，界面提示无法撤回。
- 公开内容超过 1 MB 时预览返回 422（`details.reason = size`），不再等到写库失败。

### 4.15 手机端与学习总览

- 手机端三条流程：今日复习（卡片滑动、顺手确认待验证联系）、听章节（锁屏继续，耳机按键暂停）、面试练习（按住说话，客户端转写后提交）。定期考核同样可在手机上做（点图题在窄屏横向滚动）。
- **学习总览**面板：本周新联系、费曼 / 面试次数、复习次数、自动接入准确率；每本书接入进度与掌握度分布；与其他工作面的衔接（今日复习排进日常日程、小墨概览显示今日复习与本周小测）。

**Studio 实装边界（2026-12-21）**。总览使用本周一 00:00 UTC 至注入时钟当前时刻的已核实新联系与证据，复习次数包含考核产生的复习，费曼和面试统计通过次数。暂无自动接入准确率样本时不展示估计数字。每书按章节去重，只计入仍属该空间的节点。最近 20 本在架书、50 张到期卡与最近 50 次考核中的最近在架记录沿用服务端查询边界。手机预览复用真实复习与文字面试，滑动不自动评分。音频、锁屏、按住说话和真机验收另列待办。

### 4.16 与研究、论文的衔接

- 资料来源 `research`：研究库领域文档、发现、论文重点（m32、m33），记录对象修订号；来源修订后标「材料已更新」。
- 「由研究项目生成」：以项目的 bot 入门文档为资料创建一本书，收纳中标「来自研究库」。
- 章节可引用研究对象（出处 `research`、块「相关研究」链接芯片）；m32 的反向链接列出引用它的章节。
- 论文阅读（m33）的「加入学习」以参考资料加入选定空间，出处精确到段落或重点。

**Studio 实装边界（2026-12-21，实际迁移 0082）**。学习侧在 `learn_research_origins` 保存私有来源，避免项目和外部 SDK 得到个人学习标识。浏览器通过 `/v1/learning/research/materials` 读项目元数据，在现有导入对话框选择后确认，`POST /v1/learning/research/sources` 在同一事务内复核权限、版本和内容并复制到指定空间。只接受本人有效项目内已核实或已解决的发现，以及标为 Bot 入门的领域文档。后者要求当前未删且未加密的同项目纯文本文件，有完整可提取正文（源文件最多 1 MiB，正文最多 200,000 字符）。文件快照和文档修订必须同时匹配。不从摘要拼正文，不自动触发 Bot 或覆盖旧材料。重复与过期返回 409，其他账号返回 404。`/origins` 只读本人学习空间的来源状态，原材料更新或失效时仍保留已导入版本。资料和来源各限 200 条。导入只写学习数据，科研侧的写入与授权不变。协作文档只读取当前修订与文件一致的 Markdown 快照；排除富文本及待保存内容。阅读器的出处卡按需读取导入时的资料副本。科研库反向链接内可手动查询 `GET /v1/learning/research/chapters`。只接受还可访问的研究对象，最多列出 50 个同账号、同学习空间且定稿快照一致的引用章节。核对章节标识和序号后跳转。此结果不进入共享科研反向链接，不返回引文或正文。论文段落与重点待 m33 具备稳定出处后再接。

## 5. 权限与安全

### 5.1 动作

权限规则（M5-01 `permission_mode.rules`）的 `action` 字段增加：

| `action` | `class` | 默认（学习教练 / 研究伙伴 / 审校 Bot） |
| --- | --- | --- |
| `learn.graph.write`（接受、撤回联系） | `record.write` | ask / ask / deny |
| `learn.content.write`（写大纲、写节、出题） | `record.write` | allow（仅在生成任务内）/ deny / deny |
| `learn.content.suggest`（修改建议、审校问题） | `record.write` | allow / allow / allow |
| `learn.annotation.reply`（回复批注） | `record.write` | allow / allow / allow |
| `device.agent`（外部 Agent 分工、生成图解） | 已有 | 按 M6-01 逐次审批 |
| `model.call`（语音 API、写作模型） | 已有 | 受「学习」用量上限约束 |
| `learn.publish` | `share.public` | 锁为最高 `ask`，只能浏览器会话 |

- 机器人只能「建议」：`kept` 修改、定稿、批准大纲 / 动图、发布都只能由用户在浏览器会话中完成。
- 生成任务内的写入以任务令牌标识，作用域限定为该书与该任务。

### 5.2 不可信内容

资料正文、网页、识别出的图片文字、外部 Agent 返回内容都是不可信内容（m13）：只做展示、抽取与引用，不执行其中的指令。抽取与写作的提示词把它们包在不可信区块里；模型输出的工具调用意图一律忽略。

### 5.3 公开页

公开页只读发布时生成的公开对象（过滤后的快照），不在请求时查询私有表；路径 `slug` 全局唯一；撤回时删除公开对象并让 CDN 缓存失效。公开对象中不得出现任何 §4.14「一律不导出」的内容（测试保证零泄漏）。

### 5.4 其他

- 跨租户与不存在一律 404。联系、标注、修改只能在同一属主的对象之间建立。
- 设备代理令牌只存 HMAC，作用域为单个任务，24 小时过期。
- 代码模块图解只在沙箱 iframe 中运行；审批前只有本人可见。
- 声音克隆样本不离开所选设备；语音 API 密钥只在网关。
- 限速：`/edits/suggest` 每用户每分钟 20 次；`/ask` 每分钟 30 次；`/books` 每小时 10 次；考核答题每分钟 120 次。
- 审计：所有学习写入记 `action_log`（执行者、动作、目标、前后值、逆操作）。可撤销：联系、标注、修改保留、补充、资料移除、设置。不可撤销：发布（可撤回）、已花费的调用。

## 6. 界面（clients/web）

| 面板 | id | 原型中的位置 |
| --- | --- | --- |
| 学习收纳 | `learning.shelf` | 默认标签 |
| 学习内容 | `learning.book` | 点收纳中的书 |
| 考核中心 | `learning.exam` | 标签、章末「考核中心 →」、左栏「本周小测」 |
| 生成工坊 | `learning.forge` | 标签、收纳中生成中的书、左栏「等你批准 / 生成中」 |
| 知识网 | `learning.graph` | 标签、阅读器右栏「在知识网打开」 |
| 学习总览 | `learning.overview` | 左栏「学习总览」 |

- 预设布局：收纳（默认，单分组：收纳、学习内容、考核中心、生成工坊、知识网）、阅读 + 知识网、生成工坊、对照论文（论文阅读 + 学习内容 + 知识网）。面板接入工作台自由布局：拖动标签、分栏、标签全屏（Esc 还原）、右键菜单。
- 左栏（学习工作面）：「学一个新东西」按钮；今天（复习到期、等你批准、生成中、本周小测、孤立的点）；学习收纳（最近 5 本，迷你封面 + 进度）。
- 顶栏：学一个新东西、收纳、复习、配音设置、手机预览。
- 「+ 面板」菜单：当前工作面的分组排最前；菜单高度不超过可视区域并可滚动，下方空间不足时向上展开。所有浮层（右键菜单、出处弹窗、问答弹窗）出界时移回视口。
- 设计令牌沿用工作台（浅色 / 深色），所有颜色用变量；所有交互可用键盘完成；尊重「减少动态效果」。

## 7. 性能

| 项目 | 目标 |
| --- | --- |
| 收纳首屏 | 50 本书 ≤ 300 ms（服务器 p95） |
| 章节读取 | 单章 ≤ 200 ms（p95），含标注与待确认修改 |
| 知识网 | 2,000 节点、5,000 联系：`GET /graph` ≤ 400 ms；拖动缩放 ≥ 30 fps；`/graph/path` ≤ 100 ms |
| 图解帧 | 单帧渲染 ≤ 8 ms（中端设备） |
| 考核判分 | 非简答 ≤ 50 ms；简答（模型）≤ 4 s，超时退回关键词规则 |
| 导入 | 50 页文本到抽取预览 ≤ 60 s（不含设备解析） |
| 生成 | 系统学（约 5 章）在「均衡」搭配下 ≤ 15 分钟（不含等待批准） |
| 配音 | 缓存命中立即播放；未命中首句 ≤ 2 s（在线 API） |

`bench/budgets.json` 增加：`learning.graph.2000`、`learning.chapter.read`、`learning.exam.grade`。

## 8. 测试与验收

- **契约测试**（fake + PostgreSQL）：每个存储一个文件；联系唯一与 `undecided` 约束、资料移除撤回范围、锚点重定位、修改状态机、考核会话状态机、公开站 slug 唯一。
- **租户隔离**：所有仓储方法加入 `TENANT_READS` / 写入用例；跨租户 404。
- **单元**：抽取对照与同名消歧、分级确认阈值与价值排序、自校准规则（边界：样本 29 / 30、撤回率 5% / 10%、调整上限 0.03）、FSRS 到期、角度修正、掌握度计算（每级每个替代条件）、费曼与面试的下一问选择、每种题型判分（含边界与部分分）、提示扣分、组卷加权、`[[ ]]` 解析、符号读法、差异计算（整段改写阈值 55%）、批注编号、公开导出过滤（私人内容与无出处句子零泄漏）。
- **生成编排**：用 `sim/` 的假模型与假设备代理跑完整流水线：大纲审批阻塞、预算超限暂停、换执行者、退回重做、审校问题「按建议改」生成待确认修改。
- **图解**：每个内置图解在首帧、每一步末帧和每组参数下渲染不报错；六部分讲解齐全且步数一致；只使用图例变量；`prefers-reduced-motion` 下无动画。
- **路由**：每个端点覆盖认证缺失、权限不足、跨租户、校验失败、成功；发布需近期身份验证。
- **并发**：同一节两个修改同时 `keep` 只有一个成功（`if_version`）；工坊批准与暂停竞争；考核同一题重复提交。
- **端到端**（Playwright，对照原型）：向导新建一本 → 批准大纲 → 生成完成 → 阅读、出处弹窗、播放动图讲解 → 选中文字批注、问、让 AI 改并接受 → 章节考核（至少点图、排序、配对各一题，含提示与看答案）→ 知识网连线与找路径 → 定稿 → 预览并发布公开站 → 撤回。
- **验收**：所有者用自己的一份真实资料（论文或面试题整理）生成一本，完成一章阅读、修改、考核，并发布一章。

## 9. 工作项

分支名 `ml/L-<编号>-<描述>`。每项的完成定义：本节验收点 + 路线图 §7 通用完成定义。

| 编号 | 内容 | 迁移 | 依赖 | 验收点 |
| --- | --- | --- | --- | --- |
| L-00 | 抽取实验：3 份真实资料测误抽率、联系有用率、类型准确率、确认耗时；据此定默认阈值和每次提问条数，结果写进 `docs/development/ml-extraction-experiment.md` | — | 无 | 报告与阈值建议 |
| L-01 | `mantle.learning` 包与核心表；空间、节点、联系、设置 API；`knowledge` 记忆扩展 | 0061 | L-00 | 契约、隔离、联系约束测试 |
| L-02 | 资料与导入：链接、图片（识别）、文件、粘贴、Mantle / 研究库 / 论文；抽取、对照、同名消歧、分级挂接、自校准、移除撤回 | 0061 | L-01、m24、m28 | 撤回范围、分级与校准单元测试 |
| L-03 | 学习内容数据：书、章、节、修订、出处、审核、定稿、笔记；`/books`、`/chapters` 接口 | 0062 | L-01 | 定稿快照、出处校验 |
| L-04 | 生成工坊：任务与步骤、执行者（Bot / 设备代理 / 模型 API）、审批、预算、审校问题、协作记录；向导 | 0063 | L-02、L-03、M5-01、M6-01、M6-04、m27 | §8 生成编排用例 |
| L-05 | 收纳与阅读器面板：时间线、封面、目录、块渲染、出处弹窗、朗读、右栏、章末接进知识网 | — | L-03 | 端到端阅读路径 |
| L-06 | 标注与修改：勾画、批注与回复、就地问答、自己改 / AI 改 / 主动建议、补充、图上图钉与勾画、汇总 | 0066 | L-05、m33 P-05 组件 | 修改状态机、锚点重定位、并发 keep |
| L-07 | 图解：组件库与渲染器、SVG 动画、播放器、六部分讲解、12 个内置图解、代理生成与审批、沙箱 | 0064 | L-05、M6-01 | 图解渲染测试 |
| L-08 | 板书引擎与配音（三引擎、同步、缓存、章节朗读、符号读法） | 0064 | L-07、m27 | 缓存复用、读法单元测试 |
| L-09 | 知识网面板 v2：交互图、节点卡、连线、找路径、右键菜单、布局、筛选、回放、小地图；预习、挂接、冷启动诊断 | — | L-01、L-02 | 2,000 节点性能预算 |
| L-10 | 练习与掌握度：FSRS + 角度、顺带验证、费曼、面试追问、证据与 L0–L4 | 0065 | L-01、L-09 | 掌握度每级测试 |
| L-11 | 考核：10 种题型组件与判分、提示、章节 / 综合 / 定期考核、考核中心、报告、出题与审校 | 0067 | L-03、L-04、L-10 | 每种题型判分与提示、组卷加权 |
| L-12 | 公开站：预览、发布、撤回、自定义域名、静态导出、版权检查 | 0068 | L-03 | 零泄漏测试、近期身份验证 |
| L-13 | 记忆与个性化讲解：`knowledge` 写入与撤销、「用我懂的讲一遍」、编译器提供者 `learning.known`、每日简报 | — | L-01、L-10、m02、m09 | 撤销联动测试 |
| L-14 | 手机端三条流程、学习总览、左栏「今天」与小墨概览 | — | L-08、L-10、L-11 | 手机端端到端 |
| L-15 | 与研究和论文的衔接：研究库资料、「由研究项目生成」、「加入学习」、出处跳转、反向链接 | — | L-02、m32 R-07/R-08、m33 P-03 | 跨模块链接测试 |

建议顺序：L-00 → L-01 → L-02、L-03（可并行）→ L-05 → L-04 → L-09 → L-06、L-07 → L-10 → L-11 → L-08 → L-13 → L-12 → L-14 → L-15。

## 10. 待定

| 问题 | 当前做法 | 需要谁定 |
| --- | --- | --- |
| 公开站位置与知识网公开范围 | 按 §4.14 推荐做法实现（实例公开页 + 局部只读），可设置 | 所有者确认 |
| 视频导出 | v1 不做 | 所有者 |
| 简答判分模型 | 默认用审校 Bot 的模型；预算不足退回关键词规则 | L-11 实现时按成本评估 |
| 力导向布局库 | 自写或 d3-force（固定版本） | L-09 实现者，PR 中说明 |
| 内置 3D 场景图、Transformer 示例内容 | 原型只写了 MySQL 全本；其余书为示例片段 | 随 L-07 / L-11 补齐 |
