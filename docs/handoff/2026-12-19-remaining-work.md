# 交接：剩余开发工作（2026-12-19）

本文件是 `studio/prototype-live` 分支（截至 `02cfc8c`）的交接说明：哪些已经做完、怎么做的、偏离了规格的地方、还剩什么、每一项的设计与验收要求。接手者先读 `AGENTS.md`，再读本文件，然后按 §5 的顺序开发。

> **状态说明**：§2 列出的代码全部已提交到本分支，但**没有运行测试**（所有者要求「先开发完，统一测试」），也**没有部署**（线上停在 studio-0059 / 迁移 0056）。`docs/roadmap.md` 里的状态列尚未同步，以本文件为准；合并后再更新路线图。

## 1. 基本约定（必须遵守，详见 AGENTS.md）

- 分支：继续在 `studio/prototype-live` 上开发，或从它切出 `m<里程碑>/<编号>-<描述>`。推送用 SSH：`git push git@github.com:CkEFFAF/mantle.git <branch>`（HTTPS 远端没有凭据）。
- 分层：`substrate/<domain>_protocol.py`（记录、Protocol、错误）→ `substrate/<domain>.py`（PostgreSQL，SQL 只在这里，全部是固定常量 + `$n` 参数）→ `substrate/<domain>_fakes.py`（行为一致的内存实现）→ `mantle/<package>/*.py`（服务，只依赖契约）→ `gateway/routes/<domain>.py`（路由）。
- 每个新契约模块加进 `pyproject.toml` import-linter 的 `ignore_imports`；新功能包加进四个 contract 列表（`mantle.research` 已加）。
- 租户表：`owner_kind`/`owner_id`、`enable_tenant_rls` + `protect_owner` + `GRANT ... TO mantle_app`、索引以 `owner_id` 开头、复合外键；每个仓储公开方法 `@tenant_query`，并在 `tests/integration/test_tenant_isolation.py` 登记。
- 迁移只追加；每加一个迁移同时改 `mantle/core/roles.py` 的 `SCHEMA_HEAD`、`src/mantle/ops/upgrade.py` 的 `TESTED_TRANSITIONS`、`tests/unit/test_upgrade.py` 的 `PREVIOUS`。
- **下一个迁移编号是 0072。** 规格里写的编号（m32 的 0054–0059/0069、m33 的 0060、m34 的 0074/0075、m35 的 0076–0079）都已被占用或过时，一律顺延，并在 PR 里写明实际编号。
- 时间只用注入的 `Clock`，id 只用注入的 `IdSource`；测试不发网络请求。
- 线上界面冻结：以 `clients/studio`（原型 `docs/design/prototypes/research-workspace.html`）为准，只把数据接到正式后端；有真实数据时替换样例，没有时保留样例作为教程。
- **内置 AI 原则**（`docs/specs/0007`、记忆 builtin-vs-external-ai）：固定工作交给专职 bot，bot 写入一律是建议 / 草稿 / 候选，由用户确认。
- **科研原则（所有者 2026-12-19 明确要求）**：实验中的每一步都必须是确定性的 SDK 调用或 `python -m mantle_sdk …` 命令 / 服务器规则，**不能依赖 Agent 去完成**。bot 只读和提建议。

## 2. 已完成但未测试、未部署

### 2.1 实际迁移编号

| 迁移 | 内容 |
| --- | --- |
| 0053–0056 | 日常（已上线） |
| 0057 | 学习知识网：空间、节点、成员、联系、设置 |
| 0058 | 学习资料 `learn_sources` |
| 0059 | 学习内容：书、章、节、修订、笔记 |
| 0060 | 复习、费曼、面试、证据 |
| 0061 | 考核：题库、会话、作答 |
| 0062 | 标注、修改建议、补充 |
| 0063 | 图解与板书课 |
| 0064 | 公开站 `learn_sites` + `public.mantle_learning_site(text)`（SECURITY DEFINER） |
| 0065 | 科研核心：想法、变体、仓库、链接、编号计数 |
| 0066 | 运行扩展（旁表 `research_runs`） |
| 0067 | 实验事件、项目错误分类规则 |
| 0068 | 发现、论文结论核验、测试集评测、基线 |
| 0069 | 实验队列、`device_gpu_status` |
| 0070 | 研究文档、bot 阅读状态、止损规则 |
| 0071 | 自动处理规则、触发记录、停止请求、队列暂停列 |

### 2.2 学习（L-01–L-12、L-14 后端）

