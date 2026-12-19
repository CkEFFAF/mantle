# 0007 三个工作面的架构：内置 AI、外置 AI、前端与契约

> 日期：2026-12-19。所有者确定的方向：
> 1. **分清内置 AI 和外置 AI**。学习内容生成、科研论文解析这类**固定工作交给固定的内置 AI**，长期沉淀出符合我们品味的结果；外置 AI（用户自己的 Bot、设备上的 Codex / Claude Code 等）用于开放式、对话式的工作。
> 2. 「问一句」是**临时线程**，可转存为正式会话。
> 3. 分工：**Claude 出需求、架构、接口契约和前端；GPT 按契约实现后端。**
>
> 本文件高于 0006 中与之冲突的部分；各模块规格（m31–m35）按 §7 修订。

## 1. 三类执行方式

| 类别 | 是什么 | 谁控制 | 用在哪里 | 结果放哪里 |
| --- | --- | --- | --- | --- |
| **确定性** | 规则、模板、比较、计算，不调用模型 | 代码 | 到期提醒、进度计算、看板刷新、队列派发、变化检测、导出 | 面板数据 + 运行记录 |
| **内置 AI（工序）** | Mantle 自带的固定工序：版本化的配方（输入 / 输出 Schema、提示词包、模型档案、后处理、品味规则、样例），后台无会话运行 | Mantle（所有者调教，全体用户共享基线） | 固定工作：论文解析与翻译、学习内容生成与审校、出题、日报写作、资讯筛选、捕获抽取 | 写回面板（书、节、题目、论文块、日报）；过程在「进行中」可查 |
| **外置 AI（Bot / 外部代理）** | 用户创建的 Bot、设备上的 Codex / Claude Code / OpenCode 等 | 用户 | 开放式任务、对话、需要判断和澄清的事、跨工具操作、实验报错升级 | 会话消息、任务、审批 |

**原则**

1. 同一件固定工作**只有一条内置工序**，不允许每次换不同 Bot 各写各的。外置 Bot 需要做这件事时，调用对应的内置工序作为工具（例如 Bot 说「我来帮你出题」→ 调 `learning.questions`），保证结果风格一致、可评估。
2. 内置工序**无会话**：不产生聊天记录，不占会话列表；每次运行有输入快照、输出、费用和状态。用户可在结果旁「转到对话」，把这次运行的输入输出作为引用带进与某个 Bot 的会话继续讨论。
3. 外置 Bot **不直接写**内置工序管理的数据（书的正文、论文块、题库），只能提议（编辑建议、捕获、批注），由用户或工序确认后落库。
4. 能用确定性完成的步骤不得调用模型；内置工序里能确定性完成的子步骤（切块、去重、格式化、编号、引用核对）也不走模型。
5. **Bot 是身份和对话入口**。界面上以某个 Bot 署名的固定工作（「资讯员 · 每日 AI 热点」「档案员 · 捕获」）实际由内置工序执行，Bot 只是署名与后续对话的对象；Bot 本身只做需要判断、对话或设备操作的事。
6. 逐面板的需求与执行方式见 [0008 科研](0008-research-requirements.md)、[0009 学习](0009-learning-requirements.md)、[0010 个人日常](0010-daily-requirements.md)；与本节表格冲突时以它们为准。

## 2. 功能逐项归类（三个工作面全部功能）

`D` = 确定性，`B` = 内置工序（配方 id），`X` = 外置 Bot / 代理，`Q` = 临时线程（外置 Bot），`U` = 只有用户操作。

### 2.1 科研

