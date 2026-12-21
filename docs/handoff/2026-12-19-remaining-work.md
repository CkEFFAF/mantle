# 交接：剩余开发工作（2026-12-19）

本文件是 `studio/prototype-live` 分支（原始交接提交 `02cfc8c`，最新进度见下文）的交接说明：哪些已经做完、怎么做的、偏离了规格的地方、还剩什么、每一项的设计与验收要求。接手者先读 `AGENTS.md`，再读本文件，然后按 §5 的顺序开发。

> **分支验收进度（2026-12-21）** 代码截至 `e400b83`，已推送到 `studio/prototype-live`。当前迁移 0088，下一号 0089。未合并 main，未部署。线上最后记录为 studio-0059 / 0056，尚未重新核验。
>
> **本轮范围** W-06 敏感记忆与读取控制、L-13 知识记忆与每日简报已接入。W-07 的共享规则、审批、原生 Bot 提议和群组记忆读取已接入。仍待解决个人记忆与共享记忆冲突时的询问来源，详见 §4.5。Studio 沿用现有界面。共享空间管理 UI 归 W-09。
>
> **本地验证** `uv sync --locked`、Ruff 检查与格式（1,371 个文件）、mypy（766 个源文件）及 import-linter（6 项）通过。Windows 单测 2,050 项通过，4 项沿用原有 POSIX 条件。设备端 131 项通过。全量 PostgreSQL 集成测试 1,055 项通过（493.71 秒）。修复了重复保存代码卡片的事务冲突、结构化结果二次编码、共享测试遗留嵌入任务和设备进程继承无关 Mantle 设置的问题。保留原检查、超时和断言。
>
> **Linux CI** [8c7f4ab](https://github.com/CkEFFAF/mantle/actions/runs/50710585579)、[8286dba](https://github.com/CkEFFAF/mantle/actions/runs/50721142189) 和 [e400b83](https://github.com/CkEFFAF/mantle/actions/runs/50722861579) 的 `m0` 与 `supply-chain` 均通过，包含 Compose、API 契约、基准冒烟、数据库升级与隔离、凭据扫描和依赖审计。
>
> **召回与编译** PostgreSQL 16.15 / pgvector 0.8.6 在迁移 0088 下运行 `tests/integration/context_compile_load.py`，100,000 条 1,024 维记忆，40 次采样，召回 p95 为 29.32 ms，编译 p95 为 38.62 ms。只覆盖该本地样本，真实负载待验收。
>
> **Studio 验证** 构建、脚本语法、12 项看板 / 周报 / 记录测试和 36 组离线 Edge 场景通过。图解退回单场景连续 8 次通过。浏览器使用本地拦截响应，后端接口另用 PostgreSQL 验证。真实模型、设备和线上页面未验收。
>
> **首屏预算未通过** `node clients/studio/bundle-budget.mjs` 退出 1，输出 `Studio initial shell (gzip -9): 501181 bytes (target < 300000)`。主脚本 468,248、样式 31,745、启动脚本 341、HTML 847 字节。保留 W-00 门槛，继续按工作面拆包。
>
> **下一步** 继续 W-08 访问审计和导出，随后 W-04 / W-05 连接器、B-05 / B-06、W-09。保留 B-04 设备侧缺口、科研与学习收尾、论文 P 系列和日常 D-08–D-12。未配置模型的 4,096 token 回退窗口存在完整工具目录超预算的 422，正常预览只用模拟 32K 窗口验证。ACP、GPU、WebSocket、模型与账单、TTS、耳机与锁屏、真实负载、线上快照、部署前静态资源路径、公开站缓存与 CSP 继续待验收。

<details>
<summary>保留 1f8f1f9 的 W-03、W-06 先行验收和当时的待办</summary>

> **分支验收进度（2026-12-21）** 代码截至 `195d401`，已推送至 `studio/prototype-live`。本轮未新增迁移，当前 0083，下一号 0084。未合并 main，未部署。线上最后记录为 studio-0059 / 0056，本轮未核验。
>
> **W-03** 已接入定时、自提醒、事件、日常例程和科研自动规则。工作面与 Bot 的计数、下次计划、最近结果和连续失败见 §4.5。全局统计去重。保留现有 Studio 界面。
>
> **W-06 / L-13 部分完成** 已验证讲解工具、以已知联系补充学习上下文及本地敏感标签过滤。进程内 HTTP 和 PostgreSQL 验证了学习教练和其他 Bot 的可见性差异，以及移除节点后联系消失。完整工具目录在未配置模型的 4,096 token 回退窗口中会返回 422，错误为 `The query exceeds the context preview budget`。正常预览用模拟的 32K 窗口验证，未请求真实模型。
>
> **本地验证** Windows 上 `uv sync --locked`、Ruff 检查与格式（1,310 文件）、mypy（728 源文件）、import-linter（6 项）通过。单元测试 1,995 项通过，4 项沿用原有 POSIX 平台条件。PostgreSQL 16 全量集成测试 993 项通过（425.57 秒）。单独运行 `tests/integration/automation_overview_load.py` 通过，本地小数据集、进程内已登录请求预热后采样 50 次，科研工作面总览 p95 为 11.51 ms，目标 120 ms。线上压力测试待验收。
>
> **Linux CI** [Mantle CI 50693435998](https://github.com/CkEFFAF/mantle/actions/runs/50693435998) 在 `195d401` 上的 `m0` 和 `supply-chain` 均通过，覆盖 Compose 启动、API 契约、基准冒烟、PostgreSQL 升级与租户隔离。
>
> **Studio 验证** 构建、`node --check clients/studio/dist/app.js`、5 项周报测试与 35 组离线 Edge 场景通过。新增自动化场景覆盖徽标、时间线、全局切换、失败状态和迟到响应，浏览器使用本地拦截回复，后端路由另用 PostgreSQL 验证。
>
> **首屏预算未通过** `node clients/studio/bundle-budget.mjs` 退出 1，输出 `Studio initial shell (gzip -9): 488580 bytes (target < 300000)`。主脚本 456,365、样式 31,028、启动脚本 341、HTML 846 字节。W-00 保持原门槛，按工作面拆分后复测。
>
> **下一步** 按 §5 继续 W-06 和 L-13。仍需验收 ACP、GPU、WebSocket、真实模型和账单、TTS、耳机和锁屏实机、压力负载、线上快照、部署前静态资源路径和公开页 CDN 缓存与 CSP。

</details>

<details>
<summary>保留 9a5aa21 的 W-01 和 W-02 验收及当时的待办</summary>

> **分支验收进度（2026-12-21）** 代码截至 `7d1c13f`，已推送至 `studio/prototype-live`。本轮新增迁移 0083，下一号 0084。未合并 main，未部署。线上最后记录为 studio-0059 / 0056，本轮未核验。
>
> **W-01、W-02** 已在现有 Studio 中接通工作面配置、Bot 成员、切换和逐项设置。成员关系不授予项目权限。默认模型、记忆范围、通知和自动触发限制的运行时行为见 §4.5 和 m35 §4.2。保留原有分屏和设置页，未改原型。
>
> **本地验证** Windows 上 `uv sync --locked`、Ruff 检查及格式（1,296 文件）、mypy（721 源文件）和 import-linter（6 项）通过。单元测试 1,913 项通过，4 项保留原有 POSIX 平台条件。PostgreSQL 16 全量集成测试 981 项通过（449.55 秒），含租户隔离、配置版本冲突、触发器、从 0050a 和 0056 升级到 0083 的本地备份恢复与重连。
>
> **Linux CI** [Mantle CI 50687495237](https://github.com/CkEFFAF/mantle/actions/runs/50687495237) 在 `7d1c13f` 上的 `m0` 和 `supply-chain` 均通过，包含 Compose 启动、API 契约、基准冒烟、PostgreSQL 迁移升级和租户隔离。
>
> **Studio 验证** `uv run --locked python clients/studio/build.py`、`node --check clients/studio/dist/app.js` 和 `node clients/studio/e2e/offline.mjs` 通过。5 项周报测试、34 组离线 Edge 场景通过。新增工作面场景覆盖保存、刷新、切换、隐藏、排序、自定义布局、成员变更、收件人复核和设置继承。浏览器使用本地拦截回复，正式路由另用进程内 HTTP 和 PostgreSQL 验证。
>
> **首屏预算未通过** `node clients/studio/bundle-budget.mjs` 退出 1，输出 `Studio initial shell (gzip -9): 483781 bytes (target < 300000)`。主脚本 451,690、样式 30,904、启动脚本 341、HTML 846 字节。W-00 仍需按工作面拆分并复测，保持原门槛。
>
> **下一步** 按 §5 继续 W-03 自动化总览，L-13 随 W-06 推进。保留 ACP、GPU、WebSocket、真实模型和账单对账、TTS、耳机和锁屏实机、压力负载、线上快照、部署前静态资源路径与公开页 CDN 缓存和 CSP 验收。

</details>

<details>
<summary>保留 468cb36 的学习工作面验收和当时的待办</summary>

> **分支验收进度（2026-12-21）** 代码截至 `6af7f33`，补充单测 `2740f35`，均在 `studio/prototype-live`。新增迁移 0082，下一号 0083。本轮未合并 main、未部署，线上最后记录仍为 studio-0059 / 0056。保持 Studio 现有分屏、阅读器和科研库布局，未改原型及共享图解包。
>
> **本轮完成范围** 学习考核、复习证据与总览、公开站发布和撤回、个人学习资料与本人科研项目之间的引用。各项边界和提交见 §4.3。科研资料按用户选择的版本复制进学习空间，科研侧无新增写入、Bot 工具或 SDK 权限。
>
> **本地验证** Windows 上 `uv sync --locked`、Ruff 检查及格式（1,283 文件）、mypy（714 源文件）和 import-linter（6 项）通过。单元测试 1,862 项通过，4 项仅适用于 POSIX，保留原有跳过条件。PostgreSQL 16 全量集成测试 954 项通过（426.29 秒），覆盖 0082 迁移、备份恢复、发布版本冲突、计时边界和跨账号隔离。
>
> **Linux CI** [Mantle CI 50680831657](https://github.com/CkEFFAF/mantle/actions/runs/50680831657) 在 `6af7f33` 上的 `m0` 和 `supply-chain` 两项检查均通过。随后 `2740f35` 仅新增本周统计与导入服务的 4 项单测，本地全量单测已复跑。
>
> **Studio 验证** `uv run python clients/studio/build.py`、打包脚本语法、`node clients/studio/e2e/offline.mjs` 全部通过，含 5 项周报测试和 33 组离线 Edge 场景。新增 `learning-quiz`、`learning-exam`、`learning-overview`、`learning-site` 和 `learning-research`。共享图解包 21 项通过。浏览器使用本地拦截回复，另用进程内 HTTP 和 PostgreSQL 验证正式路由，未在公网发布测试资料。
>
> **首屏预算未通过** `node clients/studio/bundle-budget.mjs` 退出 1，输出 `Studio initial shell (gzip -9): 475824 bytes (target < 300000)`。主脚本 444,040、样式 30,598、启动脚本 341、HTML 845 字节。W-00 仍需按工作面拆分并实测首屏，保持原预算门槛。
>
> **下一步** 按 §5 进入 W-01，L-13 留到 W-06。论文重点转学习资料等 m33 提供稳定段落标识及出处。继续保留 ACP、GPU、WebSocket、真实模型与账单、TTS、锁屏与真机、压力负载、线上快照和部署前的静态资源、公开页缓存与 CSP 验收。

</details>

<details>
<summary>保留 24d7cd1 的验收证据和当时的待办</summary>

> **分支验收进度（2026-12-21，后端 `e7881fa`，Studio `2b597cc`）** 已推送至 `studio/prototype-live`。新增迁移 0081，下一号 0082。未合并 main、未部署。线上最后记录为 studio-0059 / 0056，本轮未核验。沿用正式工作面、阅读器、图解和审批界面，未修改共享图解包或原型。
>
> **已验证范围** L-06 阅读器的改写、补充、选段与图解就地问答，以及 L-10 复习、费曼练习、模拟面试和掌握度的主要流程。细节和未完成项见 §4.3。答题使用服务端关键词检查。真实模型调用、计费与设备运行本轮均未执行。
>
> **本地后端** Windows 上 `uv sync --locked`、Ruff 检查与格式（1,272 文件）、mypy（707 源文件）、6 条 import-linter 契约均通过。单元测试 1,842 项通过，依原有条件跳过 4 项 POSIX 测试。PostgreSQL 16 全量集成测试 937 项通过，包含 0081、跨账号访问、旧修订、并发评分、证据回滚和面试轮数上限。
>
> **Linux CI** [Mantle CI 50672556412](https://github.com/CkEFFAF/mantle/actions/runs/50672556412) 在 `4bf29cd` 的 m0 和 supply-chain 均通过。随后 `2b597cc` 只改了 Studio 提示、离线用例和规格，重新打包跑完下述全部离线回归。另在本地复跑 40 项学习存储、HTTP 和租户隔离集成用例，全部通过。
>
> **Studio 验证** `uv run python clients/studio/build.py` 与 `node clients/studio/e2e/offline.mjs` 验证真实打包脚本，使用离线 Edge 和本地模拟接口。两个脚本语法、5 项周报测试、28 组浏览器回归通过。新增 `learning-edits`、`learning-inquiry`、`learning-due` 和 `learning-practice`。共享图解包 21 项测试全部通过。
>
> **首屏预算未通过** `node clients/studio/bundle-budget.mjs` 退出 1。原始输出为 `Studio initial shell (gzip -9): 448582 bytes (target < 300000)`。其中主脚本 416,797、样式 30,598、启动脚本 341、HTML 846 字节。W-00 仍需按工作面拆分入口，复核真实首屏传输量。
>
> **下一项** 按 §5 接 L-11 考核中心，沿用当前界面，答案与判分保留在服务端。继续保留 ACP、GPU、WebSocket、真实模型与账单、TTS、移动端、压力负载、线上快照和部署前的静态资源及 CSP 验收。

</details>

<details>
<summary>保留 9597a09 的验收证据和当时的待办</summary>

> **分支验收进度（2026-12-21，后端 `f260377`，Studio `9b06af0`）** 继续在 `studio/prototype-live` 开发。沿用 Studio 工作面与阅读器，未改动 CC 的共享图解包和原型，未合并 main，未部署。本轮无新迁移，仍为 0080，下一号 0081。线上最后记录为 studio-0059 / 0056，本轮未核验。
>
> **本轮完成** V-07 阅读器按需播放与候选审批、L-05 学习笔记和修订历史、L-06 文字与图解标注，具体范围见 §4.3。图解提问和批注都先产生草稿。没有指定学习教练就提示配置，绝不改投群聊。
>
> **本地后端** Windows 用 `uv sync --locked`、Ruff 检查和格式、mypy（704 个源文件）、6 条 import-linter 契约全部通过。`uv run pytest tests/unit -rs` 通过 1,795 项，按原有条件跳过 4 项 POSIX 测试。PostgreSQL 16 的 `uv run pytest tests/integration` 通过 925 项，含新旧修订、并发回复与删除、跨账号 404 和标注锚点校验。共享图解包 21 项通过。
>
> **Linux CI** [Mantle CI 50664960304](https://github.com/CkEFFAF/mantle/actions/runs/50664960304) 在后端提交 `f260377` 的 m0 与 supply-chain 均通过。后续 Studio 提交以本地构建和离线 Edge 为验证依据。
>
> **Studio 回归** `uv run python clients/studio/build.py` 和 `node clients/studio/e2e/offline.mjs` 通过，含主脚本和播放器语法、5 项周报测试与 24 组离线浏览器测试。新增 `learning-player`、`learning-visuals`、`learning-notes`、`learning-marks`。浏览器使用本地拦截接口，运行真实构建与 B+ 树图解。覆盖延迟加载、分屏审批保留反馈、跨账号与跨空间隔离、参数与图钉回跳、私聊草稿、重叠勾画和旧版本冲突。
>
> **首屏预算未通过** `node clients/studio/bundle-budget.mjs` 退出码 1。Windows 构建 gzip -9 合计 429,047 字节，目标小于 300,000 字节。主脚本 397,264、样式 30,598、启动脚本 341、HTML 844 字节。播放器另按需加载。仍需拆分首屏脚本并验证实际传输量。
>
> **下一项** 先按 §4.3 接正文修改建议与补充，再按 §5 继续学习工作面。真实设备 ACP、GPU、WebSocket、模型计费、语音、移动端、性能负载、线上快照及部署待验收。上线前按 §6 核验播放器静态路径与页面嵌入策略。

</details>

<details>
<summary>保留 56c7bb9 的验收证据和当时的待办</summary>

> **分支验收进度（2026-12-21，后端 `7dbb25c`，Studio `15e1009`，预算检查 `2c9326f`）** 沿 `studio/prototype-live` 继续开发，未合并 main、未部署。迁移至 0080，下一号 0081。线上沿用上次记录的 studio-0059 / 0056，本轮未查询线上数据。保留现有工作面布局。
>
> **已做** 先完成科研 Bot 自提醒、SDK / CLI 与 Studio 管理（§4.1），再接 V-03 服务端图解校验、V-04 / B-04 设备 MCP 创作和 L-05 正式书架、章节、阅读进度、逐节审核与定稿（§4.3）。Bot 的写入需要用户确认。书架不再把取消归档的书一律标记为完成。
>
> **本地回归** Windows 上 `uv sync --locked`、Ruff 检查和格式、mypy（704 个源文件）、6 条 import-linter 契约通过。单元测试 1,794 项通过，另 4 项按原有 POSIX 条件跳过。PostgreSQL 16 集成测试 925 项通过，含 0050a / 0056 升至 0080 的本地演练、科研提醒派发和撤权、原生和模拟 ACP 的图解候选、学习书架并发更新及定稿冲突。设备端 129 项通过，共享图解包 21 项通过。已检查 wheel、源码发行包与内含的校验模块。
>
> **Linux CI** [Mantle CI 50660265770](https://github.com/CkEFFAF/mantle/actions/runs/50660265770) 在 `7dbb25c` 通过。包括 Linux 单测、129 项设备测试、Compose 构建和启动、图解运行时构建自检、API 契约、性能冒烟、925 项 PostgreSQL 集成测试与供应链检查。之后的 Studio 审核交互与体积检查另以本地构建验证。
>
> **前端回归** `uv run python clients/studio/build.py` 后运行 `node clients/studio/e2e/offline.mjs`，JS 语法、5 项周报测试和 20 组离线浏览器回归通过。页面使用本地拦截接口和模拟 WebSocket，另有进程内 HTTP、真实 PostgreSQL 与 SDK 回归。覆盖切账号、迟到响应、审核冲突、窄屏切章、反馈草稿与二次确认。
>
> **首屏预算未通过** 本次 Windows 构建运行 `node clients/studio/bundle-budget.mjs` 退出码 1，gzip 9 合计 414,069 字节，目标小于 300,000。其中主脚本 382,286、样式 30,598、启动脚本 341 和入口 HTML 844 字节。需拆分并延迟加载后再测，未测线上传输量。
>
> **下一项** L-05 继续按 §4.3 接 V-07 正式图解、审批卡、阅读笔记、修订和标注。随后按 §5 推进。待验收项包括真实设备 ACP、GPU、实际 WebSocket、模型与费用、真机移动端、性能负载、线上快照演练和部署。部署前核对 §6 运行时与静态文件路径。

</details>

<details>
<summary>保留 18bd982 的科研回归证据和当时的待办</summary>

> **分支验收进度（2026-12-21，功能代码截至 `dc59544`）** 未合并 main，未部署，线上界面冻结。上次交接记录的线上版本为 studio-0059 / 0056，开发分支已到 0079。合并后再更新路线图。
>
> Windows 本地 `uv sync --locked`、Ruff 检查与格式、mypy（697 个源文件）、6 条 import-linter 契约通过。单元测试 1,724 项通过，另 4 项按原有 POSIX 条件跳过。PostgreSQL 16 集成测试 899 项通过，含真实迁移、恢复演练、科研记录首写冲突和按项目读取通知。未增加数据库迁移。
>
> Studio 构建、JS 语法检查、5 项周报测试、17 组离线浏览器回归通过。复查时先运行 `uv run python clients/studio/build.py`，再运行 `node clients/studio/e2e/offline.mjs`。需要本地 Chromium 和 playwright-core，可分别通过 `CHROME`、`PLAYWRIGHT_CORE` 指定路径。页面测试使用本地拦截接口和模拟 WebSocket，不使用线上账户。数据库测试另有进程内 ASGI 与 SDK 验证。
>
> **下一项** 科研自提醒需接入一次性职能任务、额度和取消机制，Bot 写入必须先创建候选。继续按 §5 处理学习图解 V-03、B-04 设备工具和学习前端。共享图解包分工见 §4.3。
>
> **待验收** 实际服务器事件流、GPU 真机、Linux、负载、线上快照演练及部署。按开发构建的四个静态文件分别做 gzip 9 后相加，当前为 405,021 字节，超过 W-00 的 300 KB 目标。此为本地静态体积，未测线上传输量。

</details>

<details>
<summary>保留 2026-12-20 的回归证据（cc8bed0）</summary>

> Windows 本地 `uv sync --locked`、Ruff 检查和格式、mypy（697 个源文件）、6 条 import-linter 契约通过。全量单元测试 1,687 项通过，另 4 项按原有 POSIX 条件跳过。PostgreSQL 集成测试 895 项通过，含 0050a 和 0056 至 0079 的备份恢复、迁移和重连，以及 0078 旧记录回填、异常回滚和降级。均使用本地测试数据。
>
> Studio 构建和 JS 语法检查、5 项周报测试，以及 `research`、`research-queue`、`research-library`、`research-baseline`、`duties` 五组离线浏览器回归通过。浏览器通过拦截接口模拟数据，另有进程内 ASGI、SDK 与真实 PostgreSQL 联合验证。前次设备端操作及 MCP 38 项、图解包 21 项通过。仍需 Linux、真机、性能、最新迁移的线上快照演练与部署验收。

</details>

## 1. 基本约定（必须遵守，详见 AGENTS.md）

- 分支：继续在 `studio/prototype-live` 上开发，或从它切出 `m<里程碑>/<编号>-<描述>`。推送用 SSH：`git push git@github.com:CkEFFAF/mantle.git <branch>`（HTTPS 远端没有凭据）。
- 分层：`substrate/<domain>_protocol.py`（记录、Protocol、错误）→ `substrate/<domain>.py`（PostgreSQL，SQL 只在这里，全部是固定常量 + `$n` 参数）→ `substrate/<domain>_fakes.py`（行为一致的内存实现）→ `mantle/<package>/*.py`（服务，只依赖契约）→ `gateway/routes/<domain>.py`（路由）。
- 每个新契约模块加进 `pyproject.toml` import-linter 的 `ignore_imports`；新功能包加进四个 contract 列表（`mantle.research` 已加）。
- 租户表：`owner_kind`/`owner_id`、`enable_tenant_rls` + `protect_owner` + `GRANT ... TO mantle_app`、索引以 `owner_id` 开头、复合外键；每个仓储公开方法 `@tenant_query`，并在 `tests/integration/test_tenant_isolation.py` 登记。
- 迁移只追加；每加一个迁移同时改 `mantle/core/roles.py` 的 `SCHEMA_HEAD`、`src/mantle/ops/upgrade.py` 的 `TESTED_TRANSITIONS`、`tests/unit/test_upgrade.py` 的 `PREVIOUS`。
- **截至 0088，下一个迁移编号是 0089。** 规格里写的编号（m32 的 0054–0059/0069、m33 的 0060、m34 的 0074/0075、m35 的 0076–0079）都已被占用或过时，一律顺延，并在 PR 里写明实际编号。
- 时间只用注入的 `Clock`，id 只用注入的 `IdSource`；测试不发网络请求。
- 线上界面冻结：以 `clients/studio`（原型 `docs/design/prototypes/research-workspace.html`）为准，只把数据接到正式后端；有真实数据时替换样例，没有时保留样例作为教程。
- **内置 AI 原则**（`docs/specs/0007`、记忆 builtin-vs-external-ai）：固定工作交给专职 bot，bot 写入一律是建议 / 草稿 / 候选，由用户确认。
- **科研原则（所有者 2026-12-19 明确要求）**：实验中的每一步都必须是确定性的 SDK 调用或 `python -m mantle_sdk …` 命令 / 服务器规则，**不能依赖 Agent 去完成**。bot 只读和提建议。

## 2. 原交接时已完成的实现（本轮验证见页首）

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
| 0072 | Bot 职能绑定与无会话任务 |
| 0073 | 科研看板与版本快照 |
| 0074 | 周报及稿件引用 |
| 0075 | 科研 Bot 候选与审核 |
| 0076 | Bot 执行方式及兼容迁移 |
| 0077 | 个人技能、资料库附件和 Bot 挂载 |
| 0078 | 实验记录模板、配置继承和分析备注 |
| 0079 | 实验记录的项目、想法、变体复合外键与旧数据回填 |
| 0080 | Bot 自提醒、项目运行引用及一次性唤醒 |
| 0081 | 学习正文修改建议与补充绑定节修订、转存笔记引用 |
| 0082 | 私人学习资料与研究项目来源、对象修订及文件快照的对应关系 |
| 0083 | W-01 工作面配置和有序 Bot 成员，首次访问回填。W-02 复用 settings |
| 0084 | CC 的科研代码库卡片（`79bb410`） |
| 0085 | W-06 记忆敏感度、版本化授权、可读 Bot 与请求（`ca63a60`） |
| 0086 | L-13 学习知识点同步、失效与遗忘（`7126cdc`） |
| 0087 | CC 的科研结构化结果、数组与表格（`c659b94`） |
| 0088 | W-07 共享规则、私有来源关联、提议与发布（`096b124`） |

### 2.2 学习（L-01–L-12、L-14 与 L-15 部分后端）

服务在 `src/mantle/learning/`（`web.py`、`sources.py`、`content.py`、`practice.py`、`grading.py`、`exams.py`、`marks.py`、`visuals.py`、`sites.py`、`research.py`），路由在 `gateway/routes/learning*.py`，bot 工具在 `runtime/learning_tools.py`。前端现有知识图谱、学习职能、书架、阅读和草稿审核，见 `clients/studio/src/live.js`、`clients/studio/src/learning-reader.js` 与 §4.3。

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
7. 学习 L-13 已接入 `learning.known`、`knowledge` 记忆同步、撤销与每日简报。投影限本人学习项目，简报仅含到期数量，详见 §4.5 及 m31 §4.13。

## 3. 已知缺口（已做部分里需要补的）

- ✅ `68efba5`、`e7d2ecc`、`f3d85e6` 补齐学习 sites、visuals 和 7 个科研存储的内存 / PostgreSQL 双实现契约测试，以及科研服务、路由测试。`561f81a` 增加规则触发预占与中断保护。
- ✅ `d537013`、`acc08be` 补充 SDK 离线测试，覆盖脱敏、止损、核验、评测、队列、GPU 采样、监管与停止回执。
- ✅ `acc08be` Worker 只终止本进程启动且仍存活的匹配子进程。回执失败在进程内重试，重启后不保留。模拟进程验证通过，待真机验证。
- ✅ `a17a65f` 已接入 `escalate_to_bot`，仅返回未核实建议。按 §3.1 通过职能任务提交受限事件包。原提议的 `hand_to_bot` 会写可见用户消息，不符合无会话要求。实验员仅输出结构化 `{diagnosis, confidence, proposed_actions}` 建议，无权执行实验。格式不符记失败且不重试，执行去重与预算限制（m32 §4.15.6）。
- ✅ `c677563` 科研通知随触发记录结算入队，投递前复核归属与结果。复用现有收件箱来源，无新增迁移。
- ✅ `1fa7664` 队列 ETA 用已核验的 epoch 数据估算，SDK 和 CLI 同步提供。
- ✅ `ce8a026` 现有科研事件接入事务 outbox 和 `research:<scope>`。快照过期、周报就绪分别随 R-09、R-10 实现，前端订阅和重取随 R-13 接入。
- ✅ `6f22590` 资料库协同文档更新已接研究文档 revision 去抖。
- ✅ `a4e701e` 已登记三项科研性能预算并支持离线报告检查。实际负载测量待做。
- ✅ `acc08be` SDK 0.3 文档已更新。

### 3.1 Bot 模型（影响所有 Bot 相关开发，优先处理）

**先读 [`docs/specs/0011-bot-model.md`](../specs/0011-bot-model.md)**（取代 0007 §3、§7.1 中冲突的部分）。一个 Bot = 身份 + 能力（工具、MCP、skill）+ 记忆 + 设备 + 执行方式（服务器模型 / 某台设备上的本地 Agent：Claude Code、Codex、OpenCode）+ 职能 + 权限；专职 Bot 与用户自建 Bot 是同一个模型。

工作项（0011 §10）与状态：

- ✅ **B-02 职能任务**：`cafe30f`（迁移 0072，无会话任务与执行租约）、`284e89e`（八个学习职能 Schema 与版本校验草稿）、`e273ccc`（派发私有学习任务、反馈写入 Bot 记忆）、`d3466e3`（前端接学习职能）。
- 🔶 **B-04 设备侧 MCP**  `4154b34` 绑定职能任务租约和授权文件夹。`44bdb32` 设备进程按会话通知工具列表变化。`a24c253` 普通 ACP 可在当前调用中用 `mantle.skill.load/file` 和显式授予的部分只读工具。`6496f33` 普通 ACP 补科研读取及授权检查。`3a883e5` 同一套 PostgreSQL 场景通过原生模型和 ACP 跑通大纲、写节、审校、出题，模型和设备为离线模拟。`12a5e87` 已校验首次绑定及两条 ACP 路径的设备放置。`39eff4b` 已接设备侧图解创作五个 MCP 工具，见 §4.3。尚缺自由素材上传、连接器与真机验收。
- ✅ **B-01 `executor`**（`aa39d6c`、`5d3dbc0`、`0d1a183`、`d2a8d88`，行为限制见 0011 §11，暂无可靠的额度耗尽信号）：把 `runtime` 改为 `executor`（`native` / `local_agent`，兼容读取旧的 `acp`），加 `fallback`（`wait` 默认 / `native` 明确切换并标注费用）；`/v1/devices/{id}/agents` 列出设备上已安装的 Agent。
- ✅ **B-03 技能**  `6c07eaf` 存储及隔离，`89c8c72` 浏览器会话管理与复制，`207743e` 版本化挂载、审计及撤销，`abed84c` 原生清单和读取，`268d219` 职能内置指导，`aeccbf1` 打包 V-06 图解技能原文。限制与附件格式见 0011 §12。
- ⬜ **B-05 Bot 连接器**：`bot_connectors` 与连接器工具代理（native 与本地 Agent 共用，凭据不下发设备），依赖 W-04。
- ⬜ **B-06**：`/v1/bots/{id}/capabilities` 与 Bot 详情页签（身份 · 能力 · 记忆 · 设备与执行 · 职能 · 权限）。

- **工作面配置已接入**（W-01）。`WORKSPACE_TOOLS` 同时核对工作面成员、原有项目范围、角色与 m08 权限。执行和审批恢复前复核，见 §4.5。

## 4. 剩余工作项与设计要求

每项都先读所列规格；规格与本文件冲突时，以本文件 §1、§2.4 的约定为准。

### 4.1 科研

> **方向（2026-12-20 所有者，m32 §0.4）**：科研迭代由所有者 + 研究文档 + Bot 讨论驱动，Bot 被事件唤醒、自己设提醒循环推进；多 seed、扫参等由 Bot 按实验手册里的规矩执行，**不做成平台功能**。因此新增需求：**Bot 自提醒**——工具 `bot.remind(at | after, note, context_refs)` 创建一次性定时唤醒（复用 M5 触发器 / 职能任务），到点以该 Bot 的任务唤醒并带上提醒正文与引用对象；在 Bot 详情里可查看、取消；受唤醒预算约束。运行状态对账已由 Claude 修复（`aaed445` 之后的提交，见 m32 §4.1 补充）。


以下表格保留完整要求。当前进度按可用范围区分。

- R-09 / R-10 后端及 SDK、CLI 已有看板刷新、版本快照、对比表导出、周报及引用检查。周报目前使用默认调度。周报就绪与快照过期通过 outbox 发布，Studio 已接项目订阅，不自动发收件箱。
- R-11 已有权限判定、角色默认值、项目审计及受限撤销。仅支持有安全逆操作和所需密钥的变更。SDK 可查审计，撤销仅限本人交互操作。
- R-12 已有运行租约绑定候选、本人审核接口、SDK / CLI 只读查询和工具参数、授权校验。通过审核只保存草稿。已接 5 个查询、12 个候选的正式业务回调和逐对象校验。SDK 与 CLI 查询见 `d2819a9`。`test_research_runtime.py` 在 PostgreSQL 覆盖原生权限、ACP 调用期、同账户项目隔离、租约失效、审计与去重。
- `fceaa7d`、`9ba6fcb` 修正队列预登记、运行对账和停止回执。项目任务须先核验设备、项目、队列项、变体和运行编号，失败时不得启动脚本。仅兼容原来不带项目和变体的无范围旧任务。
- `930f920` 引入 0078 实验记录，`bf7f172` 的 0079 补关联约束、版本冲突和备注存储。旧记录无法关联时迁移整体回滚，不删除孤立记录，修复关联后重跑。`d755de5` 约束同项目的证据和讨论，`8f7b9d2` 提供 SDK 和 `python -m mantle_sdk record` 11 个子命令。讨论命令仅生成本地待确认草稿，实际发送限本人近期验证的项目会话。详情见 m32 §4.16。
- R-13 已按冻结的 Studio 面板接入项目切换、实验记录、队列拖拽草稿与冲突、周报生成和复制（`cc15ba4`）、研究库和核验（`d5ec2c7`）、看板和基线导出（`03a355c`）、已保存论文草稿检查、快照更新和带出处的 LaTeX 片段（`24f6bf5`）、代码引用与父提交（`da6ef67`）、实验记录中展开参数、指标与分析（`cc8bed0`）。反向链接只统计项目内核验通过的查询结果，单次查询至多 30 条。源码与逐行差异仍缺 §4.9 只读设备作业。无法核实具体项目的群聊不自动投递周报。未提供相应接口的设备暂停和助手改看板未开放。
- R-13 现有 Bot 管理面板已接自动规则列表、启停、模板、试运行与最近触发，以及四类止损、提案权限、项目审计和阅读版本（`6da3e9c`、`29b3923`、`0bcffba`）。试运行不启动任务。无想法时仍可启停止损，同账户跨项目变体无法匹配。冲突后核对版本再写。
- R-13 实验记录接入备注、项目 / 想法 / 变体的原始模板和同项目资料库图片（`5006d20`、`8ded839`）。新增 `create_only` 避免并发首次保存覆盖。测试集评测申请、确认与拒绝（`f36dc10`、`dc59544`）只处理单个有效记录，结果由 SDK 上报。未开放替换有效评测、上传设备文件、解绑附件或自定义分级编辑。
- R-13 项目事件订阅（`cce532d`）按游标回放并保护编辑中的面板。GPU 标签、资源小窗、图钉（`38ac3f9`）共用本人在线设备与队列许可范围的交集，不展示进程。DeepSeek 时段、OpenCode Go 窗口来自按账户区分的用量卡。该改动限工作面与小墨，设置中的原型图表仍待接线。
- R-14 科研通知（`c9f9855`、`0bcffba`）以当前项目内成功触发的规则和收件箱未读回执为准。面板链接、菜单、全屏与 Esc、窄组滚动、触摸和跨组拖拽已有离线回归（`87cb725`）。复制链接仅携带工作面与固定面板编号。
- `87900f0`、`19659f3` 实现 Bot 自提醒（实际迁移 0080）。在「设置 → 科研 → Bot → 自动化 / 运行记录」查看、确认、取消、读建议。权限默认关闭，仅限原生 Bot 在当前项目租约中提出。所有者确认后才排期，引用只收同项目科研运行 ID。派发与执行前复核授权，与实验诊断共享项目滚动 24 小时 10 次、50,000 token 预算。到点仅产出待核验建议，回执通知不带正文。SDK `client.reminders`、`python -m mantle_sdk reminder list --bot …` 只读摘要。限制见 m32 末节。
- 记录界面与基准代码库（Claude，2026-12-20，m32 §4.16a、§4.17，实际迁移 0084）：指标九级分级样式与图例，分析结论标签，记录工具栏的「与 Bot 讨论」（选择项目 Bot 和会话，二次验证后提交 `/ideas/{id}/discuss`），全屏记录点代码改为全屏打开代码面板并可返回。`research_code_cards` 保存设备扫描的数据集、模型结构、损失、入口和书面概述。`python -m mantle_sdk codebase scan|show|excerpt|summary|export` 中，scan 只用 ast 解析，export 生成可开源目录和 EXPORT_REPORT。讨论摘要只加入卡片的名称和结构，不含源码和路径。**GPT 待做**：R-12 增加只读工具 `research.codebase`（读卡片和摘录，供新 Bot 入门）；项目新 Bot 的入门上下文提供者自动附上卡片概述；设备作业（§4.9）在仓库更新后自动重新扫描并推送；Studio 打包体积已超 300 KB 目标（本次前已 487 KB），需要拆分按需加载。
- CC 新增实验回报、固定提交的运行、结构化采集和组合看板（m32 §4.18–4.20）。`8c7f4ab` 修复重复保存卡片的事务冲突。`68de74c` 避免项目切换后展示旧卡片、源码或讨论结果。`7c9f123` 让 0087 的结果按 JSONB 对象写入，并以时间、ID 确定顺序。设备子进程只继承明确允许的 Mantle 配置（`1d5e54f`）。`e400b83` 在自动回报前按讨论权限复核项目与成员，屏蔽敏感失败说明，Bot 只提供待确认的分析建议。外部代理的实际能力仍取决于设备上原有的凭据和权限，需实机复核。
- 剩余科研工作包括运行中实际重读及上下文预算、记录来源选择和部分高级编辑，另有 §4.9 的设备作业。止损删除缺版本校验，界面暂不发无条件删除。共享 GPU 读取缺可核验的共享授权，当前仅本人设备。Bot 唤醒只读和创建候选，实际实验操作由确定性 SDK、CLI 或服务器规则执行。

| 项 | 规格 | 设计要点与验收 |
| --- | --- | --- |
| R-09 看板 / 快照 / 对比表导出 | m32 §2.6、§4.10–4.12 | 新迁移（实际 0073）：`research_boards`（定义 jsonb + revision）、`research_snapshots`（表 / 图冻结数据 + 输入哈希 + 版本）。刷新**只计算不调用模型**，同输入同输出；快照记录来源运行与指标的哈希，`/status` 比对后报告过期；导出 LaTeX / Markdown / CSV 为纯函数，用黄金文件测试。SDK 与 CLI 同步加 `board refresh`、`snapshot create/status`、`export table`。 |
| R-10 周报与草稿检查 | m32 §4.13 | 周报按模板从事件、运行结束原因、发现、核验变化、基线生成（确定性，不调模型；需要「文字润色」时只能作为 bot 建议）。草稿检查：引用 `open` 状态发现时警告、引用的快照过期时警告。定时生成可用现有触发器。黄金文件测试 + 断言没有模型调用。 |
| R-11 研究动作权限、审计与撤销 | m32 §5 | 给 bot 写动作加 `action` 字段与权限检查（`research.archive.write`、`research.finding.write`、`research.queue.submit` 等，见 §5.1 表）；锁定动作（测试集评测）写 allow 返回 422；所有写动作写审计（谁、哪条规则 / bot / SDK）；可撤销动作（派生变体、发现状态、标记结果、队列排序）提供 undo，重复撤销被拒。 |
| R-12 bot 工具 `research.*` | m32 §3.4 | 放在 `runtime/research_tools.py`，可调用对象从 gateway 注入（参照 `runtime/learning_tools.py` 与 `WORKSPACE_TOOLS`）。只读工具返回带编号的紧凑 Markdown，SDK 写入的名称与配置标为不可信文本。写工具一律产生建议或草稿（派生变体必须写 `change_summary`；发现必须带证据；`test_eval.request` 永远需要用户批准）。每个写工具有权限拒绝路径测试。R-17 的 `escalate_to_bot` 已接实验员诊断职能，需启用规则并指派项目 Bot，输出未经核实的诊断草稿。 |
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

- V-06 图解技能已随 `aeccbf1` 发布，图解师与教材编写职能默认取用。
- V-03 `267a6b0` 提交图解与审批旧候选均调用同源受限检查器。不可用或超时返回 503，校验未通过不入库。危险 SVG 拒绝，安全的自由素材允许排版提示，保留六部分讲解要求。V-09 素材归属尚不能核验，`asset:` 请求返回 404。
- V-04 / B-04 `39eff4b` 在图解写入职能租约内提供设备 MCP 的 `ids/check/render/sheet/submit`。检查与被动 SVG 预览在设备本机执行，提交候选须由网关再次检查。用户保留审批权。PNG、动画预览、`diff`、`asset.put`、原生预览工具与真机验收待完成。未改动共享图解包。
- L-05 `b9b2402`、`c1eee3d` 按章节汇总书状态，取消归档恢复实际进度。正式书架和工坊可进入按需加载的阅读器，显示引用、读完进度，生成中可先看草稿。历史书的错误状态随下次写入校正。示例模式保留。正式账号未接线的面板不显示模拟结果。
- L-05 `7dbb25c`、`15e1009` 已接逐节采纳、有误反馈、定稿。定稿校验章版本和全部节版本，记录审核快照，定稿后保留阅读进度写入。未全采纳时需二次确认，冲突需重读。反馈不会自动发起重写。详见 m31 §4.5.3。
- V-07 `2d92d4b`、`9b06af0` 在现有阅读器与图形库中使用共享渲染器。分镜预览、白板 / 黑板、播放控制、参数、候选批准与退回均接入。候选不会进入正文。审批冲突重读，成功后局部更新对应占位图。播放与交互在沙箱内进行。提问使用指定教练的私聊草稿，就地问答、在线配音与缓存、文楷子集、自由素材 V-09、画笔持久化及答题转掌握度尚待接入。
- L-05 `a0f5e36`、`2535f93` 的笔记按学习空间展示。支持私有新建、来源、编辑和删除，编辑公开内容先确认。列表最多 200 条，已有笔记更新按租户和 ID 单独查询。删除携带版本号。
- L-05 / L-06 `f260377`、`9b06af0` 支持逐节修订历史、选句勾画、编号批注、回复、删除和图上批注。节修订与标注版本分别检查。旧文重定位优先匹配同一句，歧义留在汇总里。图钉可定位原步骤。图形库里的批注先生成私有笔记草稿。详见 m31 §4.7、m31a §2 和 0012。

- L-06 `67c9560`、`e414d52`、`0b31be5`、`2b597cc` 已接正文修改、选段 AI 改写和补充。每个候选绑定段落和修订。显式保留才写正文，并清空旧阅读及复核状态。支持当前修订撤销、再次编辑、放弃建议、补充转正文或私有笔记。已定稿章节禁止改写。旧候选缺修订时不猜测原文。已有摘录可以展开，新增数字及绝对表述按字面比对提示复核。选段经 `learning.rewrite` 提交一个候选。仅提交本段与用户要求，不提交整章或其他批注。
- L-06 `884e35a`、`0b31be5` 选句和已批准图解的当前步骤可就地问答。服务端前后复核身份、学习工作面成员、修订与引用。只用明确选择且在学习工作面可用的原生 Bot，不调用工具或自动改投别的模型。关闭后清除追问，最多回传同一回答者最近三轮。保存批注、笔记、发到对话均先生成草稿。W-01 的通用快问线程尚未替代这一临时方案。
- L-10 `926fd27`、`e560710`、`7fad1dd`、`e7881fa`、`4bf29cd` 已接知识网练习和复习面板。每空间最多读 50 个到期点与新点，补角度、采纳材料建议、核实联系、评分均独立确认。重评带次数校验，评分与证据同事务。费曼逐环反馈、面试最多两次提示与四次追问，均按版本提交。可逐个把断口加入复习，不增加评分。结束后可转存参考提纲为私有面试笔记。掌握度只读服务端证据，章节与综合考核替代条件已分开，旧证据类别不明时不用于替代考核。

- L-11 `fde7dd5`、`6af7f33` 在阅读器章末查看题量与题型、开考或续答。考核中心提供草稿审阅、分题作答、综合考核、到期小测、历史与错题重做。可选 20 分钟限时由服务端判断，截止后拒绝答题与提示，主动交卷时未终判部分计零分。案例按小题算次数，终判前隐藏答案、解释、短答要点和时间线结果。交卷在同一事务校验作答快照并写入报告、复习计划和证据。并发或写入冲突可重新读取。
- L-14 `94a7d23`、`2740f35` 使用 `/overview` 返回本周 UTC 统计、各书掌握度与接入分布、阅读进度和最近一次在架书考核。费曼与面试按通过记录统计。手机预览复用真实复习与文字面试，滑动不评分。
- L-12 `63b7f21` 沿用 0064 发布表。阅读器内预览仅含过滤后的定稿内容，排除无出处、未具备公开授权的原材料和私人学习数据。核对版权、二次确认及近期身份验证后发布。发布与撤回在书级锁内校验版本。旧预览失效，过期撤回不会影响新版。公开页仅从快照返回 JSON 或禁脚本 HTML，禁缓存。
- L-15 `efdf604`、`dfd2456`、`2740f35` 经学习面「导入资料」确认本人有效项目的入门文档或已核实、已解决的发现。文档需可提取的完整纯文本，协作文档仅支持已同步到当前文件版本的 Markdown。0082 保存个人来源关系和修订。资料更新或失效时保留导入副本。阅读器出处卡按需展示副本。科研库反向链接可按需查看自己已定稿且修订匹配的引用章节。列表不返回正文，项目成员与外部 SDK 不获得这些私有链接。

<details>
<summary>原始图解分工与后续验收要求（进度以上文为准）</summary>

**图解 / 动图 / 板书先看 [`docs/specs/0012-learning-content-harness.md`](../specs/0012-learning-content-harness.md)**：共享渲染器 `packages/mantle-visuals`、配方 → 组件 → 图元分层与自动布局、声明式动画、作者工具 `ids/check/render/sheet/diff/submit`（native 工具、设备侧 MCP、CLI 同一实现）、内置 skill。工作项 V-01–V-08；V-01–V-03 排在学习前端之前，V-04 与 0011 B-04 一起做。**2026-12-20：Claude 已在 `packages/mantle-visuals/` 完成「我们自己的 chalkboarding」工具包（渲染器、检查、配方、描图、联系表、交互播放器、CLI、`skill/SKILL.md`、4 个范例，`npm test` 16 项通过；见 0012 顶部实现状态与 §4a 交互）。GPT 接着做：① V-03 服务器检查——在 worker 子进程里用同一份 `src/check.js` 的规则（或调用 CLI）替换 `learning/visuals.py` 的形状校验，自由素材只做安全检查；② V-04 设备侧 MCP 暴露 `ids/check/render/sheet/submit` 与 `asset.put`；③ V-07 阅读器 / 图形库 / 审批卡改用 `render` 与 `playerHtml`，监听 `mantle.visual.ask`（交给学习教练）、`mantle.visual.note`（存为标注，m31a §2 锚点加 `visual` 类型）、`mantle.visual.answer`（可计入掌握度证据）；④ 把 `skill/SKILL.md` 作为内置 skill `learning.visual` 发布（0011 B-03）。修改 `packages/mantle-visuals/` 前先在交接文档里说明，避免与 Claude 冲突。** **黑板风格（0012 §4b）**：前端上线时需随 studio 发布霞鹜文楷（LXGW WenKai，OFL）网页字体子集（常用 3500 字 + 拉丁），并在阅读器里用 `skin: "chalk"` 作为板书 / 图解的默认黑板皮肤。 **与原型一致（0012 §4e）**：阅读器保留原型图卡（`.bfig`），只把 `figSvg(id, step)` 换成 `render(...).svg`，默认风格 `studio`；`examples/bptree-studio.json` 与原型截图一致，可作接入验收的对照。**配音讲解（0012 §4d）**：阅读器需实现宿主桥接——收到播放器的 `mantle.visual.tts` 后经 m27 网关调用在线 TTS（或设备本地语音模型），按 `key` 缓存到 `learn_audio`，回 `mantle.visual.tts.result {key, url, marks?}`，并在加载时发 `mantle.visual.tts.ready`；定稿时用 `mantle-visuals narration` 的输出批量预生成整章音频；在线 TTS 计入「学习」用量（月度上限默认 ¥20，m31 §4.9）。 **自由素材（0012 §3a，所有者 2026-12-20）**：Codex / Claude Code 自己画的 SVG 动图、生成的图片、HTML 动画、视频都是正式格式、不限制；服务器 `learning/visuals.py` 的 `check_visual` 目前会拒绝 `svg` / `image` 组件（组件白名单与 `href` 禁用），V-03 / V-09 需改为：自由素材只做安全检查（清洗规则与渲染器 `sanitizeSvg` 一致、`asset:` 引用归属校验），版面与教学规则只出 warn。

</details>

| 项 | 要点 |
| --- | --- |
| L-05 阅读器 / 课程前端 | 阅读器进度见上。剩余含批注编辑与 Bot 回复、改写多候选、语义事实核验、补充润色、问答转卡、板书课程和讲解。 |
| L-10 复习 / 费曼 / 面试前端 | 主流程已接。当前是关键词辅助检查和由知识链摘取的参考提纲。专职教练深入追问、独立面试卡、语音作答及配音尚待接入或验收。 |
| L-11 考核中心 | 章末、综合、历史和错题已接。到期小测限当前书，日程为一次性。跨书抽题、每周与月度自动排期、考前冲刺、到期事件仍待接。 |
| L-14 总览 / 手机 | 总览、复习、文字面试已接。自动接入准确率需有效样本，听章节、耳机与语音需音频源及真机。 |
| L-12 公开站 | 实例站预览、发布与撤回已接。独立授权、自定义域名、静态导出、公开笔记与知识网、自动版权检查和实际 CDN 撤回待办。 |
| L-13 knowledge 记忆 | 已验证按已知联系讲解的工具与 `learning.known` 编译器提供者。0086 的 `knowledge` 投影、撤销、遗忘和每日到期计数已验证，真实学习账户与模型端到端验收待做。 |
| L-15 与研究 / 论文的衔接 | 已接资料副本和私有章节反查。由项目生成整书仍走现有学习空间、主干与大纲确认流程。节点级关联、富文本、论文段落与重点导入待办。 |

### 4.4 日常剩余

- D-09 / D-10 设备代办与实时画面（m34 §4.5，迁移顺延）：设备端 `takeover.*`、`browser.automate` 能力，停点、截图遮盖、接管；复用 0048 代理会话。
- D-11 简报与日报、写法学习（m34 §2.6、§4.6），日报里加入学习部分（今日复习、到期、考核）。
- D-08 资讯订阅需要联网抓取：必须走设备或 worker，测试用录制回放。
- D-12 今日总览、手机端收件箱与待办。

### 4.5 跨工作面（m35，W-00–W-09）

- **W-01**（`edcd73b`、`f027c4e`、`5aaa7da`）由迁移 0083 保存本人工作面的名称、图标、排序、显隐、逐项设置和有序成员。`/v1/workspaces` 首次访问回填三个内置工作面，另可创建最多 8 个自定义工作面。首次配置后不会在下次引导时加回已移除的 Bot。主工作面唯一，切换主身份同步更新旧面版本。跨账号返回 404，版本过期返回 409。
- **W-01 权限与切换** 原生 Bot 和 ACP 均保留项目、角色与工具限制。Studio 按账号记住当前工作面，切换时隔离草稿。群聊只复用相同收件人的活动会话，发送前重新核对。成员变化后旧群和记录保留，空成员不发送。
- **W-02**（`5f8cbeb`、`53271ac`、`7d1c13f`）通过 `GET /v1/settings/effective` 按工作面、个人、实例逐项解析。可用 `workspace` 指定本人的 key 或 UUID。Studio 在「概览与默认」显示来源和可用性，单项重置恢复继承。连接器待 W-04，当前只读。原生模型显式档案优先，预览、预算和调用共用路由选择。记忆召回限原权限与所选子树的交集并保留个人根本身，隐式写入不扩至群组。通知在入队和投递前均检查去向。
- **W-02 预算边界** 以 UTC 当日已记录费用按美元分计算，设置预算后若存在未知或非美元费用则暂停自动触发。归属不唯一的 Bot 需满足所有所属工作面的限制。未预留并发任务未来成本。手动触发、在途任务、用户已确认的科研自提醒和服务器止损沿用各自规则。

- **W-03**（`2965ca3`、`c28f6d5`、`cfe2edb`）通过 `GET /v1/automation/overview` 读取本人快照。省略 `workspace` 时全局去重并包含未分配的 Bot，指定本人工作面 key 或 UUID 时限定范围。仅接受浏览器会话，跨租户返回 404。结果只含展示需要的元数据。Studio 复用自动化面板、工作面与成员徽标，支持当前面与全局切换、24 小时时间线和失败提示。切换时丢弃过期响应。
- **W-03 计数** 只计启用项。日常例程归入定时且只计一次，自提醒只计已确认待派发项。事件包含缺席检查和 Webhook。科研自动规则按项目域计入工作面事件，不挂到某个 Bot，排除试运行。无域的旧项目仅出现在全局。下次时间取最早计划时间，最近结果取最新一次，连续失败取单项最大值。停用项保留历史。旧群例程可停用和删除，成员变更后不能向旧群重新启用或重发。详见 m35 §4.2。
- **W-06 / L-13 已接入部分**（`80e2199`、`34f2214`、`d68f607`、`195d401`）显式讲解工具只选已验证且另一端已确认掌握的联系。自动上下文 `learning.known` 仅用于本人发给学习教练的单聊和个人学习项目群聊，检查成员、项目、工具权限和记忆范围。最多加载 5 条联系，每条联系两端须在同一学习空间，仅附标签和方向。歧义、推断状态和命中本地敏感规则的候选不自动加载。撤销联系或移除成员后下次编译重新查询。详见 m31 §4.13。
- **W-06（0085）** `ca63a60`、`34a9579`。召回前检查可读 Bot、敏感等级、版本和运行，固定引用、画像及历史重放也要复核。敏感记忆在批准前只显示匿名提示。单次授权限当前运行，长期授权要求二次验证。变更或撤销在下次召回、重编译时生效，无法收回已传递的正文。Studio 在原有记忆设置中处理申请与撤销。限制见 m35 §4.4。
- **L-13（0086）** `7126cdc`。学习知识点在有效接入且联系已确认时同步到本人学习项目，按学习教练权限和来源可见性过滤。失去最后一个有效接入点时撤下正文和向量。主动遗忘后禁止自动重建。每日摘要沿用现有时区，只增加本人到期复习计数。详见 m31 §4.13。
- **W-07（0088）** `096b124`、`f393835`、`8286dba`。空间默认管理员审批、仅成员可读、开启脱敏。规则更新带版本，提交或审批时重查成员与来源。离队后不再访问，已发布副本仍归群组。禁止用通用记忆接口、原生 Bot 直接写入或用旧谱系恢复群组内容。个人任务可显式绑定 `shared_project_id`，不修改任务属主和作用域外键。群组读取限已分配项目、当前成员、可读 Bot 及工作面许可的交集。原生 Bot 显式授权后仅能提议，不能自动发布。已验证 PostgreSQL 中的任务、租约、审批并发、撤权、过期和迁移兼容。
- **W-07 待定** m14 的冲突询问必须关联真实情节。群组副本没有该成员的私有情节，规格也未定义确定性的冲突判据。当前两份内容独立，不覆盖个人记忆，不凭空生成询问。按 m35 §4.5 保留缺口。

按 m35 §9 继续 W-08 记忆访问审计 → W-04/W-05 连接器 → W-09 前端。W-00 专用面板 id 与首屏 300 KB 预算。`2c9326f` 新增本地测量脚本，构建后运行 `node clients/studio/bundle-budget.mjs`，按入口 HTML 与其引用的 Studio 静态资源分别 gzip 9，每个文件计一次。与 Web 一样要求小于 300,000 字节，超标时退出码 1。

## 5. 建议顺序

1. **补测试让 CI 变绿**（不改功能）：`uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run pytest tests/unit`，再跑 `tests/integration`。修复类型与逻辑问题；为 §3 列出的存储补契约测试，为科研服务 / 路由 / SDK 补单元测试。
2. §3.1：Bot 模型剩余项 B-04（其余部分），B-05 在 W-04 之后，B-06 随前端；之后的 R-12、学习前端、P 系列都依赖它。
3. §3 的实验员诊断、队列 ETA、研究文档修订去抖已提交。保留真机与性能验收。
4. R-09 → R-10 → R-11 → R-12（含 escalate）→ R-13 / R-14。
5. 学习内容制作环境 V-01 → V-03（V-04 随 B-04），然后学习前端（L-05、L-10、L-11、L-14、L-12）→ L-15。
6. W-01 到 W-03、W-06、L-13 及 W-07 主流程已在分支验证。保留 §4.5 待定项。继续 W-08 → W-04/05 → W-09。
7. P-01 → P-07 → P-02 → P-03 → P-04 → P-05 → P-06。
8. 日常 D-09–D-12，补 D-08 设备或 worker 侧订阅。
9. 部署（§6），然后交给所有者统一测试。

### 后续并行分工

| 部分 | 可独立推进的工作 | 联调依赖 |
| --- | --- | --- |
| 工作面、记忆与 Bot | W-08 记忆访问审计、过滤和 CSV 导出。W-07 冲突询问仍待确定依据 | 保留现有审计查询兼容性，先验证敏感读取与审计在同一事务中成功或失败 |
| 连接器与设备 | W-04 / W-05、B-04 剩余设备侧能力、B-05 工具代理 | 先确定连接器契约，再联调设备和原生 Bot。凭据留在服务器 |
| 工作面功能 | W-09 和 B-06 接已有面板。科研、学习收尾，P-01–P-07，D-08–D-12 | 使用 §5 的先后关系。论文有稳定来源编号后再补 L-15 段落引用 |
| 性能与发布 | W-00 拆包、真实环境验收、快照演练、部署 | 复测 300,000 字节预算和旧版升级。实机验证与本地模拟分别记录 |

## 6. 部署方法（线上服务器）

- 上次记录的线上镜像为 `mantle-cloud:studio-0059`（迁移 0056）。切换前重新核验镜像和数据库版本。部署 0057–0088 所有迁移时，运行镜像须带 Node 22.13+ 和新版 wheel 内的图解检查脚本。沿用旧镜像时同步补齐 Node 运行时依赖，并以服务用户复跑根 Dockerfile 中的图解校验。回退至 0079 之前先停止新增排期，取消已排期提醒并等已派发任务结束。
- 按原计划构建 wheel。新镜像 `FROM` 上一个镜像，同步整个 `migrations/` 目录到 `/opt/release/migrations/`，包括 `memory_spaces.py`、`memory_space_access.py` 等辅助模块。0088 出现共享数据后会拒绝直接降级，须恢复匹配版本快照。先在快照上演练（`rehearse00NN.sh`），再切换（`cutover00NN.sh`），工作目录 `/root/mantle-itest`。线上 postgres 超级用户是 `mantle_admin`。
- 前端部署前先核对实际静态目录。旧交接记载绑定挂载 `/root/mantle-rollout-7901113/web` → `/opt/mantle-web`。当前 `clients/studio/deploy.sh` 用 `MANTLE_DEPLOY_HOST`，写 `/var/www/mantle-studio`，构建端须有 Node 22.13+ 以及仓库的 `packages/mantle-visuals`。先复制 `memory-access.js`、`visual-player.js`、`visual-player.html`，再复制 `app.js`、`app.css` 和 `boot.js`，最后替换 `index.html`。核对 `/studio/memory-access.js`、`/studio/visual-player.html`、`/studio/visual-player.js` 的路径、MIME 类型和缓存，确认同站页面允许沙箱嵌入。保留 `sandbox="allow-scripts"` 与禁网策略。两路径关系未在目标机核验，先确认反向代理和挂载指向，不重命名挂载目录。
- 本地环境会杀进程（exit 137/144）：重任务放到服务器上用 nohup 跑并轮询，小步提交。
- 测试账号只通过环境变量 `MANTLE_E2E_USER` / `MANTLE_E2E_PASS` 使用，不写入文件；不要提交 `.env` 与密钥；服务器 root 口令与 GitHub 令牌不得保存。
