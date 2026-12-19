# 0006 三个工作面：保持界面不变，实现后端功能（实施交接）

> **先读 [0007](0007-workspaces-architecture.md)**：内置 AI（工序）与外置 AI 的划分、契约优先流程、前端由 Claude 负责。两者冲突时以 0007 为准。

> 对象：接手开发的代理（GPT / Codex）与人类贡献者。日期：2026-12-19。
> 所有者要求：**线上网址 https://mantle.effaf.me 的界面保持现在的样子（与原型一致），把背后的功能实现出来。**
> 本文件是执行清单；设计细节以模块规格为准：科研 [m32](modules/m32-research-workspace.md) / [m33](modules/m33-paper-reader.md)，学习 [m31](modules/m31-learning-surface.md) / [m31a](modules/m31a-learning-contracts.md)，个人日常 [m34](modules/m34-daily-workspace.md)，跨工作面 [m35](modules/m35-workspaces-settings-memory.md)。迁移编号见 [路线图 §6](../roadmap.md)。

## 0. 起点与硬性规则

### 0.1 代码基线

- **分支 `ui/studio-prototype-align`** = 线上正在运行的前端（`gpt/studio-0052` + 界面对齐修改）。所有工作从它拉分支，命名按 AGENTS.md：`m8/R-xx-…`、`ml/L-xx-…`、`md/D-xx-…`、`mw/W-xx-…`。
- 原型：[`docs/design/prototypes/research-workspace.html`](../design/prototypes/research-workspace.html)（浏览器直接打开），模块源码在 `docs/design/prototypes/src/`，说明见同目录 README。
- 界面基线截图：[`docs/design/baseline/`](../design/baseline/)（1600×1000，测试账号，2026-12-19 线上）。

### 0.2 界面冻结（最重要）

1. **不改外观**：布局、面板 id 与位置、标签栏、左栏结构、右侧助手栏、小墨气泡与小窗、顶栏、颜色与间距都保持现状。只允许三类前端改动：
   - 把组件的数据来源从临时实现（见 §1.2）换成正式接口；
   - 补齐原型里已有、但现在因缺数据而显示空状态的内容（用原型的样式，不自创样式）；
   - 修 bug、补可访问性。
2. 每个 PR 必须附**前后对比截图**（同一账号、同一视口 1600×1000 与 390×844）。除了新数据出现在原有位置外，像素布局不应变化。新增展示内容必须在原型里能找到对应画面，并在 PR 描述里写明原型位置（工作面 → 面板 → 元素）。
3. 原型与现状冲突时，以原型为准，但先在 PR 里说明，不要静默改版。
4. 首屏 gzip 预算现为超标状态（317 KB > 300 KB，继承自 `gpt/studio-0052`）。第一个前端 PR 先把它降回预算内（把 `surfaces/*.html` 沙箱与知识网等改为懒加载），之后不得再超。

### 0.3 后端规则

全部遵守 AGENTS.md §3–§6：租户表 RLS、复合外键、`@tenant_query` + 跨租户用例、SQL 只在 `substrate/<domain>.py`、契约 + fake + 契约测试、Clock / IdSource 注入、迁移可降级并更新 `SCHEMA_HEAD`、口令与秘密不入日志。新功能包：`mantle.research`、`mantle.learning`、`mantle.daily`（见系统设计 §3），加入 import-linter 独立性契约。

**禁止**继续用「把整块 JSON 压缩后塞进一条 `records` 记录」的方式保存业务数据（现状见 §1.2）。新数据一律进各自规格定义的表；旧数据按 §6 迁移。

### 0.4 部署（每个合并的工作项）