| 功能（原型位置） | 方式 | 说明 |
| --- | --- | --- |
| 导入论文、解析成结构化块、图表、公式 | B `research.paper.parse` | LaTeX 源优先（确定性）；PDF 走设备 GPU 版面模型 → CPU 版面 → GROBID（m33 §4.1）；模型只用于标题层级与段落归并的兜底 |
| 全文 / 段落翻译 | B `research.paper.translate` | 按块翻译，术语表来自品味库；先报价再执行 |
| 研究伙伴的阅读重点 | B `research.paper.highlights` | 输出：重点句 id + 类别 + 理由；用户可采纳 / 驳回（进品味反馈） |
| 选中文字问一句 | Q | 临时线程，上下文 = 选区 + 论文块引用 |
| 批注、自己的高亮 | U | — |
| 论文结论核验 | B `research.claim.check` | 输出：结论、证据块、核验状态 |
| 想法 / 变体 / 运行登记、结束原因、快照 | D | SDK 上报 + 规则 |
| 实验队列派发、GPU 接力、止损 | D | m32 §4.4–4.6 |
| 实验事件、错误分类与指纹、阶段核验 | D | m32 §4.15 |
| 实验报错需要判断时 | X | 事件包（≤8k token）唤醒项目里负责实验的 Bot，发到项目群聊（m32 §4.15.6） |
| 看板刷新、对比表导出、快照过期检测 | D | — |
| 周报 | D | 原型：「按模板从档案生成，不调用模型，每周格式一致」（0008 RS-10-2） |
| 论文草稿检查 | D | 未解决发现、过期快照、无来源数字等规则（0008 RS-4-6）；措辞检查是否加内置工序待确认 |
| 研究库文档、发现、手册 | U + X | 用户写或让 Bot 写；Bot 写入为提议 |
| 代码查看、diff | D | 设备 Git 读取 |

### 2.2 学习

| 功能 | 方式 | 说明 |
| --- | --- | --- |
| 学一个新东西：资料收集 | B `learning.collect` | 抓取链接、OCR 图片、读资料库；不可信内容标记 |
| 知识点与联系抽取、同名消歧、挂接 | B `learning.extract` + D | 阈值自动接入、批量询问（m31 §4.2） |
| 大纲 | B `learning.outline` | 必须用户批准 |
| 正文写作（逐句出处） | B `learning.write` | 出处核对为确定性步骤：引用的原文必须逐字存在 |
| 图解（SVG 动画组件） | B `learning.visual` | 只输出组件描述（m31a §3），渲染器固定；需批准 |
| 审校 | B `learning.check` | 输出问题清单，进「审校问题」 |
| 板书与配音稿 | B `learning.voice` | 语音合成为确定性调用 |
| 出题（10 种题型）与提示 | B `learning.questions` | 题目先进 `draft`，审校通过才 `approved` |
| 作答评分 | D（客观题）/ B `learning.grade`（简答、案例） | — |
| 复习调度、掌握度 L0–L4 | D | FSRS + 证据 |
| 费曼「检查因果链」 | B `learning.feynman.check` | 固定标准逐环判定（0009 LS-5-8） |
| 费曼追问、面试追问 | X（会话） | 本身就是对话；默认学习教练，记录进证据 |
| 阅读时「问」 | Q | 临时线程，上下文 = 选中句 + 出处 |
| AI 改写建议（我改 / AI 改 / 主动建议） | B `learning.rewrite` | 1–3 个候选，不落库，用户选 |
| 个性化讲解（按已懂基础） | B `learning.explain` | 读 `knowledge` 记忆 |
| 生成工坊「执行者」 | 默认全部内置；高级选项可把 `visual` 交给设备上的 Codex 等外置代理，产出仍经 `learning.check` 与 Schema 校验 | 见 §7 对 m31 的修订 |

### 2.3 个人日常

| 功能 | 方式 | 说明 |
| --- | --- | --- |
| 从聊天 / 邮件 / 文件捕获 | B `daily.capture.extract` | 外置 Bot 在对话中也可调用 `daily.capture` 工具提交（仍是捕获，不直接写） |
| 收件箱确认、分发规则 | U + D | — |
| 集合、字段、私密字段 | U + D | 私密字段永不进任何模型 |
| 集合生成文档（简历、个人陈述） | B `daily.doc.generate` | 模板 + 品味；只读非私密字段 |
| 日历、待办、目标、提醒、进度 | D | — |
| 例程：一句话创建 | B `daily.routine.draft` → U 确认 | 输出例程草稿（触发 + 步骤）；不确定的地方以问题形式列出，用户在表单里补；需要来回讨论时「转到对话」 |
| 例程：收集 / 写入 / 发送 / 等你确认 | D | 编译到 M5 工作流 |
| 例程：筛选（资讯打分） | B `daily.digest.filter` | — |
| 例程：生成（日报、简报） | B `daily.report.write` / `daily.digest.write` | 写法学习进品味库 |
| 例程：设备操作（填表、提交） | X（设备代理）+ D 停点 | 设备上执行；提交 / 付款 / 发送前必须用户确认 |
| 「问一句」 | Q | — |

### 2.4 跨工作面

