# m32 研究工作台：实验档案、研究库、队列与写作

里程碑：M8（新增，见 §8） · 包：`mantle.research`（新功能包）、`packages/mantle-sdk`（Python 库）、`device/`（队列执行与 GPU 采样）、`clients/web`（面板） · 依赖：m01、m02、m04、m07、m08、m12、m19、m24、m25、M7-03 已完成部分（F-03 实验表、比较工具、日志导入） · 交互原型：[`docs/design/prototypes/research-workspace.html`](../../design/prototypes/research-workspace.html)

> **给开发代理**：先读 `AGENTS.md`、路线图、系统设计。本规格覆盖并取代 [Experiments 插件规格](../../mantle/design/experiments-plugin-spec.md) 中「假设、启动、面板」三部分（该文件只读，不要修改），差异见 §0.3。界面、文案、交互以原型为准，原型里的数据都是示例。原型用浏览器直接打开即可，右上「+ 面板」能打开本规格的全部面板。

## 0. 背景与决定

### 0.1 要解决的问题

一个研究项目（例如 3DSSG 场景图预测）里，想法会派生出很多变体，变体又会跑很多次。现在 Mantle 只有扁平的 `experiments` 表（F-03），存在以下缺口：

1. 运行没有归属：看不出哪次运行属于哪个想法的哪个变体，也没有谱系。
2. 运行记录不完整：缺少种子、数据划分、环境、机器与卡、检查点；崩溃、中途停止、结果不佳的运行没有原因。
3. 没有地方沉淀「值得记录的现象、结果、问题」，也没有给 bot 入门用的领域文档和实验手册。
4. 队列、基线、测试集、论文表格都靠手工维护，数字无法追溯到具体运行。
5. bot 能对档案做什么没有细粒度控制，改了什么也不便审查和撤销。

### 0.2 范围

| 包含 | 不包含 |
| --- | --- |
| 想法与变体（谱系）、运行快照与结束原因、测试集评测锁 | 「按快照重跑」按钮 |
| 发现档案、论文结论核验、领域文档与实验手册（资料库文档 + 元数据） | 多种子均值 ± 标准差统计 |
| 实验队列（拖拽排序、提交生效）、派发到 GPU 设备、GPU 占用采样 | 超参数搜索、跨项目排行榜、W&B / MLflow 同步 |
| 基线登记、看板定义与无模型刷新、表格 / 图快照与过期检测、论文对比表导出 | 论文全文编辑器（沿用 M4 协同文档） |
| 周报（模板生成，不调用模型）、论文草稿素材关联 | |
| 研究动作的 bot 权限、审计与撤销、bot 文档阅读状态 | |
| 全部对象之间的链接与反向链接 | |
| `mantle-sdk` 扩展：快照、检查点、结束原因、止损规则、队列、测试集评测 | |

### 0.3 与现有设计的关系

| 现有 | 本规格的处理 |
| --- | --- |
| F-03 `experiments`、`experiment_metrics`（0034），SDK `init/log/summary/finish` | **保留并扩展**。一条 `experiments` 行就是一次「运行」。新增变体外键、快照、发起人、结束原因（§2.3） |
| M7-03 插件规格的 Hypothesis / Experiment 记录类型 | 不再实现为插件记录。Hypothesis → **想法**，规格中的 Experiment → **变体**。理由：需要强约束查询（谱系、队列、唯一性锁）、行级安全和事务；插件宿主（M7-01）尚未完成。插件规格的工具名 `exp_*` 改为 `research.*`（§3.4），`experiments.compare/best/curve` 保留 |
| M7-03 规格的日志摄取、编译器槽位 | 沿用；编译器槽位改为 `research.recent` 与 `research.onboarding` 两个提供者（§4.14） |
| 通用记录 `records` / `record_links`（0019） | 不用于本模块的结构化对象。`research_links` 只在本模块内部使用，跨模块引用（论文记录、资料库条目）通过它的 `dst_kind` 指向外部 id |
| M5 触发器与工作流（0044、0045，m09） | 实验事件注册为可订阅的事件类型；自动处理规则编译为 M5 工作流执行。m09 §4.2 目前只允许直接工具 `records.get`，本规格为研究规则新增一组确定性直接工具（§4.15.5 动作表），它们幂等、只作用于本项目的研究对象、按 `research.*` 动作权限检查；其他有副作用的操作仍走机器人任务与审批 |
| 资料库条目与协同文档（0041d、0041e） | 领域文档、实验手册、论文草稿就是资料库协同文档，本模块只加元数据表（§2.7） |
| 审批（0033、0043）、权限模式（m08，M5-01） | 研究动作映射到现有动作类别，规则增加可选 `action` 字段（§5.1） |
| 动作日志与撤销（0041i，M4-11） | 所有研究写入都写动作日志；bot 审计面板就是按 bot 和研究对象过滤的动作日志（§5.2） |
| 设备作业派发（0050）、加密设备作业（0043a）、能力广告 `compute.job` | 队列派发复用设备作业通道（§4.5） |
| 工作区布局与面板（M4-01） | 新面板通过面板注册表接入（§6） |

## 0.4 迭代由人、文档与 Bot 驱动（2026-12-20 所有者）

科研的迭代与创新主要靠：**所有者 + 研究文档 + 与 Bot 的讨论**（结论沉淀为想法、发现、核验）；Bot **被实验事件唤醒、也给自己设提醒**，循环推进。实验的具体做法——多 seed、扫参、下一步试什么——**由 Bot 按所有者在实验手册里立的规矩去做**，平台不做「种子组 / 扫参」这类策略功能。

平台的职责因此是：
1. **状态可靠**：运行、变体、队列项、事件之间一致（运行状态对账见 §4.1 补充），Bot 读到的就是事实；
2. **能被叫醒**：自动处理规则把事件交给 Bot（§4.15.6）；Bot 能给自己设提醒（「2 小时后看 v3 的结果」「明早汇总三个 seed」），到点以职能任务唤醒，带上当时的上下文；
3. **规矩在文档里**：实验手册（M-0x）写明规矩（例如「任何结论至少 3 个 seed，报均值 ± 标准差」），作为研究文档注入 Bot 上下文（§4.14）；
4. **动作都确定**：Bot 做实验用的仍是 SDK / CLI / 工具（提交队列、派生变体、登记发现…），全部可审计、可撤销。

**落地（2026-12-21 校正，迁移 0091）**：2026-12-21 的一轮实现把闭环改成了「只读 + 待确认草稿」、把自提醒改成「所有者逐条确认、到点只给建议」，与本节冲突，已按本节恢复：
- 本地 Agent Bot 在项目会话里按手册自己执行 SDK 操作，运行结束的回报要求它写分析并决定下一步（§4.18）；
- Bot 自提醒由 Bot 直接设定、立即排期，到点在原会话以普通任务唤醒，带全部工具，可以再设下一次（§4.22）；
- 入门文档与实验手册进入 Bot 上下文：原生 Bot 由编译器提供者 `research.onboarding` / `research.recent` 注入，本地 Agent 用 `python -m mantle_sdk docs onboarding` 读取；两者都记录阅读版本（§4.14）；
- 原生 Bot 的只读工具增加 `research.codebase`（读基准代码库卡片）。

## 1. 术语

| 术语 | 含义 | 标识 |
| --- | --- | --- |
| 想法 idea | 最初的研究想法：是什么、从哪来、结论 | 项目内 slug，如 `edge-pool` |
| 变体 variant | 想法下的一个具体做法，有父变体（谱系） | `想法/变体`，如 `edge-pool/v2` |
| 运行 run | 一次训练或评测，即 `experiments` 表一行 | `r-` + 短 id（显示用） |
| 快照 snapshot | 运行开始时记录的配置、种子、划分哈希、环境、机器与卡、代码、检查点 | 运行的字段 |
| 测试集评测 test eval | 变体在测试集上的唯一一次正式评测 | 每变体一条有效记录 |
| 发现 finding | 值得记录的现象 / 结果 / 问题 / 结论 | `F-01`，项目内编号 |
| 论文结论核验 claim | 论文里的说法与我们复现结果的对照 | `C-01` |
| 基线 baseline | 论文报告或我们复现的对比数值 | `B-01` |
| 快照（表 / 图） | 冻结的对比表或曲线，记录每格来源 | `T-1`、`G-1`，带版本 |
| 看板 board | 由 bot 设计、由服务器确定性刷新的图表定义 | 名称 |
| 研究文档 | 领域文档 `D-`、实验手册 `M-`，资料库协同文档 | `D-01`、`M-04` |
| 链接 / 反向链接 | 任意两个研究对象之间的有向引用 | — |

项目内编号（`F-`、`C-`、`B-`、`T-`、`G-`、`D-`、`M-`）由计数表分配，删除后不复用。

## 2. 数据模型

全部为 `public` 租户表：带 `owner_kind`、`owner_id`，迁移中调用 `enable_tenant_rls` 与 `protect_owner`，索引以 `owner_id` 开头，指向其他租户表的外键用含 `owner_id`（必要时含 `owner_kind`）的复合外键；仓储公开方法用 `@tenant_query` 注册并加入跨租户用例。`scope_id` 为项目作用域路径（`…/project:<name>`），CHECK 前缀同 `records`。可编辑表带 `version int`，写入带 `if_version`。时间 `timestamptz`。主键 UUIDv7。

迁移编号为建议值，需在路线图 §6 登记（0051–0053 已被预留）。

### 2.1 0054 想法、变体、仓库、链接、计数

**`research_ideas`**：`id`、`owner_*`、`scope_id`、`slug`（`[a-z0-9][a-z0-9-]{0,47}`）、`title`（≤120）、`origin`（Markdown，≤8000，最初想法）、`status`（`idea|active|concluded|abandoned`）、`tags text[]`（≤16）、`conclusion`（Markdown，≤8000）、`created_by jsonb`（`{kind: user|bot, id}`）、`version`、`created_at`、`updated_at`。唯一 `(owner_id, scope_id, slug)`。

**`research_variants`**：`id`、`owner_*`、`idea_id`（复合外键）、`parent_id`（可空，复合外键指向同表，必须同一想法）、`slug`（`[a-z0-9][a-z0-9.-]{0,47}`，如 `v2-seed2`）、`title`、`change_summary`（相对父变体改了什么，≤2000）、`config jsonb`（计划配置，≤64 KB）、`code_refs jsonb`（数组，元素见 §2.1.1，≤32）、`status`（`idea|ready|queued|running|done|abandoned`，由服务维护，见 §4.1）、`result_summary`（≤4000）、`key_metric jsonb`（`{name, value, step, run_id}`，展示用）、`created_by`、`version`、时间戳。唯一 `(owner_id, idea_id, slug)`。触发器禁止谱系成环，深度 ≤ 8。

#### 2.1.1 代码引用

```json
{"repo_id": "uuid", "commit": "a3f91c2…（完整 40 位）", "path": "models/gnn.py", "lines": [18, 28], "role": "impl|config|data"}
```

**`research_repos`**：`id`、`owner_*`、`scope_id`、`name`、`device_id`（复合外键，代码所在设备）、`path`（设备上的仓库根，经 m04 路径规则校验）、`remote_url`（可空，只展示）、`version`。代码查看只读、经设备执行（§4.9）。

**`research_links`**：`id`、`owner_*`、`src_kind`、`src_id uuid`、`dst_kind`、`dst_id uuid`（可空）、`dst_key text`（可空，用于非 uuid 目标，如 `repo_id@commit:path`）、`rel`、`origin`（`field|mention|manual`）、`created_by`、`created_at`。CHECK：`dst_id` 与 `dst_key` 恰有一个。唯一 `(owner_id, src_kind, src_id, dst_kind, coalesce(dst_id::text, dst_key), rel)`。索引 `(owner_id, dst_kind, dst_id)`、`(owner_id, dst_kind, dst_key)` 用于反向链接。

- `kind` 取值：`idea`、`variant`、`run`、`finding`、`claim`、`baseline`、`snapshot`、`board`、`report`、`doc`（资料库条目）、`paper`（Papers 记录或资料库 PDF 条目）、`code`、`queue_item`、`message`（会话消息）。
- `rel` 取值：`source`（来源）、`evidence`（证据）、`derived_from`、`uses_code`、`baseline_of`、`resolves`、`embeds`、`mentions`。
- 同属主约束：服务写入前确认 src 与 dst 属于同一属主，否则按不存在处理（404）。

**`research_counters`**：`owner_*`、`scope_id`、`kind`（`F|C|B|T|G|D|M`）、`next int`。主键 `(owner_id, scope_id, kind)`。分配编号时 `SELECT … FOR UPDATE`。

### 2.2 0055 运行扩展与测试集评测

`experiments` 加列（扩展再收缩，旧客户端不受影响）：

| 列 | 类型 | 说明 |
| --- | --- | --- |
| `variant_id` | uuid，可空，复合外键 | 运行所属变体 |
| `queue_item_id` | uuid，可空，复合外键 | 由队列派发时填 |
| `launched_by` | jsonb | `{kind: user|bot, id, via: sdk|queue|import}` |
| `snapshot` | jsonb，≤256 KB | 见 §2.2.1 |
| `end_reason` | text CHECK | `finished`、`failed`、`crashed`、`stopped_by_user`、`stopped_by_rule`、`stopped_by_bot` |
| `end_note` | text ≤2000 | 原因说明，例如止损规则命中详情、OOM 摘要 |
| `outcome` | text CHECK，可空 | `poor`（结果不佳但保留）、`invalid`（数据有误，不参与比较） |
| `outcome_note` | text ≤2000 | |
| `stop_rule_id` | uuid，可空 | 命中的止损规则（§2.6） |

`status` 增加取值 `stopped`。已关联变体的运行**不得**经 `DELETE /v1/experiments/{id}` 硬删除（返回 409 `linked_run`），只能标记 `outcome=invalid`。

#### 2.2.1 快照结构

```json
{
  "config": {"…": "完整配置，扁平或嵌套，≤128 KB"},
  "seed": 1234,
  "data": {"split_name": "3dssg-official", "split_hash": "sha256:…", "hashed_paths": ["data/split_3dssg.py", "…"]},
  "env": {"python": "3.11.9", "torch": "2.4.1", "cuda": "12.4", "cudnn": "9.1", "driver": "550.90", "packages_hash": "sha256:…"},
  "host": {"hostname": "lab-a100", "device_id": "uuid|null", "gpus": [{"index": 0, "name": "A100-SXM4-40GB", "uuid": "GPU-…", "mem_total_mb": 40960}]},
  "git": {"repo_id": "uuid|null", "commit": "…", "branch": "exp/edge-pool-v2", "dirty": false, "diff_sha256": null, "diff_entry_id": null},
  "checkpoints": [{"path": "ckpt/edge-pool-v2/ep34.pt", "step": 34, "kind": "best_val|last|periodic|resume_from", "sha256": "…|null"}],
  "command": "python train.py --cfg configs/edge_pool_v2.yaml",
  "resumed_from": {"run_id": "uuid", "checkpoint": "ckpt/…/ep34.pt"}
}
```

- 配置中键名匹配 `(?i)(token|secret|password|passwd|api[_-]?key|credential)` 的值替换为 `"[redacted]"`；环境变量**不得**整体采集。
- 工作区不干净时，SDK 计算 diff 的 SHA-256；diff ≤ 2 MB 时作为资料库文件上传（`diff_entry_id`），否则只记哈希并在运行详情提示。
- `checkpoints` 可在运行中追加（§7.2 `run.checkpoint()`）。

**`research_test_evals`**：`id`、`owner_*`、`variant_id`、`run_id`（产生检查点的运行）、`checkpoint jsonb`（`{path, step, rule: best_val|last|step_n}`）、`split_hash`、`metrics jsonb`（`{name: number}`）、`requested_by jsonb`、`approval_id`（复合外键 → `approvals`）、`executed_by jsonb`、`executed_at`、`superseded_by uuid`（可空）、`supersede_reason`（重评理由）、`created_at`。部分唯一索引 `(owner_id, variant_id) WHERE superseded_by IS NULL`：每个变体只有一条有效记录。

### 2.3 0056 队列与 GPU 状态

**`research_queues`**：`owner_*`、`scope_id`、`revision bigint`、`backfill bool DEFAULT false`、`allowed_devices uuid[]`。主键 `(owner_id, scope_id)`。

**`research_queue_items`**：`id`、`owner_*`、`scope_id`、`variant_id`、`rank int`（同一队列内连续排列）、`state`（`queued|dispatching|running|done|cancelled|failed_to_start`）、`command`（≤4000）、`workdir`（设备路径）、`resources jsonb`（`{gpus: 1, min_mem_gb: 20, device_id?: uuid}`）、`env jsonb`（只允许白名单键，如 `CUDA_VISIBLE_DEVICES` 由派发器设置，用户只能加 `MANTLE_*` 与显式声明的超参变量，≤32 项，值 ≤512 字符）、`submitted_by jsonb`、`submitted_at`、`started_at`、`device_job_id`、`run_id`、`version`。索引 `(owner_id, scope_id, state, rank)`。