服务在 `src/mantle/learning/`（`web.py`、`sources.py`、`content.py`、`practice.py`、`grading.py`、`exams.py`、`marks.py`、`visuals.py`、`sites.py`），路由在 `gateway/routes/learning*.py`，bot 工具在 `runtime/learning_tools.py`。前端只接了知识图谱（`clients/studio/src/live.js` 的 LEARN 段）。

### 2.3 科研（R-01–R-08、R-15–R-17 后端 + SDK 0.3）

| 项 | 服务 | 路由 |
| --- | --- | --- |
| R-01 想法 / 变体 / 链接 / `/resolve` | `research/archive.py` | `routes/research.py` |
| R-02 运行扩展 | `research/runs.py` | `routes/research_runs.py` |
| R-15 事件、错误分类、指纹、完成汇总 | `research/events.py` | `routes/research_events.py` |
| R-07 / R-03 发现、核验、基线、测试集锁 | `research/findings.py` | `routes/research_findings.py` |
| R-05 / R-06 队列、派发、GPU | `research/queue.py` | `routes/research_queue.py` |
| R-04 / R-08 止损规则、研究文档、bot 阅读 | `research/rules.py` | `routes/research_rules.py` |
| R-17 自动处理 | `research/auto.py` | `routes/research_auto.py` |

SDK（`packages/mantle-sdk/src/mantle_sdk/`，只用标准库，版本 0.3.0）：
- `_run.py`：`init(scope=, variant=, seed=, split=, snapshot=, stop_rules=, goal=)`；`run.stage / expect / event / checkpoint / finish(status="stopped", reason=, note=)`。声明式 `expect(metric, at_step=, op=, ref="parent"|"baseline:B-02", value=, margin=)` 在 `log` 到达该步时核验；非有限值自动发事件；未捕获异常发 `exp.run.error`。
- `_research.py`：快照（配置脱敏、Python/torch/CUDA/cuDNN/驱动、依赖包哈希、按 `CUDA_VISIBLE_DEVICES` 过滤的 GPU、git、数据划分哈希）、事件发送与离线文件缓存、UUIDv7。
- `_rules.py`：四种止损规则本地判断，命中后以 `stopped_by_rule` 结束并抛 `StopRequested`。
- `_client.py`：`connect()` 返回的客户端覆盖想法、变体、运行、事件、发现、核验、基线（复现基线只传运行 / 评测 id）、链接、队列、GPU、测试集评测。
- `_testeval.py`：`with mantle.test_eval(...) as ev: ev.record(metrics)`，等待浏览器批准。
- `_supervise.py`：`python -m mantle_sdk run -- <命令>` 监管进程（启动、退出码与信号、OOM、卡住），不上报命令行与环境。
- `_worker.py`：`python -m mantle_sdk queue worker --device <id>` 设备端 worker（GPU 采样与阈值上报、领取、启动、确认）。
- `_cli.py`：`queue / test-eval / idea / variant / finding / claim / baseline / run / link / error-class / snapshot --print`。

### 2.4 与规格的偏离（都选了更保守的方案，PR 中需说明并更新规格）

1. **运行扩展用旁表** `research_runs`，没有给 `experiments` 加列：旧 SDK 与实验存储完全不受影响。关联变体的运行 `DELETE /v1/experiments/{id}` 返回 409，`details.reason=linked_run`（错误码用 `state_conflict`，没有新增枚举）。
2. **队列派发改为设备拉取**：设备 worker 上报 GPU、`POST /queue/claim` 领取（租约 10 分钟，过期转 `failed_to_start`，不自动重试）。只有本账号自己的设备能领取（不支持 `compute.job` 共享设备）。没有使用设备作业通道 0050。
3. **测试集评测审批**记在评测记录本身（`requested → approved/rejected → done`），批准接口要求浏览器会话 + 近期二次验证（`RecentPrincipal`），不复用 `approvals` 表。
4. **自动处理规则不编译为 M5 工作流**，而是在事件入库时由服务器执行确定性引擎（无模型、无表达式求值，条件只支持等值 / 列表）。去重键 `(rule, run|item, kind, fingerprint)`，冷却与每日上限生效；`stop_run` 默认需要批准。`request_test_eval`、`move_item`、`run_script` 未实现（记录为不支持）。
5. **令牌授权**：研究接口用已有的 `experiments.read` / `experiments.write`（浏览器会话同样通过），没有新增 `research.*` 授权；止损规则、自动处理规则的修改，以及停止批准、测试集批准，仍然只允许浏览器会话。
6. **实验事件表没有分区**，保留期通过 `purge`（180 天）实现。
7. 学习 L-13（`knowledge` 记忆）没有做，因为要改记忆子系统的种类约束，归到 W-06 一起做。

