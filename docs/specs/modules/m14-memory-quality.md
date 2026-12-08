# m14 记忆质量、生命周期与评估

里程碑：M2（记忆存储与检索基础）、M3（审阅、生命周期、评估、嵌入选型） · 包：`mantle.memory`、`mantle.evals` · 依赖：m01、m02、m27 · 技术设计：[模块 14](../../mantle/design/technical-design.md#module-14-memory-quality-and-evaluation)

## 1. 范围

记忆是用户信任的核心：错误记忆比没有记忆更糟。本模块定义记忆的结构、审阅、衰减与整理，以及让质量可度量的评估框架。

## 2. 数据模型

- **0014**（M2-04）`memory_items`：`id`、`owner_*`、`scope_id`、`kind`（`fact|preference|decision|procedure|result|todo|profile`）、`content`、`summary`（≤ 200 字符）、`importance`（0–1）、`confidence`、`trust`、`status`（`active|superseded|archived|deleted`）、`superseded_by`、`source jsonb`（证据引用）、`authority_bot_id`、`last_used_at`、`use_count`、`feedback int`、`valid_until`、`version`、时间戳；全文列。`memory_embeddings`：`memory_id`（复合外键）、`owner_id`、`model`、`dim`、`embedding vector`（HNSW 索引，按模型分表达式索引）。
- **0022**（M3）：`memory_candidates`（见 m02 §2）、`memory_lineage`（`memory_id`、`parent_kind`（`candidate|memory|import`）、`parent_id`、`op`（`create|merge|update|supersede`））、`eval_cases`（`id`、`owner_*`、`suite`、`input jsonb`、`expected jsonb`、`created_from`）、`eval_runs`（`id`、`suite`、`config jsonb`、`metrics jsonb`、`started_at`）。

## 3. 接口

```python
class Memory(Protocol):                              # m01 已定义的契约扩展
    async def remember(self, ctx, item: NewMemory) -> MemoryItem
    async def recall(self, ctx, query: RecallQuery) -> list[ScoredMemory]
    async def update(self, ctx, id, patch, expected_version) -> MemoryItem
    async def supersede(self, ctx, old_id, new: NewMemory) -> MemoryItem
    async def forget(self, ctx, id) -> None          # 删除内容，保留墓碑与谱系
```

HTTP：`/v1/memory`（列表、搜索、详情含谱系与证据、编辑、删除）、`/v1/memory/review`（候选列表、批准、编辑后批准、拒绝、合并）、`POST /v1/memory/{id}/feedback`（有用 / 错误 / 过时）、`/v1/evals`（管理员与属主：运行、结果）。

## 4. 行为

### 4.1 写入

- 嵌入异步：写入后入作业队列（`interactive` 车道，失败重试）；检索时缺嵌入的条目只参与全文。
- 每条记忆必须有证据来源（消息、记录、导入、用户手写）；用户手写的 `trust=user`、`confidence=1`。

### 4.2 审阅队列

- 候选按作用域与机器人分组；显示内容、证据片段、冲突的现有记忆与差异。
- 操作：批准、编辑后批准、拒绝（可选“不再提取此类”生成负例）、合并到现有。
- 未处理的候选 14 天后过期（保留在谱系中标记 `expired`）。

### 4.3 生命周期与夜间整理

- 衰减：有效重要度 = `importance × 0.5^(距上次使用天数 / 半衰期)`，半衰期按种类（`fact` 180 天、`todo` 14 天、`result` 365 天、`preference` 与 `profile` 不衰减）。
- 夜间作业（每用户，后台车道，可延后到低谷）：合并近重复、标记矛盾送审、归档低于阈值且 90 天未用的条目、过期 `valid_until`、重新嵌入（模型更换时）。
- 用户反馈“错误”立即降为 `archived` 并生成负例评估用例；“过时”设 `valid_until=now`。
- 删除：内容与嵌入立即删除；谱系与墓碑保留 30 天后清除。

### 4.4 嵌入选型（M3-08）

在中英混合个人数据集与公开基准上比较 2–3 个候选（含一个可本地运行的模型）；指标：召回@10、nDCG@10、费用、延迟；结论写入 `docs/development/m3-embedding-selection.md`，档案 `embed` 默认绑定据此设置。更换模型走重新嵌入作业，期间新旧并存、按模型过滤检索。

### 4.5 评估框架（M3-07）

| 套件 | 内容 | 门槛（发布 M3） |
| --- | --- | --- |
| 公开基准 | LongMemEval 子集、LoCoMo 子集（只用许可允许的部分，数据不入库，下载脚本） | 不低于基线配置 |
| 个人金标准 | 用户（开发者自用实例）标注的 ≥ 100 条查询 → 期望记忆 | 召回@5 ≥ 0.8 |
| 场景测试 | 跨项目泄露、过时事实被新事实取代、偏好变化、矛盾处理 | 泄露 0，其余全部通过 |
| 回放对比 | 录制的真实会话在新旧配置下的编译结果差异，人工抽查 | 无回归标记 |
| 蒸馏 | 标注对话 → 期望候选 | 精确率 ≥ 0.85，召回 ≥ 0.6 |

`mantle-eval run <suite> [--config]` 命令；结果写 `eval_runs`，CI 每晚运行场景测试与蒸馏套件（模型录制回放），配置变更 PR 必须附报告。

## 5. 权限与安全

- 记忆读取受 RLS 与机器人知识边界双重约束。
- 公开基准数据不提交到仓库。
- 评估用例来自用户数据时属于该用户（租户表），不进入共享报告，报告只含指标。

## 6. 性能

检索 p95 < 80 ms（每用户 10 万条）；夜间整理每 1 万条 < 2 分钟（不含模型调用）。

## 7. 测试与验收

契约测试（fake 与 PostgreSQL）；衰减与整理的时钟测试；审阅操作的端到端；评估门槛作为 M3 退出条件。

## 8. 工作项

M2-04、M3-04、M3-05、M3-07、M3-08。