**`device_gpu_status`**（设备属主的表，可被持有该设备 `compute.job` 共享的用户读取）：`owner_*`、`device_id`、`gpu_index`、`name`、`uuid`、`util_pct`、`mem_used_mb`、`mem_total_mb`、`temp_c`、`processes jsonb`（`[{os_user: "lin"|"other", mem_mb, run_id?}]`，不含命令行和进程环境）、`sampled_at`。主键 `(owner_id, device_id, gpu_index)`，每次采样覆盖写，只保留最新值。

### 2.4 0057 发现、论文结论核验、基线

**`research_findings`**：`id`、`owner_*`、`scope_id`、`code`（`F-01`）、`kind`（`phenomenon|result|problem|conclusion`）、`status`（`open|verified|resolved|rejected`）、`title`（≤200）、`body`（Markdown ≤20000，支持 `[[F-03]]`、`[[edge-pool/v2]]`、`[[r-0451]]` 提及语法）、`created_by`、`version`、时间戳。唯一 `(owner_id, scope_id, code)`。

**`research_claims`**：`id`、`owner_*`、`scope_id`、`code`（`C-01`）、`paper_kind`（`record|library`）、`paper_id`、`anchor`（论文中位置，如 `§4.3` 或阅读器锚点 id）、`statement`（≤1000）、`status`（`unverified|consistent|partial|inconsistent`）、`note`（≤4000）、`version`、时间戳。

**`research_baselines`**：`id`、`owner_*`、`scope_id`、`code`（`B-01`）、`method`（≤120）、`source`（`reported|reproduced`）、`split`（≤120）、`eval_set`（`val|test`）、`checkpoint_rule`（`final|best_val|last|step`）、`step int`（可空）、`metrics jsonb`（`{"val/mR@50": 23.99, …}`，键为指标名，允许为空对象表示待填）、`citation`（≤500，reported 时必填）、`run_id`（reproduced 时必填，复合外键）、`test_eval_id`（`eval_set=test` 且 reproduced 时必填）、`registered_by`、`version`、时间戳。

约束：`reproduced` 的数值由服务从 `experiment_metrics`（指定 step）或 `research_test_evals` 读取后写入，用户不能手填；`reported` 由用户填写并必须有出处。

### 2.5 0058 研究文档、bot 阅读、止损规则

**`research_docs`**：`id`、`owner_*`、`scope_id`、`entry_id`（资料库条目，复合外键）、`code`（`D-01` 或 `M-01`）、`kind`（`domain|manual`）、`bot_onboarding bool`、`priority int`（入门包排序）、`revision int`（内容变化时 +1，由协同文档更新事件驱动，30 秒去抖）、`summary`（≤1000，可选，展示与紧凑入门包用）、`version`。

**`research_bot_reads`**：`owner_*`、`bot_id`、`doc_id`、`revision_read`、`read_at`、`run_id`。主键 `(owner_id, bot_id, doc_id)`。机器人运行的上下文包含该文档时 upsert。

**`research_stop_rules`**：`id`、`owner_*`、`scope_id`、`code`（`R1`）、`applies_to jsonb`（`{ideas?: [slug], variants?: ["idea/variant"], derived_only?: bool}`，空为全部）、`rule jsonb`（§4.4 语法）、`enabled bool`、`doc_id`（所属手册，展示用）、`version`、时间戳。实验手册 M-04 的规则表由这张表渲染，正文其余部分仍是协同文档。

### 2.6 0059 看板、快照、周报

**`research_boards`**：`id`、`owner_*`、`scope_id`、`name`、`definition jsonb`（§4.10，≤64 KB）、`baseline_id`（可空）、`designed_by`、`revision int`、`version`。

**`research_snapshots`**：`id`、`owner_*`、`scope_id`、`code`（`T-1`、`G-1`）、`kind`（`table|figure`）、`version_no int`、`spec jsonb`（§4.11）、`cells jsonb`（每格 `{row, col, value, source: {kind: run|baseline|test_eval, id, step, metric}}`）、`series_ref`（figure：资料库中的 CSV 文件）、`created_by`、`created_at`。唯一 `(owner_id, scope_id, code, version_no)`。旧版本不删除。

**`research_reports`**：`id`、`owner_*`、`scope_id`、`period_start`、`period_end`、`template_version`、`body`（Markdown）、`sources jsonb`（生成时引用的对象 id 列表）、`created_at`。唯一 `(owner_id, scope_id, period_start, template_version)`。

论文草稿不单独建表：资料库协同文档 + `research_docs`（`kind=draft`，在 0058 的 CHECK 中加入）+ `research_links(rel=embeds)`。

### 2.7 0069 实验事件与自动处理

**`research_events`**：`id`（UUIDv7，SDK 或监管器生成，唯一）、`owner_*`、`scope_id`、`run_id`（可空，复合外键）、`queue_item_id`（可空）、`device_id`（可空）、`seq`（运行内序号）、`kind`、`source`（`sdk|supervisor|server`）、`err_class`、`fingerprint`（12 位十六进制，可空）、`payload jsonb`（≤ 16 KB，字段按 §4.15.1）、`stderr_ref`（资料库条目，可空）、`created_at`。索引 `(owner_id, run_id, seq)`、`(owner_id, scope_id, fingerprint)`、`(owner_id, scope_id, created_at desc)`。按月分区，保留 180 天（运行结束原因与汇总另存在 `experiments`，不受影响）。

**`research_auto_rules`**：`id`、`owner_*`、`scope_id`、`name`、`template`（内置模板 id，可空）、`trigger jsonb`（事件类型 + 条件表达式）、`actions jsonb`（§4.15.5 动作列表与参数）、`cooldown_s`、`max_per_day`、`enabled`、`workflow_id`（编译出的 M5 工作流，复合外键）、`version`。

**`research_auto_firings`**：`id`、`owner_*`、`rule_id`、`event_id`、`dedupe_key`（唯一）、`outcome`（`done|skipped_cooldown|skipped_limit|needs_approval|failed`）、`actions jsonb`（实际执行的动作与结果）、`workflow_run_id`、`created_at`。

**`research_error_classes`**：内置分类规则以数据文件随版本发布；项目追加的正则存这里：`owner_*`、`scope_id`、`class`、`pattern`、`field`（`exc_type|message|stderr`）、`version`。

**Bot 唤醒预算**沿用 m27 用量与限额，`usage_records` 增加来源标签 `research.escalation`。

## 3. 接口

### 3.1 Python 契约（`substrate/research_protocol.py`）

记录类型：`Idea`、`Variant`、`CodeRef`、`Repo`、`Link`、`RunSnapshot`、`TestEval`、`QueueItem`、`QueueState`、`GpuStatus`、`Finding`、`Claim`、`Baseline`、`ResearchDoc`、`BotRead`、`StopRule`、`Board`、`Snapshot`、`Report`。存储协议按对象拆分为 `IdeaStore`、`QueueStore`、`FindingStore`、`BaselineStore`、`SnapshotStore`、`LinkStore` 等，每个都有 PostgreSQL 实现与 fake。领域错误：`NotFound`、`VersionConflict`、`QueueChanged`、`TestEvalExists`、`LinkedRun`、`LockedAction`、`InvalidRule`、`CrossOwner`。

### 3.2 HTTP 端点（`gateway/routes/research.py`）

前缀 `/v1/research`，作用域参数 `scope`（项目作用域 id）。读取需 `research.read`，写入需 `research.write`，队列写入需 `research.queue`，SDK 令牌另需已有的 `experiments.write`。新增令牌授权 `research.read`、`research.write`、`research.queue`、`research.test_eval`。

| 方法与路径 | 说明 |
| --- | --- |
| `GET /ideas?scope=&q=&status=` | 想法树：想法 + 变体（含状态、关键指标），`q` 匹配标题、slug、来源、改动、结果 |
| `POST /ideas`、`PATCH /ideas/{id}` | 创建、修改（`if_version`） |
| `GET /ideas/{id}` | 想法档案：来源、变体谱系、过程时间线（由链接与运行事件生成）、结论、反向链接 |
| `POST /variants`、`PATCH /variants/{id}` | `parent_id` 可选；派生时默认复制父变体 `config` 与 `code_refs` |
| `GET /variants/{id}` | 变体详情：运行列表（含快照、结束原因）、测试集评测、发现、反向链接 |
| `GET /resolve?ref=edge-pool/v2&scope=` | SDK 用：`想法/变体` → id；不存在返回 404 |
| `POST /runs/{id}/outcome` | 标记 `poor`/`invalid` 与说明 |
| `POST /runs/{id}/stop` | 请求停止运行中的运行（经设备作业发信号），`end_reason=stopped_by_user|stopped_by_bot` |
| `POST /variants/{id}/test-evals` | 申请测试集评测，创建审批；已有有效记录返回 409 `test_eval_exists`，除非带 `supersede_reason` 且通过二次确认 |
| `POST /test-evals/{id}/result` | SDK 回填结果（只允许审批通过且未回填的记录，单次） |
| `GET /queue?scope=` | 队列：`revision`、运行中项、排队项（按 `rank`）、最近完成 |
| `PATCH /queue` | 请求带 `scope`，仅更新给出的 `backfill`、`allowed_devices`。显式空数组解除设备限制。若给出 `revision` 则须与当前版本一致，冲突返回 409 `queue_changed` 和当前版本。 |
| `POST /queue/items` | 提交（变体、命令、工作目录、资源） |
| `PUT /queue/order` | 请求体 `{revision, item_ids: [...]}`，必须恰好是当前全部 `queued` 项的一个排列；`revision` 不一致返回 409 `queue_changed`（附最新排队顺序，只返回 queued 项的 id 和 rank；命令、工作目录、环境和备注不得进入错误响应）；成功后 `revision+1` |
| `GET /queue/room?scope=` | 各设备还剩多少显存、线程、内存 |
| `PATCH /queue/items/{id}` | 修改排队项的资源（§4.5 Q-02） |
| `PATCH /queue/devices/{device_id}` | 一台机器留几张卡给别人（§4.5 Q-04） |
| `DELETE /queue/items/{id}` | 取消排队项（运行中的用 `/runs/{id}/stop`） |
| `GET /gpus?scope=` | 队列允许设备上的最新 GPU 状态 |
| `GET/POST/PATCH /findings`、`/claims`、`/baselines` | 常规增改查；基线 `reproduced` 只接收 `run_id`+`step` 或 `test_eval_id` |
| `GET /links/backlinks?kind=&id=` | 反向链接，按 `src_kind` 分组 |
| `POST /links`、`DELETE /links/{id}` | 手动链接（`origin=manual`）；`field` 与 `mention` 链接由服务维护，不能手动删 |
| `GET /code?ref=` | 代码查看：文件内容与相对父变体提交的 diff（§4.9） |
| `GET/PUT /boards/{id}`、`POST /boards/{id}/refresh` | 刷新只计算，不调用模型（§4.10） |
| `POST /snapshots`、`GET /snapshots/{id}`、`GET /snapshots/{id}/status`、`POST /snapshots/{id}/versions` | 创建、读取、过期检测、生成新版本 |
| `POST /exports/table` | 请求体：行、指标、格式（`latex|markdown|csv`）、选项；返回文本（§4.12） |
| `GET /reports?scope=&period=`、`POST /reports/generate` | 周报 |
| `GET /docs?scope=`、`PATCH /docs/{id}` | 研究文档元数据（正文走资料库协同文档接口） |
| `GET /bots/{bot_id}/knowledge` | bot 读过的文档、修订号、是否过期、上下文预算占用 |
| `GET/PUT /stop-rules` | 止损规则；只允许浏览器会话修改（§5.1） |

错误：跨租户与不存在一律 404；`409 version_conflict|queue_changed|test_eval_exists|linked_run`；`422` 校验失败；`403 step_up_required`。

### 3.3 事件（outbox）

`exp.*`（实验事件，见 §4.15.1）、`research.auto.fired`、`research.idea.changed`、`research.variant.changed`、`research.run.ended`（含 `end_reason`）、`research.queue.changed`（含 `revision`）、`research.queue.dispatched`、`research.test_eval.requested|completed`、`research.finding.changed`、`research.baseline.changed`、`research.snapshot.stale`、`research.doc.revised`、`research.report.ready`。WebSocket 频道 `research:<scope>` 推送这些事件的摘要（只含 id 与类型），前端收到后重取。

当前（0071）事件与业务变更共用一个数据库事务。实验事件只记录事件编号，科研事件只记录对象编号、队列修订号或运行结束原因，不带标题、日志、指标、配置或原始事件包。运行首次结束时按当前用户的变体或队列项确定项目，无法确定时不广播。自动处理在触发记录结算时发出事件。快照过期和周报就绪分别随 R-09、R-10 接入。

订阅和发送时均要求本人会话或对该项目有 `experiments.read` 权限的个人令牌。项目路径必须符合授权路径格式，不允许通配符。事件仅投递到路径完全匹配的 `research:<scope>`，实时与回放均不经通用频道转发。除频道、游标和类型外，帧内只有 `data.id`，队列修订用事件编号作刷新提示。撤权后不再发送排队中的数据。

### 3.4 机器人工具

所有工具返回带对象编号的紧凑 Markdown；结果按 m13 标记来源（SDK 写入的名称、配置为不可信文本）。

| 工具 | 动作（§5.1） | 说明 |
| --- | --- | --- |
| `research.ideas` / `research.idea` / `research.variant` | read | 树、档案、变体详情 |
| `research.search` | read | 跨想法、变体、发现、文档、核验的全文检索 |
| `research.backlinks` | read | |
| `research.cite` | read | 在来源里逐字找到引文后返回记号 `[^s3]`（0112，[0019 §4](../0019-citations.md)）；随科研项目自动可用，设备文件另按 `device.read` 的授权 |
| `research.idea.create` / `research.variant.derive` | `research.archive.write` | 派生变体必须写 `change_summary` |
| `research.finding.add` / `research.finding.update` | `research.finding.write` | 必须至少链接一个变体或运行作为证据；`phenomenon`、`problem` 可以改为正文带核对过的引用（0023 §4）。提议随项目自带 |
| `research.doc.draft` | `research.archive.write` | 起草领域文档或手册（Markdown，≤18,000 字）。随科研项目自动可用；只存为待确认草稿，所有者在研究库或项目群聊里采纳后才建文档并登记（0104）；提交时不因来源再次询问；`POST /v1/research/candidates/{id}/return`（`scope`、`version`、`note`，仅浏览器会话）退回修改 |
| `research.claim.update` | `research.finding.write` | |
| `research.queue.submit` | `research.queue.submit` | |
| `research.queue.reorder` | `research.queue.reorder` | 同 `PUT /queue/order` 语义 |
| `research.run.stop` | `research.run.stop` | 必须给出原因 |
| `research.baseline.register` | `research.baseline.write` | |
| `research.test_eval.request` | `research.test_eval.request` | 永远需要用户批准 |
| `research.board.design` | `research.archive.write` | 修改看板定义，`revision+1` |
| `research.snapshot.create` | `research.archive.write` | |
| `experiments.compare/best/curve` | read | 已有，保留 |

## 4. 行为

### 4.1 状态维护

- 变体 `status`：有运行中的运行 → `running`；否则有排队项 → `queued`；否则有任一 `finished` 运行 → `done`；用户可手动设 `abandoned`；`idea`/`ready` 由用户设。由服务在 `research.run.ended`、`research.queue.changed` 事件中重算。
- 想法 `status` 只由用户或有权限的 bot 修改。
- 过程时间线不存表：按时间合并变体创建、运行开始 / 结束（带原因）、发现创建、测试集评测、手写过程条目（`research_links` 中 `src_kind=idea, rel=mentions` 的带时间备注，或想法正文里的日期列表）。

**运行状态对账（2026-12-20）**：运行可能在研究路径之外结束——旧 SDK 直接改实验状态、日志导入、心跳中断被标为 `crashed`、脚本不用 SDK。服务端在三处补齐：改实验状态时同步结束原因；列出实验 / 读想法树 / 读变体 / 读运行 / 读队列前对账（未结束的运行若实验已结束或失联即补记）；队列 worker 报告进程退出时，若脚本没有结束运行，按「已送达的停止请求 → stopped_by_* / 退出码 0 → finished / 信号 → crashed / 其他 → failed」补记并同步实验状态。队列 worker 在启动进程**之前**先建好运行（关联变体与队列项）并以 `MANTLE_RUN_ID` 传给子进程，SDK 的 `init` 发现它就接上同一个运行；单独使用 `mantle_sdk run --` 时监管器自己建运行、结束时补记。同一运行的事件按发生时间排序（SDK 与监管器各自计数的 seq 只作并列时的次序）；离线缓存按运行分文件。卡住判定同时看 stdout / stderr 与该进程所在 GPU 的利用率（安静但 GPU 在算不算卡住）。

### 4.2 运行登记与结束原因