## 3. 已知缺口（已做部分里需要补的）

- **契约测试缺失**：科研的 9 个存储（research、research_runs、research_events、research_findings、research_queue、research_rules、research_auto，以及学习的 sites、visuals）只登记了跨租户用例，没有 `tests/integration/test_*_store.py` 契约测试文件（fake + postgres 参数化）。单元测试只有 `tests/unit/test_research_events.py`（分类与指纹）。科研服务和路由都没有单元 / 路由测试。
- **SDK 测试缺失**：快照（临时 git 仓库、伪造 `nvidia-smi`）、脱敏、止损四种规则、声明式核验、测试集流程（批准 / 拒绝 / 超时）、队列 CLI、worker 的 `sample()/changed()`、监管器。
- ✅ 已由 `acc08be` 完成。~~**SDK worker 未拉取停止信号**~~：服务器已有 `GET /v1/research/queue/devices/{id}/signals` 与 `POST /stops/{id}/delivered`，`_worker.py` 需要在每轮循环里取信号，对本 worker 启动的子进程发 SIGTERM，然后回执 `delivered`（`Worker` 需要记录 item → Popen 映射，`supervise` 需要把 Popen 交给调用者）。
- **`escalate_to_bot` 未接 bot**：`Engine` 的 `escalate` 回调为空，触发时记录 `no bot connected`。需要在 `routes/research_auto.py` 的 `build_engine` 里注入：按工作面找到「实验员」bot 与其对话，调用 `routes/daily_tasks.py` 的 `hand_to_bot(...)`，把事件包作为 brief；bot 回复必须是结构化 `{diagnosis, confidence, proposed_actions}`，否则记失败、不重试（m32 §4.15.6）。
- ✅ 已由 `c677563` 完成。~~**通知没有进收件箱**~~：`notify` 只写入触发记录，`GET /v1/research/auto/notifications` 列出。收件箱 `Notice` 需要 task/approval/message 等目标；方案二选一：给 `NoticeSource` 增加研究触发 id（需要迁移与 m22 规格修改），或把通知挂到一个「研究动态」任务上。
- **队列 ETA**（m32 §4.5 最后一条）没做。
- **`research.*` 事件没进 outbox / WebSocket 频道 `research:<scope>`**（m32 §3.3），前端目前只能轮询。
- **研究文档 revision 去抖**：`bump_revision` 已有，但还没有从资料库协同文档更新事件调用它。
- **bench/budgets.json**：反向链接、看板刷新、想法树三个性能预算未加。
- SDK `README.md` 未更新到 0.3。

### 3.1 与 0007 设计未对齐（影响所有 Bot 相关开发，优先处理）

- **专职 Bot 的职能任务没有实现**（0007 §3）。设计：任务 `kind='duty'`、`duty`、`subject`、`input`、`output`；`bot_duties` 关联表保证同一用户同一职能只有一个 Bot；职能任务**无会话**（不写聊天消息，只在「进行中」可见）；输出经 Schema 与确定性检查后由领域服务写回；用户的采纳 / 修改 / 驳回转成该 Bot 的记忆。**现状**：领域交给 Bot 的工作都走 `gateway/routes/daily_tasks.py` 的 `hand_to_bot`，会在对话里发一条可见的用户消息再建任务，与「无会话」不一致；也没有 `bot_duties`。需要新增迁移（任务表加列 + `bot_duties`）、职能注册（`mantle.<domain>.duties`）、把学习的生成 / 出题 / 改写 / 图解调用改成职能任务，保留「转到对话」。
- **专职 Bot 必须可以用本地 Agent（Claude Code / Codex / OpenCode）执行**（0007 §7.1，所有者 2026-12-19 修订）。底层已有：`Bot.runtime = {"kind": "acp", ...}` 与 `runtime/external.py`、设备侧 MCP（M6-02，目前只暴露 6 个通用工具）。**缺的**：
  1. 设备侧 MCP 暴露职能工具 `mantle.learning.*`（复用 `runtime/learning_tools.py` 的注入可调用对象），以后科研 / 日常的职能工具同样暴露；
  2. 这些工具只在职能任务租约内可用，作用域限定到该任务；
  3. 写回走同样的确定性检查，结果都是草稿；
  4. 设备离线时等待，不自动切到模型 API；
  5. 生成向导和书卡上显示「Bot · 执行方式」，可为每个分工选择内置模型档案或本机 Agent。
  验收：用 `sim/` 的假 ACP 代理跑完「大纲 → 写一节 → 审校 → 出题」，产出与 native 路径通过同一组检查；工具在任务外调用被拒；设备离线时任务等待而不产生模型调用。
