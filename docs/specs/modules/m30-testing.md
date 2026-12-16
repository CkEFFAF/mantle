# m30 测试策略与端到端旅程

里程碑：全部 · 位置：`tests/`、`sim/`、`bench/`、`clients/web/e2e/`、`.github/workflows/` · 技术设计：[模块 30](../../mantle/design/technical-design.md#module-30-testing-strategy)

## 1. 测试分层

| 层 | 内容 | 工具 | 运行 |
| --- | --- | --- | --- |
| 单元 | 纯逻辑：评分、路由、权限解析、放置、锚点、配额窗口、峰谷时段、滑块判定 | pytest、Hypothesis；前端 Vitest | 每个 PR |
| 契约 | 每个存储契约对 fake 与 PostgreSQL；每个供应商与代理适配器对录制流量 | pytest | 每个 PR |
| 集成 | 模块 + 真实 PostgreSQL（+ 对象存储） | Testcontainers / Compose | 每个 PR |
| 隔离 | 目录检查、跨租户查询注册表、API 跨租户模糊测试、升级后隔离 | pytest | 每个 PR |
| API | OpenAPI 生成的属性测试 | Schemathesis | 每个 PR |
| 端到端 | 产品旅程，浏览器 + 模拟设备 | Playwright | 冒烟每个 PR，完整每晚 |
| 设备实验室 | Windows、macOS、Linux 真机，一台中继后的 GPU 服务器 | 手动触发 + 每晚 | M1 起 |
| 性能与浸泡 | 模块 29 目标 | `mantle-bench`、k6 | 每晚 / 每周 |
| 故障注入 | 崩溃、网络分区、供应商宕机、时钟跳变 | Toxiproxy、进程终止、故障钩子 | 每周 |

## 2. 现有约定（必须沿用）

- 契约测试：`@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))`。
- 集成测试的数据库 fixture `migrated_database`（会话级）：0001 → 种子数据 → head → 降级到 0001 → head；测试结束降级到 base。
- 每个修改共享种子数据的测试在结束时恢复（事务回滚或显式清理）。
- `@tenant_query` 注册表与 `TENANT_READS` 一一对应（`test_every_postgres_repository_method_is_registered_and_covered`）。
- 目录测试：`public` 每张表的 owner 列、强制 RLS、四条策略、全局属主约束、属主不可变触发器、外键包含 `owner_id`；`auth` 权限白名单；`admin` 只有函数执行权限且函数为 `SECURITY DEFINER` 并固定 `search_path`。
- 静态规则：SQL 不得拼接；`auth.` 表只在 `substrate/auth.py`；`Principal` 只在 `mantle.auth` 签发；`TenantContext` 只由 `Principal` 派生。
- 测试中弃用警告视为错误；`asyncio.run` 禁用。

## 3. 模拟器与夹具

| 工具 | 位置 | 里程碑 |
| --- | --- | --- |
| 设备模拟器（协议 v4 参考实现，可配置库存、能力、延迟、故障，单机上千个） | `sim/device.py` → `sim/devices/` | M1 |
| 供应商模拟器（OpenAI 兼容、DeepSeek 余额、OpenCode Go 用量、限速头、配额状态、峰谷时段） | `sim/provider.py` | M0，M2 扩展 |
| 模型录制回放（规范化请求哈希；磁盘夹具格式 `tests/fixtures/models/*.jsonl`） | `mantle.models.replay` | M0，M2 扩展 |
| 邮件 fake（记录发送内容）与 Mailpit | `mantle.auth.mail` | M1 |
| 网络模拟（Toxiproxy） | Compose profile `chaos` | M6 |
| 工作流时钟（可推进的 `FakeClock`） | `mantle.core.fakes` | M5 |
| 代理测试桩（假 ACP 代理） | `sim/acp_agent.py` | M6 |
| 合成数据生成器 | `mantle.bench.dataset` | M0，各里程碑扩展 |

CI 永不调用真实模型、供应商或邮件服务。

M1 浏览器旅程使用一次性 PostgreSQL 测试库、回环网关、进程内邮件夹具和 v4 模拟设备。浏览器验证滑块界面的备用邮件路径，拖动采样由前端组件测试验证。旅程调用实际注册、会话、设备登记和共享接口。通过 `uv run pytest tests/integration/web_journey.py -s` 单独运行，需提前构建 Web 客户端并安装 Playwright 浏览器。

M2 每个 PR 运行 `clients/web` 的 `npm run e2e:m2`，用 HTTP 和 WebSocket 夹具驱动真实工作区。在 Python 集成套件中，聊天与任务同时经过实际 PostgreSQL、网关、监督器和供应商模拟器。

夜间运行 `uv run --locked pytest tests/integration/web_m2_journey.py -s`。旅程 7 使用构建后的工作区、回环网关、临时 PostgreSQL 和 OpenCode Go 模拟器。测试验证三个任务同时运行、歧义选择、超限排队、取消后的槽位接续和另一个机器人的独立回复。模拟器账本与 Mantle 持久化汇总使用同一批请求对账。

## 4. 端到端旅程

每条旅程同时是原型中的演示路径，作为对应里程碑的退出门槛。

| # | 旅程 | 里程碑 |
| --- | --- | --- |
| 1 | 以滑块注册；用令牌登记笔记本和工作站；经工作站中继加入 GPU2；添加 DeepSeek 与 OpenCode Go 密钥；创建项目 | M1（前半）、M6（中继）、M2（密钥） |
| 2 | 夜间实验循环：笔记本休眠、工作转移、问题汇入早间摘要 | M5 |
| 3 | 与 Claude Code 的编码任务：委派、提权审批、交给服务器、拉取请求 | M6 |
| 4 | 邀请实验室同学使用设备（选定权限）；对方运行作业；拥有者撤销 | M1（邀请与撤销）、M6（作业） |
| 5 | 导入 ChatGPT 导出、审阅、确认检索使用了新记忆 | M3 |
| 6 | 在 Word 文档中对选区评论，机器人以修订建议回复，接受 | M4 |
| 7 | 三个并发任务；含糊消息让机器人询问属于哪个任务 | M2 |
| 8 | 在新主机上从备份恢复整个服务器并重新连接设备 | M7 |

## 5. 每次故障测试后检查的不变量

- 没有作业被启动两次；同一作用域内事件不丢失、不乱序。
- 没有部分写入；每个被接受的写入都在事件日志中。
- 没有跨用户可见的数据。
- 每个运行到达终态，或可见地等待并给出原因。

## 6. 覆盖要求（按领域）

每个模块规格的 §7 列出该模块必须的测试。跨领域必须项：

- 账户与会话、多用户隔离、设备共享、设备登记：见 m26 §7。
- 并发与异步：路由分类器的标注消息集（不确定必须询问）；只在安全点转向；暂停、恢复、取消语义；并行运行竞争。
- 记忆与上下文：模块 14 的评估作为发布门槛；编译器黄金测试；跨项目泄露必须为零。
- 安全：提示注入红队语料（m13）配合污染规则；依赖、密钥、静态扫描。
- 备份、恢复、升级：自动恢复演练；在匿名化快照上从上一版本迁移；新旧设备客户端混跑。

## 7. CI 工作流

| 工作流 | 触发 | 内容 | 时限 |
| --- | --- | --- | --- |
| `mantle-ci.yml` | PR、推送 main、手动 | 静态检查、单元、Compose 栈、Schemathesis、基准冒烟、集成与隔离、供应链 | < 15 分钟 |
| `codeql.yml` | PR、推送 main、每周 | CodeQL | < 20 分钟 |
| `web-ci.yml`（C-01） | PR（`clients/web/**`） | ESLint、tsc、Vitest、构建体积、Playwright 冒烟 | < 10 分钟 |
| `nightly.yml`（C-06） | 每晚 | 完整端到端、参考规模基准、设备模拟器规模测试 | 数小时 |
| `weekly.yml`（M6、M7-05、M7-06） | 每周、手动、恢复相关 PR | [Compose 隔离恢复与设备重连](../../development/m7-backup-restore.md#每周隔离演练)与[迁移失败注入](../../development/m7-migration-rollback.md)已接入。长时间浸泡、断网与进程故障待实现 | 恢复任务 15 分钟，全套目标一夜 |

## 8. 工作项

A-16、B-09、B-10、C-06，以及每个工作项自带的测试。