1. SDK `init(variant="edge-pool/v2")` → `GET /resolve` 得到 `variant_id`；创建运行时一并发送 `snapshot`、`launched_by`。
2. 环境变量 `MANTLE_QUEUE_ITEM` 存在时，服务把运行与排队项关联，排队项转 `running`。
3. 结束：正常退出 `finished`；未捕获异常 `failed`（`end_note` 为异常类型与最后一行消息，不含完整堆栈中的局部变量）；SDK 心跳 10 分钟中断 `crashed`（已有逻辑，补 `end_reason`）；止损 `stopped_by_rule`；用户或 bot 停止 `stopped_by_user|stopped_by_bot`。
4. 设备执行器在进程非零退出且 SDK 未结束运行时，上传 stderr 最后 200 行为资料库文件并把链接写入 `end_note`，与插件规格一致。
5. 失败、崩溃、停止、结果不佳的运行与正常运行一样展示在变体详情中，**不得**被默认过滤掉。

### 4.3 测试集评测锁

1. 申请：用户或 bot 调用 `POST /variants/{id}/test-evals`（指定运行与检查点规则）→ 创建审批（类别 `job.launch`，动作 `research.test_eval.request`）。即使权限模式为 allow 也强制询问用户。
2. 批准后，若提交时附带命令，则作为高优先级排队项派发；否则 SDK 脚本通过 `mantle.test_eval(...)` 取得一次性执行凭证（审批 id + HMAC 令牌，只存哈希）。
3. 结果回填后记录 `executed_by`、`executed_at`、`split_hash`，并发事件；看板、基线、导出只从这里取测试集数字。
4. 重评：必须给 `supersede_reason`、二次确认；旧记录保留并设 `superseded_by`。
5. 并发：两次同时申请，唯一索引保证只有一条成功，另一条返回 409。

### 4.4 止损规则

规则语法（JSON，服务端校验）：

```json
{"op": "below_baseline", "metric": "val/mR@50", "at_step": 15, "baseline": "B-02", "same_step": true}
{"op": "nonfinite", "metric": "train/loss"}
{"op": "no_improve", "metric": "val/mR@50", "patience": 10, "and_below_parent_same_step": true}
{"op": "overfit", "metric": "primary", "patience": 5, "drop": 0, "then": "stop"}   // 服务端判断，见 0024 §4
{"op": "below_value", "metric": "val/mR@50", "at_step": 20, "value": 18.0}
```

- `below_baseline` 只能引用 `reproduced` 基线（需要逐步曲线）；引用 `reported` 返回 422。
- SDK 在 `init` 时取回适用规则（`GET /stop-rules?variant=`），在每次 `log()` 后本地判断；命中后调用 `finish(status="stopped", end_reason="stopped_by_rule", end_note=…, stop_rule_id=…)` 并退出训练循环（抛 `mantle_sdk.StopRequested`，脚本可捕获后保存检查点）。服务端不主动杀进程。
- 规则变化写动作日志；手册 M-04 的规则表实时渲染这张表。

### 4.5 队列与派发

- 排序：`rank` 为 0..n-1 连续整数。`PUT /queue/order` 在一个事务里校验 `revision` 和 id 集合，重写 rank，`revision+1`。前端拖拽只改本地草稿，点「提交到队列」才调用；收到 409 时显示最新队列并保留草稿差异供用户重做。每行有「移到最前」，右键还有「移到最后」；拖到列表上下边缘会自动滚动，拖过首尾即放到最前、最后。只标出用户动过的项和它原来的名次，被挤开的不标；底部一行写移动了几项，不重列整个队列。后台任务保持原名次，不受实验调整影响。
- 派发器（worker 定时作业，每 15 秒，且在 `research.queue.changed`、`research.run.ended`、GPU 状态变化时唤醒）：
  1. 读取允许设备（队列 `allowed_devices`，为空时取用户拥有或被共享 `compute.job` 的设备）上的最新 GPU 状态，空闲判定：无进程或显存占用 < 1 GB 且利用率 < 5% 持续 2 个采样周期。
  2. 严格按 rank 取队首；队首资源不满足时，`backfill=false` 不跳过（默认），`backfill=true` 时可派发后面资源更小的项。
  3. 通过设备作业通道（0050，加密作业 0043a）下发：命令、工作目录、`CUDA_VISIBLE_DEVICES`、`MANTLE_PROJECT`、`MANTLE_VARIANT`、`MANTLE_QUEUE_ITEM`、一次性 SDK 令牌（作用域限定该项目、`experiments.write`，24 小时过期）。
  4. 设备回执失败 → `failed_to_start`，通知用户，排队项留在原位但不再自动重试。
- 预计时间：运行中项按最近 5 个 epoch 的平均耗时 × 剩余 epoch；排队项按前序累计，只作提示。
  - 轮次口径（沿用 0034、0066、0069，无新增迁移）。训练脚本通过 `config.epochs` 提供总轮数，每轮结束写 `epoch_seconds`，`step` 为从 0 开始的轮次。仅取同用户同项目、队列项和变体均匹配的当前运行。最近五轮连续、耗时均为正且总轮数有效时，`GET /queue` 的 `running[].remaining_seconds` 返回向上取整的剩余秒数。普通训练步、命令行和环境变量都不能作为轮次依据。
  - `queued[].wait_seconds` 表示按 rank 串行排在前面的工作量，等于当前运行的剩余秒数加上各前序排队项提交时显式提供的 `estimated_seconds`（可选正整数，最大 2147483647，存入 resources）。0 表示前方无剩余工作量，不保证 GPU 可用。队列暂停、允许回填、并行运行、派发中或缺少前序时长时，相应等待估计为 `null`。显示提示不改变调度。SDK 使用 `client.queue_eta()` 和 `python -m mantle_sdk queue eta`。

- **队列补全（2026-12-27，Q-01，无迁移，客户端 0.4.8）**：
  - 「不跳过」只保护能在这台设备上跑的项。指定了别的设备、仓库没在这台登记、或这台的卡数和显存总量不够的项，不挡后面的项；能跑但在等卡的项照旧保住自己的位置（不限于队首）。
  - `GET /queue` 增加 `held`、`held_reason`、`devices[]`（`online` = worker 三分钟内报过，`gpus`、`free`），排队项的 `waiting`（`held|offline|unplaceable|behind|no_card|soon`），已结束项的 `outcome`（`ok|failed|stopped|lost`）与 `exit_code`。退出码非 0 不再显示为「已完成」。
  - worker 领取时带上自己手里的项 `running`。这台设备上记为运行中、worker 不认识、且分到的卡在确认启动后已连续 6 次采样空闲的项，记为中断并关闭其运行，卡随即可用，提交它的会话照常收到回报。进程脱离 worker 后仍占显存的不动；不用卡的项没有凭据，也不动；旧 worker 不带 `running`，不做判断。
  - 采样超过三分钟不能用于判定失联或派发。更换显卡或采样中断超过三分钟后重新计数。具名的其他用户进程带 `other=true` 时按匿名 `other` 同样预留显存。派发写入时再次核对队列版本、暂停状态和允许设备。同时锁住设备，设备上若有领取时没看到的任务（例如另一个项目的队列刚派的），这次不派，下一轮重新选卡。重新排队时清空旧趋势，趋势回写只接受当前运行编号。
  - `POST /queue/items/{id}/requeue`：已结束、已取消、启动失败的项按原命令排到最后，其他状态 409。页面可取消排队、重新排队、切换「能跑的先跑」（即 `backfill`）。
  - 每台设备只运行一个 worker。`mantle device sdk queue worker … --keep` 记住它，设备重启或 worker 崩溃后由客户端在一分钟内重新拉起；`--no-keep` 取消，不影响正在跑的。

- **放置规则与 Bot 规划（2026-12-27，Q-02，无迁移，客户端 0.4.12）**。所有者定：能单卡就单卡，没有空卡时看能不能塞下，塞得下就共卡；要多少资源由 Bot 自己判断规划，不做设置界面。
  - `resources.mode`：`auto`（不写时的默认）先找空卡独自用，没有空卡再共用一张显存塞得下的卡；`exclusive` 从不共卡（测速度等怕干扰的）；`cpu`（`gpus` 为 0）。每张卡要的显存取 `gpu_mem_gb`，没写时用 `min_mem_gb` 代替，都没写就只能等空卡，跑的时候也不让别人进来。`max_per_card` 是一张卡最多几个，默认 2。`cpus`（线程）和 `ram_gb` 对三种模式都有效。`reason` 是规划的依据，页面悬停可见。
  - 共卡条件：卡上没有不可共用的项；已在卡上的个数取「分到这张卡的项数」与「占 1 GB 以上显存的进程数」中较大者，不由 Mantle 启动的进程也占位；上限取同卡各项中最小的 `max_per_card`。剩余显存 = 总量 − max(实测已用 + 启动不足 5 分钟的项所写显存, 全部已分配项所写显存) − 1 GB。先选个数少的卡，再选剩余多的。
  - CPU 与内存：剩余线程 = 设备线程数 − 已派发和运行中各项所写之和。剩余内存取两者较小：总量减各项所写之和；两分钟内实测的空闲量减启动不足 5 分钟的项所写内存；再留 2 GB。容量来自设备清单，设备不公开 `processor_memory` 时不判断。
  - 避免只能独占的项一直轮不到：`backfill=false` 时照旧按顺序等；`backfill=true` 时，为排在前面、能在这台跑的独占项留出它要的卡数（先空闲、再独占中的、再共用个数最少的），后面可共卡的项不进这些卡。
  - Bot 规划：工具 `research.queue`（读：各设备余量、正在跑的实际占用、排队项与等待原因）和 `research.queue.plan`（改一个排队项的资源，立即生效，位置不变，直到开跑都能再改）。项目里的每个 Bot 都有，权限同自我提醒；不能改顺序、增减实验。本地 Agent 用 `queue room`、`queue edit`、`queue submit` 的同名参数。
  - 何时叫 Bot：排队超过 1 分钟还没写 `gpu_mem_gb`（且不是 `exclusive`、`cpu`）的项，每分钟扫描一次，合并交给项目里「谁来分析」的 Bot，每项只叫一次（`research_automation_work` 的 `look`，键 `plan:<项>`）；任何自动化程度都生效，受唤醒次数和预算限制。实验结束叫醒 Bot 分析时，也请它顺手重新规划还在等的。没有叫到 Bot 时，默认规则照常工作。
  - 接口：`GET /queue/room`；`PATCH /queue/items/{id}`（只改给出的字段，`null` 去掉；位置和 `revision` 不变；已派发 409，不合适的组合 422，跨租户 404）。领取时核对 `version`，不会按改之前的资源启动。
  - `waiting` 增加 `no_memory`（卡上有位置但显存不够）和 `no_host`（CPU 或内存不够）。有项写了 `gpu_mem_gb` 或 `mode=cpu` 时不再给串行等待估计。
  - 共卡的项进程丢失时，要等整张卡空下来才能判定（同 Q-01 的凭据），在此之前仍占一个位置。
  - **在哪台跑是设置，不是默认；空卡叫人（2026-12-28，Q-05，无迁移）**。起因：服务器 2 跑完后空了一个半小时，排队的 6 个都写死在 SSG。所有者定：指定设备只是一种设置，不能再空卡。
    - `resources.workdirs`（设备 → 目录）说明代码在哪些设备上准备好了，最多 16 台；`resources.device_id` 只表示“只在这台跑”。都没写的不限设备（例如固定提交的仓库）。
    - 提交时的 `device_id` + `workdir` 只登记“在这台准备好了”，不再绑定；`only=true` 才绑定。带 `code` 的提交照旧。旧的排队项改动时，原来绑定的设备自动登记为已准备好。
    - 派发时交给设备的 `workdir` 是它自己的目录。不能绑到代码没准备好的设备（422 `device_id`）。
    - 能去几台时，先去有空卡的那台：要共卡才能在本机跑、而别的在线设备有空卡放得下，就让给那台。
    - 页面：排队项上选「自动 / 只在某台」。固定提交的项（`resources.code`）没有目录清单，可选的是登记了该仓库的 GPU 设备，一台都没登记就是全部 GPU 设备（2026-12-28 补）。Bot：`research.queue.plan` 的 `ready_on`+`workdir`、`anywhere`。命令：`queue submit --also 设备=目录 --only`、`queue ready`、`queue edit --anywhere`（随下一版客户端）。
    - 空卡：队列可用的卡（已扣掉留给别人的和别人在用的）连续约 10 分钟没人用，且没有排队项能去，就叫「谁来分析」的 Bot。有实验在等（用户指定了设备的不算）：按顺序把代码和数据同步过去，自检后登记。没有实验在等：挑两三个建议给用户选，不自己加进队列（只对 24 小时内在那台跑过实验的项目）。同一台同一种情况 6 小时内只叫一次；队列暂停时不叫；受唤醒次数和预算限制。
  - 接活程序不是实验（2026-12-28）：Bot 用后台命令启动的 `queue worker` 会一直运行，不列入队列的「运行中」，也不读它日志里的轮次；它是否在线看设备标签（「没在接活」）。对话的后台栏仍列出它，不显示轮次和预计时间。
  - **给别人留卡（2026-12-27，Q-04，迁移 0126）**。所有者定：共用的机器（SSG3090）默认留一张整卡给别人，队列不能把卡全占了。`devices.spare_gpus`（0–16，默认 0）是一台机器留几张，对这个账号所有项目的队列都有效；自己独用的机器不留。
    - 队列最多同时用「卡数 − 留的张数」张。已经用着的先算进去，要共卡就挤在这几张上；其余的卡空着也不派。别人用哪张不影响这个数。
    - 避开别人（所有者 2026-12-27）：设备端把别的系统用户的 GPU 进程报成 `other`，占 256 MB 以上就算这张卡有人在用。这样的卡不算空卡，`exclusive` 和没写显存的项不进；能共卡的项先去没有别人的卡，都有人时才共用，并且除自己要的以外，还要给别人留出 4 GB 或他们现在用量的一半（取大者），塞不下就等。不会因为有人在用就停止排实验，也不会停正在跑的。别人的程序以后涨得比这更多时，队列不会让出已经在跑的卡。
    - 设的时候已经用多了：不停正在跑的，新的只放到其中几张上（先选没有别人的，再选项数多的），其余的等它自己空出来。
    - 需要的卡数超过能用的，显示 `unplaceable`；只因为留卡才没开跑的，`waiting` 为 `spare`。
    - 接口：`PATCH /queue/devices/{device_id}`（`{"spare_gpus": 1}`，权限同队列设置，别人的设备 404）；`GET /queue` 的 `devices[]` 和 `GET /queue/room` 带 `spare_gpus` 和 `others`（有别人在用）；命令 `queue spare N --device ID`。队列顶部每台设备有一个选项「全部可用 / 最多用 N 张 / 不派实验」（所有者 2026-12-27 要求做成设置），改了马上生效；排队顺序有没提交的改动时先锁住。
    - 用 `gpus=0` 再自己写 `CUDA_VISIBLE_DEVICES` 的项，队列看不出它占卡，不受这条约束，不要这样提交。
  - 位置标签（2026-12-27，仅前端）：运行中的项用标签写明服务器和卡。服务器是实底标签，卡是描边标签，两组各 4 种颜色、互不重复，多于 4 个时循环；同一台服务器、同一编号的卡颜色始终相同，CPU 用灰色。排队区的设备列表用同样的服务器颜色。窄面板里标签竖排，不隐藏。
  - 最近完成（2026-12-28，仅前端）：一行一条，实验与 Bot 直接跑的命令合在一起，按完成时间从新到旧；写明结果、设备、用时和完成时间（今天、昨天、月-日，悬停看完整时间）。先显示 8 条，其余展开；「后台任务」里的结束记录用同样的行。
  - 后台任务与失联（2026-12-27，仅前端）：想法带「运维」标签的变体不是实验（读日志、入库、离线分析），队列把它们收进底部一行折叠的「后台任务」，不计入运行中、排队的数量，也不出现在「最近完成」；调整顺序时它们的位置不变。所在设备没在接活时，运行中的项显示「失联」和最后报到的轮次，不写「运行中」，也不给预计剩余时间。`GET /queue` 的 `recent` 里实验和后台任务各取最近 20 条，互不挤占；`devices[]` 带 `name`。
  - **后台任务自动归档（2026-12-29，Q-06，无迁移，客户端不变）**。
    - 带「运维」标签的想法只列最近用过的 100 个变体（`SIDE_LISTED`，按 `updated_at`），排队和运行中的始终在列；更早的算已归档。归档由列表规则得出，不写状态，不删任何记录和运行；同名任务再跑一次就自动回到列表。
    - `GET /research/ideas` 和 `GET /research/ideas/{id}` 的回复带 `archived`（没列出的个数）；`GET /research/ideas?archived=true` 连已归档的一起列。实验记录里「已归档 N 条」点开后才读。
    - 按名字查变体（`resolve`、`[[想法/变体]]`、Bot 建记录）直接按 `slug` 查，已归档的也能查到。以前是在最早的 500 个里找，第 501 个起建得出来却查不到，`job run` 用新标题就报 404。
    - 普通想法的列表仍最多 500 个，超过时留最近改过的。
  - **后台任务工具 `job`（2026-12-27，Q-03，无迁移，客户端 0.4.13）**。给终端里的本地 Agent 会话（Claude Code、Codex 等）用：在别的设备上读日志、跑分析，输出直接返回，不再借实验提交。
    - `mantle device sdk job run "做什么" --device 名称 [--workdir] [--script 本地文件] [--python 解释器] [--limit 30m] [--wait] [--detach] -- 命令或脚本参数`；另有 `job read|stop|list|devices`。标题必填（2–80 字），就是页面上看到的名字；同名任务共用一个变体，挂在带「运维」标签的想法下，没有就建一个。
    - 走同一个队列 worker（`mode=cpu`、`gpus=0`），权限仍是 `experiments.write`，没有新增权限。执行器随任务下发，只需要设备上有 `python3`，设备客户端不必升级。脚本压缩后约 10 kB 以内，更大的先放到设备上。
    - 标准输出是任务输出，退出码是任务的退出码；还没结束时返回 75，任务继续，可用 `job read` 再取。输出和退出码存在运行摘要的 `_job`（末尾约 36 kB），全文在设备的 `~/.cache/mantle-jobs/`（仅本人可读，保留 7 天）。输出会存到 Mantle，不要打印密钥。
    - 默认 30 分钟到时结束，最长 1 天。`job stop` 只能停这类任务，不能停实验（在运行摘要写 `_job_stop`，执行器约 15 秒内看到）。设备没在接活时立即报错，不排队。
    - 提交时不带会话回报，跑完也不叫 Bot 分析：高度自动化的「无人看管的实验」不包括「运维」想法下的运行。Mantle 会话里的 Bot 仍用 `device.run`（`not_experiment`）。
    - **内存（客户端 0.4.14）**：`--ram` 声明最多用多少 GB，默认 2。服务器按它排队（`no_host`）；执行器启动前再看本机可用内存，声明值加余量（总内存的 1/16，最多 2 GB）不够就等，10 分钟仍不够则不启动。运行中整组进程（PSS）超过声明值就结束它。任务的 `oom_score_adj` 设为 1000，机器真的耗尽内存时先结束它而不是训练。起因是 2026-12-27 SSG3090 疑似因多个离线分析并行耗尽内存而失联。
    - **传文件**：`job put 文件… --device --to 目录`、`job get 路径… --device --to 目录`，支持文件夹和通配，一次最多 500 MB，默认不覆盖已有文件（`--force` 才覆盖），不传链接，校验 SHA-256 后才写入，压缩包里的路径不能越出目标目录。设备上需要 Python 3.7 以上。
    - 中转接口 `PUT|POST /queue/items/{id}/parts/{to-device|from-device}/{seq}`（均需 `experiments.write`；只限本人的、正在运行的 `job`，其他项 404，对端没准备好 409）。每段最多 1 MiB，只在服务器内存里停留，每个方向最多积压 4 段、全局 64 MiB，3 分钟没人取就丢弃，不落盘。服务器重启会中断传输，重做即可。
    - **读曲线**：`run metrics 运行ID或想法/变体… --key 'val/*' [--last N] [--json]`，每步一行，多个运行并排；变体取最近一次有指标的运行；不写 `--key` 时列出有哪些指标。