1. 后端：按现有 rollout（快照 → 预演 `rehearse.yaml` → `cutover.sh`），迁移在预演中先跑；镜像标签 `studio-00NN`。
2. 前端：构建后把 `dist/assets` 复制进服务器 `/root/mantle-rollout-7901113/web/assets`（保留旧哈希文件），最后替换 `index.html`；先 `tar` 备份 `web/` 到 `snapshots/web-before-<时间>.tgz`。**不要重命名 `web` 目录**（容器是绑定挂载）。
3. 部署后用测试账号对照 `docs/design/baseline/` 截图验收，并在 PR 里贴线上截图。

## 1. 现状盘点

### 1.1 面板映射（前端已有，id 复用通用面板）

| 工作面 | 面板（标签） | 当前面板 id | 组件 | 当前数据来源 |
| --- | --- | --- | --- | --- |
| 科研 | 论文阅读 | `library` | `surfaces/views.tsx` `Paper` | 本地选择 PDF；重点存 `records(type=item, org.mantle.research.reading)` |
| 科研 | 阅读笔记 / 研究库 / 论文草稿 | `documents` / `records` / `overview` | `surfaces/research.tsx` | `records(type=item, org.mantle.research.*)` |
| 科研 | 实验记录 / 代码 | `experiments` / `files` | `surfaces/research.tsx` `ResearchPanel`、`lab.tsx` | `/v1/experiments`（M2 实验表）；假设存 `records(item)` |
| 科研 | 实验队列 / 看板 / 基线 / 周报 | `tasks` / `devices` / `memory` / `usage` | `studio-views.tsx` `Queue`、`research.tsx` | `/v1/tasks`；看板、基线、周报为 `records(item)` 草稿 |
| 学习 | 收纳 / 内容 / 考核中心 / 生成工坊 / 知识网 | `library` / `overview` / `documents` / `tasks` / `records` | `surfaces/shelf.tsx`、`learning/*`、沙箱 `learning/learning.html` | 整个学习状态 gzip 后存一条 `records(item, org.mantle.learning)`，上限 48 KB；课程列表 `records(item, org.mantle.learning.course)` |
| 日常 | 日历 / 目标 / 集合 | `records` / `documents` / `library` | `surfaces/planner.tsx`、`studio-views.tsx` `TodoList` | `records(type=todo)`（日程 = 带 `due` 的待办；目标 = `tags:['goal']`） |
| 日常 | 收件箱 / 待办 | `tasks` / `files` | `surfaces/inbox.tsx` `InboxCaptures`、`TodoList` | 收件箱 = `/v1/notifications`；「放进去」写 todo / note / memory |
| 日常 | 例程 | `overview` | `studio-views.tsx` `Routines` | `/v1/triggers`；一句话创建 = 带提示词开新对话 |
| 共通 | 左栏工作面、Bot 列表、徽标 | — | `surfaces/studio.tsx`、`layouts/navigation.tsx` | `/v1/bots`、`/v1/tasks`、`/v1/triggers` |
| 共通 | 右侧助手栏 | — | `surfaces/studio.tsx`、`views.tsx` `Group` | `/v1/conversations` |
| 共通 | 小墨气泡与小窗 | — | `companion/pet.tsx`、`shortcuts.tsx`、`mini.tsx` | 会话、用量卡片、审批、通知 |
| 共通 | 设置（按工作面） | — | `manage/*` | 现有设置接口；工作面覆盖尚无后端 |

### 1.2 必须替换的临时实现

| 临时实现 | 问题 | 替换为 |
| --- | --- | --- |
| 学习状态整块存一条 record（48 KB 上限） | 无法多端协作、无法查询、超限丢数据、Bot 无法读写 | m31 的 `learn_*` 表与 `/v1/learning/*`（L-01…L-11） |
| 科研草稿 / 假设 / 看板 / 基线存 `records(item)` | 无结构、无链接与审计 | m32 的 0054–0059 表与 `/v1/research/*` |
| 日程 = 带 `due` 的 todo，目标 = 带 tag 的 todo | 无重复规则、无提醒、无里程碑与进度来源 | m34 0072 `daily_events / daily_todos / daily_goals / daily_milestones / daily_key_results` |
| 收件箱 = 系统通知 | 不是 Bot 捕获；无分发规则 | m34 0070 `daily_captures / daily_route_rules` |
| 例程 = 触发器 + 「一句话交给 Bot」 | 无步骤、监督方式、输出 | m34 0073 例程编译到 M5 |
| 面板 id 复用通用 id（`library` 在三处含义不同） | 保存的布局跨工作面混淆 | 注册专用面板 id（§2.1），保留旧 id 的读取兼容 |