| 功能 | 方式 |
| --- | --- |
| 右侧群聊、@Bot | X |
| 小墨「问一句」 | Q |
| 小墨「资源 / 审批 / 通知 / 更多」 | D |
| 记忆写入、夜间维护 | 现有 m14（写入器为内置；夜间维护确定性为主） |

## 3. 内置工序引擎（新包 `mantle.pipelines`）

### 3.1 概念

- **配方（recipe）**：`key`（如 `learning.write`）+ `version`。包含：输入 / 输出 JSON Schema、提示词包（系统提示、步骤模板）、模型档案（m27 路由档案名，如 `builtin.writer`）、确定性前后处理（代码里注册的函数名）、预算上限、并发上限、是否需要人工批准。配方是**全局**的，由实例管理员（所有者）发布。
- **运行（run）**：某用户对某对象执行一次配方。输入快照、输入哈希（同输入可复用结果）、状态、步骤、费用、输出引用、审阅结论。
- **品味（taste）**：让结果越来越像「我们要的样子」的资产，分三层：
  1. **规则**：短句写法要求（「术语第一次出现附英文」「每节先给结论再给推导」），全局一份 + 每用户覆盖；
  2. **样例**：被采纳的高质量输出片段（全局精选 + 用户自己的），作为少样本示例按相似度取用；
  3. **反馈**：每次采纳 / 修改 / 驳回及差异和理由。
- **评估集**：每个配方一组固定输入与期望（或评分准则）。新版本配方或新品味规则必须在评估集上不低于现行版本才能启用。

### 3.2 数据模型（迁移 0080–0081，路线图 §6 预留）

全局表（`admin` 模式，经 `SECURITY DEFINER` 函数读取）：

- `admin.pipeline_recipes`：`key`、`version`、`status`（`draft|canary|active|retired`）、`input_schema`、`output_schema`、`prompt_pack jsonb`、`model_profile`、`steps jsonb`、`budget_cents`、`needs_approval bool`、`created_at`。主键 `(key, version)`。
- `admin.taste_rules_global`：`id`、`recipe_key`、`text`（≤200）、`weight`、`status`、`source`（`owner|distilled`）、`version`。
- `admin.taste_examples_global`：`id`、`recipe_key`、`input_digest`、`output jsonb`、`note`、`embedding`。

租户表（`public`，遵守 AGENTS.md §4）：

- `pipeline_runs`：`id`、`owner_*`、`recipe_key`、`recipe_version`、`subject jsonb`（`{kind, id}`，如 `learn_section`）、`input jsonb`（快照，≤256 KB，敏感字段已剔除）、`input_sha256`、`state`（`queued|running|awaiting_approval|done|failed|cancelled`）、`output jsonb`、`cost_cents`、`model`、`error_code`、`started_at`、`ended_at`。索引 `(owner_id, subject->>'id', created_at desc)`、`(owner_id, recipe_key, input_sha256)`。
- `pipeline_steps`：`run_id`、`idx`、`kind`（`deterministic|model|device|approval`）、`name`、`state`、`output jsonb`、`cost_cents`、时间戳。
- `pipeline_feedback`：`id`、`owner_*`、`run_id`、`target jsonb`（输出中的具体片段）、`verdict`（`accepted|edited|rejected`）、`before`、`after`、`reason`（≤300）、`created_at`。
- `taste_rules_user`：`id`、`owner_*`、`recipe_key`、`text`、`status`（`proposed|active|disabled`）、`source`（`user|distilled`）、`version`。
- `taste_examples_user`：`id`、`owner_*`、`recipe_key`、`output jsonb`、`from_run`、`embedding`。

### 3.3 执行

1. 调用方（`research`、`learning`、`daily` 服务，或 Bot 工具）通过 `substrate.pipelines_protocol.PipelineRunner.submit(ctx, recipe_key, subject, input)` 提交，得到 run id。功能包不互相导入，统一经契约。
2. 作业队列（0016）执行步骤：确定性步骤直接运行；模型步骤经 m27 网关、固定模型档案；设备步骤（如 GPU 版面解析）经 M6 派发；批准步骤经 0043。
3. 组装提示词：配方提示词包 + 生效的全局品味规则 + 用户品味规则 + 按相似度取 ≤3 个样例 + 输入。总长受配方预算约束。
4. 输出必须通过输出 Schema 和配方的确定性校验（例如逐句出处的原文必须逐字存在）。失败重试一次，再失败则 `failed` 并给出错误码，不把模型原文写入错误。
5. 同一 `(recipe_key, recipe_version, input_sha256)` 已有 `done` 结果时直接复用，不再调用模型。
6. 结果写回由调用方服务完成（例如 `learning` 把 `learning.write` 的输出写成 `learn_sections`），工序引擎不知道领域表。