### 4.6 GPU 采样（设备端）

顶栏的 GPU 小窗始终按设备写每张卡的利用率和显存（设备自己的读数）；项目采样只在一台设备都没有读数时代替它，不随队列程序启停换样子（所有者 2026-12-27）。

- 设备客户端每 10 秒执行 `nvidia-smi --query-gpu=index,name,uuid,utilization.gpu,memory.used,memory.total,temperature.gpu --format=csv,noheader,nounits` 与 `--query-compute-apps=gpu_uuid,pid,used_memory`，用 `/proc/<pid>` 取进程属主用户名。
- 属于设备客户端自己派发的进程标注 `run_id`；其他用户进程：设备属主开启「显示其他用户名」时报告 OS 用户名，否则报告 `other`。不得上报命令行、环境变量、工作目录。
- 仅在数值变化超过阈值（利用率 ±5%、显存 ±256 MB、进程集合变化）时上报，最少每 60 秒一次心跳。

### 4.7 链接维护

- 结构字段自动生成 `origin=field` 链接：变体 → 父变体（`derived_from`）、运行 → 变体、基线 → 运行（`baseline_of`）、变体 → 代码（`uses_code`）、发现的证据列表（`evidence`）、草稿嵌入（`embeds`）。
- 正文提及：保存发现、想法、手册、草稿时解析 `[[…]]`，生成 `origin=mention` 链接（先删后建，同一事务）。
- 2026-12-23 起，正文提及和指向其他对象的字段在查看时直接从原文读出，双向显示，写法与接口见 [0019 §3](../0019-citations.md)；`origin=mention` 的行只为兼容保留。
- 反向链接查询按 `dst` 索引一次取回，按 `src_kind` 分组，单组最多 50 条，附总数。

### 4.8 发现与核验

- 发现状态 `open` 的问题在草稿中被引用时，草稿检查器给出警告（§4.13）。
- 「从这里新建想法」：创建想法并加 `source` 链接到该发现。
- 核验状态变化写动作日志；周报列出本周变化的核验。

### 4.9 代码查看

- `GET /code?ref=<repo_id>@<commit>:<path>[&parent=<commit>]`：服务派发只读设备作业，在仓库根执行 `git show <commit>:<path>`，以及 `git diff <parent>..<commit> -- <path>`（parent 默认为父变体的同路径引用的提交）。
- 路径校验：拒绝绝对路径、`..`、非仓库内路径；commit 必须匹配 `[0-9a-f]{7,40}` 并经 `git rev-parse --verify` 确认；单文件 ≤ 1 MB。
- 结果按 `(repo_id, commit, path)` 缓存为资料库对象（提交不可变）。设备离线时显示缓存或「设备离线」。

### 4.10 看板

`definition` 结构：

```json
{"widgets": [
  {"type": "tile", "metric": "val/mR@50", "run": {"variant": "edge-pool/v2", "pick": "latest"}, "delta_vs": "board_baseline"},
  {"type": "line", "metric": "val/mR@50", "runs": [{"variant": "edge-pool/v2"}, {"variant": "edge-pool/v1"}], "baseline_curve": true},
  {"type": "bars", "metric_prefix": "val/R@50/", "keys": ["hanging_on", "supported_by"], "runs": [{"variant": "edge-pool/v2"}]},
  {"type": "table", "rows": [{"baseline": "B-02"}, {"variant": "edge-pool/v2"}], "metrics": ["val/mR@50", "val/tail_mR@50"]}
]}
```

- 刷新：服务按定义读取 `experiment_metrics`（抽稀到每条曲线 ≤ 400 点）和基线，返回渲染数据；**不调用模型**，同一数据同一输出。客户端可设每 5 分钟自动刷新（运行中时）。
- 看板基线可切换；`delta_vs` 用当前基线；基线与运行的 `eval_set`、轮次不一致时返回警告字段，界面显示「不是同轮对比」。
- bot 修改定义走 `research.board.design`，`revision+1`，旧定义保留在动作日志中可撤销。

### 4.11 快照与过期检测

- `spec`：`{rows: [{kind: baseline|variant|run, id, label, pick: latest|step:N|best_val}], metrics: [{key, label, goal: max|min}], eval_set: val|test}`。
- 创建时解析每格来源并冻结数值。`GET /snapshots/{id}/status` 重新解析：数值变化或 `pick=latest` 有更新的 step → 该格过期，返回旧值 / 新值 / 新来源。
- 「更新快照」生成 `version_no+1`，旧版本保留。worker 在 `research.run.ended` 和每小时检查被草稿嵌入的快照，过期时发 `research.snapshot.stale` 通知。

### 4.12 对比表导出

- 输入：行（基线、变体）、指标、格式、选项（最优加粗、次优下划线、小数位、是否附来源注释）。
- LaTeX 使用 booktabs，基线与我们的方法之间加 `\midrule`；未跑完的运行行名加 `$^\dagger$` 并生成脚注；每个数字后可选附 `% r-0451@40` 来源注释（默认开）。
- Markdown 用 `**` 与 `<u>`；CSV 不加格式。
- 警告（随结果返回）：有空值、混用 val/test、reported 与未完成运行混排、不同 checkpoint 规则。
- 导出结果可一键保存为快照 `T-n`。

**R-09 落地约定（迁移 0073）**。沿用 0034 的指标标识符限制，示例里的 `val/mR@50`、`val/R@50/` 在写入和查询时统一用 `val/mR_50`、`val/R_50/`，不自动替换以免混淆两个指标。变体选择按实验创建时间和 ID 降序，`latest` 取每项指标最后一步，`best_val` 只认已记录的检查点，test 只认未被替代的已完成评测。缺失项留空并警告。图快照最多 8 条曲线，每条最多 400 点，直接冻存在单元格内，避免为每次预览创建资料库文件。表最多 40 行、20 列。来源保留结构化对象和可导出的 citation。输入哈希包含种类、定义和有序单元格，更新时以此前版本 ID 校验并发。导出按原始数值的不同名次标注，Markdown 和 CSV 保留输入顺序，LaTeX 稳定地将基线排在前面。选项为 `bold_best`、`underline_second`、`decimals`（0 到 8，默认 2）和 `sources`。草稿嵌入后的定期检查随 R-10 接入。

### 4.13 周报与论文草稿

> 周报由 [0027](../0027-weekly-report.md) 取代：几个 Bot 分工写，模板 v2 不再自动生成。

- 周报模板 v2 固定小节：本周结束的运行（含原因）、正在运行（进度与关键指标 vs 看板基线）、新发现、待解决问题、核验变化、基线变化、下周计划（队列顺序）。按用户时区每周一 08:00 生成（可在设置中改），也可手动生成。**不调用模型**。「发到群聊」以用户身份发送消息。
- 草稿：协同文档中用 `{{table:T-1}}`、`{{figure:G-1}}`、`{{finding:F-03}}`、`{{claim:C-02}}`、`{{variant:edge-pool/v2}}` 嵌入。面板显示每个素材的状态（最新 / 已过期）。「投稿前检查」列出：过期快照、引用的 `open` 发现、`unverified` 或 `inconsistent` 核验、测试集数字不是来自测试集评测记录。
  - **数字的出处**：小数或百分数所在的行有任一嵌入，就算写了出处。表格整张只要一处：写在表内，或写在紧挨着表格的上、下一行文字里（中间最多空一行）。没有出处的表格只报一次。章节编号和 arXiv 编号不算数字。测试集数字不因写了出处而放行。
  - **页面**：同类提醒折成一行并写明处数，展开后列出行号和原文；正文按 Markdown 和公式排版，不再显示源码。

**R-10 落地约定（迁移 0074）**。期间 `this` / `last` 为用户时区的日历周，按周一零时左闭右开。对有科研记录且有效的项目，后台每小时复查，按当地周一 08:00 生成上周报告，重启后补当周漏跑的任务，不覆盖已有同周版本。手动生成仅在时间严格较新时更新并保留 ID。固定时间的自定义设置尚待接入。各组素材最多取 1000 项，每节显示前 100 项，报告上限 1 MiB 和 10000 个来源。运行状态与队列顺序以生成时可见记录为准，不追溯历史排序，不自动发群聊。

`POST /drafts/check` 限 262144 字符、64 个不同引用。未带 `doc_id` 时只读。带编号需额外写权限，以完整稿替换本人同项目协作文档的引用，按检查时的具体版本追踪，不留正文。游离小数、百分比及测试集数值按行提示，最多 100 条行提示。运行结束事件唤醒复查，另有每小时补查；快照过期按版本去重。两类事务事件 `research.report.ready`、`research.snapshot.stale` 只含 ID，走科研频道；不伪装成自动规则触发记录写入收件箱。

### 4.14 bot 入门包与阅读状态

- 协同文档的有效增量与 `library.research_revision` 作业同事务保存。仅绑定了本用户研究档案的条目入队，作业载荷只有条目编号。按用户、条目和 30 秒时间窗合并，执行时在资料库写锁内复核最新更新时间。距离最后一次编辑不足 30 秒时，按最新序列号延后再查。
- 静默 30 秒后，仍可见、尚未覆盖此次编辑的研究档案各递增一次修订号，同事务写入 `research.doc.revised`。重复增量、日志压缩、保存快照、已移入回收站的条目和已处理的旧作业不会再次递增。此内部规则沿用 0070 表及现有用户接口。

- 编译器提供者 `research.onboarding`：会话作用域为研究项目且机器人属于该项目时，按 `priority` 取 `bot_onboarding=true` 的文档。预算不足时用 `summary`，并在追踪中注明「摘要」。提供者 `research.recent` 输出最近变体、运行中队列、开放问题（取代插件规格的 `experiments.recent`）。
- 每次运行把实际放进上下文的文档与修订号写入 `research_bot_reads`。
- 文档 `revision` > `revision_read` 即「需要重读」；「重读」把这些文档标记为下一次运行强制全文加载。
- **实现（0091 同期）**：`research.onboarding` 只在研究域项目的未归档项目会话、且 Bot 是项目与会话成员、读权限为 allow 时生效；按 `priority, code` 取至多 20 份 `bot_onboarding` 文档，放在上下文稳定区（独立 4,000 token 预算）。正文不超过 6,000 字时全文放入，否则用 `summary` 并注明「摘要」，没有摘要时截断并注明。文档的信任级沿用资料库条目（所有者本人写的为可信）。`research.recent` 紧随其后，列想法与状态、队列中的项和基准代码库卡片（不可信）。实际进入上下文的文档按修订号写入 `research_bot_reads`（只在版本变化时写，避免每次运行都写审计）。本地 Agent 用 `GET /v1/research/onboarding?scope=&bot_id=`（`experiments.read`）/ `python -m mantle_sdk docs onboarding` 读取同一批文档，读取即记为已读，`changed` 标出新增或更新的文档。

### 4.15 实验事件与确定性自动处理

**原则**：实验过程中能用程序判断的事（报错分类、阶段指标核验、完成汇总、GPU 接力派发、重试、通知），一律由服务器上的规则按确定逻辑处理，不唤醒 Bot。Bot 只在规则明确要求「需要判断」时被唤醒，并且只拿到一份预先整理好的事件包，而不是整段日志和对话。这样不花 token、结果可复现，也不会因为上下文过长而漏看或编造。

#### 4.15.1 事件从哪里来

| 来源 | 什么时候发 | 不依赖 SDK |
| --- | --- | --- |
| SDK（进程内） | `init`、阶段点（`run.stage`）、阶段核验（`run.expect`）、指标非有限值、未捕获异常、`finish`、自定义事件 | 否 |
| 设备监管器（设备客户端，见 4.15.3） | 进程启动与退出、退出码与信号、显存不足、卡住、stderr 末尾 | 是 |
| 服务器 | 心跳超时、止损规则命中、队列派发与失败、GPU 空闲 / 占用变化、设备离线 | 是 |

**事件目录**（写入 `research_events`，同时作为 m01 事件发出，供 M5 触发器订阅）：

| 类型 | 主要字段 |
| --- | --- |
| `exp.run.started` | 运行、变体、设备、GPU、排队项 |
| `exp.run.stage` | 阶段名（如 `warmup_done`、`epoch_10`）、步、指标快照 |
| `exp.run.check` | 阶段核验结果 `pass|fail`、规则、实际值、比较对象（父变体同步值 / 基线 / 固定值）、差值 |
| `exp.run.error` | 错误类别（4.15.2）、错误指纹、异常类型、首行消息、出错位置（文件:行）、stderr 末尾的资料库链接 |
| `exp.run.nonfinite` | 指标名、步 |
| `exp.run.stalled` | 最后心跳时间、最后一次日志的步、GPU 利用率 |
| `exp.run.stopped` | `end_reason`（规则 / 用户 / Bot）、规则 id |
| `exp.run.finished` | 确定性汇总（4.15.4） |
| `exp.run.best`、`exp.run.plateau`、`exp.run.evaluated`、`exp.run.checkpoint`、`exp.run.artifact`、`exp.run.phase`、`exp.run.resumed`、`exp.run.note`、`exp.run.alert`、`exp.run.attention` | 训练代码用 SDK 说的，见 [0023](../0023-experiment-records.md) §5 |
| `exp.queue.dispatched`、`exp.queue.failed_to_start`、`exp.queue.held` | 排队项、设备、原因 |
| `exp.gpu.freed`、`exp.gpu.busy`、`exp.device.offline` | 设备、GPU 序号 |

- 每个事件有全局唯一 `event_id`（SDK 生成 UUIDv7，服务器去重），按运行内序号有序；SDK 与监管器同时报告同一次退出时，按 `(run_id, kind, 指纹)` 合并为一条。
- 事件正文只含结构化字段与短文本（每个字段有长度上限）；stderr、堆栈全文存资料库，事件里只放链接。日志内容是不可信数据（m13），不进入任何 Bot 的系统提示。