## 2. 共通外壳（先做）

### 2.1 专用面板 id（W-00，纯前端，不改外观）

在面板注册表登记专用 id，组件不变，只换注册名；旧布局里的通用 id 按「工作面 + 旧 id」映射到新 id（读取时转换，保存时写新 id）。

| 工作面 | 新 id | 旧 id |
| --- | --- | --- |
| 科研 | `paper`、`readnotes`、`kb`、`draft`、`exprec`、`code`、`queue`、`exp`、`base`、`report` | `library`、`documents`、`records`、`overview`、`experiments`、`files`、`tasks`、`devices`、`memory`、`usage` |
| 学习 | `shelf`、`book`、`exam`、`forge`、`kmap` | `library`、`overview`、`documents`、`tasks`、`records` |
| 日常 | `cal`、`goals`、`vault`、`inbox`、`todo`、`routines` | `records`、`documents`、`library`、`tasks`(收件箱模式)、`files`、`overview` |

验收：旧账号的已保存布局打开后外观不变；新保存的布局只含新 id。

### 2.2 工作面与设置（m35：W-01、W-02、W-03）

| 界面位置 | 现状 | 接口 | 验收 |
| --- | --- | --- | --- |
| 左栏「工作面 3」与「+」 | 前端常量 + 自定义布局 | `GET/POST/PATCH /v1/workspaces` | 新建自定义工作面后刷新仍在；内置三个只能隐藏 |
| 群组 · 科研/学习/日常 的 Bot 列表 | 按 `bots.projects` 推断 | `PUT /v1/workspaces/{id}/bots` | 把 Bot 加进某工作面后在该工作面左栏出现 |
| Bot 名字旁「定时 / 提醒 / 事件」徽标 | 前端按 `/v1/triggers` 计数 | `GET /v1/automation/overview?workspace=` | 与例程、研究自动规则数一致 |
| 设置顶部「全局 / 科研 / 学习 / 个人日常」 | 只切换展示 | `GET /v1/settings/effective?workspace=` | 每行显示「继承自全局 / 本工作面覆盖」 |
| 连接器 | 前端页面已有 | W-04 `/v1/connectors` | 新工具默认停用；映射动作类别后可用 |
| 记忆：共享空间、审计、敏感 | 前端五个页签已有（GPT 0051/0052 已做受保护记忆） | W-06…W-08 | 与 m35 §8 测试一致 |

## 3. 科研工作面

按面板列出：**界面元素 → 后端 → 工作项**。界面已存在的只接数据；「补齐」一栏是原型有、现在空状态的内容。

### 3.1 论文阅读（`paper`）与阅读笔记（`readnotes`）

| 界面元素（原型） | 现状 | 后端 / 接口 | 工作项 |
| --- | --- | --- | --- |
| 打开论文：资料库 / 本地 PDF | 本地文件，不上传 | `POST /v1/papers`（来源：资料库条目、arXiv id、上传）；解析作业 | P-01 |
| 阅读工具行：侧栏 / 翻译 / 重点高亮 / 阅读重点 | 按钮已在，翻译 = 引用到对话 | `POST /v1/papers/{id}/translate`（按块，先估费用）；`/highlights` | P-02、P-03 |
| 补齐：左侧「目录 / 图表 / 阅读重点 / 批注」四页签、A- / A+、正文结构化阅读 | 无 | `GET /v1/papers/{id}/blocks`（结构化块）、`/figures`、`/annotations` | P-01、P-04、P-05 |
| 选中文字 → 问 / 批注 / 引用 | 引用到群聊草稿 | `POST /v1/papers/{id}/annotations`、就地问答 `POST /v1/papers/{id}/ask` | P-05 |
| 研究伙伴已读、重点数 | 无 | `paper_reading_state`（0060） | P-03 |
| 设备 GPU 解析 | 无 | 设备能力 `paper.parse`，让位实验队列 | P-07 |