### 3.4 品味沉淀循环

1. 用户在界面上的每次「采纳 / 改写后采纳 / 驳回」都写 `pipeline_feedback`（例如学习正文的「自己改」、论文重点的驳回、日报发送前的修改）。
2. 夜间作业按配方汇总反馈，用一次小模型调用把高频修改归纳为**候选规则**（`taste_rules_user.status = proposed`），在「设置 · 品味」里给用户确认；用户也可直接写规则。
3. 被采纳且未再修改的输出片段进入用户样例库。
4. 所有者可以把某些用户规则 / 样例提升为全局（设置 · 实例 · 品味），提升前在评估集上跑一遍对比，结果不下降才允许。
5. 配方新版本走 `draft → canary`（只对所有者账号生效）`→ active`；随时可回退到上一版本。

### 3.5 接口（GPT 实现，契约由 Claude 维护在 OpenAPI）

| 端点 | 说明 |
| --- | --- |
| `GET /v1/pipelines/runs?subject=&recipe=&state=` | 「进行中」与历史 |
| `GET /v1/pipelines/runs/{id}` | 步骤、费用、输出摘要 |
| `POST /v1/pipelines/runs/{id}/cancel` | 取消 |
| `POST /v1/pipelines/runs/{id}/feedback` | 采纳 / 修改 / 驳回 |
| `POST /v1/pipelines/runs/{id}/to-conversation` | 以引用方式带进与某 Bot 的会话（新建或指定） |
| `GET/POST/PATCH /v1/taste/rules` | 用户品味规则 |
| `GET /v1/taste/examples`、`DELETE /v1/taste/examples/{id}` | 用户样例 |
| 管理：`/admin/v1/pipelines/recipes`、`/admin/v1/taste/*`、`/admin/v1/pipelines/evals` | 发布配方、提升品味、跑评估 |

领域专用的提交端点仍在各自规格里（如 `POST /v1/learning/books`、`POST /v1/papers/{id}/translate`），由领域服务内部调用工序引擎。

## 4. 外置 AI 与会话

1. **工作面群聊**：每个工作面一个默认群聊，成员 = 工作面 Bot（m35 `workspace_bots`）。首条消息自动建群（已实现）。
2. **临时线程（问一句）**：
   - `conversations.kind` 增加 `quick`；不出现在会话列表与侧栏「最近会话」；只对创建者可见。
   - 上下文：创建时附带「助手能看到」的对象引用（当前面板、选区、论文块、学习句子），以 `refs` 保存。
   - 7 天无活动自动删除（墓碑 30 天）；`POST /v1/conversations/{id}/keep` 转为普通 `direct` 会话（保留消息）。
   - 小墨「问一句」小窗、学习阅读器「问」、论文选区「问」都用它。
3. **事件升级**：确定性规则判断需要人或 Bot 判断时（实验报错未分类、例程停点异常），生成事件包发到对应项目群聊并 @负责 Bot（m32 §4.15.6）。
4. **Bot 调用内置工序**：工具 `pipeline.run(recipe_key, subject, input)`，权限按配方声明的动作类别判定；Bot 不能绕过配方直接写领域表。

## 5. 前端架构（Claude 负责）

### 5.1 目录

```
clients/web/src/
  workspaces/
    shared/        外壳：工作面切换、左栏、右侧群聊、小墨、顶栏、运行记录（进行中）、临时线程小窗
    research/      paper、readnotes、kb、draft、exprec、code、queue、exp、base、report 面板
    learning/      shelf、book（阅读器）、exam、forge、kmap 面板
    daily/         cal、goals、todo、inbox、vault、routines、ops（设备代办）、dreport 面板
  api/
    <domain>.ts    每个领域一个类型化客户端（由 OpenAPI 生成的 schema.ts 派生），查询键与失效规则集中定义
  mocks/
    <domain>.ts    契约假数据（与 OpenAPI 示例一致），后端未上线时按开关启用
```