#### 4.15.2 错误分类与指纹（确定性）

- **分类**：按异常类型、消息和退出码匹配内置规则表，得到 `oom`（`CUDA out of memory`、退出码 137 且内核记录 OOM）、`nccl`、`cuda_driver`、`disk_full`、`file_not_found`、`data_error`（数据加载异常）、`nonfinite`、`killed`（SIGTERM/SIGKILL 且非 OOM）、`user_code`（其余 Python 异常）、`unknown`。规则表是版本化的数据文件，用户可以在项目里追加正则。
- **指纹**：`sha256(类别 + 异常类型 + 规范化消息（去掉数字、地址、路径中的用户名）+ 最内层两个用户代码栈帧的「文件:函数」)` 取前 12 位。同一指纹在项目里出现过时，事件自动链接到上一次的运行和发现（如果当时记过发现），界面显示「这个错误第 N 次出现」。

#### 4.15.3 设备监管器

- 队列派发的命令、以及用户用 `python -m mantle_sdk run -- <命令>` 启动的进程，都由设备客户端以子进程监管：记录退出码与信号、stderr 最后 200 行（仅在异常退出时上传）、`/proc` 与 `nvidia-smi` 的进程状态。
- **卡住判定**：心跳仍在但 30 分钟没有新的 `log`，且该进程所在 GPU 利用率持续低于 5%；或进程存活但心跳超过 10 分钟没有（`crashed` 判定沿用 §4.2）。
- 监管器只上报，不自行杀进程；停止由规则动作 `stop_run` 发起（需要的话先审批）。
- 不依赖 SDK：没用 SDK 的训练脚本也能得到启动、退出、报错、卡住事件；配合日志导入（`--follow`）还能得到指标。

#### 4.15.4 完成时的确定性汇总

`exp.run.finished` 由服务器计算，不调用模型：最终与最佳指标（按项目的主指标与方向）、相对父变体同步值和已登记基线的差值、是否超过项目设定的「值得关注」阈值、运行时长、GPU 小时、检查点列表、止损记录、错误次数。这份汇总直接用于通知、看板、周报和事件包。

#### 4.15.5 自动处理规则

**参数覆盖约定（R-17）**：`requeue.halve` 只接受变体 `config.tunable` 字符串数组中明确声明的 ASCII 参数名，且队列项已提供对应的 `HP_<大写参数名>` 十进制整数（至少 2）。例如 `{"tunable":["batch_size"]}` 允许将 `HP_BATCH_SIZE=9` 变为 `4`。减半向下取整，与重排在同一次状态转换保存。条件不满足时不重排、不发成功通知，失败记录不包含环境值。达到重试上限时只执行 `else` 分支。

每个项目有一组规则（实验手册 M-04「自动处理」页渲染、编辑）。规则 = 触发事件 + 条件（M5 受限表达式）+ 一串确定性动作。规则编译为 M5 工作流（m09 §4.2）执行，复用其持久化、幂等键、计时器和审批节点。

**确定性动作**（新增为工作流的直接工具节点，只能在研究规则中使用，均幂等、按 `research.*` 动作权限检查）：

| 动作 | 说明 | 默认是否要审批 |
| --- | --- | --- |
| `notify` | 按模板发到收件箱和通道（设置 › 通知去向），模板只引用事件字段 | 否 |
| `requeue` | 把同一排队项重新放回队列，可带参数覆盖（只能覆盖变体声明为可调的参数，如 `batch_size`）；每个运行最多 N 次（默认 1） | 否 |
| `hold_queue` / `release_queue` | 暂停或恢复派发（如磁盘满、设备离线） | 否 |
| `dispatch_next` | 立即触发派发器（GPU 接力） | 否 |
| `move_item` | 设备离线时把排队项改派到其他允许设备 | 否 |
| `stop_run` | 停止运行（`end_reason=stopped_by_rule`） | 是（可在规则里改为否） |
| `mark_outcome` | 标记 `poor` / `invalid` 并写说明 | 否 |
| `draft_finding` | 生成一条「待确认」发现草稿，内容只用事件字段填模板 | 否 |
| `propose_baseline` | 把运行提为基线候选，等用户确认 | 否 |
| `request_test_eval` | 发起测试集评测申请（§4.3，永远要用户批准） | 是（锁定） |
| `run_script` | 在指定设备上运行项目里登记过的脚本（如评测、导出图表），命令只能从登记表选，不能由事件内容拼接 | 是 |
| `escalate_to_bot` | 唤醒指定 Bot 处理一份事件包（4.15.6） | 否（花费受预算约束） |

**规则的限制**：每条规则有冷却时间、每天最多触发次数、重试上限；同一运行的同类动作不会因重复事件执行两次（幂等键 `(rule_id, run_id, event_kind, 指纹)`；一次运行里可以多次发生的 `exp.run.*` 用事件编号代替 `run_id`）。规则可以「试运行」：用历史事件回放，显示会执行哪些动作而不执行。所有执行写动作日志（谁＝哪条规则），可在实验记录的运行时间线上看到「自动处理做了什么」。

**内置规则模板**（新项目默认开启前四条）：

1. **显存不足**：`exp.run.error where class == "oom"` → `requeue`（`batch_size` 减半，最多 1 次）+ `notify`；第二次仍 OOM → `mark_outcome(invalid)` + `notify`。
2. **瞬时错误**：`class in ["nccl","cuda_driver"]` → 等 2 分钟后 `requeue`，最多 2 次；`disk_full` → `hold_queue` + `notify`。
3. **见过的错误**：指纹在项目中出现过 → `notify`（附上次的运行和发现链接），不唤醒 Bot。
4. **完成**：`exp.run.finished` → `notify`（确定性汇总）；超过「值得关注」阈值时再 `propose_baseline` + `draft_finding`。
5. **阶段核验失败**：`exp.run.check where result == "fail"` → `notify`；用户可选加 `stop_run`。
6. **GPU 接力**：`exp.gpu.freed` 或 `exp.run.finished` → `dispatch_next`；`exp.device.offline` 且有排队项绑定该设备 → `move_item` 到其他允许设备 + `notify`。
7. **卡住**：`exp.run.stalled` → `notify`；30 分钟后仍卡住 → `stop_run`（需审批）。
8. **未知错误**：`class in ["user_code","unknown"]` 且指纹首次出现 → `escalate_to_bot(实验员)`。

#### 4.15.6 需要判断时才唤醒 Bot：事件包

- `escalate_to_bot` 不把日志或对话交给 Bot，而是交一份固定结构的事件包：事件字段、错误类别与指纹、出错位置前后 20 行代码（从运行快照的提交读取）、stderr 最后 50 行、相对父变体的配置差异、最近 3 次同变体运行的结束原因、确定性汇总。整包上限 8k token，超出时按固定顺序截断。
- Bot 的回复必须是结构化结果：`diagnosis`（≤ 300 字）、`confidence`、`proposed_actions`（只能从规则动作表中选，且只能是建议）、可选的修复补丁（以草稿分支提交，经 M6-01 设备代理，永远需要用户审批后才合并或重跑）。非结构化回复记为失败，不重试。
- 去重与预算：同一指纹 1 小时内只唤醒一次；每个项目每天唤醒次数和 token 上限可设（默认 10 次、5 万 token），超出时只通知。
- Bot 的诊断写进运行时间线和发现草稿，标明「Bot 推断，未验证」。
- **与 §0.4 的关系**：事件包诊断是规则触发的一次廉价分诊，输出仍只是结构化建议，不直接执行动作。推进实验的是提交该运行的 Bot：运行结束或没能启动时它在原会话被唤醒（§4.18 回报），能读到这份诊断，再按项目手册决定重跑、修复或停止；没有来源会话的运行（所有者手动提交）只通知。

**0072 落地边界**。浏览器在 `/v1/duties/assignments/research.diagnose` 显式指派实验员。目标必须与事件所属项目完全匹配。只投递已存事件，按本用户职能绑定锁串行核验事件、指纹和滚动预算。同一事件不重放，每次预留 5,000 token（最多 1,024 输出），按 24 小时 10 次、50,000 预留计算，超额只通知。此轮不开放提高限额。预留数不代表供应商实际账单。

诊断仅接受能限制输出并关闭工具的原生模型，职能不具备执行实验、调用脚本或自动应用建议的权限。配置本机 Agent 时拒绝执行诊断，不自动回退。只传分类、来源、次数与数值型退出码、信号，暂不发送原始错误、日志、代码、配置、对话或其他项目的 Bot 记忆。无效输出直接失败。候选保存在职能任务，不自动登记正式发现或补丁。通过 `GET /v1/research/auto/diagnoses?scope=…&run_id=…`、SDK `diagnoses` 或 `python -m mantle_sdk run diagnoses` 取最近 100 条未验证建议。实验员模型输出只允许五种动作名称，服务不会执行。可配置项目预算、专用计费来源和发现面板待接。

#### 4.15.7 界面

- 实验记录的运行详情增加「事件」时间线：每个事件一行（来源、类别、指纹、处理结果），自动处理执行的动作和 Bot 诊断都挂在对应事件下面。
- 实验手册 M-04 改为两页：「止损规则」（§4.4）与「自动处理」（规则列表、开关、试运行、最近触发记录）。
- 左栏「今天」和小墨的「通知」只显示规则决定要通知的事件，不显示所有事件。

### 4.23 界面上的想法、变体与规则删除

- 实验记录面板可新建和编辑想法、派生和编辑变体。只提交改动的字段并携带版本，冲突时表单和草稿保留。「排队」「运行中」由队列写入，界面不提供这两个选项。
- 想法来源是 `rel=source` 的链接，可选本项目可见的论文、发现、研究文档和其他想法。文字与来源分开提交，来源部分失败时明确提示。SDK 登记的来源（`origin=field`）不可在界面移除。
- `DELETE /stop-rules/{id}`、`DELETE /auto/rules/{id}` 接受可选 `version`，不符返回 409。界面总是携带。

## 5. 权限与安全

### 5.1 研究动作

权限规则（M5-01 的 `permission_mode.rules`）增加可选字段 `action`。匹配顺序：设备 → 范围深度 → `action` 精确匹配优先于仅 `class` → 同等具体时拒绝优先。

| `action` | `class` | 锁 | 默认（研究伙伴 / 实验员 / 代码助手） |
| --- | --- | --- | --- |
| `research.archive.write` | `record.write` | | allow / allow / ask |
| `research.finding.write` | `record.write` | | allow / allow / ask |
| `research.queue.submit` | `job.launch` | | deny / ask / deny |
| `research.queue.reorder` | `job.move` | | deny / ask / deny |
| `research.run.stop` | `job.move` | | deny / allow / deny |
| `research.baseline.write` | `record.write` | | ask / ask / deny |
| `research.test_eval.request` | `job.launch` | 最高 `ask` | deny / ask / deny |
| `research.doc.edit` | `files.write` | | ask / deny / deny |
| `research.stop_rule.write` | `record.write` | 最高 `ask` | deny / deny / deny |

- 带锁的动作写入 `allow` 规则时返回 422 `locked_action`；预设 `autopilot_within_limits` 也不能绕过。
- 放宽规则需要浏览器会话、CSRF、近期身份验证（与 m08 一致）。
- 默认值写入角色模板（研究伙伴、实验员、代码助手），用户可按机器人修改。

### 5.2 审计与撤销

- 所有研究写入（用户与 bot）写 `action_log`：`actor`、`action`（上表 `action` 名或用户操作名）、`target`（研究对象 kind:id）、`before`、`after`、`undo`。
- 可撤销：档案字段修改、发现与核验、基线登记、看板定义、文档元数据、链接。不可撤销（`undo` 为空，界面不显示撤销按钮）：队列派发后的运行、停止运行、测试集评测。
- 「Bot 管理 › 审计」= 动作日志按 `actor.kind=bot` 与研究目标过滤；撤销本身也记一条日志。

### 5.3 其他

- 跨租户访问一律 404；链接只能在同一属主内建立。
- 快照脱敏规则见 §2.2.1；diff 文件按资料库权限存储，只有属主可读。
- 其他用户的 GPU 信息只含用户名或 `other` 与显存，不含任务内容。
- 队列提交限速：每用户每分钟 30 次；`PUT /queue/order` 每分钟 60 次。
- 派发给设备的 SDK 令牌只存 HMAC，24 小时过期，作用域限定。

## 6. 界面（clients/web）

面板 id 与原型一致，经面板注册表接入 M4-01 自由布局。每个面板必须支持：标签全屏（Esc 还原）、窄宽两种布局（容器查询，窄时侧栏收为「浏览」按钮）。

| 面板 | 原型位置 | 要点 |
| --- | --- | --- |
| `exprec` 实验记录 | 「实验记录」 | 搜索 + 状态筛选 + 想法/变体树；想法档案（来源、变体谱系表、选中变体详情、过程、结论、反向链接）；变体详情含运行列表（可展开快照、结束原因、检查点）与测试集评测区 |
| `kb` 研究库 | 「研究库」 | 领域文档（bot 入门标记）、发现档案、论文结论核验、实验手册；文档页显示「引用了 / 反向链接」 |
| `code` 代码 | 「代码」 | 文件标签、提交与分支、带行号 diff、被哪些变体引用 |
| `queue` 实验队列 | 「实验队列」 | 运行中（进度环）/ 排队（可拖拽，上下移按钮）/ 最近完成；草稿状态显示「未提交」与提交栏；行点击进入变体 |
| `exp` 实验看板 | 「实验看板」 | 看板选择、基线选择、刷新与自动刷新、让助手改看板、登记运行为基线 |
| `base` 基线登记 | 「基线登记」 | 登记表（勾选导出）、登记表单、导出（格式、指标、加粗/下划线、警告、复制、存为快照） |
| `draft` 论文草稿 | 「论文草稿」 | 章节素材、快照状态、过期差异、投稿前检查 |
| `report` 周报 | 「周报」 | 周期选择、复制 Markdown、发到群聊 |
| `bots` Bot 管理 | 「Bot 管理」 | 权限矩阵（锁、放宽二次确认）、审计（撤销）、知识（阅读状态、重读） |
| 小墨「资源」小窗 | 左下小墨 | GPU 服务器卡片（你的 / 其他用户 / 空闲），点击进入 GPU 详情；GPU 不常驻任何面板 |

链接芯片统一组件：图标 + 编号 + 标题，按类型着色（想法、变体、发现、核验、基线、文档、手册、代码、队列、看板）。

**同一原型中的其他部分**：论文阅读器见 [m33](m33-paper-reader.md)，学习面见 [m31 学习面](m31-learning-surface.md)。属于 m07 的改动另开工作项 R-14：每个标签的全屏按钮与右键菜单（全屏打开、拆分到右侧 / 下方、最大化分组、固定标签、复制面板链接、关闭 / 关闭其他 / 关闭右侧）；小墨助手（左下吉祥物，气泡：问一句、资源、专注、审批、通知、更多，资源卡可钉到顶栏）。

## 7. Python 库（`packages/mantle-sdk`）

保持「只用标准库」。版本升到 0.3，旧调用全部兼容。

### 7.1 运行与快照

```python
import mantle_sdk as mantle

run = mantle.init(
    project="3dssg",
    name="edge-pool-v2",
    variant="edge-pool/v2",  # 新增：想法/变体；也可来自环境变量 MANTLE_VARIANT
    config=cfg,  # 完整配置，自动脱敏
    seed=1234,  # 新增
    split={
        "name": "3dssg-official",
        "paths": ["data/split_3dssg.py", "data/splits/"],
    },  # 新增：计算哈希
    snapshot=True,  # 新增，默认 True：采集 env/host/git
)
run.checkpoint("ckpt/edge-pool-v2/ep34.pt", step=34, kind="best_val")  # 新增，可多次调用
run.finish()  # 原有
```

- 采集：Python 版本（`platform`）；PyTorch / CUDA / cuDNN 版本：`importlib.util.find_spec("torch")` 存在时才导入，失败不报错；驱动与 GPU：`nvidia-smi` 子进程（超时 3 秒），按 `CUDA_VISIBLE_DEVICES` 映射；`packages_hash`：对 `importlib.metadata.distributions()` 的「名称==版本」排序后取 SHA-256；git：`git rev-parse HEAD`、`git rev-parse --abbrev-ref HEAD`、`git status --porcelain`、脏时 `git diff HEAD` 哈希（≤2 MB 时上传）。任何采集失败只记录缺失字段，不影响训练。
- `split.paths` 支持文件与目录，目录按相对路径排序逐文件哈希，≤ 2 GB，超出时只哈希文件名与大小并标注 `approx`。
- `mantle_sdk snapshot --print`：只打印将要上传的快照，便于检查脱敏。

### 7.2 结束原因与止损

```python
try:
    for epoch in range(cfg.epochs):
        ...
        run.log({"val/mR@50": m}, step=epoch)  # 每次 log 后检查止损规则
except mantle.StopRequested as stop:  # 命中规则
    save_checkpoint(...)  # 脚本自行收尾
    raise SystemExit(0)  # SDK 已以 stopped_by_rule 结束运行
```

