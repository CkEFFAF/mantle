# 模块实现规格

每个模块一份规格，是编码的直接依据。产品论证见技术设计对应章节（每份规格开头有链接）；系统级约定（数据库、租户、错误、事件、日志、测试结构）见 [系统设计](../../system-design.md)，各规格不再重复。

## 统一结构

| 节 | 内容 |
| --- | --- |
| 头部 | 里程碑、所在包、依赖模块、技术设计章节 |
| 1 范围 | 本规格覆盖什么、明确不覆盖什么（按里程碑分版本） |
| 2 数据模型 | 表、列、约束、索引、所属模式、迁移编号 |
| 3 接口 | Python 契约、HTTP 端点、WebSocket 频道、MCP 工具、事件类型 |
| 4 行为 | 状态机、算法、默认值、边界情况 |
| 5 权限与安全 | 谁能做什么、动作类别、二次确认、限速、污染规则 |
| 6 性能 | 本模块相关的模块 29 目标 |
| 7 测试与验收 | 必须存在的测试；验收标准 |
| 8 工作项 | 对应路线图编号 |

规格中的 **必须**、**不得** 是硬性要求；**应** 是默认做法，偏离需在 PR 中说明理由；**可** 是可选。

## 索引

| 规格 | 模块 | 里程碑 |
| --- | --- | --- |
| [m01-substrate](m01-substrate.md) | 1 个人底座（作用域、记录、记忆、事件） | M1–M2 |
| [m02-context-compiler](m02-context-compiler.md) | 2 上下文编译器与蒸馏器 | M3 |
| [m03-agent-runtime](m03-agent-runtime.md) | 3 代理运行时 | M2 |
| [m04-capability-fabric](m04-capability-fabric.md) | 4 能力网络与设备协议 v4 | M1、M5、M6 |
| [m05-plugin-system](m05-plugin-system.md) | 5 插件系统 | M4、M7 |
| [m06-gateway-api](m06-gateway-api.md) | 6 网关、API、令牌、MCP | 全部 |
| [m07-workspace-ui](m07-workspace-ui.md) | 7 工作区界面 | M1、M2、M4 |
| [m08-bots-placement-permissions](m08-bots-placement-permissions.md) | 8 机器人、放置、权限模式 | M2、M5 |
| [m09-automation](m09-automation.md) | 9 触发器、工作流、审批 | M5 |
| [m10-external-agents](m10-external-agents.md) | 10 外部代理 | M6 |
| [m11-private-networks](m11-private-networks.md) | 11 私有网络与中继 | M6 |
| [m12-offline-sync](m12-offline-sync.md) | 12 离线与同步 | M4、M6 |
| [m13-trust](m13-trust.md) | 13 提示注入与内容信任 | M3 |
| [m14-memory-quality](m14-memory-quality.md) | 14 记忆质量与评估 | M2、M3 |
| [m15-upgrades](m15-upgrades.md) | 15 版本与升级 | M7 |
| [m16-backup-export](m16-backup-export.md) | 16 备份、恢复、导出 | M7 |
| [m17-plugin-sdk](m17-plugin-sdk.md) | 17 插件 SDK 与信任 | M7 |
| [m18-wake-context](m18-wake-context.md) | 18 唤醒上下文 | M5 |
| [m19-files-documents](m19-files-documents.md) | 19 文件与文档 | M4 |
| [m20-conversations](m20-conversations.md) | 20 会话管理 | M2 |
| [m21-task-trigger-panels](m21-task-trigger-panels.md) | 21 任务与触发器面板 | M2、M5 |
| [m22-async-interaction](m22-async-interaction.md) | 22 异步交互与监督器 | M2 |
| [m23-file-transfer](m23-file-transfer.md) | 23 文件传输 | M6 |
| [m24-library](m24-library.md) | 24 项目资料库 | M4 |
| [m25-cross-cutting](m25-cross-cutting.md) | 25 横切能力（引用、搜索、注意力、撤销、交接、模板、在场、移动） | M2、M4、M5 |
| [m26-accounts-devices](m26-accounts-devices.md) | 26 账户、会话与设备登记 | M1 |
| [m27-model-gateway](m27-model-gateway.md) | 27 模型供应商、用量与路由 | M2 |
| [m28-knowledge-import](m28-knowledge-import.md) | 28 知识导入技能 | M3 |
| [m29-performance-platform](m29-performance-platform.md) | 29 性能与平台机制（队列、事件分发、缓存） | 全部 |
| [m30-testing](m30-testing.md) | 30 测试策略与端到端旅程 | 全部 |
| [m31-learning-surface](m31-learning-surface.md) | 31 学习面（学习收纳、多 Agent 生成、阅读器与标注、图解与配音、知识网、练习与考核、公开站） | ML |
| [m31a-learning-contracts](m31a-learning-contracts.md) | 31 附录：块、出处、锚点、图解组件、板书、生成任务、题目的 JSON 契约 | ML |
| [m32-research-workspace](m32-research-workspace.md) | 32 研究工作台（实验档案、研究库、队列、基线、写作） | M8 |
| [m33-paper-reader](m33-paper-reader.md) | 33 论文阅读（结构化阅读、重点标注、批注、就地问答） | M8 |
| [m34-daily-workspace](m34-daily-workspace.md) | 34 个人日常（收件箱、集合、日历与目标、例程、设备代办、日报与简报） | MD |
| [m35-workspaces-settings-memory](m35-workspaces-settings-memory.md) | 35 工作面、按工作面的设置、MCP 连接器、记忆敏感度、共享空间与审计 | MW |

`docs/specs/0001`–`0005` 是 M1 阶段 A 的细化规格，与 m26 一起使用；二者冲突时以 m26 为准。