### 3.2 实验记录（`exprec`）与代码（`code`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 「浏览」想法 / 变体树、想法档案、变体谱系 | 运行列表 + 假设 item | `/v1/research/ideas`、`/variants`、`/links`（0054） | R-01 |
| 运行快照、结束原因、检查点 | M2 实验表 | 0055 运行扩展、SDK 0.3 | R-02 |
| 测试集评测锁 | 无 | 0055 + 审批 | R-03 |
| 代码：文件、提交、diff、被哪些变体引用 | 读设备文件 | `research_repos` + 设备 Git 读取 | R-01、R-09 |

### 3.3 实验队列（`queue`）、看板（`exp`）、基线（`base`）、周报（`report`）、草稿（`draft`）、研究库（`kb`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 队列：运行中（进度环）/ 排队（拖拽）/ 最近完成 | `/v1/tasks` | 0056 队列、派发器、设备执行 | R-05 |
| GPU 状态（小墨「资源」里的 GPU 卡片也用它） | 无 | 0056 设备 GPU 采样 | R-06 |
| 看板：选择看板、基线、自动刷新 | records 草稿 | 0059 看板确定性刷新 | R-09 |
| 基线登记与导出 | records 草稿 | 0057 基线、0059 导出 | R-07、R-09 |
| 周报、论文草稿检查 | records 草稿 | 0059 周报、草稿检查 | R-10 |
| 研究库：领域文档、发现、结论核验、手册 | records 草稿 | 0057、0058 | R-07、R-08 |
| 实验事件、自动处理、错误分类 | 无 | 0069 | R-15…R-17 |

### 3.4 科研外壳

| 界面元素 | 后端 | 工作项 |
| --- | --- | --- |
| 顶栏项目切换器 | `/v1/scopes`（已有） | — |
| 右侧「在项目中开始协作」→ 群聊 | `/v1/conversations`（已有） | — |
| 机器人工具 `research.*` | MCP 与运行时工具 | R-12 |
| 研究动作权限、审计、撤销 | m32 §5 | R-11 |

## 4. 学习工作面

### 4.1 学习收纳（`shelf`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 时间线封面卡片、筛选（面试 / 科研入门 / 兴趣 / 生成中） | 状态 blob | `GET /v1/learning/books`（0062） | L-03 |
| 「学一个新东西」向导 | 前端向导 | `POST /v1/learning/books`（m31a §5.1）→ 生成任务 | L-04 |
| 左栏「今天」：复习到期 / 等你批准 / 生成中 / 章节小测 / 未挂接的点 | blob 内计算 | `GET /v1/learning/today` 聚合 | L-10、L-11、L-02 |
| 左栏「学习空间」、进度环、联系数 | blob | `/v1/learning/spaces`（0061） | L-01 |
| 参考材料 | blob | `/v1/learning/sources` | L-02 |

### 4.2 学习内容（`book`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 合集头（章数、图解数、笔记、定稿、待审） | blob | `/v1/learning/books/{id}` | L-03 |
| 「本合集的图解」SVG 动画卡片 | 内置图解 | `learn_visuals`（0064）、组件渲染器 | L-07 |
| 章节列表、阅读进度、定稿 / 只有大纲 | blob | `learn_chapters`、`learn_sections` | L-03 |
| 阅读器：逐句出处、勾画 / 批注 / 问 / 自己改 / AI 改 / 补充 / 图上标注 | 沙箱 `learning.html` 内 | 0066 `/v1/learning/annotations`、`/edits`、`/additions` | L-05、L-06 |
| 板书与配音 | 浏览器语音 | 0064 `learn_lessons`、`learn_audio` | L-08 |

