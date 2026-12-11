# m02 情节、写入器与上下文编译器

里程碑：M3 · 包：`mantle.context`（编译器）、`mantle.memory`（情节、写入器） · 依赖：m01（记录、记忆）、m13（信任）、m14（记忆模型、评估）、m27（模型网关 `embed`、档案 `summarize`、`distill`） · 技术设计：[模块 2](../../mantle/design/technical-design.md#module-2-context-compiler-and-distiller)，M3 部分以设计文档“M3 redesign: memory and import”页签（2026-12-10）为准

## 1. 范围

M3 让机器人记得住。机器人看到的一切先切成**情节**（可检索的历史），**写入器**把情节变成直接提交的记忆，**编译器**在每次模型调用前把记忆与会话组装成三块上下文。原生机器人、设备上的本地代理（F-02）和导入的历史走同一条路径。只有与已确认记忆冲突的改动才询问用户，没有逐条审阅队列。

## 2. 数据模型

迁移 0037：`episodes`（`id`、`owner_*`、`scope_id`、`source_kind` ∈ `conversation|run|agent_session|import`、`source_id`、`started_at`、`ended_at`、`title`（≤ 120 字符）、`summary`（≤ 300 词）、`message_ids uuid[]`、`trust`、`provenance`、`status` ∈ `active|archived`、`last_used_at`、时间戳；全文列）与 `episode_embeddings`（结构同 `memory_embeddings`）。

迁移 0038：`context_traces`（`run_id`、`owner_*`、`blocks jsonb`（每块的条目、得分、token 数）、`prefix_hash`、`tokens`、`created_at`），30 天后由维护作业清除。追踪保存每个运行最近一次编译的标识和计数，界面仅在属主会话中读取。

写入器使用的 `memory_lineage`、`memory_questions` 见 m14 §2。

## 3. 接口

```python
class EpisodeCutter(Protocol):
    async def close(self, ctx, source: EpisodeSource) -> list[Episode]   # 切分、摘要、入嵌入队列

class MemoryWriter(Protocol):
    async def write(self, ctx, episode: Episode) -> WriteReport          # 一次模型调用 → 操作列表 → 提交

class ContextCompiler(Protocol):
    async def compile(self, ctx, req: CompileRequest) -> CompiledContext

@dataclass(frozen=True)
class CompileRequest:
    bot: Bot; run: Run | None; conversation_id: UUID | None
    query: str
    model: ModelInfo                       # 窗口、输出预留
    blocks: frozenset[Literal["stable", "recalled", "conversation"]]  # 本地代理不要 conversation
    exclude_ids: frozenset[UUID] = frozenset()                        # 本会话已发送的条目

@dataclass(frozen=True)
class CompiledContext:
    messages: tuple[ModelMessage, ...]
    included: tuple[IncludedItem, ...]     # id、种类、得分、块、token
    prefix_hash: str
```

HTTP：`GET /v1/episodes?scope=&q=`、`GET /v1/episodes/{id}`、`GET /v1/runs/{id}/context`、`POST /v1/context/preview`。

## 4. 行为

### 4.1 情节

- 关闭时机：会话空闲 30 分钟、运行结束、本地代理会话结束或空闲 30 分钟、导入批次完成。
- 切分与摘要：档案 `summarize`（本地模型，见 §4.6）按话题切分，每段一个情节；标题、≤ 300 词摘要、消息范围。用户轮次少于 3 的会话只保存情节，不交给写入器，除非有人要求记住。
- 信任取本次模型调用的全部输入与模型输出的最低级别（m13）。每个情节链接其话题实际涵盖的原始消息。
- 存量迁移将每条 M2 `summaries` 行转换为一个情节，链接原摘要覆盖的完整消息前缀，并排队做本地嵌入。迁移沿用旧摘要文字，按情节的长度上限截取。聊天界面继续显示原有摘要。
- 分批处理时只在消息之间截断。一条消息超出常规批次预算时，单独送给摘要模型处理。消息编辑或撤回会清除受同批输入影响的派生情节及其嵌入，重新处理仍可读取的证据。
- M3-03 从会话与运行中读取已持久化的消息。可继续的 ACP 会话从最后一个已保存的消息接续，等会话空闲 30 分钟且没有进行中的 ACP 调用才关闭。M3-07 接入完整的本地代理记忆会话，M3-08 接入导入批次。
- 情节不被写入器修改；一年未使用归档。归档情节只能经 `recall` 工具显式检索。

### 4.2 写入器

1. 输入：情节摘要与其消息（截断至 8,000 token），以及目标作用域内向量最相近的 10 条活跃记忆。
2. 一次档案 `distill` 调用，结构化输出为**对记忆的操作**：`add`、`reinforce(id)`、`update(id, text)`、`supersede(id, text)`、`expire(id)`，每条附证据引用（消息 id）与种类、建议作用域、置信度、`valid_until`。
3. 自动提交与询问：

| 操作 | 自动提交 | 询问用户 |
| --- | --- | --- |
| `add` | 总是；层级按证据（m14 §4.1） | 从不 |
| `reinforce` | 总是；追加证据，可能晋级 | 从不 |
| `update`、`supersede` | 目标为 `observed` 或 `tentative` | 目标为 `confirmed` 且证据不是用户本人更新的陈述；或两条都是 `confirmed` |
| `expire` | 目标为 `todo` 或有时效的 `fact` | 目标为已确认的 `decision` 或 `preference` |

4. 不可信证据只能 `add`（层级至多 `tentative`）或 `reinforce`；旧陈述永不取代较新的条目。
5. 放置：情节最窄作用域（任务 → 项目 → 机器人）；只有用户本人陈述的偏好进入个人作用域或档案；不越过机器人知识边界（m08 §4.3）。
6. 提交：同一事务写记忆、`memory_lineage`（前后文本）、事件 `memory.written`。
7. 询问：生成 `memory_questions`（新旧文本、来源与日期、选项“用新的 / 保留旧的 / 都保留”）。每用户每天至多 3 条以选择块发到产生它的会话（与 F-01 审批同一机制），其余留在记忆面板；14 天未答自动关闭，保留旧条目。
8. 机器人 `memory.remember` 工具与用户编辑不经写入器，直接写入。

### 4.3 编译器：三块

| 块 | 内容 | 默认上限 | 缓存 |
| --- | --- | --- | --- |
| 稳定块 | 平台规则、角色与机器人指令、已确认的档案与偏好、置顶项 | 档案 800 token，置顶 1,500 token | 供应商前缀缓存；记录 `prefix_hash` |
| 召回块 | 本条消息的最佳记忆（≤ 15 条）、≤ 3 个情节片段、插件上下文（如最新实验） | 1,800 token | 每轮 |
| 会话块 | 本会话较早部分的情节摘要，然后是最近轮次原文（至少最近 6 轮） | 剩余全部 | 每轮 |

当前消息总在最后且不截断。窗口紧张时先缩召回块，再把旧轮次换成情节摘要；稳定块与当前消息不截断。

原生任务恢复时，以该任务最新的完整用户消息为当前消息。会话块的原文及较早情节均须归属当前任务。独立的召回块继续遵循机器人的作用域授权。

编译器解析当前作用域、机器人和个人作用域中的置顶引用，并检查目标的实时状态与机器人权限。记录和记忆使用当前内容，作用域使用标题，网址作为外部文本送入模型。调试预览与实际运行使用同一组可用工具及其定义预算。

### 4.4 召回与评分

- 候选：全文前 40 + 向量前 40，倒数排名融合（k = 60）。
- 记忆写入同步维护按属主索引的词项。普通全文查询先查一个必须出现的词项，再用原全文表达式对同一作用域内的候选排序。复杂表达式按原全文条件搜索。
- 迁移 0038 为 Qwen3-Embedding-0.6B 与 BGE-M3 的 1,024 维记忆向量建立各自的 HNSW 部分索引。情节沿用 0037 的向量索引。过滤作用域、状态、模型和日期后，向量候选不足时对相应数据执行精确排序。
- 得分 = 相关度 × 层级权重（`confirmed` 1.0、`observed` 0.8、`tentative` 0.5）× 按种类的新鲜度（半衰期：`todo` 14 天、`fact` 180 天；`decision`、`preference`、`profile` 不衰减）× 作用域接近度（任务 1.0、项目 0.9、机器人 0.8、个人 0.7）。
- MMR（λ = 0.7）去冗余；低于相关度下限的条目不放入（“谢谢”之类的消息不带召回块）。
- 渲染：每条一行，`[m6f1c · decision · 3dssg] 所有消融实验使用 VG150 划分。`
- `memory.recall` 工具扩展为同时检索情节与归档条目，可按种类、作用域、日期过滤；机器人用它回答关于过去的问题，而不是在每轮提示中携带历史。
- 显式召回发给模型前重新校验条目的内容、状态和机器人权限。若来源已撤回，同一运行随后发送的消息仅带仍获授权的证据。原生运行的恢复检查点只记录工具的执行状态，模型可按当前权限重新读取所需内容。
- 使用反馈：回复引用了条目 id 或复述了其特有词语即视为使用，更新 `last_used_at`、`use_count`。

### 4.5 预算与 token 计数

预算 = 上下文窗口 − 输出预留 − 工具定义 − 10%。成功执行编译后的请求时，迁移 0038 扩展的 M2 用量记录只保存供应商标识、UTF‑8 提示字节数和原有的实测输入 token 数。每个用户按供应商取上一完整 UTC 周的字节与 token 比例的第 20 百分位，至少需要 12 个样本。缺少样本时按每 token 3 字节估算，有样本时在每 token 1–3 字节间取值。结合所有可用候选模型中最保守的估算，供任务与预览共用。校准沿用已有请求的用量，无需下载分词器或请求供应商。

上下文窗口来自聊天档案实际绑定的模型。选择能够容纳稳定块与当前消息的最小窗口，后续候选模型至少具备该窗口。模型目录尚无窗口资料时按 4,096 token 估算。预览估算显示的上下文。原生运行预算还计入实际装载的工具定义。

### 4.6 本地模型

`summarize` 与 `distill` 档案默认绑定本地模型：首选 GPU 设备上的 `model.complete` 设备操作（设备端由 Ollama 或 llama.cpp 提供），否则服务器 CPU 上的小模型。M3-02 在写入器评估集上比较 Qwen3 指令模型的不同规模，取通过门槛的最小者。没有可达的本地模型时，情节与写入作业留在后台车道等待。托管模型只在用户开启回退时使用，默认每天上限 0.50 USD。

用户通过模型设置为后台摘要与蒸馏单独选择一个托管模型，默认关闭，改动需要浏览器会话和 CSRF 校验。首版支持个人 OpenAI 账户的官方 HTTPS 接口。管理员在模型目录登记支持 JSON 的带日期模型快照、上下文窗口和标准档美元费率。普通路由档案和机器人档案独立于此设置。后台作业只在设备与服务器本地路径不可用后检查用户选择。托管输出按供应商来源标为 `untrusted`。

每天按 UTC 划分预算，每个用户的上限为 0.50 USD。发送前使用完整输入窗口和显式输出上限估算最高费用，在 PostgreSQL 中锁定用户设置后按当前 UTC 日期预留金额。所有进程共用同一天的预留与已结算金额，切换模型、删除账户或关闭设置都保留当日用量。响应提供有效用量时按登记费率结算，超时、取消或用量不明时保留预留。取消设置后，后续请求无法预留。预算不足时后台作业继续等待本地模型或下一日额度。

### 4.7 本地代理（F-02 运行时）

- 上下文输入：新开 ACP 会话时，编译器生成稳定块与召回块，放在首条提示前（“Context from Mantle”）。同一会话后续提示只带增量：本会话尚未发送的召回条目，≤ 600 token；已发送 id 与 ACP 会话 id 一起存于运行检查点。
- 工具：`session/new` 传入一个 MCP 服务器（设备客户端为该会话启动的 stdio 进程），提供 `memory.recall`、`memory.remember`、`records.query`、`experiments.list`、`experiments.get`。调用经本地管道到设备客户端，再经设备已认证的连接（新帧 `call`，带 `run_id`）到网关。网关只接受该设备上该运行的调用仍活跃时的请求，并按机器人知识边界检查。不向代理提供任何令牌（代理能读到自己的环境与文件）。
- 记忆输出：设备已把代理的文本、工具调用和计划作为日志行流回；运行时保存为运行记录，会话结束或空闲 30 分钟切为情节，交给写入器。
- 信任：用户提示 `trusted`；可观察的动作（写入的文件、命令与退出码、测试结果）`internal`；代理自由文本 `untrusted`。代理调用 `memory.remember` 写 `tentative`，若用户本轮提示要求记住则为 `observed`。
- 不支持 MCP 的代理：设备客户端把简报写到工作目录的 `.mantle/context.md` 并提示代理读取；此时没有记忆工具。

## 5. 权限与安全

- 编译只读请求主体可读的作用域（RLS），并按机器人知识边界过滤；跨项目泄露为零（m14 场景套件）。
- 不可信片段的定界与转义见 m13；不可信证据产生的记忆至多 `tentative`。
- 上下文追踪只对属主开放。
- 设备 `call` 帧只在对应 invoke 活跃时有效；工具调用按机器人授权，不按设备授权。

## 6. 性能

编译 p95 < 150 ms（每用户 10 万条记忆，不含查询嵌入；查询嵌入每条消息计算一次）。情节与写入器在后台车道异步运行，不阻塞回复。

夜间基准使用 `uv run --locked pytest -s tests/integration/context_compile_load.py`。它在可销毁的 PostgreSQL 数据库中写入 10 万条带 1,024 维合成向量的记忆，用预计算查询分别测量召回与编译，并检查纯向量命中和作用域隔离。

## 7. 测试与验收

- 编译黄金测试：固定数据 + 固定查询 → 各块条目与顺序快照；预算边界（刚好、超出、极小窗口）；相关度下限。
- 写入器：录制回放的模型回复下，每种操作 × 层级 × 信任的提交或询问分流；旧陈述不取代新条目；撤销恢复前文。
- 本地代理：假 ACP 代理通过 MCP 调用 `memory.recall` / `memory.remember`；运行结束后的调用被拒绝；会话转为情节。
- 评估门槛见 m14 §4.6。

## 8. 工作项

M3-03（情节）、M3-04（编译器）、M3-05（写入器）、M3-07（本地代理）。