- **工作面配置对象未建**（W-01）：现在的工作面只隐含在作用域路径 `…/domain:<name>` 里，`WORKSPACE_TOOLS` 靠 Bot 项目路径判断。W-01 建好后改为读工作面配置。

## 4. 剩余工作项与设计要求

每项都先读所列规格；规格与本文件冲突时，以本文件 §1、§2.4 的约定为准。

### 4.1 科研

| 项 | 规格 | 设计要点与验收 |
| --- | --- | --- |
| R-09 看板 / 快照 / 对比表导出 | m32 §2.6、§4.10–4.12 | 新迁移（0072 起）：`research_boards`（定义 jsonb + revision）、`research_snapshots`（表 / 图冻结数据 + 输入哈希 + 版本）。刷新**只计算不调用模型**，同输入同输出；快照记录来源运行与指标的哈希，`/status` 比对后报告过期；导出 LaTeX / Markdown / CSV 为纯函数，用黄金文件测试。SDK 与 CLI 同步加 `board refresh`、`snapshot create/status`、`export table`。 |
| R-10 周报与草稿检查 | m32 §4.13 | 周报按模板从事件、运行结束原因、发现、核验变化、基线生成（确定性，不调模型；需要「文字润色」时只能作为 bot 建议）。草稿检查：引用 `open` 状态发现时警告、引用的快照过期时警告。定时生成可用现有触发器。黄金文件测试 + 断言没有模型调用。 |
| R-11 研究动作权限、审计与撤销 | m32 §5 | 给 bot 写动作加 `action` 字段与权限检查（`research.archive.write`、`research.finding.write`、`research.queue.submit` 等，见 §5.1 表）；锁定动作（测试集评测）写 allow 返回 422；所有写动作写审计（谁、哪条规则 / bot / SDK）；可撤销动作（派生变体、发现状态、标记结果、队列排序）提供 undo，重复撤销被拒。 |
| R-12 bot 工具 `research.*` | m32 §3.4 | 放在 `runtime/research_tools.py`，可调用对象从 gateway 注入（参照 `runtime/learning_tools.py` 与 `WORKSPACE_TOOLS`）。只读工具返回带编号的紧凑 Markdown，SDK 写入的名称与配置标为不可信文本。写工具一律产生建议或草稿（派生变体必须写 `change_summary`；发现必须带证据；`test_eval.request` 永远需要用户批准）。每个写工具有权限拒绝路径测试。同时把 R-17 的 `escalate_to_bot` 接上（§3）。 |
| R-13 科研前端面板 | m32 §6、`docs/specs/0008` | 在 `clients/studio/src/live.js` 把实验记录、研究库、代码、队列（拖拽只改草稿，点「提交到队列」调 `PUT /queue/order`，409 时显示最新队列并保留草稿差异）、看板、基线、草稿、周报、Bot 管理、自动处理（规则列表、开关、试运行、最近触发）、止损规则接到上面的接口。界面冻结，只换数据。e2e：拖拽排序提交、导出复制、全屏与 Esc、窄宽布局。 |
| R-14 m07 改动 | m32 §6、m07 | 标签全屏与右键菜单、小墨通知只显示规则决定要通知的事件（读 `/auto/notifications`）。 |

### 4.2 论文阅读（m33，P-01–P-07）

全部未开始。迁移从当时的下一个编号起（规格写 0060，已占用）。要点：
- P-01 论文与块存储、导入接口、解析作业：LaTeX 源码路线优先，否则服务器 CPU 版面模型；统一后处理与合理性检查；回归集。**解析不得在网关进程里执行用户代码**，用 worker 作业。
- P-07 设备上解析：能力广告 `paper.parse`，按引擎与空闲 GPU 派发，**让位实验队列**（复用 `device_gpu_status` 与队列状态），超时转下一路线。
- P-02 按块翻译，缓存，费用确认（模型调用走 m27 网关与预算）。
- P-03 标注存储、bot 标注作业与确认（bot 标注是候选）。
- P-04 阅读器面板，P-05 编号批注与就地问答，P-06 阅读队列与 m32（`claims.paper_id`、链接 `paper`）、m31（学习资料）的衔接。

### 4.3 学习

