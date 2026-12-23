# m14 记忆模型、生命周期与评估

里程碑：M2（记忆存储与检索基础）、M3（层级、谱系、询问、生命周期、嵌入、评估） · 包：`mantle.memory`、`mantle.evals`、`mantle.models.embedding` · 依赖：m01、m02、m13、m27 · 技术设计：[模块 14](../../mantle/design/technical-design.md#module-14-memory-quality-and-evaluation)，M3 部分以设计文档“M3 redesign: memory and import”页签（2026-12-10）为准

## 1. 范围

错误记忆比没有记忆更糟，但逐条审阅无法持续。本模块定义记忆的层级与状态、谱系与撤销、对冲突的询问、衰减与夜间维护、本地嵌入，以及让每次改动可度量的评估。

## 2. 数据模型

- **0020**（M2-04，已合并）`memory_items`、`memory_embeddings`：种类 `fact|preference|decision|procedure|result|todo|profile`，`trust`、`provenance`、`status`、`superseded_by`、`valid_until`、`last_used_at`、`use_count`、`feedback`、`version`。
- **0039**（M3-05）：
  - `memory_items` 增加 `tier` ∈ `confirmed|observed|tentative`、`statement_at`（陈述或确认时间）、`episode_id`（复合外键到 `episodes`），并为 `status` 增加 `expired`。存量按有效信任和来源回填，可信的属主陈述为 `confirmed`，未知来源和不可信材料为 `tentative`，其余为 `observed`。
  - `memory_lineage`：`id`、`owner_*`、`memory_id`、`op` ∈ `add|reinforce|update|supersede|expire|promote|demote|archive|edit|forget|undo`、`before jsonb`、`after jsonb`、`actor jsonb`（写入器、机器人、用户、导入、维护作业）、`episode_id`、`evidence jsonb`、`undone_by`、`created_at`。
  - `memory_questions`：`id`、`owner_*`、`new_memory_id`、`existing_memory_id`、`reason`、`status` ∈ `open|answered|expired`、`answer` ∈ `use_new|keep_old|keep_both`、`message_id`、`created_at`、`answered_at`。
- **0040**（M3-10）：`eval_cases`（`id`、`owner_*`、`suite`、`input jsonb`、`expected jsonb`、`created_from` ∈ `user|feedback|repeat|fixture`）、`eval_runs`（`id`、`owner_*`、`suite`、`config jsonb`、`metrics jsonb`、`started_at`、`ended_at`；全局基准结果属主为全局）。

## 3. 接口

```python
class Memory(Protocol):                              # m01 契约扩展
    async def remember(self, ctx, item: NewMemory) -> MemoryItem
    async def recall(self, ctx, query: RecallQuery) -> list[ScoredMemory]      # 含情节与归档（可选）
    async def apply(self, ctx, ops: Sequence[MemoryOp], actor) -> list[LineageEntry]
    async def undo(self, ctx, target: LineageTarget) -> list[LineageEntry]     # 一次改动、一个情节或一个导入任务
    async def forget(self, ctx, id) -> None          # 删除内容与嵌入，保留墓碑与谱系 30 天

class Embedder(Protocol):                            # 本地嵌入工作进程
    model: str; dim: int
    async def embed(self, texts: Sequence[str]) -> list[list[float]]
```

HTTP：`GET /v1/memory?scope=&kind=&tier=&q=`、`POST /v1/memory/browse`（浏览器个人面板）、`GET /v1/memory/{id}`（证据与谱系）、`PATCH /v1/memory/{id}`（编辑后为 `confirmed`）、`DELETE /v1/memory/{id}`、`POST /v1/memory/{id}/feedback`（沿用 M2 的 `useful|wrong|stale`）、`POST /v1/memory/lineage/{id}/undo`、`GET /v1/memory/questions`、`POST /v1/memory/questions/{id}`、`GET /v1/evals/cases`、`POST /v1/evals/cases`、`DELETE /v1/evals/cases/{id}`、`POST /v1/evals/runs`、`GET /v1/evals/runs`、`GET /v1/evals/signals`。

查询某条记忆的谱系时，先按变更时间倒序，再按该记忆的变更后版本号从大到小排列，最后用记录编号倒序打破平局。替代项采用自身快照的版本。时间相同且缺少对应版本的关联记录排在有版本的记录后面。排序在截取条数前完成。撤销仍须校验当前版本。

## 4. 行为

### 4.1 层级

| 层级 | 含义 | 来源 | 召回权重 |
| --- | --- | --- | --- |
| `confirmed` | 用户说过、写过或接受过 | 用户直接陈述；手动编辑；回答询问 | 1.0 |
| `observed` | 机器人从可信材料推断 | 写入器，证据仅含 `trusted` 或 `internal` | 0.8 |
| `tentative` | 有依据但较弱 | 不可信证据、导入、单次提及、其他助手的平台记忆 | 0.5 |

晋级：被召回并在 3 次运行中使用且未被纠正，或从 2 个独立情节中抽取到同一陈述 → 升一级（至多 `observed`；`confirmed` 只来自用户）。降级与归档见 §4.3。

写入器用证据中的用户原句校验 `confirmed`。比对时统一标点、空白和常见的「请记住」措辞。来自用户的可信证据若只支持模型推断，仍以 `observed` 保存。用户手动替换正文或确认提案后，以用户的来源标记为 `trusted` 和 `confirmed`，原证据保存在谱系中。读取时对当前用户判定为不可信的条目以 `tentative` 处理。新增的不可信条目以 `tentative` 的 `result` 保存，所引消息记在谱系中。提炼的取舍、用户原话与 30 天归档见 [0016 §8](../0016-conversation-memory.md)。

**断言**：其他助手或外部页面的说法不是事实，存为 `tentative` 的 `result`，文本注明来源（“ChatGPT 建议……”“论文报告……”），`trust = untrusted`。

### 4.2 状态

`active` → `superseded`（链接到取代者）或 `expired`（`valid_until` 已过）→ `archived`。`deleted` 立即删除内容与嵌入，墓碑与谱系 30 天后清除。归档条目只经 `recall` 工具显式检索，不自动进入提示。

降级迁移 0039 时将 `expired` 记忆转为归档，保留正文及显式召回能力。

### 4.3 夜间维护

每用户一个作业，后台车道，低谷时段；除重新嵌入外不调用模型：

| 步骤 | 规则 |
| --- | --- |
| 过期 | `valid_until` 已过；`todo` 30 天未使用 |
| 合并 | 同作用域内相似度 > 0.92 的 `observed` / `tentative` 条目合并证据 |
| 晋级 | 见 §4.1 |
| 降级 | 被召回 5 次从未使用：重要度减半 |
| 归档 | `observed` / `tentative` 180 天未使用；情节一年未使用。`confirmed` 从不自动归档 |
| 重新嵌入 | 嵌入模型不是当前模型的条目与情节 |
| 清除 | 30 天前删除条目的墓碑 |

**M3-09 实现约定**（[运行与验证](../../development/m3-nightly-maintenance.md)，迁移 `0041a`）

- 后台每小时按本地日历投递 03:00 的个人作业，缺少时区时用 UTC。启动或漏过整点时补投当地当天已到期的作业。每个用户保留一个进度行，按记忆、情节两阶段处理，批次上限 200。完成后只发布当天的 `memory.maintained` 计数事件。
- 同一原生运行多次保存召回块、报告使用，各计一次。直接搜索和仅展示都不能作为已使用的证据。正文变更清零本轮计数。两个情节必须有不同 ID、支持同一正文和种类，已撤销的谱系不计。不可信来源、负反馈都不能自动晋级。相同正文只自动减半一次。
- 合并限于本人同作用域、同种类、同层级、同信任级别、同权威机器人和同有效期的活动记忆。跳过含导入任务标识、负反馈、待答冲突的条目。用已有向量做近邻检索，余弦相似度须严格大于 0.92。保留较小 ID，另一条通过 `superseded_by` 关联。保留项的谱系展示合并记录，原记录和证据仍可追溯。撤销时只恢复被取代项，当前版本上不立即重做用户刚撤销的同一操作。
- 闲置时长从创建、最后使用、最近陈述三者中最晚的时刻算起。明确过期和待办超时优先，其余自动修改避开已确认条目和待答冲突。情节一年按 365 天计。没有配置本地嵌入进程时跳过相似合并和重新嵌入。重新嵌入仅提交后台任务。
- 删除后仅允许清除本人的已擦除墓碑，要求应用截止时间和数据库时间都已满 30 天。相应谱系随外键清除。原导入撤销流程仍受迁移 0041 的条件限制。

### 4.4 用户纠正、撤销与摘要

- 编辑 → `confirmed`；“错误” → 归档并生成评估用例（`created_from = feedback`）；“过时” → `valid_until = now`。
- 每次改动都有谱系行，可撤销一次改动、一个情节的全部改动或一个导入任务的全部改动；撤销本身也是谱系行。
- 撤销要求当前版本仍与谱系中的结果相符。按情节或导入任务撤销时先核对整组版本，再在同一事务内逆序恢复。撤销取代操作时同时恢复原记忆并撤回替代项。读取或回答问题时，已满 14 天的待答问题转为已过期。
- 谱系由浏览器会话在记忆详情中读取。浏览器可用 `GET /v1/memory/{id}?include_deleted=true` 读取属主可见的墓碑及撤销所需的谱系。按导入任务撤销只选取写入时标记为该导入任务的操作。
- 个人面板通过浏览器会话读取，只检索当前用户持有的记忆，排除共享组和全局条目。显式指定不可用范围时返回 404。按读者可见层级和当前有效期筛选后，再按更新时间和 ID 降序分页。搜索词走 POST 请求体，避免进入 URL。列表和详情均禁用缓存。
- 浏览器端编辑、反馈与遗忘都携带看到的版本。在锁住行之后检查版本，过期请求返回 409。为兼容旧客户端，反馈和遗忘的版本参数可省略。“有用”反馈按强化写入谱系，替代操作在新旧条目上都可查到同一变更。
- 最近使用信息只从当前用户 30 天内的上下文记录中选取已确认使用的记忆，不显示仅入选过候选集的条目。个人令牌不返回使用上下文或谱系。
- 每周摘要默认开启，工作台内展示最近七天新增且仍有效的条目，每行带“撤销”“错误”。面板按当前版本定位可撤销变更，版本变化时拒绝操作。为避免后台推送个人内容，首页提醒只显示入口。关闭偏好保存在当前浏览器，详见 m07 §3.3。
- 仅从用户本人浏览器会话的可信消息收集重复陈述。识别中英文明确提示（例如“我说过……”），在同一范围内仅有一条有效个人记忆的正文与陈述相符时记录 `repeat`。跳过模糊和多义匹配，避免把不相关的对话加入用例。浏览器对本人记忆标错时创建 `feedback` 反例。个人令牌、机器人和组记忆不参与自动收集。
- 用例关联记忆以及产生它的消息或谱系。消息被编辑或抹除、标错被撤销、目标被遗忘时，在原事务中删除相应用例。浏览器可独立删除或导出个人用例。

### 4.5 嵌入（M3-02）

- 默认模型：Qwen3-Embedding-0.6B（1,024 维），在服务器 CPU 上经 ONNX Runtime 运行，独立工作进程（`mantle-embed`），网关 `embed()` 调用它；不使用托管嵌入服务。
- 对照：bge-m3。在中英混合个人集上比较召回@10、nDCG@10、延迟与内存，只有 bge-m3 更高时才替换。结论、内存占用与吞吐写入 `docs/development/m3-embedding-selection.md`。
- 嵌入异步：写入后入后台车道作业；缺嵌入的条目只参与全文检索。更换模型走重新嵌入，期间新旧并存、按模型过滤检索。

### 4.6 评估（M3-10）

| 套件 | 内容 | 门槛 | 何时运行 |
| --- | --- | --- | --- |
| 场景 | 跨项目与机器人泄露、新事实取代旧事实、偏好变化、矛盾、记忆投毒 | 泄露 0；全部通过 | 每个触及 `mantle.memory`、`mantle.context`、`mantle.importer` 的 PR |
| 写入器集 | 60 个标注情节（中英），期望操作 | `add` 与 `supersede` 精确率 ≥ 0.85；错误取代 `confirmed`：0 | 同上 |
| 个人集 | 用户一次写好的 100 条查询，加自动收集的用例 | 召回@5 ≥ 0.8 | 每晚，在用户实例上 |
| 公开基线 | LongMemEval 子集，脚本下载，不入库 | 比上个版本下降不超过 2 分 | 每周 |
| 在线信号 | 每次使用的“错误”比例、每天询问数、每轮上下文 token | “错误” < 3%；询问中位数 ≤ 3/天 | 记忆面板展示 |

M3-10 的[个人评估](../../development/m3-personal-evaluations.md)先建立无外部模型依赖的文本召回基线。正例按范围检查前五名，反例单列误召率，测试不修改实际使用次数。每天 UTC 03:00 和手动运行共用 `eval.run`，按 24 条分批，按游标原子推进。个人运行结果写 `eval_runs`，只含汇总和运行元数据。开始满 5 分钟仍未结束的运行标为 `delayed`，停止自动轮询，允许用户刷新或重新发起。延迟标记不代表运行失败，也不终止正在执行的作业。公开场景和写入器仍通过离线命令与 CI 录制回放验证。统一命令 `mantle-eval run <suite> [--config]` 支持 writer、personal、longmemeval、octopus。详见[评估工具与结果](../../development/m3-evaluation-baselines.md)。

- 个人集保留原有正反例汇总。独立验收只取手写问题，忽略大小写并合并空白，同一问题只按最大用例 ID 计一次。至少 100 条、前五召回率不低于 80% 才达到门槛，自动收集的样本不能凑数。
- 公开基线固定清洗版 LongMemEval S 的 120 道可回答问题。全文会话用 BM25 取候选，再应用 Mantle 上下文排序和去重。按题平均计算前五条覆盖的证据会话比例。回退门槛为相对固定参考值下降不超过 2 个百分点。迁移 0041b 允许每周一 UTC 03:00 在本地数据集上运行，结果以全局属主写入 `eval_runs`，每周保留一份。只记录汇总与评估版本信息。
- Octopus 原生提示由旧项目在其环境内重建并录制。Mantle 在本地重编译同轮输入并与录制的消息核对，两边的消息用同一个本地分词器计数。每个会话抽一轮隐藏来源的回答做人工判断。缺少真实录制、独立问题或人工评分时维持待验收。

在线信号按含今天在内的最近 30 个 UTC 自然日统计。只统计本人上下文中确认使用过的个人记忆。每次标错归给同一记忆最近的一次使用，每次使用至多计一次，已撤销的标错不计。询问按创建日计数，包括零询问日。上下文按每次运行保存的最新记录计算 token 中位数和最近值。没有使用或上下文时相应比率或 token 留空。

写入器套件的首批标注是 60 条中英合成情节。离线评分读取独立记录的提交和询问结果，输出汇总指标。CI 用固定候选和真实本地模型录制的回复重放到 PostgreSQL，校验请求摘要，从谱系和待答问题读回实际结果。场景检查还核对取代链、已确认正文与新旧偏好，防止以少写或不询问来提高精确率。使用方法见[写入器用例](../../development/m3-writer-evaluation.md)。

**对 Octopus 的 token 目标**：用 Octopus-public 仓库自身的提示词构造代码，在 50 个已导入的 Octopus 会话上重建其提示；Mantle 对同样的轮次编译；两边用同一个本地分词器计数。Mantle 中位数至少低 30%。质量：抽 50 轮，两边回答无标签并排比较，Mantle 胜或平的次数不少于负。

## 5. 权限与安全

- 读取受 RLS 与机器人知识边界双重约束。
- 公开基准数据不提交到仓库。
- 来自用户数据的评估用例属于该用户，报告只含指标。

## 6. 性能

召回 p95 < 80 ms（每用户 10 万条）；夜间维护每 1 万条 < 2 分钟（不含重新嵌入）。嵌入工作进程的吞吐在 M3-02 测量并写入选型说明。

## 7. 测试与验收

契约测试（fake 与 PostgreSQL）覆盖层级、状态、谱系与撤销；夜间维护的时钟测试；询问的端到端（选择块回答后写入）；评估门槛作为 M3 退出条件（路线图 §2）。

## 8. 工作项

M2-04（已完成）、M3-02、M3-05（层级、谱系、询问）、M3-06（记忆面板）、M3-09（夜间维护）、M3-10。