### 4.3 考核中心（`exam`）、生成工坊（`forge`）、知识网（`kmap`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 10 种题型、3 级提示、章节 / 综合 / 定期考核 | blob 内题目 | 0067 `/v1/learning/questions`、`/sessions`、`/attempts` | L-11 |
| 复习、费曼、面试追问、掌握度 L0–L4 | blob | 0065 | L-10 |
| 生成工坊：分工、执行者（项目 Bot / 外部代理 / 模型 API）、审批、预算、审校问题、协作记录 | 前端演示 | 0063 `learn_jobs / steps / check_issues / job_log`，执行者走 m10 外部代理与 m27 模型 | L-04 |
| 知识网（力导向图）、挂接、冷启动 | blob | 0061 节点与联系、`GET /v1/learning/graph` | L-01、L-02、L-09 |
| 公开站预览 | 无 | 0068 | L-12 |

### 4.4 学习的数据迁移

上线 L-01/L-03 时提供一次性迁移作业：读取每个用户 `records(item, org.mantle.learning)` 的 blob，解码后写入 `learn_*` 表（空间、节点、联系、书、章、节、复习状态），成功后把旧 record 标为 `migrated`（不删除，保留 30 天）。迁移失败的用户继续读旧 blob，界面不变；迁移作业可重入。

## 5. 个人日常工作面

### 5.1 日历（`cal`）、目标（`goals`）、待办（`todo`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 月 / 周视图、分类色（会议 / 截止 / 提醒 / 待办 / 学习 / 生活）、当天列表 | todo 记录 + tag | `daily_events`（rrule、提醒）、`GET /v1/daily/calendar`（合并学习复习与研究截止） | D-05、D-06 |
| 顶栏「下一项 · N 分钟后」 | 当天 todo | 同上 | D-06 |
| 目标卡片、里程碑、关键结果、进度 | todo + tag，无进度 | `daily_goals / milestones / key_results`，`refs` 进度来源 | D-05、D-06 |
| 左栏「目标」进度条 | 只显示完成与否 | 里程碑进度 | D-06 |
| 待办筛选（未完成 / 今天 / 即将 / 已完成） | todo 记录 | `daily_todos` | D-05 |
| ICS 导入导出 | 无 | `/v1/daily/calendar/import`、`calendar.ics` | D-05 |

### 5.2 收件箱（`inbox`）与集合（`vault`）

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 捕获卡片、去向选择、「放进去」、忽略、按类型筛选 | 系统通知 → 写 todo / note / memory | `daily_captures`、`/v1/daily/captures/{id}/accept|dismiss`、`daily.capture` 机器人工具 | D-02 |
| 「捕获规则」 | 打开自动化设置 | `daily_route_rules` | D-02 |
| 集合：自定义字段表、模板（个人档案、联系人、证件…）、私密字段 | 无（标签存在，内容空） | 0071、`reveal` 需二次验证 | D-03 |
| 集合生成文档（简历、个人陈述…） | 无 | `daily_doc_jobs` | D-04 |

收件箱迁移顺序：D-02 上线后，`InboxCaptures` 改读 `/v1/daily/captures`；系统通知回到通知中心（小墨「通知」与 `/inbox`）。卡片外观不变。

### 5.3 例程（`routines`）、设备代办、日报