- `init(stop_rules="auto"|"off"|[...])`：默认从服务端取适用规则；`off` 时在快照中记录「止损关闭」。
- `run.finish(status="stopped", reason="stopped_by_user", note="…")`：脚本自行停止时说明原因。
- 未捕获异常 → `failed`，`end_note` 为异常类型与消息首行。

### 7.3 队列

```python
mantle.queue.submit(
    "edge-pool/v3",
    project="3dssg",
    cmd="python train.py --cfg configs/edge_pool_v3.yaml",
    workdir="~/3dssg-research",
    gpus=1,
    min_mem_gb=20,
)
mantle.queue.list(project="3dssg")  # 返回排队与运行中项
mantle.queue.cancel(item_id)
```

CLI：`python -m mantle_sdk queue submit|room|edit|list|cancel`。令牌需 `research.queue`。派发运行时设备注入 `MANTLE_PROJECT`、`MANTLE_VARIANT`、`MANTLE_QUEUE_ITEM`、`MANTLE_TOKEN`，脚本里的 `mantle.init()` 无需改动即可关联。

### 7.4 测试集评测

```python
with mantle.test_eval(
    project="3dssg",
    variant="edge-pool/v1",
    checkpoint="ckpt/edge-pool-v1/best_val.pt",
    step=41,
    rule="best_val",
    wait=True,
    timeout_s=86400,
) as ev:  # 等待用户批准
    metrics = evaluate(model, test_loader)
    ev.record(metrics)  # 单次，重复调用报错
```

未批准、已拒绝、已有有效记录时抛 `mantle.TestEvalRejected`（附原因）。CLI：`python -m mantle_sdk test-eval request|status`。

### 7.5 阶段点、核验与事件

```python
run = mantle.init(project="3dssg", variant="edge-pool/v2", config=cfg, seed=1234)

# 声明阶段核验：在第 15 步时，val/mR@50 不低于父变体同一步的值减 0.5
run.expect("val/mR@50", at_step=15, op=">=", ref="parent", margin=-0.5, name="early_check")
run.expect("train/loss", at_step=5, op="<", value=2.0)

for epoch in range(cfg.epochs):
    ...
    run.log(
        {"val/mR@50": m, "train/loss": l}, step=epoch
    )  # 到达 at_step 时自动核验并发 exp.run.check
    if epoch == cfg.warmup:
        run.stage("warmup_done", step=epoch, metrics={"lr": lr})  # 阶段点：发 exp.run.stage

run.event("data_reloaded", {"shard": 3})  # 自定义事件（类型自动加前缀 exp.custom.）
```

- `expect` 的比较对象：`value`（固定值）、`parent`（父变体最近一次完成运行在同一步的值）、`baseline:B-02`（已登记的复现基线）。核验在 SDK 本地按日志值计算，结果以事件上报，服务器按同样规则复算一次，两者不一致时以服务器为准并标记。
- 事件和指标走同一个后台发送队列，断网时缓存在本地（最多 10 MB），恢复后按序补发。
- 未捕获异常、非有限值、`StopRequested` 都自动发对应事件，脚本无需改动。
- `python -m mantle_sdk run -- python train.py ...`：由设备监管器启动并监管进程（§4.15.3），不改训练脚本也能得到启动、退出、报错、卡住事件。
- 只用标准库的要求不变；指纹计算与错误分类在服务器做，SDK 只上报原始字段。

### 7.6 其他

- `python -m mantle_sdk import … --variant edge-pool/v2`：日志导入也能关联变体。
- 新异常：`StopRequested`、`TestEvalRejected`、`VariantNotFound`。
- 测试：用假传输测试快照采集（临时 git 仓库、伪造 `nvidia-smi` 输出）、脱敏、规则判断（四种 `op`）、测试集流程（批准 / 拒绝 / 超时）、队列 CLI。

## 8. 工作项（建议加入路线图「M8 研究工作台」）

| 编号 | 内容 | 迁移 | 验收 |
| --- | --- | --- | --- |
| R-01 | `mantle.research` 包与 import-linter 规则、想法 / 变体 / 仓库 / 链接 / 计数存储与路由、`/resolve` | 0054 | 契约测试、跨租户用例、谱系成环拒绝、编号并发分配 |
| R-02 | 运行扩展：快照、结束原因、`outcome`、关联运行禁止删除；SDK 0.3 快照与检查点 | 0055 | 旧 SDK 仍可写入；快照脱敏测试 |
| R-03 | 测试集评测锁、审批联动、SDK `test_eval` | 0055 | 并发两次申请只成功一次；拒绝路径 |
| R-04 | 止损规则存储、SDK 判断、手册渲染 | 0058 | 四种规则单元测试；reported 基线被拒 |
| R-05 | 队列存储、排序提交（revision）、派发器、设备执行与回执 | 0056 | 并发排序 409；派发端到端（sim 设备） |
| R-06 | 设备 GPU 采样与 `device_gpu_status`，隐私开关 | 0056 | 不含命令行；共享用户可读、非共享 404 |
| R-07 | 发现、核验、基线；提及解析与反向链接 | 0057 | 反向链接分组；reproduced 基线数值只能来自运行 |
| R-08 | 研究文档元数据、bot 阅读状态、编译器提供者 `research.onboarding`/`research.recent` | 0058 | 修订号去抖；预算不足时用摘要 |
| R-09 | 看板定义与确定性刷新、快照与过期检测、对比表导出 | 0059 | 同输入同输出；过期检测；导出黄金文件测试 |
| R-10 | 周报生成（定时 + 手动）、草稿嵌入与投稿前检查 | 0059 | 模板黄金文件；无模型调用断言 |
| R-11 | 研究动作权限（`action` 字段、锁）、审计视图、撤销 | — | 锁定动作写 allow 返回 422；撤销后再撤销被拒 |
| R-12 | 机器人工具 `research.*` | — | 每个写工具的权限拒绝路径 |
| R-13 | Web 面板：实验记录、研究库、代码、队列、看板、基线、草稿、周报、Bot 管理 | — | e2e：拖拽排序提交、导出复制、全屏与 Esc、窄宽布局 |
| R-14 | m07 改动：标签全屏与右键菜单、小墨 | — | 见 §6 |
| R-15 | 实验事件：`research_events`、SDK `stage`/`expect`/`event` 与离线缓存、服务器复算核验、错误分类与指纹、确定性完成汇总 | 0069 | 分类规则表单元测试（每类至少 2 个真实错误样本）；SDK 与监管器重复事件合并；断网补发顺序 |
| R-16 | 设备监管器：`mantle_sdk run --`、退出码与信号、OOM 判定、卡住判定、stderr 末尾上传 | — | sim 设备上无 SDK 脚本也产生启动 / 报错 / 卡住事件；不上报命令行与环境变量 |
| R-17 | 自动处理规则：规则存储、编译为 M5 工作流、确定性动作节点、内置模板、试运行、幂等与冷却、事件包与 `escalate_to_bot` 结构化回复、唤醒预算 | 0069 | OOM 重排一次后第二次标记无效；同指纹 1 小时只唤醒一次；Bot 非结构化回复被拒；试运行不产生副作用；`stop_run` 默认走审批 |

建议顺序：R-01 → R-02 → R-15 → R-16 → R-07 → R-05/R-06 → R-17 → R-03/R-04 → R-09 → R-11/R-12 → R-08 → R-10 → R-13 → R-14。R-13 可在 R-01、R-02 合并后按面板分批开发。

## 9. 测试与验收

- 每个存储一个契约测试文件（fake 与 PostgreSQL 两种实现）；每个公开仓储方法在 `tests/integration/test_tenant_isolation.py` 加跨租户用例。
- 并发测试：编号分配、队列排序提交、测试集评测唯一、派发器不重复派发同一项。
- 路由测试：认证缺失、权限不足（含锁定动作）、跨租户、校验失败、成功。
- SDK：只用标准库；在无 torch、无 nvidia-smi、非 git 目录下均能运行。
- 端到端（sim 设备）：提交两项 → 拖拽交换 → 提交 → 派发 → 运行 SDK 写指标 → 命中止损规则 → 运行显示「按规则停止」→ 周报列出该运行。
- 端到端（sim 设备，自动处理）：第一项模拟 CUDA OOM → 规则减半 batch 重排 → 重跑完成 → 完成汇总通知 → GPU 空闲后自动派发第二项；第二项抛首次出现的用户代码异常 → 事件包唤醒实验员（假模型）→ 诊断写进时间线；全过程没有其他模型调用（断言网关调用次数为 1）。
- 性能（加入 `bench/budgets.json`）：反向链接查询 p95 < 30 ms（1 万链接）；看板刷新 p95 < 300 ms（8 条曲线 × 5 万点）；想法树（50 想法、500 变体）p95 < 80 ms。

## 10. 待定

1. 是否允许跨项目共享基线登记（例如多个 3DSSG 子项目共用）。默认不允许，按项目隔离。
2. GPU 空闲判定阈值是否按设备可配。默认全局常量。
3. 周报是否需要可编辑模板。v1 固定模板，后续再开放。
4. 论文结论核验与 Papers 插件（M7-03 未完成部分）的记录关系：本规格先支持资料库 PDF 条目，Papers 完成后再加 `paper_kind=record`。

## 11. SDK 0.3 安全边界（基线测试修订）

- 创建实验、运行快照和事件（包括额外字段与离线缓存）均在发送或落盘前递归脱敏。除 §2.2.1 的键名外，还遮盖 Cookie、Authorization、private_key、request_body 等同类键，忽略大小写和连字符或下划线差异。调用者仍不得把秘密写进自由文本。
- 快照的 `command` 只保留入口文件名。位置参数也可能包含秘密，因此不保留参数值。未设置 `CUDA_VISIBLE_DEVICES` 时记录全部有效设备，显式空字符串表示不暴露 GPU。无法取得显存总量的行不进入快照。
- 监管器将子进程的标准错误流转发给本地终端。SDK 自动上报的异常和监管器事件只传结构化信息及匹配到的固定诊断短语，匹配不到时短语为空。原始异常消息和标准错误尾部可能包含请求体与凭据，不写入事件或离线缓存。项目自定义规则不能依赖这些原文。HTTP 失败只报告状态和固定提示，不回显响应正文或传输异常消息。

## 12. 自动处理重放与停止回执（0071）

执行有副作用的规则之前，先按原去重键原子登记一次触发。复用 0071 的结果字段，暂记为 `failed` 和 `[{"interrupted":true}]`，执行后仅原租户可以一次性更新结果。中断时保留此记录供人工核实，不自动重复通知、重排或停止。此约定只保证同一个去重键的动作至多执行一次，不保证外部操作一定成功。

停止请求只能从 requested 转为 approved 或 rejected，只有 approved 可以转为 delivered。无权访问的请求返回 404，同一租户的过期版本或非法转换返回 409。

`Client.queue_signals(device_id)` 和 `python -m mantle_sdk queue signals --device …` 只读。用 `Client.queue_worker(device_id)` 或 `python -m mantle_sdk queue worker --device …` 执行。停止需有可核对的运行中队列项，跨用户、项目或运行不匹配返回 404。重新排队清除上一轮运行、设备和启动时间，上一轮的请求不再下发。只向本机本工作进程创建且仍在运行的子进程发送终止信号（POSIX SIGTERM，Windows TerminateProcess），成功发信号后才允许 worker 回执，不提供单独的回执命令。回执失败在进程内重试，不跨重启保存。界面（2026-12-29）：队列里每个运行中的项有「停止」按钮，确认后调用 `POST /runs/{id}/stop`；停止期间这一行显示「正在停止…」（由 `GET /stops` 判断，刷新后仍在），设备失联时说明要等它恢复连接。未提交的排序草稿不受影响。

## 13. 收件箱（沿用 0041h、0071）

收件箱开启时，完成或待审批的触发记录只要有成功的 notify 或 propose_baseline，就在同一事务中按触发记录编号排入一条通知。投递前复核归属和成功状态，使用固定文案，实验内容留在科研工作面。去重、摘要与投递偏好见 m25。利用现有 JSON 来源字段，无须创建占位任务或修改表结构。

## 14. 科研来源的项目边界（沿用 0068）

- 发现的变体、运行证据和验证集复现基线必须能沿运行、变体、想法追溯到目标项目。评测请求还必须与运行登记的变体一致。同一用户的其他项目也按不可见处理，返回 404。
- 没有科研扩展记录的旧实验只保留原有的测试集评测流程。变体必须属于目标项目，实验的项目名须与该作用域的项目名一致。评测经用户批准、已完成且未被替代后，才能用作复现基线。保存时锁定评测并重新核对来源和数值。已被替代的请求不能再审批或写结果。
- 论文报告基线不得附带复现运行或评测编号。核验的论文来源若是 UUID，按指定的记录或资料库类型核对当前用户和项目，资料库仅接受未删除的非文件夹条目。旧版非 UUID 引文仅作文本保存，不用于读取任何对象。

## 15. 科研工作面新建 Bot 的默认权限（R-11，沿用 0027）

§5.1 的默认矩阵由工作面初始化服务在创建专职 Bot 时应用。全局角色模板按版本缓存，其他工作面和个人 Bot 也会复用这些模板。为保持历史版本含义，初始化只修改本次创建所用的模板副本，保留全局模板及其版本号，无需迁移。

- 仅限科研工作面的研究伙伴（`research-partner`、`research@1`）、实验员（`lab-runner`、`lab@1`）、代码助手（`code-helper`、`coding@1`），且原权限模式必须与 0027 内置值完全一致（`ask_for_risky`，规则为空）。
- 已有 Bot、已配置的权限模式、其他模板版本和用户自行创建的 Bot 保持原样。重复初始化不补写权限。用户可在近期身份验证后通过现有权限接口按 Bot 调整。
- 预览的 `action` 参数可传原动作类别或 §5.1 的具体动作名。精确规则必须与类别匹配，锁定动作的放行配置返回 HTTP 422 `locked_action`。即使宽泛规则允许或开启自动驾驶，锁定动作仍须用户确认，拒绝或超出限额的请求仍然拒绝。
- 科研写操作的 `allow` 仅允许 Bot 提出草稿或候选。用户确认前不能据此修改科研数据或执行实验。

## 16. 研究动作日志与撤销边界（R-11，复用 0041i）

- 浏览器、SDK、自动规则和后台作业分别记为 user、sdk、rule、system，主体由已验证的调用上下文注入。规则记规则 ID，SDK 只记用户 ID，不记录凭据。操作摘要只含类型、主体、目标、版本、时间及撤销状态。高频 GPU 采样、计数器和指标流保留原有观测记录，不逐条写用户动作日志。
- 研究查询 `GET /v1/research/actions` 和 SDK `actions`、CLI `audit list` 仅返回本人指定项目的精确匹配项。多态链接无独立项目字段，保守记到本人根范围，只能从本人动作历史查看。撤销沿用浏览器会话的 `POST /v1/actions/{id}/undo`，PAT 不能执行或绕过交互确认。
- 只有与当前版本、状态和作用域相符的操作才可撤销。撤销派生将未运行、未排队且无后继的子变体标为已放弃，保留谱系与引用。变更父级、代码关联、运行中状态时不提供字段回退。手工新增链接可撤销，删除和自动生成的链接不重放。已派发、停止、测试集评测一律不撤销。
- 可恢复的旧文本和配置只存于加密恢复数据中，缺少密钥则不提供恢复。成功撤销与原动作失效、变更事件及不可再次撤销的 `research.undo` 同一事务提交。还原后的版本继续递增。

## 17. 科研工具候选的安全边界（R-12，迁移 0075）

- 工具层只接受 Bot 当前任务所属的项目，项目必须在该 Bot 的成员列表中。科研工作面自动补齐五个只读工具，旧项目还需显式授权工具名。写入候选须显式授权工具、启用权限引擎并通过动作规则；返回一律按不可信内容处理。事件不携带提案原文。
- 服务器按有效 Bot 版本、活动项目和未过期的运行租约保存候选。列表与 PAT 查询只显示摘要，只有所有者的浏览器能读取内容和进行决定。接受仅收作用户草稿，不执行实验、不授予权限、不替代测试集评测审批。
- 0011 的执行方式、skill 与设备工具权限尚未全部接通。当前独立验证工具定义和候选复核，暂不向生产 Bot 或外部 ACP 注册调用入口。

### R-12 实施约束（迁移 0075，运行时接线无新增迁移）

