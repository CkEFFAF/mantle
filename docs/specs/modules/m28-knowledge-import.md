# m28 知识导入

里程碑：M3 · 包：`mantle.importer` · 依赖：m01、m02（情节、写入器）、m13（信任）、m14（层级、撤销）、m29（作业队列）、m24（上传 blob，M4 前用临时上传目录） · 技术设计：[模块 28](../../mantle/design/technical-design.md#module-28-knowledge-import-skill)，M3 部分以设计文档“M3 redesign: memory and import”页签（2026-12-10）为准

## 1. 范围

把其他助手与旧系统的历史整段导入，成为会话与可检索的情节。只有用户本人说过的话会变成记忆，而且只是 `tentative`，因此大规模导入不需要审阅。适用于 ChatGPT、Claude 与 Octopus；其他格式的代理技能（模块 28 的 Knowledge Import Skill）在 M3 之后。

## 2. 数据模型

迁移 0041：`import_jobs`（`id`、`owner_*`、`recipe` ∈ `chatgpt|claude|octopus|mantle`、`status` ∈ `uploaded|parsing|preview|sampling|importing|summarizing|writing|done|failed|cancelled|undoing|undone`、`source_path`（M4 前为临时上传路径）、`source_sha256`、`options jsonb`（作用域映射、排除的会话与时间段）、`stats jsonb`（会话、消息、情节、记忆条数，跳过数及原因）、`progress jsonb`（按会话的检查点）、`error_code`、`version`、时间戳）。

导入产生的会话、消息、情节、记录与记忆在 `provenance` 中带 `{import_job_id, original_id}`；同一迁移为 `conversations` 增加 `provenance` 列（其余表已有），并在这些表的 `provenance->>'import_job_id'` 上建部分索引，用于幂等与撤销。

## 3. 接口

HTTP：`POST /v1/imports`（multipart 上传，≤ 2 GB）、`GET /v1/imports/{id}`（状态、统计、20 条样本、时间估计）、`POST /v1/imports/{id}/sample`（先导入 20 个会话）、`POST /v1/imports/{id}/confirm`（带映射与排除）、`POST /v1/imports/{id}/cancel`、`DELETE /v1/imports/{id}/data`（撤销）。

命令：`mantle-admin import octopus --dsn <旧库>`（输出导入包）。

```python
class Recipe(Protocol):
    name: str
    def sniff(self, path: Path) -> bool
    def parse(self, path: Path) -> Iterator[BundleEntity]     # 流式，不整体载入内存
```

导入包 `mantle-import/v1`：JSON Lines 加清单；实体 `source`、`conversation`（标题、时间、消息：角色、作者、文本、时间戳、附件引用、分支父消息）、`memory`（平台记忆与自定义指令）、`document`；每个实体保留原 id。

## 4. 行为

1. **上传**：计算 SHA-256；同一用户的重复上传提示已导入。`sniff` 识别配方。
2. **解析与预览**：统计、时间范围、20 个样本会话、按本地模型估计的耗时。解析时按常见密钥模式（API 密钥、令牌、口令字段）脱敏。
3. **映射**：来源中的项目映射为 Mantle 项目作用域，其余进入个人作用域；可排除会话或时间段。
4. **样本运行**：先导入 20 个会话并走完情节与写入器，用户检查质量与速度后再确认全量。
5. **写会话**：每批 500 条消息一个事务，保留原时间戳；用户消息作者为本人，助手消息作者为只读的导入机器人（如“ChatGPT（导入）”）。按 `(import_job_id, original_id)` 幂等。
6. **情节**：本地模型切分与摘要（m02 §4.1），后台车道，按会话记录检查点，中断后继续。
7. **写入器（导入模式）**：

| 导入内容 | 结果 |
| --- | --- |
| 用户关于自己、工作与选择的陈述 | `tentative` 记忆，之后按使用晋级 |
| 对方助手说的话 | 只进入情节，可经 `recall` 检索，从不成为记忆 |
| 平台保存的记忆与自定义指令 | `tentative` 的 `preference`、`profile` |
| 90 天前的 `todo` 或有时效的事实 | 以已过期状态导入 |
| 文档 | `untrusted` 记录，除非用户标为本人所写 |

导入的陈述永不取代较新的记忆；两个平台中的同一偏好合并为一个条目、两个来源。导入不产生询问。
8. **报告**：新增的会话、情节、记忆，跳过的内容及原因。
9. **撤销**：`DELETE /v1/imports/{id}/data` 在后台分批删除该任务产生的会话、消息、情节、记录、记忆与谱系。

配方要点：

- **ChatGPT**：导出 zip 中 `conversations.json`（树形 `mapping`，取 `current_node` 回溯的当前分支；跳过系统与隐藏消息）。
- **Claude**：导出 zip 中 `conversations.json`（`chat_messages` 线性列表）与项目文档（作为记录）。
- **Octopus**：`mantle-admin import octopus` 读取旧库生成导入包：会话；机器人（保留原指令，映射到最接近的角色模板）；记忆（初始为 `tentative`，旧服务有手写证据且本人核对保存的变为 `confirmed`）；设备只作为提示，需重新登记。
- 未知字段忽略并计入 `stats.skipped`，不失败。

## 5. 权限与安全

- 上传文件不可信：zip 检查路径穿越与解压炸弹（总解压 ≤ 10 GB、单文件 ≤ 2 GB、文件数 ≤ 100 万）；JSON 流式解析限制嵌套深度。
- 导入只写入导入者自己的作用域；导入机器人只读，不能被路由或执行。
- 解析器在网关之外的作业进程中运行，不执行导入内容中的任何代码。

## 6. 性能

1 万个会话（约 20 万条消息）的解析与写入 < 10 分钟，内存峰值 < 500 MB。情节与写入器随后在本地模型上后台运行，进度显示在导入页面。

## 7. 测试与验收

- 每个配方的合成夹具（结构以真实导出为准，真实样本不入库）：分支选择、附件、未知字段、密钥脱敏。
- 安全：路径穿越、zip 炸弹、深度嵌套 JSON。
- 幂等重跑；样本运行后全量不重复；撤销删除全部派生对象。
- 导入模式写入器：对方助手内容不产生记忆；旧陈述不取代新记忆；跨平台合并。
- 旅程 5（m30）：导入 ChatGPT 导出 → 机器人用导入的历史回答。
- Octopus 迁移演练报告 `docs/development/m3-octopus-migration.md`。

## 8. 工作项

M3-08（导入与配方）、M3-11（Octopus 迁移）。

## 9. M3-08 实现约定

以下约定细化以上设计。操作和实测数据见[导入说明](../../development/m3-knowledge-import.md)。

- 使用 `Archive.parse()` 在同一个受限流中识别输入、选择解析逻辑和统计未知字段，避免预检后再次读取整个文件。限制解压总量 10 GiB、单文件 2 GiB、中央目录 32 MiB、成员 100 万、JSON 深度 64、单词元 1 MiB、单对象计量 8 MiB、实体 25 万、源项目 500。未读取附件二进制。预览时长按本地配置和数量估算。
- `GET /v1/imports` 返回本账号最近 20 个任务。上传要求已完成二次验证的浏览器会话。样本与确认请求的正文包含 `version`、`projects`、`exclude`、`since`、`until`，停止和移除要求 `?version=`。试导入真实写入并固定范围，继续时从同一检查点接续。相同摘要直到撤销完成后才允许重新上传。
- 解析期间保留 `uploaded`，按批次把模型分析和存储包含在 `sampling` 或 `importing` 中。工作进程在事务外本地分析，模型仅能选择用户原话的序号，无可用模型时使用本地摘取。每批情节、谱系与检查点一起提交，无需再投递通用写入器作业。导入会话已归档，助手使用任务 ID 作为只读作者，没有可执行的机器人身份。
- `import_memory_sources` 通过含属主的复合外键记录同一作用域内合并的偏好与各自证据。移除时保留其他来源和用户后来改写的正文，清理本次导入产生的历史快照。
- 旧库命令增加必填的 `--user-id` 与 `--output`，DSN 可通过 `MANTLE_OCTOPUS_DSN` 提供。单账号只读导出会话，原机器人指令、建议模板和设备提示只进入不可信笔记。独立记忆服务的提取及手写来源确认见 §10。可编辑的中间文件不能自行声明 `confirmed`。

## 10. M3-11 旧库记忆与手写核对

- 原命令保持默认行为。显式指定 `--memory-source shared|separate` 并给出新的 `--report` 路径才读取 PostgreSQL 记忆表。仅选旧账号私有机器人，校验配置后端，按旧服务的命名规则匹配命名空间。要求旧库使用 ASCII 机器人 ID，命名空间与任何其他机器人冲突时拒绝。只读连接按可重复读快照访问，禁止自动使用旧库中保存的连接信息。独立库另需 `MANTLE_OCTOPUS_MEMORY_DSN` 和逐个指定的 `--memory-agent`，读取正文前核对每个命名空间的非空会话链接。
- 取有效、未被替换的原子记忆。按命名空间与原 ID 的组合摘要生成稳定标识。按类别转换偏好、决定、待办，其他保守地保存为事实。超过 4000 字、空白和触发脱敏规则的记忆只计入跳过数。报告仅含汇总、摘要与候选动作。匹配新增或修订日志必须是唯一的用户操作，实体、目标、时间及正文一致。新增另验人工候选，修订另验旧记录指向当前条目。
- `POST /v1/imports/{id}/octopus-review` 限浏览器会话和有效 CSRF。请求为 `{source_sha256, candidates: [{original_id, content_sha256}]}`。最多 20 个原 ID，不可重复。空列表只核验导入包。任务须是本人已完成的 Octopus 导入。跨账号返回 404，文件不匹配、任务状态冲突或重复候选返回 409，结构非法返回 422。
- 按来源关联、个人根作用域、主来源 ID、正文摘要、有效期及未改动的初始版本筛选。返回 `{memory_id, original_id, content, version}` 数组。核对只读且不缓存，不提升任何内容的信任。原始报告未签名，不能替代人的判断。原设计中旧库手写内容确认为 `confirmed` 的步骤放在本人逐条查看之后，沿用 `PATCH /v1/memory/{id}` 的正文和版本检查。详见[演练报告](../../development/m3-octopus-migration.md)。