| 界面元素 | 现状 | 后端 | 工作项 |
| --- | --- | --- | --- |
| 「用一句话创建」 | 交给 Bot 对话 | Bot 调 `daily.routine.draft` → 例程草稿 → 用户确认；或服务端模板匹配 | D-07、D-08 |
| 例程卡片（状态：正常 / 等你确认 / 草稿待确认 / 出错） | 触发器字段 | `daily_routines`、`daily_routine_runs` | D-07 |
| 例程详情：触发、步骤（收集 / 筛选 / 设备操作 / 生成 / 写入 / 等你确认 / 发送）、监督方式、输出 | 触发器详情 | 编译到 0044 / 0045 | D-07、D-08 |
| 设备代办：子步骤、截图时间线、实时画面、暂停 / 接管 / 继续 | 无 | 0074、设备 `takeover.*`、0048 画面 | D-09、D-10 |
| AI 热点简报、日报（含写法学习） | 无 | 0075 | D-11 |
| 左栏「今天」计数、「例程等你」 | 前端计数 | `GET /v1/daily/overview` | D-12 |

## 6. 小墨与右侧助手栏（已对齐，只补数据）

| 界面元素 | 现状 | 补齐 | 工作项 |
| --- | --- | --- | --- |
| 气泡「资源」小窗 | 供应商用量卡片 | GPU 卡片（R-06）、可钉到顶栏 | R-06 |
| 「问一句」小窗 | 与选中 Bot 的单独对话 | 小墨能看到的上下文 = 当前面板（`助手能看到` 芯片同源） | W-02 |
| 「审批」「通知」小窗 | 已接审批与通知 | 例程「等你确认」、设备代办停点也进审批 | D-07、D-09 |
| 右侧群聊首条消息自动建群 | 已实现 | 工作面 Bot 来自 `/v1/workspaces` | W-01 |

## 7. 实施批次

每批内可并行；每个工作项一个 PR，PR 描述包含：工作项编号、规格章节、界面截图对比、偏离说明。

| 批次 | 工作项 | 完成后线上可见的变化（界面不变，数据变真） |
| --- | --- | --- |
| 0 | 首屏预算回到 300 KB 内；W-00 专用面板 id | 无可见变化 |
| 1 | W-01、R-01、L-01、D-01（四个包骨架与契约） | 工作面与 Bot 归属可保存 |
| 2 | L-03 + 学习迁移；D-05；D-02；R-02 | 学习收纳 / 内容来自数据库；日历有重复与提醒；收件箱是 Bot 捕获 |
| 3 | L-04、L-10、L-11；D-03、D-07、D-08；R-05、R-07；W-02、W-03 | 生成工坊真实运行；考核与复习计分；集合与例程可用；队列可派发 |
| 4 | P-01、P-03…P-05；L-06、L-07、L-09；D-06、D-11 | 论文结构化阅读与批注；学习标注、图解、知识网；目标进度；日报 |
| 5 | R-06、R-15…R-17、P-07、D-09、D-10、W-04…W-08、L-08、L-12 | GPU 状态与自动处理；设备代办实时画面；连接器；记忆共享与审计；配音与公开站 |

## 8. 验收清单（每个 PR）

- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run pytest tests/unit`
- [ ] `uv run pytest tests/integration`（含跨租户用例）
- [ ] `clients/web`：`npm run lint && npm run typecheck && npm test && npm run build`（预算通过）
- [ ] 相关 Playwright 用例通过；新增端点有路由测试（认证缺失、权限不足、跨租户、校验失败、成功）
- [ ] 1600×1000 与 390×844 截图与 `docs/design/baseline/` 对比：布局不变，只有数据变化
- [ ] 部署到线上后用测试账号复核，贴线上截图
- [ ] 路线图对应条目状态更新

## 9. 已知问题（接手时注意）

1. 端到端用例在 `gpt/studio-0052` 上就有 23 个失败（命令面板、布局、面板 SDK、引导、助手肖像等），与界面对齐修改无关；批次 0 一并修复或在 PR 中逐个说明。
2. 首屏预算超标（§0.2 第 4 条）。
3. 线上测试账号的 Bot 没有归属科研项目，所以科研左栏没有 Bot；W-01 后由工作面 Bot 决定。
4. 通知标题有英文（「Task completed」），来自后端通知模板，按 i18n 规则补中文。