| 项 | 要点 |
| --- | --- |
| L-05 阅读器 / 课程前端 | 接 `routes/learning_content.py`（书架、书、章节、阅读进度、修订、笔记）、`learning_marks.py`（标注 / 建议 / 补充）、`learning_visuals.py`（图解与板书）。 |
| L-10 复习 / 费曼 / 面试前端 | 接 `learning_practice.py`（`/review/due`、`/review/{node}`、`/feynman`、`/interviews`、`/mastery`）。 |
| L-11 考核中心前端 | 接 `learning_exams.py`；判分在服务器，前端拿不到答案（`public_body`）。 |
| L-14 总览 / 书架前端 | 接 `/overview`；手机端三条流程。 |
| L-12 公开站前端 | 接 `learning_sites.py`（发布 / 撤下需近期二次验证，公开页 `GET /v1/public/learning/{slug}`）。 |
| L-13 knowledge 记忆 | 与 W-06 一起：记忆种类约束加 `knowledge`，编译器提供者、个性化讲解、每日简报。 |
| L-15 与研究 / 论文的衔接 | 学习节点 ↔ 研究对象链接（`research_links` 的 `dst_kind` 需要扩展或在学习侧建链接表），论文 → 学习资料导入。 |

### 4.4 日常剩余

- D-09 / D-10 设备代办与实时画面（m34 §4.5，迁移顺延）：设备端 `takeover.*`、`browser.automate` 能力，停点、截图遮盖、接管；复用 0048 代理会话。
- D-11 简报与日报、写法学习（m34 §2.6、§4.6），日报里加入学习部分（今日复习、到期、考核）。
- D-08 资讯订阅需要联网抓取：必须走设备或 worker，测试用录制回放。
- D-12 今日总览、手机端收件箱与待办。

### 4.5 跨工作面（m35，W-00–W-09）

按 m35 §8 的依赖顺序：W-01 工作面与工作面 bot（`/v1/workspaces`）→ W-02 设置解析 `/v1/settings/effective` → W-03 自动化总览（触发器、例程、**研究自动规则 `research_auto_rules`**）→ W-06 记忆敏感度与可读 bot（含学习 `knowledge`）→ W-07 共享空间 → W-08 记忆访问审计 → W-04/W-05 连接器 → W-09 前端。W-00 专用面板 id 与首屏 300 KB 预算。

## 5. 建议顺序

1. **补测试让 CI 变绿**（不改功能）：`uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run pytest tests/unit`，再跑 `tests/integration`。修复类型与逻辑问题；为 §3 列出的存储补契约测试，为科研服务 / 路由 / SDK 补单元测试。
2. §3.1：职能任务 + 专职 Bot 可用本地 Agent 执行（之后的 R-12、学习前端、P 系列都依赖它）。
3. §3 的其余缺口：`escalate_to_bot` 接 bot、outbox 事件（停止信号与收件箱通知已完成）。
4. R-09 → R-10 → R-11 → R-12（含 escalate）→ R-13 / R-14。
5. 学习前端（L-05、L-10、L-11、L-14、L-12）→ L-15。
6. W-01 → W-02 → W-03 → W-06（含 L-13）→ W-07 → W-08 → W-04/05 → W-09。
7. P-01 → P-07 → P-02 → P-03 → P-04 → P-05 → P-06。
8. 日常 D-09–D-12。
9. 部署（§6），然后交给所有者统一测试。

## 6. 部署方法（线上服务器）

- 线上镜像 `mantle-cloud:studio-0059`（迁移 0056）。部署 0057 起所有迁移：构建 wheel；新镜像 `FROM` 上一个镜像，再把每个新迁移 COPY 到 `/opt/release/migrations/versions/`；先在快照上演练（`rehearse00NN.sh`），再切换（`cutover00NN.sh`），工作目录 `/root/mantle-itest`；线上 postgres 超级用户是 `mantle_admin`。
- 前端：`clients/studio/deploy.sh`（`MANTLE_DEPLOY_HOST` 环境变量指定主机），静态文件绑定挂载 `/root/mantle-rollout-7901113/web` → `/opt/mantle-web`；先复制新 `assets/`，最后替换 `index.html`；不要重命名 `web` 目录。
- 本地环境会杀进程（exit 137/144）：重任务放到服务器上用 nohup 跑并轮询，小步提交。
- 测试账号只通过环境变量 `MANTLE_E2E_USER` / `MANTLE_E2E_PASS` 使用，不写入文件；不要提交 `.env` 与密钥；服务器 root 口令与 GitHub 令牌不得保存。