- 普通任务只能从本次租约绑定的任务范围解析一个项目。科研域下的绑定项目默认可查询，旧版直属项目要显式授权。读取和提交前在同一事务中检查 Bot 版本、项目状态、真实任务、设备与租约，返回前再验租约。设备侧普通 ACP 仅在当前调用开放五个只读工具。
- 浏览器以 `PATCH /v1/bots/{id}` 设置 `research_tools`，须近期验证身份，替换已知科研工具授权且保留其他工具。每项提案均需显式授予相应工具并通过动作权限。未启用权限引擎时不注册提案工具。测试集评估仍必须逐次确认。所有提案都只进候选，采纳只保留草稿，不调用任何实验执行器。
- 查询投影上限 30 项，题名最多 160 字，摘要最多 320 字。含路径、凭据样式或异常详情的字段置空，搜索同样排除这些字段。工具用带对象编号的 Markdown 代码片段，标记为不可信。反链只接受能证明归属的目标，目标类型有歧义时拒绝。
- 同一投影可用 `POST /v1/research/lookup`、SDK 的 `research_ideas/idea/variant/search/backlinks`（均以 `research_` 开头）和 `python -m mantle_sdk lookup` 查询。搜索词只在请求体，命令行支持标准输入。审核仍限本人浏览器，SDK 不代用户确认。

### 运行登记和启动回执补充（无新迁移）

- 同项目关联在提交、重排后再入队、认领、登记、启动和结束时核对。来自其他项目或其他运行的回报不替换当前绑定。同一运行的重复启动确认幂等。事件存储默认保留单一来源序号顺序，混合时间线 API 在分页前按发生时间、序号和事件编号排序。
- 项目 worker 必须成功预登记并收到与本次设备、项目、队列项、变体、运行一致的启动回执才执行命令。预登记失败时不再回退到无关联执行，尝试将未启动的实验和队列项记为失败，网络未恢复时仍需检查服务端状态。仅无项目范围且同时不含项目及变体字段的旧任务兼容原流程。
- 停止请求按设备、运行与认领时间匹配，进程退出等待停止回执。显式结束原因优先于进程退出码；运行心跳、脚本和监管器的事件缓冲独立处理。运行对账每次最多检查 500 条开放记录。

### R-13 接入约定（无新迁移）

- 论文草稿只列所选项目的 Markdown 和富文本文档。选择后读取已保存版本，有后续编辑时标明版本差异。调用草稿检查只传范围和正文，省略 `doc_id`，避免查看时修改反向引用。切换项目或文档后忽略旧请求的返回。
- 逐格差异来自快照状态接口。用户选择更新时才创建新版本并重查，旧版本保留。LaTeX 导出为转义后的正文片段，图和表均附数值表，每格列明来源，检查警告以注释保留。导出不调用编译器。
- 周报支持复制，群聊目的地尚不能验证到具体项目时不自动投递。没有可用的设备暂停接口或精确的助手授权时，不模拟暂停或助手修改看板成功。
- 代码面板先以当前项目的仓库清单和变体引用交叉验证，按仓库编号、完整提交号、相对路径合并。旧 `repo` 仅接受 UUID。无法核实的引用只计数，不显示路径。运行分支来自同一引用变体已加载的匹配提交，单独标识工作区改动。父变体跳转必须是同一想法、仓库和路径。复制内容为 `repo_id@commit:path`，不包含设备目录或远端 URL。§4.9 只读设备作业和缓存待接入，引用行号不代替源码差异。

### 4.16 实验记录（实际迁移 0078、0079）

迁移 0078 保存项目、想法和变体的模板、参数继承标志与备注。0079 按属主、项目、想法、变体回填外键，阻止在同一账户内混用项目。发现历史孤立记录时整次迁移回滚，保留原数据，修复关联后重新升级。模板写入只接受当前属主的有效项目。更新时以版本号处理并发，冲突后须重新读取。项目模板由想法和变体逐级覆盖，变体配置只存相对父级的改动，空值移除继承的键。

- 用户指定变体时只读取该想法内的对应变体。找不到或跨项目时返回 404。派生只接受完整配置或增量其一。备注来源 `decided_from` 新写入仅接受同项目的 `{kind,id}`，其中 id 是可核验的 UUID。旧自由文本 key 无法校验，保留原数据。附件限可用的同项目图片，论文来源限同项目资料库 PDF。
- 讨论必须由本人在近期验证的浏览器会话发起，且目标为同项目未归档的会话，Bot 已启用、已分配至该项目且属于此会话。项目无法核实时拒绝发送。讨论摘要不包含原始配置。Bot 只读和提议，候选仍由人审核。
- 运行 `python -m mantle_sdk record` 可用 `show`、`config`、`derive`、`inherit`、`template`、`set-template`、`notes`、`attach`、`board`、`freeze`、`discuss`。对应 SDK 为 `record`、`variant_config`、`record_derive`、`variant_inherit`、`record_template`、`record_set_template`、`record_notes`、`record_attach`、`record_board`、`record_freeze`、`record_discussion_draft`。最后一项仅在本地生成未发送的草稿。模板和备注可提交版本号，遇 409 不自动重试。

### 4.16a 记录界面：分级样式、分析与讨论（2026-12-20 所有者）

- 指标变化按优化方向计算后分级：`flat` 持平，`up1..up4` 为略有提升、较高、高、非常高，`down1..down4` 为略有降低、较低、很低、非常低。Studio 每级使用不同样式：提升用绿色，降低从琥珀到红色，等级越高颜色越深，箭头越多（↑ ↑↑ ↑↑↑，→ 表示持平）。表头附九级图例。未知等级按持平显示，不解析为 HTML。 2026-12-26 起分级按每个指标自己的平时波动，降低统一用红色，见 [0024](../0024-training-watch-and-comparison.md) §2。
- 每个变体显示依据（通常来自之前的分析或讨论）、假设、分析，以及服务端判定的符合预期、部分符合预期或不符合预期。
- 记录工具栏有「与 Bot 讨论」。可选择本项目已启用的 Bot，以及这个 Bot 所在的未归档项目会话，填写问题后提交 `POST /ideas/{id}/discuss`。提供分析、创新、核查三个预设问题。服务器要求近期二次验证时先完成验证再重试一次，取消即停止。没有可用会话时不发送，并提示先建会话。
- 全屏查看记录时点击代码引用，代码面板也以全屏打开，并提供「返回」回到原来的全屏面板。源码在覆盖层内显示，按 Esc 关闭，不再打开在全屏层后面的小分组里。

### 4.17 基准代码库卡片（实际迁移 0084）

新 Bot 需要先了解训练代码中的数据集和网络结构，才能讨论创新。开源时也要能直接导出干净的代码。

- `research_code_cards` 每个项目仓库一张卡片，按租户隔离，外键指向 `research_repos` 并级联删除。字段包括扫描结果 `card`（≤256 KB，键限 commit、branch、language、frameworks、entry、datasets、models、losses、configs、files、deps、license、tree、warnings）、设备选择共享的源码摘录 `excerpts`（≤200 段、合计 ≤512 KB、每段 ≤20,000 字符）、书面概述 `summary`（≤8,000 字）、`summary_by`、`scanned_at` 和版本。
- 接口：`GET /v1/research/repos/{id}/card` 返回卡片和摘录目录，不含源码。`GET …/card/excerpts/{excerpt_id}` 返回一段源码。`PUT …/card` 写入设备的新扫描，保留已写概述，首次写入以外都要匹配版本。`PUT …/card/summary {summary, version}` 修改概述。读取需要 `experiments.read`，写入需要 `experiments.write`，跨租户返回 404。
- 扫描在设备上运行：`python -m mantle_sdk codebase scan [--path .] [--repo 名称|UUID --push] [--no-excerpts]`。扫描器只用 `ast` 解析，不导入也不执行代码。识别 `Dataset` 子类（初始化参数、`__getitem__`/`__len__`）、`nn.Module` 子类（`self.x = Y(...)` 子模块、forward 输入）、损失、带 `__main__` 的入口及其 argparse 参数、配置键、依赖、许可和目录。配置中疑似密钥的字段记为警告。
- 讨论摘要只加入卡片中的名称和结构（框架、数据集、模型子模块、输入、损失）及书面概述，均经 `safe_text` 过滤。不包含源码、路径和命令行参数。Bot 需要源码时用 SDK 读取摘录（`codebase show|excerpt`）。
- 导出：`python -m mantle_sdk codebase export --out 目录 [--repo …] [--idea …] [--license MIT --holder …] [--include glob]`。从入口和数据、模型、损失文件出发，沿仓库内的导入收集模块。附带配置（疑似密钥值替换为 `<REDACTED>`）、requirements 和许可。根据卡片生成 README，可附加服务器上的概述与实验记录结果表（最佳值加粗）。`EXPORT_REPORT.md` 列出仍需人工检查的本机绝对路径、内网地址和疑似密钥。源码原样复制，不做静默改写。导出目录不能位于仓库内部。
- Studio 的代码面板会显示「基准代码库」：概述（可编辑，带版本）、框架、数据集、模型结构表、损失和入口。只有设备共享过的摘录才显示「看源码」，点开后在覆盖层内显示带行号的源码，全屏时同样适用。

### 4.18 实现 → 运行 → 回报闭环（2026-12-20 所有者）

所有者在项目会话里吩咐设备上的本地 Agent Bot（Claude Code、Codex 等）实现想法，GPU 设备执行，结果回到同一会话，由 Bot 分析后继续迭代。凭据是设备上配置一次的 `MANTLE_URL` / `MANTLE_TOKEN`：由所有者在设备页点「启用实验 SDK」得到（见下），也可以在设备上自己设环境变量，后者优先。每次运行不另发令牌。普通 ACP 只从设备继承 Mantle 的 SDK 地址与令牌，当前科研任务的四个标识由设备校验后注入。数据库、测试环境变量及上次运行的标识不传给子进程。职能执行不继承任何 `MANTLE_` 变量，沿用其专用 MCP 授权。

- **SDK 从哪来（2026-12-23，客户端 0.3.9）**：客户端安装包自带 `mantle_sdk`（`mantle_device/_sdk`，无第三方依赖）。启动 Agent 时把它追加到 `PYTHONPATH` 末尾，并用 `MANTLE_PYTHON` 给出能运行它的解释器。设备上也可以运行 `mantle device sdk ARGS`，例如 `mantle device sdk queue worker`。
- **启用与停用**：只有设备主人在浏览器里能操作，别人得到 404。
  - `POST /v1/devices/{id}/sdk` 需要近期身份验证。服务器新建一个个人访问令牌（`user:<本人>/**`，默认只有 `experiments.read`、`experiments.write`，365 天，名称为「实验 SDK · 设备名 · 设备尾号」），经设备连接（操作 `client.sdk`，特性 `client.sdk.v1`）送达。设备没有保存成功就立即吊销并返回 503；重复启用会换新令牌并吊销旧的；设备离线或客户端太旧返回 409。令牌不出现在响应和日志里。
  - `DELETE` 立即吊销，设备离线也有效；解除配对时一并吊销。
  - `GET` 返回是否启用、有效期、最近使用时间，以及设备用自带 SDK 实际访问服务器的结果（`refused`、`unreachable`、`missing`）。只能经跳板机上网的设备会显示连不上，SDK 在那里不可用。
  - 设备把令牌存在配置目录的 `sdk.key`：Windows 用 DPAPI 加密，其他系统仅本人可读。职能执行拿不到它。
- **全部权限（2026-12-28 所有者，客户端 0.4.21，无迁移）**：设备页「实验 SDK」下有开关「全部权限」，每台设备单独设，默认关。
  - 打开时 `POST /v1/devices/{id}/sdk` 带 `{"access":"full"}`，同样需要近期身份验证。令牌得到 `GrantOperation` 的全部操作，范围仍是本人；换新令牌并吊销旧的。关掉就换回只能做实验的令牌。Bot 来要时只给实验权限。`GET` 的 `access` 报告当前是哪一档。
  - 只认浏览器会话的接口（发新令牌、账号安全、审批、接受草稿、自动化程度）仍然拒绝令牌，设备不能给自己放权。
  - 令牌在设备上只有本人可读，但能登录同一系统账号的人也能用。多人共用的 GPU 服务器保持关闭。
  - `/v1/documents` 从只认浏览器会话改为也接受有 `documents.read`、`documents.write` 的令牌（新增的两个操作）。只有 `library.*` 的令牌仍然只能读已保存的版本，打不开正在编辑的文档；越租户仍是 404。新增 `GET /v1/documents/{id}/text`，返回当前正文和 `seq`。
  - 命令：`document list|show|create|write`。`write` 必须带读到的 `--seq`，其间有人改过就拒绝，不覆盖。
- **Bot 来要（2026-12-24）**：工具 `device.sdk` 检查这台设备的 SDK 能不能用；没启用时向所有者弹出请求，点「允许」就启用（同样需要近期验证，0011 §1.4）。缺 `MANTLE_TOKEN` 时 Bot 调用它，不再让所有者自己去设置里找。
- **上下文**：本地 Agent 在科研项目会话中运行时，服务端在 `agent.run` 参数里附 `research {scope, conversation_id, bot_id, task_id}`。设备校验后设成 Agent 进程的环境变量 `MANTLE_SCOPE`、`MANTLE_CONVERSATION_ID`、`MANTLE_BOT_ID`、`MANTLE_TASK_ID`，格式不对就忽略。新会话的提示词前附科研流程说明：先读项目手册（`docs onboarding`），读记录和代码库卡片、实现并推送、派生变体、写依据与预期、关联代码、提交队列、给自己设提醒；多种子、扫参与下一步按手册的规矩做（§0.4）。2026-12-21 曾被改为「只读 + 待确认草稿」，与 §0.4 冲突，已恢复：Bot 自己执行这些 SDK 操作，每一步都有审计、可撤销，所有者随时可在会话中叫停。继续中的会话不再重复。职能任务不带这部分。
- **登记**：`python -m mantle_sdk variant code-refs <变体> --repo <名称|UUID> --commit HEAD --path … [--lines a-b] [--role impl|config|data]`，同一文件加提交号的引用会被替换。对应 SDK `variant_code_ref`。
- **提交**：`queue submit` 从环境变量读取会话和 Bot，作为 `reply_to` 发送，也可以显式传入。服务端把它存进队列项的 `submitted_by`。多卡任务用 `--gpus N`，可以用 `--device` 指定设备。不指定设备时，由服务端在允许的设备里挑空闲 GPU，并设置 `CUDA_VISIBLE_DEVICES`。
- **回报**：运行结束（worker 上报 finished）或没能启动（failed）时，如果队列项带来源会话，服务端以所有者名义往该会话发一条「实验结果自动回报」，内容有结束原因、说明和读取记录的命令，并给该 Bot 建任务，附实验记录摘要（谱系、依据、分级对比、代码库卡片）。回报前按讨论接口复核项目与全部参与者。会话已归档、项目不匹配、目标 Bot 停用或成员失去项目权限时跳过。敏感失败说明不进入对话。指令要求 Bot 把分析写入 record notes，再按项目手册决定下一步（§0.4）。设备上 SDK 令牌的权限范围由设备所有者配置。回报失败不影响队列状态。

- **多设备代码同步**：`queue submit … --repo <名称> --commit HEAD --workdir <仓库内相对路径>` 把提交号写进队列项的 `resources.code`。同名仓库可以在多台设备上各登记一次（各自的本机路径）。已登记的情况下，固定了提交的任务只派给登记过该仓库的设备；一台都没登记时不做限制。领取时下发 `MANTLE_CODE_REPO / MANTLE_CODE_COMMIT / MANTLE_CODE_PATH`。worker 在本机仓库检查这个提交，缺了就 `git fetch`，再在 `<仓库>/.mantle/runs/<队列项>` 建独立工作区运行，不动设备上原来的检出。输出留在工作区里。仓库没登记本机路径时，可以用 `queue worker --repo 名称=路径`。准备失败（提交不存在、路径不对）时上报「没能启动」并说明原因，同时回报给来源会话。多卡由 `--gpus N` 申请，服务端只分配同一设备上的空闲卡，并设置 `CUDA_VISIBLE_DEVICES`。

#### 4.18.1 代码中心与本机设置（2026-12-28 所有者，客户端 0.4.15，无迁移）

起因：同一份实验代码在两台 GPU 服务器之间靠拷贝整树、改路径来搬运。所有者定：代码只有一份，机器差异不进代码，做成通用的，不针对某个项目或设备。