- 现有 `features/surfaces/*`、`features/learning/*` 按面板迁到 `workspaces/*`，迁移过程中外观不变（0006 §0.2 冻结规则）。
- 学习面的 `learning.html` 沙箱与研究面的 `workbench.html` 沙箱逐步替换为 React 组件；替换完成前沙箱只读正式接口，不再写 record 大块数据。
- 面板 id 用 0006 §2.1 的专用 id。

### 5.2 契约优先的开发方式

1. Claude 为每个工作项先写 **OpenAPI 片段**（路径、请求响应 Schema、错误码、示例），放在 `docs/api/<domain>.yaml`，合入后生成 `clients/web/src/api/schema.ts`。
2. Claude 按契约做前端，并在 `mocks/<domain>.ts` 提供与示例一致的假数据；开关 `localStorage['mantle:mock:<domain>']` 或构建变量启用，便于在后端上线前完成界面。
3. GPT 按同一 OpenAPI 实现后端；CI 的 Schemathesis 校验后端与契约一致，前端测试校验假数据与契约一致。
4. 后端上线后关闭对应假数据开关；界面不需要改。

### 5.3 前端约定

- 数据只经 `api/<domain>.ts`；组件不直接调用 `api.GET`。
- 每个面板三态：加载（`Loading` 骨架）、空（原型里的空状态文案与按钮）、错误（可重试）。
- 内置工序的运行用统一组件 `RunStatus`（进度、费用、步骤、取消、转到对话、采纳 / 驳回），出现在结果旁和「进行中」。
- 动效、颜色、间距沿用现有 tokens；新增样式先在原型里有对应。

## 6. 分工与流程

| 阶段 | Claude | GPT |
| --- | --- | --- |
| 需求对齐 | 逐工作面对照原型列功能清单，与所有者确认 | — |
| 设计 | 规格（m31–m35、本文件）、OpenAPI 片段、配方清单与 Schema | 评审规格中的数据库与迁移可行性 |
| 前端 | 面板组件、数据层、假数据、前端测试 | — |
| 后端 | — | 包、迁移、仓储、服务、路由、作业、工序引擎、契约测试 |
| 验收 | 关掉假数据，用线上测试账号对照原型与基线截图 | 修复契约不符 |

每个工作项的交付顺序：OpenAPI 片段（Claude）→ 前端接假数据（Claude）→ 后端实现（GPT）→ 切换真数据并部署（Claude 复核）。

## 7. 对现有规格的修订

- **m31**：生成工坊的「执行者」默认全部为内置工序（`learning.collect / outline / write / visual / check / voice`）；「省钱 / 均衡 / 质量」预设改为同一配方下的**模型档案**选择（由内置配方决定可选档案），不再在不同 Bot 之间切换。外置代理只作为高级选项用于 `visual`（代码模块），且产出必须通过 `learning.check` 与组件 Schema 校验。m31a §5.2 的执行者结构保留 `{"kind": "builtin", "recipe": "learning.write", "profile": "quality"}`，其余种类标为高级。
- **m33**：`research.paper.parse / translate / highlights` 归入内置工序；「研究伙伴已读」改为「内置阅读重点已生成」，研究伙伴 Bot 读取的是工序产出的重点。
- **m34**：例程中的 `filter` 与 `generate` 步骤默认用内置配方（`daily.digest.filter`、`daily.report.write`、`daily.doc.generate`）；`executor` 字段只在设备操作步骤指向外置代理。「一句话创建」改为 `daily.routine.draft` 内置工序 + 表单确认。
- **m35**：设置新增「品味」页：用户规则、候选规则、样例；管理员页新增配方与全局品味。
- **路线图**：新增「PL 内置工序」轨道（PL-01 引擎与运行、PL-02 品味与反馈、PL-03 评估与发布、PL-04 临时线程），迁移 0080–0081。

## 8. 待所有者确认的问题

1. 内置工序默认用哪些模型（按配方给档案）：例如解析兜底与抽取用便宜模型，写作与审校用质量模型。是否接受按配方固定档案、只在设置里给「质量 / 均衡 / 省钱」三档？
2. 全局品味由谁维护：只有所有者，还是允许把其他用户的规则提升为全局（需要用户同意）？
3. 用户的采纳样例能否（匿名后）进入全局样例库？默认建议：不进入，除非用户在设置里明确开启。
4. 临时线程 7 天清理是否合适？
5. 外置代理用于学习图解（代码模块）是否保留？还是图解也完全内置（只用组件描述）？
