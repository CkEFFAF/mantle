# m28 知识导入

里程碑：M3 · 包：`mantle.imports` · 依赖：m01、m02（蒸馏）、m14（审阅）、m13（信任）、m29（作业队列）、m24（上传 blob，M4 前用临时上传目录） · 技术设计：[模块 28](../../mantle/design/technical-design.md#module-28-knowledge-import)

## 1. 范围

从其他助手与旧系统导入历史，转换为会话、记录与记忆候选。导入数据全部为 `untrusted`，记忆走审阅。

## 2. 数据模型（迁移 0022 的一部分）

`import_jobs`：`id`、`owner_*`、`recipe`（`chatgpt|claude|octopus|markdown|jsonl`）、`status`（`uploaded|parsing|preview|importing|distilling|review|done|failed|cancelled`）、`source_blob`（上传引用与哈希）、`options jsonb`（目标作用域、时间范围、包含会话、是否蒸馏）、`stats jsonb`（会话数、消息数、附件、候选数、跳过数及原因）、`error_code`、时间戳。导入的对象带 `source = {import_job_id, original_id}`，用于幂等与撤销。

## 3. 接口

HTTP：`POST /v1/imports`（上传，multipart 或分块，上限 2 GB）、`GET /v1/imports/{id}`（状态、统计、预览样本）、`POST /v1/imports/{id}/confirm`（带选项）、`POST /v1/imports/{id}/cancel`、`DELETE /v1/imports/{id}/data`（撤销导入：删除该任务产生的全部对象）。

```python
class Recipe(Protocol):
    name: str
    def sniff(self, path) -> bool
    def parse(self, path) -> Iterator[ImportItem]     # 流式，不整体载入内存
```

`ImportItem`：`conversation`（标题、时间、消息列表、附件引用）、`note`、`record`、`memory_hint`（源系统已有的记忆，如 ChatGPT “记忆”）。

## 4. 行为

1. 上传 → 计算哈希（同一用户同一哈希重复上传提示已导入）→ `sniff` 识别配方。
2. 解析预览：抽样 20 条与统计，用户选择范围与目标作用域后确认。
3. 导入：批量写会话与消息（`trust=untrusted`、保留原时间戳、作者映射：用户 → 本人，助手 → 标注来源的系统机器人“导入的 ChatGPT”）；附件存 blob。
4. 蒸馏（可选，默认开）：逐会话入后台车道，可延后至低谷；`memory_hint` 直接成为候选；全部候选进入审阅队列（按导入任务分组，支持批量批准）。
5. 幂等：以 `(import_job_id 来源, original_id)` 去重，重跑不产生重复。

配方要点：

- **ChatGPT**：导出 zip 中 `conversations.json`（树形 `mapping`，取当前分支 `current_node` 回溯；跳过系统与隐藏消息）。
- **Claude**：导出 zip 中 `conversations.json`（`chat_messages` 线性列表）、`projects`（项目文档作为记录）。
- **Octopus**：从旧实例导出包（M3-11 先定义导出格式与导出脚本）：会话、机器人定义（映射为角色模板最接近者并保留原指令）、记忆（作为候选，信任按原系统来源）、设备列表（只作为提示，需重新登记）。
- 未知字段忽略并计入 `stats.skipped`，不失败。

## 5. 权限与安全

- 上传文件当作不可信：zip 解压检查路径穿越与解压炸弹（总解压上限 10 GB、单文件 2 GB、文件数 100 万）；JSON 流式解析深度限制。
- 导入只写入导入者自己的作用域。

## 6. 性能

10 万条消息的导入（不含蒸馏）< 10 分钟；内存峰值 < 500 MB。

## 7. 测试与验收

- 每个配方的夹具（合成的小导出文件，格式以真实导出结构为准；真实样本不入库）；分支选择、附件、未知字段。
- 安全：路径穿越、zip 炸弹、深度嵌套 JSON。
- 幂等重跑；撤销导入删除全部派生对象（含记忆与候选）。
- 旅程 5（m30）：导入 ChatGPT 导出 → 审阅 → 检索使用了新记忆。
- Octopus 迁移演练报告 `docs/development/m3-octopus-migration.md`。

## 8. 工作项

M3-09、M3-10、M3-11。