- **代码中心**：自己的一台服务器上放私有 git 仓库，用 `scripts/code-hub/mantle-code-hub`（`init|repo|key|drop|list`）管理，仓库和设备都是参数。专用系统账号，sshd 只执行 `serve`：只收发 git，不能登录、转发或访问别的路径。每台设备一把密钥，`read` 或 `write`，可限定仓库，可单独停用。不接受改写或删除历史，单次推送上限 100 MB（权重和数据不进仓库）。账号不能改自己的密钥清单。
- **设备接入**：`scripts/code-hub/join.sh 主机 端口 主机公钥` 生成本机密钥和独立的 ssh 设置（`~/.config/mantle-code/`），不改用户原有的 ssh 配置。主机公钥写死，不自动信任。
- **本机设置** `~/.config/mantle-code/machine.json`：对所有仓库或某个仓库的环境变量，以及放在 `PATH` 最前的目录（选定 Python 环境）。只留在本机，不上传。不能设置 `MANTLE_*`、`PATH`、`CUDA_VISIBLE_DEVICES`。
- **仓库声明** `mantle.json`：`needs`（变量名 → `dir|file|value`）和可选的自检命令 `check`。只写需要什么，不写在哪里。
- **派发**：固定提交的任务，worker 建好工作区后注入本机设置，再核对该提交的 `needs`；缺了就「没能启动」，只写变量名和原因，不写值。优先级：提交时写的变量 > 仓库的本机设置 > 通用本机设置 > 环境。没登记本机路径时自动从代码中心克隆。
- **工作区**（客户端 0.4.16）：目录名用完整的任务编号。之前只用前 8 位，那是提交时间，同一分钟提交的两个任务会共用目录、跑错代码。目录已存在但提交不符时拒绝启动。
- **命令** `mantle device sdk machine`：`set [--repo 仓库] 名称=值 [--path 目录]`、`unset`、`show`、`check 仓库`（取最新提交，在干净目录里核对并自检）、`join 仓库 --device ID`（自检通过才登记，之后队列才会把它派到这台）、`clone 仓库 目录`（开发用的工作副本）。
- **提交**（客户端 0.4.17）：所有本地 Agent 开发实验都用 `queue submit 想法/变体 --repo 仓库 --commit HEAD --workdir . --cmd "python …"`。提交所在仓库有 `mantle.json` 时，命令自动包一层 `machine script`：由设备当前的客户端建工作区、给出本机设置，再由命令原地替换自己，所以停止信号直接到训练进程，也不依赖 worker 的版本。提交还没推送到远程时拒绝提交。`PYTHONPATH` 的本机设置放在前面，不覆盖实验 SDK 的路径。会话里的科研流程说明、`mantle_sdk` 帮助和仓库的 `AGENTS.md` 都只教这一种写法。
- **旧 worker 下的轮次和指标**（客户端 0.4.20）：worker 启动后一直用启动时的代码。0.4.16 之前的 worker 按 8 位目录名找采集规则，找不到完整编号目录里的结果；0.4.11 之前的不读轮次。所以 `machine script` 发现 worker 的目录不是本次工作区时，让设备当前的客户端（`machine attend`）旁听输出：读轮次，按 `.mantle/capture.toml` 采集，结束后再扫一次。输出经 `tee -p` 分流，旁听程序出错不影响训练；训练仍是命令自己的进程，停止信号和退出码不变。worker 已在看这个目录时不启动，避免重复入库。
- 新增一台设备：接入、`set`、`join`。新增一个仓库：`repo`，在每台设备上 `set`、`join`。两者都不改代码。

### 4.19 结构化结果与 SDK 采集框架（实际迁移 0087）

- **数据只有两类**：标量序列（已有），以及按运行保存的带标签数组和表格（`research_results`）。数组有 1–4 个命名轴，各轴可以带标签，单个数组最多 25 万个格子；表格是列加行，最多 1 万行。记录位置 `at` 可以是任意轴（`{"epoch": 3}`、`{"step": 1200}`）。平台不解释含义。
- **接口**：`POST /runs/{run}/results`（`experiments.write`，运行必须属于某个项目变体）、`GET /results?scope&run_id&key`、`GET /results/catalog?scope` 列出键、类型、运行数和形状。
- **SDK**：`run.log(values, step, at=…)`、`run.capture(key, value, at=…)`（自动识别类型）、`run.log_array`、`run.log_table`、`mantle_sdk.autolog()`（转发 TensorBoard 的 `add_scalar(s)` 和 `wandb.log`，原有调用照常执行）、`@mantle_sdk.evaluate(prefix, axis=…)`。
- **规则文件** `.mantle/capture.toml`：`axes`；`[[stdout]]` 正则（分组名里的 `__` 表示 `/`）；`[[files]]` 路径模板（`{名字}` 读作位置，`{key}` 读作键），支持 json / jsonl / csv / tsv / npy / npz / txt，可指定标签；包含 tfevents 的路径在装了 tensorboard 时读取。`python -m mantle_sdk run -- …` 和队列 worker 发现规则后会自动逐行采集、每 10 秒扫描文件，结束时再扫一次。
- **命令**：`capture check`（离线试跑，可附 `--log` 已保存的输出）、`capture init`（根据输出文件生成规则草稿，路径里的 `ep12` 会变成 `{epoch}`）、`capture backfill --run`（把已跑完的结果补录进来）。

### 4.20 可组合看板查询

- 看板定义新增部件 `{"type": "query", …}`，与原有四种部件并存。结构为：`select`（`rows` 显式引用：`idea/variant`、运行 UUID、基线编号，每行可单独设 `point`；`idea` 选该想法的全部变体；`runs` 取 `latest` 或 `all`）→ `metrics`（键或通配，按所选运行的键展开，最多 60 个）或 `result`（结构化结果键）→ `point`（`series` / `last` / `best` 按某指标的最优步 / `at` 在任意轴的某个值）→ `transforms`（`aggregate` 聚合同一变体的多次运行，支持 mean/std/min/max/n；`delta` / `ratio` 相对 first、parent 或第几行，带九级分级；`sort`；`top`；数组可用 `normalize` 按行、列或全局归一，`diff` 相对参考行求差，`top_cells` 取前 K 个非对角格）→ `view` / `encode`，原样交给前端。
- 接口：`POST /board-query {scope, query}` 预览单个查询；`GET /board-catalog?scope` 列出标量键及出现的运行数、可作轴的键（`step`，以及取值为整数的 epoch 等键）和结构化结果目录。计算是确定的，不调用模型。

**看板界面（2026-12-22 重做）**：编辑窗口独立、可拖动，左侧部件列表，中间实时预览，右侧设置；提供 7 种模板，选中即按真实数据画图。面板卡片的 ⋯ 与右键菜单可编辑、复制、移动、删除，删除可撤销。图形按实际像素宽度绘制，悬停显示数值，不同指标不共用坐标轴。`DELETE /v1/research/boards/{id}?version=` 删除整个看板，版本不符返回 `409`，跨租户返回 `404`；应用角色的删除权限由迁移 0105 授予。

### 4.21 Bot 提案：采纳并执行

- 新增 `POST /candidates/{id}/apply {scope, version}`，只限所有者浏览器会话（与 decide 相同）。它用与手动操作相同的服务执行一次提案，成功后把候选标记为 accepted，并返回新建或修改对象的编号。执行不了时（版本已变化、引用对象不在本项目、提交队列时该变体还没有过命令可沿用、字段缺失）返回 422 并在 `details.reason` 说明原因，候选保持 pending。原有 `decide` 不变，仍表示「只采纳为草稿」或拒绝。
- 已支持：新建想法、派生变体、登记发现、更新发现状态、核验论断、登记基线、提交到队列（沿用该变体最近一次的命令、目录和资源）、调整队列顺序、停止运行（走所有者停止流程）、修改看板（带版本）、冻结快照。测试集评测仍须在评测面板选检查点确认。
- Studio：「Bot 管理 → Bot 提案」列出待审核提案，可查看内容（作为不可信文本转义显示），提供「采纳并执行」「只采纳为草稿」「拒绝」，需要时先做二次验证。

### R-13 止损规则的适用范围与修改

- 编辑和启停直接按属主、规则编号、版本核验，无想法的项目也可管理止损。查询 SDK 适用规则时，指定变体须属于请求项目，否则返回 404。
- `applies_to` 省略筛选条件表示整个项目。明确指定 `ideas` 或 `variants` 时须为非空列表，内容分别为想法短名、`想法短名/变体短名`。`derived_only` 仅允许布尔值。旧记录中格式不合法的条件不下发，避免意外扩大适用范围。
- 止损步数必须是非负整数，阈值必须是有限数值，同步骤比较开关必须是布尔值。新建规则在 Studio 默认关闭。用户明确启用后，SDK 下次初始化才读取。409 时保留本地草稿，核对最新版本后再操作。当前删除接口没有版本检查，Studio 不提供无条件删除。

### R-14 科研通知与小墨

- `GET /v1/research/auto/notifications` 支持按项目过滤。保留原有省略范围的调用，只读本人有效项目。按服务端时间回看 1 至 30 天，默认 1 天，先按范围、时间、执行结果筛选，再取最近 1000 条。
- 只展示已完成或等待批准的触发中确实成功、没有跳过的通知或基线提议。每次触发最多一条，提议优先。返回触发、规则、项目、时间、同项目运行编号（可空）和固定文案，不转发动作参数、命令或错误详情。收件箱投递也排除跳过的动作。
- SDK 使用 `client.research_notifications(scope=..., days=1)`，命令行使用 `python -m mantle_sdk run notices --days 30`。两者使用当前项目范围。
- 助手以收件箱未读回执为准，按触发编号关联当前科研项目近 30 天的通知，切换项目丢弃旧请求。无法关联时不猜测内容。标记已读须由服务器确认，刷新列表不产生新通知。

### R-13 Bot 文档阅读记录

查看阅读记录和记录阅读版本都核验 Bot 的归属及项目成员关系。仅同一用户下、明确加入文档所属项目的 Bot 有效，无此 Bot、非本项目成员或其他租户统一返回 404。用户打开文档不代表 Bot 已读。未绑定实际读取操作之前，界面只展示服务端已记录的版本差异，不提供强制重读或虚构预算。

### R-13 单项模板、备注和首次保存

- `GET /v1/research/{ideas|variants}/{subject_id}/record-template?scope=...` 仅返回目标在该项目内的原始覆盖项、备注和它们共用的版本。无覆盖记录返回空对象和空版本，主体或项目不匹配返回 404。展示用的继承结果不能作为编辑起点。
- 创建项目模板、单项模板或变体备注时可传 `create_only: true`，与正整数 `version` 互斥。并发创建或版本不符均返回 409，保留草稿，由用户核对后决定。保留已有省略版本的调用，并继续拒绝 0 版本。这里复用原有记录唯一约束和版本更新，不新增迁移。
- SDK 在 `record_template` 传 `idea_id` 或 `variant_id` 读取原始覆盖项，`record_set_template` 和 `record_notes` 支持 `create_only=True`。命令行对应 `python -m mantle_sdk record template --idea-id ID` 或 `--variant-id ID`，`set-template` 和 `notes` 支持 `--create-only`。

### R-13 既有 Bot 管理面板

- 自动处理区按当前项目显示规则、启停、模板确认、试运行和最近触发。试运行预览最近 200 个事件中的匹配和动作，不实际执行，也不预测冷却、当日额度或重试余额。安装默认规则会启用模板，须单独确认。队列和研究库手册入口复用此面板。
- 权限矩阵仅列明确绑定当前项目的成员。科研项目默认开放五项只读查询，十二项写工具只产生提案。预览调用策略接口，不授权。编辑仅面向启用中的原生 Bot，并提示影响该 Bot 的所有项目。提交时保留显式只读授权，使用 Bot 版本与近期二次验证。冲突后重新读取，不代用户重试。本地代理只读。
- 审计仅展示本项目记录，撤销需要服务端支持、用户确认及近期验证。知识页仅跳转已核验的文档。关闭二次验证窗口或点击遮罩均取消操作。

### R-13 / R-14 科研订阅与标签定位

- 仅订阅当前账户、工作面及项目对应的 `research:<scope>`。根据序号去重，重连请求回放，服务端要求重同步时按项目刷新。事件只用于提示重新读取，不把事件内容当作业务记录。编辑、排序、审批中的面板延后局部更新。
- Studio 复制面板链接使用 `#工作面/面板`，兼容旧的 `#面板`。只定位注册过的标签，保留接收人的项目和权限，不复制查询参数、账户、项目或记录。这里沿用 Studio 的单页路由，不依赖旧 Web 客户端的 `/p`。
- 窄分组中仅标签条横向滚动，活动标签自动移入可见区域，分组操作保持可见。沿用原有拖拽、全屏、Esc 和标签右键菜单。

### R-13 测试集评测面板

实验记录按当前变体读取评测。初次申请限已完成变体的成功运行，从已登记检查点选择验证集最佳、最后一次或指定步，不开放自由输入路径和替换有效记录。用户明确确认后提交，审批使用评测记录版本和浏览器近期验证。SDK 的最佳或末次检查点申请未带步数时，仅当运行、规则和路径唯一匹配时补充显示登记步数。指定步评测始终要求步数。无法核实检查点时禁用批准，仍可拒绝该申请。409 重新拉取，无自动覆盖。批准不执行测试，最终数值仅展示 SDK 回填的结果。界面不显示设备路径。

### R-13 设备采样与小墨资源

- 资源小窗、图钉和 GPU 面板复用同一项目快照。按项目请求队列和显卡样本，与本人在线、未撤销的设备名册取交集。队列未配置设备限制时沿用服务端本人设备范围。当前接口没有可核验的共享设备样本授权，所以不显示访客设备。当前项目分配由队列确认，其他忙卡仅标为占用，不展示系统进程、设备路径或其他用户名。
- 仅在页面可见且使用资源窗、GPU 图钉或详情时每 10 秒读取。按两次 60 秒心跳的保守界限，丢弃 120 秒前、未来或无法校验的采样。空数据不当作有卡或空闲。资源窗可打开现有 GPU 标签，保持当前项目。
- 小墨的 DeepSeek 峰谷和 OpenCode Go 配额来自 `GET /v1/usage/cards`，按账户时区和订阅分开显示。时段只反映配置，不推断折扣或最低价。顶栏展示首个有效时段和使用率最高的有效 5 小时窗口，悬停可核对账户。过期窗口不显示旧用量。可见时每分钟、切换边界及手动刷新时重新读取 Mantle 的数据，不主动向供应商请求刷新。

### 4.22 Bot 自提醒（迁移 0080，0091 改为 Bot 直接设定）

按 §0.4，自提醒是 Bot 推进实验的手段，不需要所有者逐条确认。0080 的首版（所有者确认后才排期、到点只给待核验建议、不能再设提醒、仅原生 Bot）与 §0.4 冲突，0091 改为：

- **设定**：原生 Bot 在项目会话任务中调用工具 `bot.remind(at | after, note, context_refs)`；研究域项目的 Bot 默认就有这个工具（和只读工具一样），其他项目需显式授权，实际调用仍按 Bot 的权限策略判定（`record.write`）。本地 Agent Bot 用 `python -m mantle_sdk reminder set --after 2h "看 v3 的结果" [--run <运行>]` 或 `--at <带时区时间>`，会话和 Bot 取自 `MANTLE_CONVERSATION_ID` / `MANTLE_BOT_ID`，对应 `POST /v1/research/reminders`（`experiments.write`）。服务端核对：Bot 启用且是项目成员，会话是该项目未归档的项目会话且 Bot 在其中，引用是同项目运行。提醒立即排期（`scheduled`），一次性作业与提醒同事务写入。
- **限制**：`note` 1–600 字符，最晚 30 天后；每个 Bot 每个项目在途提醒至多 100 条；原生 Bot 的相同提案在同一运行内幂等，SDK 的相同提醒在同一分钟内幂等。
- **唤醒**：到点在同一事务里复核 Bot、项目、工具与引用，再按项目滚动 24 小时至多 48 次唤醒（超出标 `budget_exceeded`）。通过后先给 Bot 建一个普通任务（附「你之前写给自己的提醒」和相关运行），再以所有者名义在原会话发一条服务端生成的「自提醒到期」消息（不含提醒正文），任务关联这条消息。Bot 因此带着全部工具继续，并可以再设下一次提醒。会话已归档或 Bot 已不在会话中时标 `failed`，不建任务。模型花费按工作面与 Bot 的现有预算约束。
- **查看与取消**：`GET /v1/research/reminders?scope=&bot_id=`；所有者浏览器可读正文、引用和任务状态，SDK 只读排期摘要（含 `origin`：`tool` / `sdk`）。所有者在「设置 → 科研 → Bot → 自动化」随时取消 `scheduled`（`POST /reminders/{id}/decision`，`decision` 只接受 `cancel`）。0080 遗留的 `pending` 行仍可取消。
- **迁移 0091**：`run_id` 改为可空（SDK 来源没有原生运行），增加 `conversation_id`（复合外键到会话）、`origin`、`dispatched_at`，状态默认 `scheduled`，去掉状态与版本号的绑定约束。降级前需取消所有新式排期提醒，降级会删除 0089 之后创建的提醒。

#### 项目授权与旧提醒兼容（0091）

所有者已确认在授权项目内由 Bot 按手册调用确定性 SDK 并自行设定提醒。项目限定的科研令牌只能用于其获授权的项目。查询仓库卡片、变体、运行、记录或队列项时，按数据库中的归属检查权限。已有显式账号根授权仍覆盖本人的科研项目。设备操作沿用配置的 SDK 令牌，部署时优先使用项目授权。令牌代表授予它的所有者，不能单凭请求中的 Bot 标识证明某一次运行身份。

本地 Agent 启动前复核项目成员。原生提醒的会话须与运行任务一致，派发前复查成员、权限及预算。旧版 0080 已确认但缺会话的待派发提醒继续按原诊断范围处理，避免在迁移中擅自建立会话。
