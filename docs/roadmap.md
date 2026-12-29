# Mantle 开发路线图

状态：已批准 · 版本：2026-12-10 · 维护：每个合并的 PR 同步更新本文件中对应工作项的状态

本文件规定**做什么、按什么顺序做、做到什么程度算完成**。怎么做见 [系统设计](system-design.md) 与 [模块规格](specs/modules/README.md)；协作方式见仓库根目录的 [`AGENTS.md`](../AGENTS.md)。

---

## 0. 当前状态与起点

| 里程碑 | 状态 |
| --- | --- |
| M0 基础设施 | ✅ 完成（`main`） |
| M1.0 平台硬化 | ✅ 完成（PR #2：就绪退避、属主值对象、群组写入、`admin` 函数、属主不可变、密钥目录、主体、JSON 日志与指标、可信代理、CI 供应链） |
| M1 阶段 A 身份 | ✅ 完成（PR #2、#15、#16） |
| M1 阶段 B 设备 | 🔶 代码已合并（PR #15、#16），B-10 待真机验收 |
| M1 阶段 C Web 与收尾 | ✅ 完成（PR #15、#16） |
| M2 | 🔶 旅程 7 与模拟供应商对账已验证，[退出验收](development/m2-exit.md)跟踪性能、真实对账与评审 |
| M3 | 🔶 已落地来源与信任、后台模型链路、情节、编译器与写入器。本地代理已接入共享记忆，Web 记忆面板已接通。[历史导入](development/m3-knowledge-import.md)和只读旧库导出已接通。[夜间维护](development/m3-nightly-maintenance.md)已通过单用户 1 万条压测。[Octopus 合成迁移演练](development/m3-octopus-migration.md)通过。真实迁移与个人评估仍待验收 |
| M4 | 🔶 [工作区布局](development/m4-workspace-layouts.md)、[首方面板 SDK](development/m4-panel-sdk.md)、[资料库](development/m4-library.md)、[设备文件服务](development/m4-device-files.md)、[多格式查看器](development/m4-file-viewers.md)、[协同文档](development/m4-collaborative-documents.md)、[选区评论](development/m4-comments.md)、[办公文件编辑](development/m4-office-editor.md)、[命令面板和全局搜索](development/m4-command-search.md)、[收件箱](development/m4-inbox.md)、[动作日志](development/m4-action-history.md)、[交接、模板库与在场](development/m4-continuity.md)及[移动视图与安装](development/m4-mobile-pwa.md)已接通（13/13）。[退出验收](development/m4-exit.md)记录旅程 5、6 和前端目标。真实导入待测，Word 内机器人修订尚未接通，资料库上传 CPU 超标。设备索引与本地文件旧版保留策略待定 |
| M5 | 🔶 [机器人权限与审批](development/m5-permissions.md)、[设备作业与租约](development/m5-placement.md)、[触发器](development/m5-triggers.md)、[持久工作流](development/m5-workflows.md)、[自然语言审批回复](development/m5-approval-replies.md)、[唤醒包](development/m5-wake.md)、[任务与触发器面板](development/m5-panels.md)、[通知渠道与摘要](development/m5-channels.md)、[工作流导入](development/m5-workflow-import.md)已接通（9/9）。[七晚模拟](development/m5-exit.md)通过，R-M5 全库评审与默认开启待验收 |
| M6 设备网络 | 🔶 7 个工作项均有实现。支持经中继首次登记，代理跨机交接与远端 PR 仍在开发，旅程 1、3、4 均待设备实验室验收。见[交付与验收清单](development/m6-exit.md) |
| M7 平台与发布 | 🔶 [分项进展和退出条件](development/m7-exit.md)已整理。见 [1.0 验收记录](releases/1.0/acceptance.md)，暂缓发布 |

后续工作从 `main` 开分支，数据库迁移头为 `0050b`。M1 的退出门槛见 §2。

---

## 1. 工作方式

1. **一个工作项一个 PR**，分支名 `m<里程碑>/<工作项编号>-<简短描述>`，例如 `m1/A-04-login`。
2. **先规格后代码。** 工作项引用的模块规格中如有“待定”且影响本项，先在 PR 中补齐规格。
3. **每个 PR 必须 CI 全绿**（Mantle CI、CodeQL）；不得跳过、禁用或放宽已有测试与检查。
4. **完成定义**见 §7。合并时把本文件中该项的状态改为 ✅ 并附 PR 编号。
5. **功能开关**：每个里程碑的用户可见功能放在 `MANTLE_FEATURES`（逗号分隔）后面，退出门槛通过前默认关闭。
6. **评审检查点**（§5）由 Claude 对整个代码库做一次全面评审；涉及迁移、RLS、认证、加密、设备协议的 PR 合并前单独请求评审。

---

## 2. 里程碑总览

| 里程碑 | 交付 | 退出门槛 | 单人全职估计 |
| --- | --- | --- | --- |
| **M1 账户与设备** | 模块 26 全部；设备令牌登记、协议 v4 核心、设备私有与邀请；管理员；最小 Web 界面；设备客户端 | 三台真实设备登记并在线 24 小时；隔离套件全绿；API 目标达标；Playwright 旅程（注册→登记→邀请→撤销）通过 | 6–8 周（原计划） |
| **M2 会话与模型** | 底座记忆/记录/引用（模块 1、25.1）；群组；模型网关与 OpenAI 兼容、DeepSeek、OpenCode Go 适配器、用量卡片与限额（模块 27）；机器人、监督器、并发运行与路由（模块 3、8 的机器人部分、22）；会话与摘要（模块 20）；WebSocket 中枢；聊天界面 | 与多个机器人并发聊天不阻塞；用量与供应商报告的误差在设定容差内；旅程 7 通过 | 8–10 周 |
| **M3 记忆与导入** | 本地嵌入与本地写入模型；情节；三块上下文编译器与 `recall` 工具；直接提交的写入器（层级、谱系、撤销、只对冲突询问）；记忆面板；本地代理共享记忆；夜间维护；评估（模块 2、13、14）；ChatGPT、Claude、Octopus 导入与 Octopus 数据迁移（28） | m14 §4.6 的评估门槛通过；每轮提示词 token 中位数比 Octopus 低至少 30% 且质量不降；Octopus 数据已导入并写出迁移演练报告；旅程 5 通过；本地代理机器人能召回同项目原生机器人会话中的决定 | 6–8 周 |
| **M4 工作区与文档** | 布局系统（7）；文件、查看器、编辑、评论、办公编辑器（19）；资料库（24）；命令面板、注意力、撤销、在场、模板（25.2–25.7）；移动视图（25.8） | 旅程 5、6 通过；前端目标达标 | 8–10 周 |
| **M5 自动化** | 放置与权限模式（8）；触发器、工作流、审批（9）；唤醒包（18）；任务与触发器面板（21）；通知渠道与摘要推送 | 旅程 2 在模拟的一周中通过 | 6–8 周 |
| **M6 设备网络** | 外部代理（10）；中继与私有网络（11）；离线与同步（12）；文件传输（23）；共享设备的访客沙箱 | 旅程 1、3、4 在设备实验室通过 | 8–10 周 |
| **M7 平台与发布** | 升级（15）；备份、恢复、导出（16）；插件 SDK 与首方插件 Experiments、Papers（5、17）；公开 API 与 MCP（6）；全面安全评审 | 旅程 7、8 通过；模块 29 全部目标达标；恢复演练通过；发布 1.0 | 6–8 周 |

端到端旅程的定义见 [模块 30 规格 §4](specs/modules/m30-testing.md#4-端到端旅程)。

---

## 3. 工作分解

状态图例：✅ 完成 · 🔶 进行中 · ⬜ 未开始。“规格”列指向主要依据的模块规格。

### M1 账户与设备

#### 阶段 A：身份

| 编号 | 内容 | 规格 | 前置 | 状态 |
| --- | --- | --- | --- | --- |
| A-00 | `admin` 函数、属主不可变、语句超时 | [m26](specs/modules/m26-accounts-devices.md) | — | ✅ PR #2 |
| A-01 | `auth` 模式与认证存储 | m26 | A-00 | ✅ PR #2 |
| A-02 | 事件表与 outbox 最小实现、审计事件类型（迁移 0005） | [m01](specs/modules/m01-substrate.md) §事件 | A-01 | ✅ PR #15 |
| A-03 | 幂等键（迁移 0006）与依赖项 | [m06](specs/modules/m06-gateway-api.md) | A-02 | ✅ PR #15 |
| A-04 | 密码哈希（Argon2id + pepper + kid）、口令策略与泄露口令表、数据密钥加密（AES-GCM） | m26 | A-01 | ✅ PR #15 |
| A-05 | 邮件：`Mailer` 协议、SMTP 实现、记录型 fake、Mailpit 开发容器 | m26 | — | ✅ PR #15 |
| A-06 | 滑块挑战：图片生成、单次尝试、浏览器绑定、轨迹判定、邮件替代 | m26 | A-01 | ✅ PR #15、#16 |
| A-07 | 注册：首位管理员、注册模式、邀请码、邮件验证或审批 | m26 | A-03 A-04 A-05 A-06 | ✅ PR #15 |
| A-08 | 登录：限速、锁定、枚举防护、会话创建与 Cookie、CSRF、`resolve_principal` 接入会话 | m26 | A-07 | ✅ PR #15 |
| A-09 | 会话管理：`/v1/me`、会话列表、撤销、全部退出、登出 | m26 | A-08 | ✅ PR #15 |
| A-10 | 密码重置、改口令、改邮箱 | m26 | A-08 A-05 | ✅ PR #15 |
| A-11 | TOTP 与恢复码；强制二次验证模式 | m26 | A-08 | ✅ PR #15 |
| A-12 | 二次确认（step-up） | m26 | A-11 | ✅ PR #15 |
| A-13 | 通行密钥（WebAuthn） | m26 | A-12 | ✅ PR #15 |
| A-14 | 个人访问令牌与授权（迁移 0011）；`resolve_principal` 接入令牌 | m26、m06 | A-12 | ✅ PR #15 |
| A-15 | 管理员接口 `/admin/v1` | m26 | A-12 A-14 | ✅ PR #15 |
| A-16 | 身份 API 端到端测试与基准 | [m30](specs/modules/m30-testing.md)、[m29](specs/modules/m29-performance-platform.md) | A-15 | ✅ PR #15 |
| A-17 | M1 收尾 R2，稳定会话内的 CSRF 令牌并验证跨标签页写入 | m26 | A-16 | ✅ PR #16 |

#### 阶段 B：设备

| 编号 | 内容 | 规格 | 前置 | 状态 |
| --- | --- | --- | --- | --- |
| B-01 | `packages/mantle-protocol`：v4 帧定义与编解码 | [m04](specs/modules/m04-capability-fabric.md)、m26 | — | ✅ PR #15 |
| B-02 | 设备 CA 与证书签发、续期、吊销 | m26 | A-04 | ✅ PR #15 |
| B-03 | 设备、登记令牌、能力广告表（迁移 0013）与存储 | m26、m04 | A-02 | ✅ PR #15 |
| B-04 | 登记令牌签发（step-up）与 `/v1/devices/enroll` | m26 | B-02 B-03 A-12 | ✅ PR #15 |
| B-05 | 设备连接服务：独立 TLS 端口、握手、心跳、在线状态、撤销断开、签名挑战模式 | m04 | B-01 B-04 | ✅ PR #15 |
| B-06 | 库存与能力广告推导；设备 API | m04 | B-05 | ✅ PR #15 |
| B-07 | 设备邀请与授权（迁移 0015）、访客可见性 | m26 | B-06 | ✅ PR #15 |
| B-08 | `device/`：设备客户端与 CLI（登记、库存、连接、服务模式） | m04 | B-01 B-04 | ✅ PR #15 |
| B-09 | 设备模拟器升级为协议参考实现；1,000 设备基准 | m30、m29 | B-05 | ✅ PR #15 |
| B-10 | Linux（NVIDIA GPU）、macOS 和 Windows 各一台真机登记并在线 24 小时 | [m04 §7](specs/modules/m04-capability-fabric.md#7-测试与验收)、m30 | B-07 B-08 | ⬜ 待真机验收 |
| B-11 | M1 收尾 R3，锁定跨租户策略清单并校验设备邀请领取人（迁移 0017） | m26 | B-07 | ✅ PR #16 |

#### 阶段 C：Web 与收尾

| 编号 | 内容 | 规格 | 前置 | 状态 |
| --- | --- | --- | --- | --- |
| C-01 | `clients/web/` 工程、设计令牌、OpenAPI 生成的客户端、CI（ESLint、类型检查、Vitest、构建体积） | [m07](specs/modules/m07-workspace-ui.md) | A-09 | ✅ PR #15 |
| C-02 | 认证页面：注册（滑块）、验证、登录、二次验证、重置 | m07、m26 | C-01 A-13 | ✅ PR #15、#16 |
| C-03 | 账户安全页：会话、凭证、令牌 | m07 | C-02 A-14 | ✅ PR #15 |
| C-04 | 设备页：列表、登记弹窗、详情、邀请与授权 | m07 | C-03 B-07 | ✅ PR #15 |
| C-05 | 管理员页 | m07 | C-03 A-15 | ✅ PR #15 |
| C-06 | Playwright 旅程与夜间工作流 | m30 | C-04 C-05 | ✅ PR #15、#16 |
| C-07 | 作业队列（迁移 0016）与 worker 定时器：清理过期挑战、限速窗口、分区维护 | m29 | A-02 | ✅ PR #15 |

### M2 会话与模型

| 编号 | 内容 | 规格 | 前置 | 状态 |
| --- | --- | --- | --- | --- |
| M2-01 | 群组与成员（迁移 0018），`Principal` 群组集合由成员关系计算 | m01 | M1 | ✅ PR #18 |
| M2-02 | 作用域 API（树、创建项目与任务作用域） | m01 | M2-01 | ✅ PR #19 |
| M2-03 | 记录、记录模式、版本、链接（迁移 0019） | m01 | M2-02 | ✅ PR #21 |
| M2-04 | 记忆条目与嵌入表（迁移 0020）、写入与检索（全文、向量，嵌入异步） | m01、[m14](specs/modules/m14-memory-quality.md) | M2-02 C-07 | ✅ PR #22 |
| M2-05 | 引用与置顶（迁移 0021）、解析服务、反向链接 | [m25](specs/modules/m25-cross-cutting.md) §25.1 | M2-03 | ✅ PR #23 |
| M2-06 | 事件订阅 API 与 WebSocket 中枢，替换事件追加的实例级咨询锁（R4，迁移 0022） | m06、m01、m29 | A-02 | ✅ PR #24 |
| M2-07 | 中文全文搜索与分词基准（迁移 0023） | m29 | M2-04 | ✅ PR #25、#40。[三方基准](development/m2-cjk-search.md) |
| M2-08 | 供应商账户、凭证加密、模型目录（迁移 0024） | [m27](specs/modules/m27-model-gateway.md) | M1 | ✅ PR #26 |
| M2-09 | OpenAI 兼容、DeepSeek、OpenCode Go、Anthropic 适配器，录制回放与流式响应 | m27 | M2-08 | ✅ PR #27 |
| M2-10 | 用量记录、小时汇总、配额窗口、用户限额（迁移 0025）与对账 | m27 | M2-09 | ✅ PR #28 |
| M2-11 | 路由档案（迁移 0026）、绑定条件、熔断与故障转移、令牌桶 | m27 | M2-10 | ✅ PR #29 |
| M2-12 | 用量卡片 API（OpenCode Go、DeepSeek 专用） | m27 | M2-10 | ✅ PR #30 |
| M2-13 | 机器人记录、角色模板、模型档案（迁移 0027） | [m08](specs/modules/m08-bots-placement-permissions.md) | M2-03 | ✅ PR #31 |
| M2-14 | 任务与运行（迁移 0028）、状态机、并发上限 | [m22](specs/modules/m22-async-interaction.md)、[m21](specs/modules/m21-task-trigger-panels.md) | M2-13 | ✅ PR #32 |
| M2-15 | 代理运行时的工具循环、工具注册表与底座工具 | [m03](specs/modules/m03-agent-runtime.md) | M2-11 M2-14 | ✅ PR #33 |
| M2-16 | 会话、消息与实时订阅，线程和摘要表（迁移 0029） | [m20](specs/modules/m20-conversations.md) | M2-14 | ✅ PR #35 |
| M2-17 | 监督器的消息路由、转向、控制与兄弟运行上下文（迁移 0030） | [m22](specs/modules/m22-async-interaction.md) | M2-15 M2-16 | ✅ PR #36 |
| M2-18 | 空闲与手动摘要（迁移 0031） | [m20](specs/modules/m20-conversations.md) | M2-16 C-07 | ✅ PR #37 |
| M2-19 | Web 聊天面板、任务卡片、用量与供应商页 | m07 | M2-17 M2-12 | ✅ PR #38 |
| M2-20 | 退出门槛验证（迁移 0032） | m30 | 以上 | 🔶 PR #39、#41、#42。旅程 7、模拟对账和 Linux 持续吞吐已复验，真实对账和 R-M2 评审待完成。[验收记录](development/m2-exit.md) |

### MF 聚焦轨道（2026-12-10 起优先）

所有者决定先把日常要用的能力做完整：机器人、跨设备、本地代理机器人、实验看板。多用户（群组、共享、管理）与认证增强暂缓。本轨道从 M5、M6、M7 中抽出最小可用部分，分支名 `mf/F-<编号>-<描述>`。

F-01 的单次批准只允许原任务在原路径以原参数执行同一次操作。设备客户端同时校验本机允许目录和机器人授权目录，比较解析符号链接后的路径。对命令而言，目录限制约束工作目录，子进程仍以设备用户的系统权限运行。

F-02 批准启动指定代理。ACP 会话请求的额外权限由 M6-01 逐次向用户审批，未获批准时拒绝。ACP 无法加载旧会话时，新会话会收到最近的对话上下文。

F-05 的复制批准绑定源设备、源路径、目标设备、目标路径和覆盖设置。网关逐块中继，目标设备在完整接收后替换文件。传输中断时，已有目标文件保留。

| 编号 | 工作项 | 来源 | 状态 |
| --- | --- | --- | --- |
| F-01 | 设备调用通道（invoke/log/result/取消）、设备侧操作（系统信息、文件列表/读/写、命令）与允许文件夹；文件夹授权与审批（每次询问、可按文件夹永久允许）；机器人设备工具 | M5-01/02 最小部分、M6 | ✅ PR #43，迁移 0033 |
| F-02 | 本地代理机器人：经 ACP 在设备上驱动任意 CLI 代理，输出流回聊天；机器人 `runtime={kind:acp, device_id, agent, cwd}`，同一会话续接 ACP 会话，设备上线时恢复等待设备的任务；`device.agent` 工具 | M6-01 | ✅ PR #44 |
| F-03 | 实验：`experiments`/`experiment_metrics` 表、Python SDK（`packages/mantle-sdk`，`mantle_sdk.init/log/finish`，令牌权限 `experiments.write`）、指标序列查询与抽稀、超时标记 crashed、机器人工具 `experiments.list/get` | M7-03 | ✅ PR #45，迁移 0034 |
| F-04 | 实验面板：`/experiments` 列表（项目/状态筛选、分页、摘要指标列、运行中自动刷新）、详情（配置/摘要/备注、按前缀分组的指标曲线、平滑、对数坐标、悬停读数、表格视图、标记完成/失败、删除）、最多 8 个实验对比（叠加曲线、配置差异）；令牌表单加入 `experiments.read/write` | M7-03 | ✅ PR #46 |
| F-05 | 跨设备文件：网关按 512 KiB 分块中继复制（`POST /v1/device-transfers`，不落盘，≤1 GiB）、机器人工具 `device.copy`（两端分别授权，先检查不消耗一次性授权）；设备面板：文件浏览/上传/下载/复制到其他设备、运行命令、机器人访问（授权增删、待审批处理） | M6-05、M4-04 | ✅ PR #47 |

### M3 记忆与导入

M3 的前置项 R5 已完成（PR #48，迁移 0035）。作业领取按队列和计划时间筛出最多 1,000 条就绪候选，在候选范围内按属主轮转，再按候选主键加锁。可运行 `uv run --locked pytest tests/integration/job_claim_load.py -s` 复测积压性能及领取公平性。

M3 于 2026-12-10 重新设计（设计文档“M3 redesign: memory and import”页签）：机器人看到的一切先切成情节，写入器直接提交记忆并可撤销，只有与已确认记忆冲突时才询问；提示词分为稳定、召回、会话三块，机器人用 `recall` 工具检索过去；设备上的本地代理在 M3 就共享记忆；导入只把用户本人的陈述变成 `tentative` 记忆。嵌入、情节摘要与写入器默认使用本地模型，托管模型只作为用户开启的回退。

执行顺序：M3-02 → M3-03、M3-04 → M3-05 → M3-06、M3-07、M3-08、M3-09（可并行）→ M3-11；M3-10 从 M3-02 起同步建设，并作为 M3-04、M3-05 每个 PR 的门槛。

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| M3-01 | 来源与信任级别贯穿事件、消息、记忆、记录 | [m13](specs/modules/m13-trust.md) | ✅ PR #49，迁移 0036 |
| M3-02 | 本地嵌入工作进程（Qwen3-Embedding-0.6B，bge-m3 对照）、网关 `embed()`、后台嵌入；设备供应商与 `model.complete` 设备操作；写入模型选型 | [m14](specs/modules/m14-memory-quality.md) §4.5、[m02](specs/modules/m02-context-compiler.md) §4.6 | 🔶 [本地链路与托管回退](development/m3-embedding-selection.md)已实现，[写入器同输入对照](development/m3-writer-evaluation.md#m3-02-写入模型对照)已完成。1.7B、4B、8B 中仅 8B 达标。中英个人集上的嵌入对照待完成 |
| M3-03 | 情节：切分、摘要、嵌入；M2 摘要转换为情节（迁移 0037） | [m02 §4.1](specs/modules/m02-context-compiler.md#41-情节) | ✅ PR #53，迁移 0037。完整本地代理会话与导入触发见 M3-07、M3-08 |
| M3-04 | 上下文编译器：三块、评分、相关度下限、`recall` 工具扩展、token 计数校准、上下文追踪（迁移 0038）、不可信定界 | m02 §4.3–§4.5、m13 §4 | ✅ PR #55，迁移 0038 |
| M3-05 | 写入器：对记忆的操作、层级、谱系与撤销、询问（迁移 0039）、不可信证据规则 | m02 §4.2、m14 §4.1–§4.4 | ✅ PR #56，迁移 0039。补充同一时刻跨写入器的[谱系顺序与撤销回归](releases/1.0/acceptance.md#同一时刻的记忆撤销) |
| M3-06 | 记忆面板（Web）：浏览、搜索、证据与谱系、“为何使用”、询问、每周摘要、撤销 | m14 §4.4、m07 | ✅ [记忆面板](specs/modules/m07-workspace-ui.md#33-m3)已接入。摘要通过站内提醒展示，偏好按浏览器保存。个人评估和在线指标见 M3-10 |
| M3-07 | 本地代理共享记忆：会话简报与增量、设备 MCP 服务器与 `call` 帧、代理会话转情节 | m02 §4.7 | ✅ PR #57、#58。M3-03 已接入代理会话转情节。跨设备实机验证另行记录 |
| M3-08 | 导入：导入包、ChatGPT/Claude/Octopus 配方、样本运行、导入模式写入器、撤销（迁移 0041） | [m28](specs/modules/m28-knowledge-import.md) | 🔶 [文件导入、单账号只读导出、试导入与撤销](development/m3-knowledge-import.md)已接通，迁移 0041。[复核](development/review-m3-08-knowledge-import.md)中的问题已修复。合成旅程 5 和 20 万消息压测通过。M3-11 已接通 PostgreSQL 独立记忆与逐条核对，仍待真实来源验收 |
| M3-09 | 夜间维护：过期、合并、晋级与降级、归档、重新嵌入、清除 | [m14 §4.3](specs/modules/m14-memory-quality.md#43-夜间维护) | ✅ [按用户本地时间调度、断点续跑与撤销](development/m3-nightly-maintenance.md)，迁移 0041a。[合并前复核](development/review-m3-09-nightly.md)中的候选过滤问题已修复。合成 1 万条维护耗时 64.50 秒 |
| M3-10 | 评估：场景、写入器集、个人集（自动收集）、LongMemEval 基线、对 Octopus 的 token 重放（迁移 0040、0041b） | m14 §4.6 | 🔶 [写入器与场景评估](development/m3-writer-evaluation.md)已接入实际模型录制及数据库回放。[个人用例、定时评估与在线指标](development/m3-personal-evaluations.md)已接入（0040）。[合并前复核](development/review-m3-10-personal-evaluations.md)发现的重试耗尽后无法重新运行问题已修复。[公开检索基线与本地盲评工具](development/m3-evaluation-baselines.md)已接通，迁移 0041b。[复核记录](development/review-m3-10-baselines.md)。LongMemEval 子集 Recall@5 为 68.46%。**待验收**，100 条真实手写查询、50 个已导入 Octopus 会话的原生提示回放及 50 轮人工盲评 |
| M3-11 | Octopus 数据迁移演练与正式迁移 | m28 | 🔶 [单账号导出、记忆来源核对及合成演练](development/m3-octopus-migration.md)通过。[复核记录](development/review-m3-11-octopus-migration.md)。**待验收**，真实快照演练、本人核对及正式迁移 |

### M4 工作区与文档

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| M4-01 | 布局系统、分割、标签组、保存布局、独立链接 | [m07](specs/modules/m07-workspace-ui.md) | ✅ PR #66 · [使用说明](development/m4-workspace-layouts.md) · [复核](development/review-m4-01-layouts.md) · 迁移 0041c |
| M4-02 | 面板契约与 SDK；首方面板迁移 | m07、[m05](specs/modules/m05-plugin-system.md) | ✅ PR #67 · [使用与接入](development/m4-panel-sdk.md) · 无新增迁移 |
| M4-03 | blob、资料库条目、文件版本；对象存储 | [m24](specs/modules/m24-library.md) | ✅ PR #68 · #70、[#98](reviews/2026-12-15-m4-M4-03-windows-verify.md) 修复 Windows 并发去重与校验 · [配置与验收](development/m4-library.md) · 迁移 0041d · 上传 CPU 未达标，参考机待测 |
| M4-04 | 设备文件服务：列表、范围读取、搜索、写回 | [m19](specs/modules/m19-files-documents.md) | ✅ PR #69 · [使用与验证](development/m4-device-files.md) · 无新增迁移 |
| M4-05 | 查看器：文本、代码、Markdown、日志、PDF、图片、表格、笔记本 | m19 | ✅ PR #71 · [使用与验证](development/m4-file-viewers.md) · [合并复核](development/review-m4-05-viewers.md) · 无新增迁移 |
| M4-06 | 编辑与协同文档（Yjs） | m19、[m12](specs/modules/m12-offline-sync.md) | ✅ PR #72 · [使用与验证](development/m4-collaborative-documents.md) · [合并复核](development/review-m4-06-documents.md) · 迁移 0041e · 跨机性能待测 |
| M4-07 | 评论、锚点、建议 | m19 | ✅ PR #73 · [使用与验证](development/m4-comments.md) · [合并复核](development/review-m4-07-comments.md) · 迁移 0041f · Word 修订旅程待验收 |
| M4-08 | 办公编辑器（WOPI）选型与集成 | m19 | ✅ PR #74 · [使用与配置](development/m4-office-editor.md) · [合并复核](development/review-m4-08-office.md) · 迁移 0041g · 真实容器及旅程 6 待验收 |
| M4-09 | 命令面板与全局搜索 | m25 §25.2 | ✅ PR #76 · [使用与范围](development/m4-command-search.md) · [合并复核](development/review-m4-09-command-search.md) · 无新增迁移 · 设备路径索引策略待定 |
| M4-10 | 注意力与收件箱 | m25 §25.3 | ✅ PR #77 · [使用与范围](development/m4-inbox.md) · [合并复核](development/review-m4-10-inbox.md) · 迁移 0041h · 外部渠道与离开期间摘要归 M5-08 |
| M4-11 | 动作日志与撤销 | m25 §25.4 | ✅ PR #78 · [使用与边界](development/m4-action-history.md) · [合并复核](development/review-m4-11-actions.md) · 迁移 0041i · 设备本地文件旧版保留策略待定 |
| M4-12 | 交接、模板库与在场 | m25 §25.5–25.7 | ✅ PR #82 · [操作与范围](development/m4-continuity.md) · [合并复核](development/review-m4-12-continuity.md) · 迁移 0042 · 工作流和记录结构为草稿，执行归 M5，插件扩展归 M7 |
| M4-13 | 移动视图 | m25 §25.8、m07 | ✅ PR #83 · [移动视图与安装](development/m4-mobile-pwa.md) · [复核](development/review-m4-13-mobile.md) · PR #84 [长会话滚动复测](development/m4-thread-performance.md) · PR #85 [导航计时与验收记录](development/m4-exit.md) · 无迁移，真机安装待验收，Web Push 归 M5-08 |

### M5 自动化

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| M5-01 | 权限模式与动作判定、审批、污染运行高风险确认与隔离读取器 | m08、m09、m13 | ✅ PR #86 · [操作范围](development/m5-permissions.md) · [复核](reviews/2026-12-13-m5-M5-01-permissions.md) · 迁移 0043 |
| M5-02 | 放置引擎、租约与纪元、迁移类别 | m08、m04 | ✅ PR #87 · [操作与范围](development/m5-placement.md) · [复核与修复](reviews/2026-12-13-m5-M5-02-placement.md) · 迁移 0043a |
| M5-03 | 触发器、条件求值、调度与缺席检测 | [m09](specs/modules/m09-automation.md) | ✅ PR #88 · [使用与修复](development/m5-triggers.md) · [复核](reviews/2026-12-13-m5-M5-03-triggers.md) · 迁移 0044 |
| M5-04 | 持久工作流引擎、节点、计时器、停止条件 | [m09](specs/modules/m09-automation.md) | ✅ PR #89 · [使用与修复](development/m5-workflows.md) · [复核](reviews/2026-12-13-m5-M5-04-workflows.md) · 迁移 0045 |
| M5-05 | 自然语言审批回复 | [m09](specs/modules/m09-automation.md) | ✅ PR #90 · [使用与验证](development/m5-approval-replies.md) · [复核](reviews/2026-12-13-m5-M5-05-approval-replies.md) · 复用 0043 |
| M5-06 | 唤醒包 | [m18](specs/modules/m18-wake-context.md) | ✅ PR #97 · [使用与验证](development/m5-wake.md) · [复核](reviews/2026-12-15-m5-M5-06-wake.md) · 复用 0028、0029、0044、0045 |
| M5-07 | 任务与触发器面板 | [m21](specs/modules/m21-task-trigger-panels.md) | ✅ PR #99 · [使用与验证](development/m5-panels.md) · [复核](reviews/2026-12-15-m5-M5-07-panels.md) · 复用 bots.sidebar，无迁移 |
| M5-08 | 通知渠道（邮件、浏览器推送、Telegram、QQ 等适配器）与离开期间摘要 | m25 §25.3 | ✅ PR #108 · [配置与验证](development/m5-channels.md) · [复核](reviews/2026-12-15-m5-M5-08-channels.md) · 迁移 0046，真实渠道待验收 |
| M5-09 | 工作流导入转换器 | m09 | ✅ PR #109 · [转换范围](development/m5-workflow-import.md) · [复核](reviews/2026-12-15-m5-M5-09-workflow-import.md) · [七晚模拟](development/m5-exit.md) · 复用 0045，迁移头 0046 |

### M6 设备网络

| 编号 | 内容 | 规格 |
| --- | --- | --- |
| M6-01 | 外部代理：适配器目录、发现、ACP/CLI/终端三级、隔离、交付、提权。🔶 PR #92 [逐次提权](development/m6-agent-permissions.md)（[复核](reviews/2026-12-15-m6-M6-01-agent-permissions.md)）及 PR #111 [代理目录、会话计量、隔离与本地交付](development/m6-agent-sessions.md)已实现。可[保存经校验的补丁到个人资料库](development/m6-agent-sessions.md#将补丁保存到个人资料库)。交互接管、跨机交接与远端交付待完成 | [m10](specs/modules/m10-external-agents.md) |
| M6-02 | PR #112 [设备侧 MCP 服务器](development/m6-agent-mcp.md)，六项工具、审批与会话隔离，真机验收待完成 | m10、m06 |
| M6-03 | 设备图与中继、SSH 链路 · 🔶 PR #110 [已登记目标与手动探测](development/m6-device-links.md)，PR #117 已实现定时往返测量及传输速率采样 · [复核](reviews/2026-12-15-m6-M6-03-device-links.md) · 0047，已支持[经跳板首次登记](development/m6-device-links.md#经跳板首次登记)，自动安装、路由调度与真实链路验收待完成 | [m11](specs/modules/m11-private-networks.md) |
| M6-04 | 设备离线（0050）。🔶 PR #115 [作业回执、本地状态缓存、纪元围栏和迟到结果](development/m6-device-sync.md)已实现，1 万条回执本机基准通过。其他写入类型和断网真机验收待完成 | [m12](specs/modules/m12-offline-sync.md) |
| M6-05 | 文件传输服务（0049、0050b）。🔶 PR #94 [校验、续传与文件夹复制](development/m6-verified-copies.md)（[复核](reviews/2026-12-15-m6-M6-05-verified-copies.md)）及 PR #113 [后台传输、分块回执与进度列表](development/m6-transfer-service.md)已实现。PR #122 增加后台单文件重名自动改名。PR #125 支持[实时进度订阅与重连刷新](development/m6-transfer-service.md#实时进度)。PR #127 支持将自有设备的单文件在前台[保存到个人资料库](development/m6-transfer-service.md#保存到个人资料库)，另有[夜间浏览器验收](development/m6-transfer-service.md#浏览器与网关联调)。PR #131 支持[从个人资料库后台发送到自有设备](development/m6-transfer-service.md#从个人资料库发送到设备)。后台传入资料库、局域网直连、中继调度与真机吞吐待完成 | [m23](specs/modules/m23-file-transfer.md) |
| M6-06 | 共享设备访客沙箱。🔶 PR #116 [显式授权、隔离短作业、撤销收尾和双边审计](development/m6-guest-sandbox.md)已实现。跨机放置、持久检查点和真机验收待完成 | m26、m04 |
| M6-07 | 代理视图（TensorBoard、Jupyter 经路径打开）。🔶 PR #96 [HTTP 与 WebSocket 代理视图](development/m6-proxy-views.md) · [复核](reviews/2026-12-15-m6-M6-07-proxy-views.md) · 多跳与来宾联调待验收 | m11 |

### M7 平台与发布

| 编号 | 内容 | 规格 |
| --- | --- | --- |
| M7-01 | 插件清单 v2、宿主、沙箱、权限。🔶 [离线清单校验与权限比较](development/m7-plugin-manifest.md)已实现。宿主、安装、隔离与撤销待完成，预留迁移 0051 | [m05](specs/modules/m05-plugin-system.md)、[m17](specs/modules/m17-plugin-sdk.md) |
| M7-02 | 🔶 PR #126 [Python SDK、脚手架、离线构建、内存宿主、打包与验签](development/m7-python-plugin-sdk.md)已实现（[评审与修复](reviews/2026-12-16-m7-M7-02-python-plugin-sdk.md)）。PR #128 的 [TypeScript 客户端](../clients/plugin-sdk/README.md)已提供 20 个令牌接口（[评审与修复](reviews/2026-12-16-m7-M7-02-typescript-client.md)）。面板桥、开发模式安装与真实宿主验收待完成 | [m17](specs/modules/m17-plugin-sdk.md) |
| M7-03 | 首方插件 Experiments、Papers。🔶 #93 [实验比较与最佳运行工具](development/m7-experiment-tools.md)及 #95 [训练日志手动导入](development/m7-experiment-import.md)已实现。假设、自动摄取、编译器槽位、启动与 Papers 待完成 | m05、[插件规格](mantle/design/experiments-plugin-spec.md) |
| M7-04 | 公开 API 收口、MCP 服务器、ACP 服务端。🔶 #114 [MCP 服务器](development/m7-mcp-server.md)已实现读取与记忆、记录写入；交互工具与 ACP 服务端待完成 | m06 |
| M7-05 | 备份目的地、备份运行、恢复演练（预留迁移 0052）、导出与导入。🔶 #91、#121 [离线备份、校验与恢复](development/m7-backup-restore.md)已实现（迁移 0050a）。PR #132 [每周隔离演练](development/m7-backup-restore.md#每周隔离演练)覆盖合成旧库升级、原证书重连、撤销状态与回执。独立主机和真实设备待验收，实例定时备份与恢复、告警、用户导入导出待完成 | [m16](specs/modules/m16-backup-export.md) |
| M7-06 | 升级流程、设备客户端分阶段更新、签名。🔶 PR #134 [只读升级预检](development/m7-upgrade-preflight.md)核对候选版本、数据库版本、本地备份、密钥和工作目录空间。PR #133 [迁移失败回滚演练](development/m7-migration-rollback.md)覆盖 `0050a` 和 `0050b` 的升级、带数据降级和再升级。维护模式、升级程序回退、旧版快照和设备分批更新待完成。设备客户端签名、自动更新与退回见 W-22 | [m15](specs/modules/m15-upgrades.md) |
| M7-07 | 每用户数据密钥（可选加密；原预留的 0053 已被 D-05 日常计划占用，届时取下一个空闲编号）。Q4 待定，须确认搜索取舍 | m16 |
| M7-08 | 全面安全评审与修复 | 系统设计 §5 |
| M7-09 | 🔶 [验收结果](releases/1.0/acceptance.md)、[发布说明草案](releases/1.0/release-notes.md)与[发布检查清单](releases/1.0/checklist.md)已整理。[设备空闲采样](development/m7-device-idle.md)已覆盖两种配置，Windows 和 Ubuntu 同步配置内存仍超标，发布待签收 | m29、m30 |

> **状态说明（2026-12-21）**：M8、ML、MD、MW 的工作项大多已在 `studio/prototype-live` 分支实现，但尚未合并 main，所以下表仍是 ⬜。合并前的逐项进度、偏离与验收以 `docs/handoff/2026-12-19-remaining-work.md` 为准；合并时按该文件更新本表。

### M8 研究工作台

规格见 [m32 研究工作台](specs/modules/m32-research-workspace.md)、[m33 论文阅读](specs/modules/m33-paper-reader.md)。交互原型见 [`docs/design/prototypes/research-workspace.html`](design/prototypes/research-workspace.html)。取代 M7-03 中「假设、启动、面板」部分。学习面见下方 ML。

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| R-01 | `mantle.research` 包、想法 / 变体 / 仓库 / 链接 / 计数、`/resolve`（0054） | m32 §2.1 | ⬜ |
| R-02 | 运行快照、结束原因、结果标记；SDK 0.3 快照与检查点（0055） | m32 §2.2、§7.1 | ⬜ |
| R-03 | 测试集评测锁与审批、SDK `test_eval`（0055） | m32 §4.3、§7.4 | ⬜ |
| R-04 | 止损规则与 SDK 判断（0058） | m32 §4.4、§7.2 | 🔶 含按版本删除 |
| R-05 | 实验队列：排序提交、派发器、设备执行（0056） | m32 §4.5、§7.3 | ⬜ |
| R-06 | 设备 GPU 采样与隐私开关（0056） | m32 §4.6 | ⬜ |
| R-07 | 发现、论文结论核验、基线、提及与反向链接（0057） | m32 §2.4、§4.7 | ⬜ |
| R-08 | 研究文档元数据、bot 阅读状态、编译器提供者（0058） | m32 §4.14 | ⬜ |
| R-09 | 看板确定性刷新、表 / 图快照、对比表导出（0059） | m32 §4.10–4.12 | ⬜ |
| R-10 | 周报与论文草稿检查（0059） | m32 §4.13 | ⬜ |
| R-11 | 研究动作权限、审计与撤销 | m32 §5 | ⬜ |
| R-12 | 机器人工具 `research.*` | m32 §3.4 | ⬜ |
| R-13 | Web 面板 | m32 §6 | 🔶 含想法、变体与来源的新建和编辑（m32 §4.23） |
| R-14 | m07 改动：标签全屏与右键菜单、小墨 | m32 §6、m07 | ⬜ |
| R-15 | 实验事件：SDK 阶段点 / 核验 / 自定义事件、错误分类与指纹、确定性完成汇总（0069） | m32 §4.15、§7.5 | ⬜ |
| R-16 | 设备监管器：不依赖 SDK 的启动、退出、OOM、卡住事件 | m32 §4.15.3 | ⬜ |
| R-17 | 自动处理规则：编译为 M5 工作流的确定性动作、内置模板、试运行、事件包唤醒 Bot（0069） | m32 §4.15.5–4.15.6 | ⬜ |
| P-01 | 论文导入与结构化解析（LaTeX 源码 → 版面模型，统一后处理，0060） | m33 §4.1 | 🔶 分支 `claude/wizardly-brown-xilb8p`，实际迁移 0096；正文提取为 LaTeX 与 pypdfium2 启发式，见 m33 §9 |
| P-02 | 按块翻译与费用确认（0060） | m33 §3.1 | 🔶 同上，未做费用预估 |
| P-03 | 重点标注存储、研究伙伴标注作业与确认（0060） | m33 §4.2 | 🔶 同上 |
| P-04 | 阅读器面板：侧栏四页、正文、操作行、选区、全屏 | m33 §4.3 | 🔶 同上 |
| P-05 | 编号批注与回复、就地问答弹窗 | m33 §4.3、§4.4 | 🔶 同上 |
| P-06 | 阅读队列与研究、学习的链接 | m33 §4.5 | 🔶 同上 |
| P-07 | 设备上的论文解析（GPU 版面 / 公式模型、GROBID），让位实验队列 | m33 §4.1、0013 §8 | ⬜ |
| P-08 | MinerU 输出规范化器、MinerU 云端 API 适配器、设置「文档解析」与同意记录 | 0013 §5、§6 | ⬜ |

### ML 学习面

所有者 2026-12-16、12-18 确定方向：学习的本质是联系；学习面以「一本学习内容」为单位，从学习收纳进入，由多 Agent 协作生成，配阅读器、知识网和考核。规格见 [m31 学习面](specs/modules/m31-learning-surface.md) 与 [m31a 契约](specs/modules/m31a-learning-contracts.md)，交互原型同上（左栏选「学习」）。以内置功能包 `mantle.learning` 实现（不走插件宿主，理由见 m31 §0.3）。分支名 `ml/L-<编号>-<描述>`。取代分支 `ml/L-00-learning-surface-spec` 的旧 ML 路线。

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| L-00 | 抽取实验：误抽率、联系有用率、类型准确率、确认耗时，定默认阈值 | m31 §4.2 | ⬜ |
| L-01 | `mantle.learning` 包、空间 / 节点 / 联系 / 设置、`knowledge` 记忆扩展（0061） | m31 §2.1 | ⬜ |
| L-02 | 资料与导入、抽取、同名消歧、分级挂接、自校准、移除撤回（0061） | m31 §4.1、§4.2 | ⬜ |
| L-03 | 学习内容数据：书、章、节、修订、逐句出处、审核、定稿、笔记（0062） | m31 §2.2、§4.5 | ⬜ |
| L-04 | 生成工坊与向导：多 Agent 分工、执行者、审批、预算、审校问题（0063） | m31 §4.1、§4.3 | ⬜ |
| L-05 | 学习收纳与阅读器面板 | m31 §4.4、§4.6 | 🔶 仅余板书课程与真实模型验收 |
| L-06 | 标注与修改：勾画、批注、问、自己改 / AI 改 / 主动建议、补充、图上标注（0066） | m31 §4.7 | 🔶 批注编辑、Bot 回复、多候选、润色已接（m31 §4.7） |
| L-07 | 图解：组件渲染器、SVG 动画、播放器、内置图解、代理生成与审批（0064） | m31 §4.8 | ⬜ |
| L-08 | 板书与配音（0063） | m31 §4.8.7、§4.9 | 🔶 板书生成与播放、浏览器语音听节与听章已接；在线语音 API、本地模型与音频缓存待做 |
| L-09 | 知识网面板 v2（交互图）、预习、挂接、冷启动 | m31 §4.10 | ⬜ |
| L-10 | 复习、费曼、面试追问、掌握度证据与 L0–L4（0065） | m31 §4.11 | ⬜ |
| L-11 | 考核：10 种题型、提示、章节 / 综合 / 定期、考核中心（0067） | m31 §4.12 | 🔶 分支 `claude/wizardly-brown-xilb8p`，定期考核实际迁移 0097（m31 §4.12.4） |
| L-12 | 公开站（0064） | m31 §4.14 | 🔶 自定义域名、独立授权、自动版权检查待做 |
| L-13 | `knowledge` 记忆、个性化讲解、编译器提供者、每日简报 | m31 §4.13 | ⬜ |
| L-14 | 手机端三条流程、学习总览 | m31 §4.15 | ⬜ |
| L-15 | 与研究、论文的衔接 | m31 §4.16 | ⬜ |

### MD 个人日常

所有者 2026-12-18 确定方向：日常事务因人而异，不做专门功能，只做五个通用原语——收件箱（Bot 捕获 → 确认分发）、集合（自定义表 + 按模板生成文档）、日历与目标、例程（触发 + 步骤 + 执行者 + 监督 + 输出，编译成 M5 工作流）、设备代办（在用户自己的设备上操作，可实时看、随时接管）。日报、AI 热点、到期提醒都是例程的输出。规格见 [m34 个人日常](specs/modules/m34-daily-workspace.md)，原型同上（左栏选「个人日常」）。以内置功能包 `mantle.daily` 实现。分支名 `md/D-<编号>-<描述>`。

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| D-01 | `mantle.daily` 包骨架、契约与 fake、import-linter 契约 | m34 §3.1 | ✅ studio-0054 |
| D-02 | 收件箱捕获与分发规则（**实际用 0054**）、`daily.capture` 工具、收件箱面板 | m34 §2.1、§4.1 | 🔶 捕获、接受 / 编辑 / 丢弃 / 撤销、分发规则与 3 条内置规则、`daily.capture`（只给工作面 Bot）、收件箱面板接真数据已上线（studio-0055），集合去向见 D-03。开发分支 `51d0745`、`43f033d`、`ab4e5d1` 已接入规则面板、五类筛选、日常 Bot 撤权检查和 DS-4-3 同类捕获确认前编辑，隔离联调通过，尚未部署。事件 outbox、过期清理作业及跨存储原子性待补 |
| D-03 | 集合、字段、行、私密字段加密与查看（**实际用 0055**）、集合面板 | m34 §2.2、§4.2 | 🔶 12 个内置模板、自定义集合、字段编辑（私密 / 公开互转、删除字段清值）、加行 / 改行 / 确认 / 删除、行版本、私密字段 AES-GCM 加密 + 二次验证查看 + 审计、谁能读、`daily.collection.query`、收件箱「放进集合」已上线（studio-0056）；`file` / `ref` 字段类型、全文检索列、归档 30 天清理作业待做 |
| D-04 | 集合模板与文档生成（不需要迁移） | m34 §4.2.1、§4.2.4 | 🔶 「用数据生成文档」= 日常群聊里给档案员（或选定 Bot）的任务：只带已确认行的非私密字段、每条编号、要求标注来源；11 个文档模板（studio-0057）。存资料库、Word / PDF 导出、上传自己的模板待做 |
| D-05 | 日程、待办、目标、里程碑、关键结果、日标记、一句话添加（**实际用 0053**，见迁移表），ICS 导入导出 | m34 §2.3 | 🔶 存储、`/v1/daily/*`、原型日历 / 待办 / 目标 / 日标记接真数据已上线（studio-0054）；ICS、目标建议与周检查待做 |
| D-06 | 日历合并视图、提醒触发、里程碑 `refs` 进度 | m34 §4.3 | 🔶 日历订阅链接（ICS，提醒由手机日历按 VALARM 弹出，迁移 0056）、导入 .ics、目标风险计算、每周检查、让日程助手拆待办 / 排时间 / 起草检查（studio-0059）。跨工作面的里程碑 `refs` 进度待学习 / 科研后端 |
| D-07 | 例程定义与编译到 M5（不需要迁移）、试运行、运行视图 | m34 §2.4、§4.4.1 | 🔶 例程 = M5 定时触发器 + 专职 Bot + 要求，任务带 `conversation_id` 把结果发到日常群聊（触发器模板新增字段，Bot 必须在该群）；一句话创建（确定性中文时间解析）、开关、现在运行、改名 / 改时间 / 改要求、删除、运行记录（studio-0058）。`0bea3fc` 已接入单次群聊例程试运行及监督停点预览，尚未部署。多步骤编排、设备步骤和正式监督审批待补 |
| D-08 | 内置例程模板：资讯订阅、汇总报告、到期提醒、从聊天整理 | m34 §4.4.2 | 🔶 每日早报、每日汇报、每周回顾、到期提醒、收件箱整理已上线；Bot 读工具 `daily.calendar.list` / `daily.todos.list` / `daily.inbox.list`。资讯订阅需要联网工具（M5 网络动作类未开放），网页操作随 D-09 设备代办 |
| D-09 | 设备代办会话（0074）：派发、停点、截图遮盖、接管；设备端 `takeover.*` 与 `browser.automate` 能力 | m34 §2.5、§4.5 | ⬜ |
| D-10 | 设备代办实时画面（复用 0048 代理会话） | m34 §4.5 | ⬜ |
| D-11 | 简报与日报（0075）、写法学习 | m34 §2.6、§4.6 | ⬜ |
| D-12 | 今日总览、手机端收件箱与待办 | m34 §3.2、§6 | ⬜ |

### MW 工作面、设置与记忆共享

规格见 [m35 工作面、设置、连接器、记忆共享与审计](specs/modules/m35-workspaces-settings-memory.md)。工作面（科研 / 学习 / 个人日常）成为可配置对象，设置先按工作面划分；补齐 MCP 连接器（Mantle 调用外部 MCP）、记忆敏感度、共享空间与访问审计。分支名 `mw/W-<编号>-<描述>`。

| 编号 | 内容 | 规格 | 状态 |
| --- | --- | --- | --- |
| W-00 | 专用面板 id（科研 / 学习 / 日常），旧布局兼容读取；首屏预算回到 300 KB 内 | 0006 §2.1、§0.2 | ⬜ |
| W-01 | 工作面与工作面 Bot（0076）、回填、`/v1/workspaces` | m35 §2.1、§4.1 | ⬜ |
| W-02 | 设置解析 `/v1/settings/effective`，各模块读取工作面覆盖 | m35 §4.2 | ⬜ |
| W-03 | 自动化总览 `/v1/automation/overview` | m35 §3.2 | ⬜ |
| W-04 | 连接器（0077）：HTTP、OAuth、工具发现、动作类别映射 | m35 §2.2、§4.3 | ⬜ |
| W-05 | 设备侧 stdio 连接器 | m35 §4.3 | ⬜ |
| W-06 | 记忆敏感度与可读 Bot（0078）、编译器过滤与敏感批准 | m35 §2.3、§4.4 | ⬜ |
| W-07 | 共享空间规则、分享与提议（0078） | m35 §4.5 | ⬜ |
| W-08 | 记忆访问审计（0079） | m35 §2.4、§4.6 | ⬜ |
| W-09 | 前端：设置按工作面、Bot 卡片与详情、连接器、记忆页签 | m35 §6 | ⬜ |
| W-11 | 群聊可邀请其他用户和他们的 Bot（0098）：成员页、用户名 / 链接邀请、点名路由；设置 Bot 页重做 | m20 §4.1、m35 | 🔶 已上线，分支 `feat/research-learning-finish` 待合并。附件原文件不跨账号共享，Bot 只读得到内联的小文本 |
| W-12 | 设置补全（0099、0100）：设备管理、密码 / 通行密钥 / 会话、数据导出与删除账号、通道试发与事件选择、Bot 说话风格与通道、各用途模型、模型登记、供应商备注、记忆归档与批量撤销、管理员角色与建号 | m16 §5、m27 §4.1、m35、0011 §1.1、0014 | 🔶 已上线，分支 `feat/research-learning-finish` 待合并。未做：连接器 OAuth。资料库的「Bot 生成 / 设备同步」筛选在有写入方之前不显示 |
| W-13 | 设备直传（0101，客户端 0.2.0）：局域网 → ZeroTier → 云端中转，断点续传、逐块校验、显示路线；Studio 设备「文件」页：浏览、下载、发送到其他设备 | m23 §7.2 | 🔶 服务端已上线，分支 `feat/research-learning-finish` 待合并；各设备更新客户端后生效，真机测速待做 |
| W-14 | 界面第三轮（0102）：论文预翻译与自动标重点、六类标识与速读、图表卡片；自建面板与带模板的新工作面；置顶磁贴拖拽与最后一条消息；可拖动的小墨；Go 三个额度常驻顶栏并自动刷新；空状态示意图与对话页重做 | m33 §9、m35 §4.1.2、m27 §4.5、0014 §1.2 | 🔶 分支 `feat/research-learning-finish` |
| W-15 | 界面第四轮（0103）：论文常驻对话（分栏 / 浮窗）、选区屏蔽插件、行内变量与 SimpleTex 公式识别、可自定义资源面板、旧客户端 GPU 采样；修复 Bot 详情打不开、日历与目标页样式冲突 | m33 §4.4、0013 §4.4、m27 §4.5、0014 附录 B | ✅ |
| W-16 | 研究库重做与 Bot 起草文档（0104）；GPU 定时读数、失败原因与刷新；新建群聊窗口重做 | 0008 §3、0014、m32 §4.21 | 🔶 分支 `feat/research-learning-finish` |
| W-19 | Bot 可设置执行 Agent、设备范围、权限模式与逐项权限、内置工具开关；界面用真实设备名 | 0011 §1.2 | 🔶 分支 `feat/research-learning-finish` |
| W-20 | 设备上 Agent 的 5 小时与一周额度；顶栏常用入口；文件先选设备 | 0014 附录 C | 🔶 分支 `feat/research-learning-finish` |
| W-21 | Bot 改动的文件、文件引用与弹窗（预览、批注、选区修改）；@设备指定工作位置；论文列表显示 pipeline 图 | 0015 §5.1–5.2、m33 §4.3 | 🔶 分支 `feat/research-learning-finish`；客户端 0.3.2 |
| W-22 | 设备客户端自动更新：签名安装包走现有连接，空闲时换版，失败退回，网页上可看版本、立即更新和开关 | m15 §4 | 🔶 分支 `feat/research-learning-finish`；客户端 0.3.4 |
| W-23 | 顶栏各入口独立的可拖动小窗、能真正提问的「问一句」、右键菜单 | m35 §6.2 | 🔶 分支 `feat/research-learning-finish` |
| W-24 | 通道页重做（磁贴添加、改动即存、可搜索时区）；设备固定颜色与本地 Agent 标识 | m35 §6.3 | 🔶 分支 `feat/research-learning-finish` |
| W-25 | 资料库分布式存放（0105）：原件放到自选设备，服务器只留缓存；资料库页重做 | m24 §9 | 🔶 分支 `feat/research-learning-finish`；客户端 0.3.5 |
| W-26 | 设备上 Agent 的模型与思考强度选择；设备详情图示 | 0014 附录 D | 🔶 分支 `feat/research-learning-finish`；客户端 0.3.5 |
| W-10 | 设备远程终端、浏览器、桌面（客户端 0.3.6）；文件打不开时说明原因；科研 Bot 权限改为逐个选择；本地 Agent 离线默认改用内置模型 | 0014 §3.5.1、0011 §4.1、§4.2 | 🔶 分支 `feat/research-learning-finish`；USB 手机与 `device.remote` 授权待开发 |
| W-27 | 实验看板界面重做，可删除看板 | m32 §4.20 | 🔶 分支 `feat/research-learning-finish` |
| W-28 | 面板间距、账号页图标、模型页额度图示与供应商小卡片 | m35 §6.4 | 🔶 分支 `feat/research-learning-finish` |
| W-29 | 手机端（审核、观察、对话、学习）、窗口缩放与设置页版式 | m35 §6.5 | 🔶 分支 `feat/research-learning-finish` |
| W-30 | 本地 Agent 与内置 Bot 功能一致（0106、0107）：共用工具清单与权限，可跨设备写入、执行和启动一层 Agent，可提交科研提案；权限页可逐项设置；审批后原地继续；交接长内容原文送达；离线或额度用完时由内置模型接手新任务 | 0011 §4.2、§11、0015 §4 | 🔶 分支 `feat/research-learning-finish`；真实 Agent 走查待所有者 |
| W-31 | 设备档案（0108）：Bot 查到的安装路径、环境用法和已知问题记在设备上，其他 Bot 开工前先读；所有者可确认、修改、删除 | 0011 §3.1 | 🔶 分支 `feat/research-learning-finish`，已上线 |
| W-32 | 操作放权（不再逐次询问，与内容审核分开）；审批与 Bot 私聊收成一行、详情开独立窗口；修复只批准一次的写入被设备拒绝 | 0011 §1.3、0015 §5 | 🔶 分支 `m8/topic-followups` |
| W-33 | 退回重做：图解、题目、大纲、章节、科研提案（0109）；内容审核放权（独立开关） | 0009 §4 | 🔶 学习服务端已完成；界面、科研部分和内容审核放权开发中 |
| CS-01 | 插话：所有者的消息可打断生成和只读工具，写操作做完再处理；本地 Agent 同一会话接着做；停止、送达状态、提问按钮 | 0017 §5 | 🔶 分支 `m8/topic-followups`；Codex 真机验证待做，设备客户端待发布 |
| CS-02 | 为摘要与记忆提取选择模型，没有模型时显示已暂停 | 0017 §2、m02 §4.6 | 🔶 分支 `m8/topic-followups` |
| CS-03 | 单聊连续与自动摘要 | 0017 §3 | ⬜ |
| CS-04 | Bot 私聊两边可见、带各自背景 | 0017 §4 | ⬜ |
| CS-05 | 自动审查 | 0017 §6 | ⬜ |
| CS-06 | 语义搜索可用所有者的 Cloudflare 账户（0110） | m02 §4.6 | 🔶 分支 `m8/topic-followups` |
| RV-01 | 审议院：多个 Bot 从现提的视角审科研草稿，勾选采纳后退回（0111） | 0018 | 🔶 已上线，分支 `m8/topic-followups` |
| RV-02 | 审议院接讲义、图解、题目 | 0018 §7 | 🔶 已上线，分支 `m8/device-sdk` |
| RV-03 | 审议院：新版本逐条对照、只审改动、改好通知（0114） | 0018 §8 | 🔶 已上线，分支 `m8/topic-followups` |
| LK-01 | 科研各板块内容联动：统一引用写法、双向联系、标签与小窗、`[[` 补全、论文段落互通 | 0019 §3 | 🔶 分支 `m8/topic-followups` |
| CT-04 | 引用的设备文件在服务器存原件、同名草稿可更新或另存（0115） | 0019 §7、§9 | ✅ 已上线（2026-12-24），未合并 main |
| CT-01 | 研究库引用：`research.cite` 当场核对、正文数字与来源卡（0112） | 0019 | 🔶 已上线，分支 `m8/topic-followups` |
| CT-02 | 研究库引用：选中操作、编辑时插入引用、旧文档补出处 | 0019 | ⬜ |
| CT-03 | 研究库引用：重新核对、审议院使用出处 | 0019 | ⬜ |
| LR-01 | 本地 Agent 主持学习：只给主题，由它上网找资料、拟大纲，采用后接着写（0113，客户端 0.3.10） | 0020 | 🔶 已上线，分支 `m8/topic-followups` |
| LR-02 | 写作时上网补来源；聊天里的网页搜索不再逐次询问 | 0020 | 🔶 已上线，分支 `m8/topic-followups` |
| TP-01 | 任务进度：步骤、预计完成时间、自提醒；任务、审批、通知统一样式（客户端 0.3.11） | 0021 | 🔶 已上线，分支 `m8/topic-followups` |
| LW-01 | 批准大纲后自动逐节写、审校、配图、出题；生成工坊显示真实进度，可暂停、继续、重写成图文 | 0020 §8 | 🔶 已上线，分支 `m8/learning-forge` |
| LX-01 | 正文分步推导、图随正文生成并可直接采用或退回、表格和代码块 | 0020 §9 | 🔶 已上线，分支 `m8/learning-shelf` |
| LX-02 | 学习方案可停止、可转后台；删除书；上限页面重排 | 0020 §10 | 🔶 已上线，分支 `m8/learning-shelf` |
| LX-03 | 学习空间改名和删除、公开站的图解 | 0020 §9–10 | 🔶 已上线，分支 `m8/learning-shelf` |
| LX-04 | 图解会演动作（送值、移动、变形、镜头、数值过渡）、分镜先行、本地 Agent 交稿前看截图、内置 Bot 按检查意见改稿、12 个配方（客户端 0.4.1） | 0012 §4–5、§8b | 🔶 已上线，分支 `m8/visual-motion` |
| RS-01 | 运行提速：每步核对记忆可见性与检索的查询先筛选再判权限（真实数据上结果一致，核对快约 20 倍）；用时不含等待（0117）；提示 Bot 合并调用、交稿前逐条对照要求 | 0021 §4 | 🔶 已上线，分支 `m8/run-overhead` |
| TW-01 | 几个 Bot 分工合作：第一个牵头、并行与接力、只汇总一次、整组停止、一张卡片 | 0022 | ✅ 已上线（2026-12-24），未合并 main |
| AP-01 | 管理员权限：按 Bot、按设备在设置里开关，未授权的命令在设备端不能提权（客户端 0.3.13） | 0011 §1.4 | ✅ 已上线（2026-12-24），未合并 main |
| ER-01 | 起实验必带记录（想法、变体、来源、代码、运行），从日志读轮次；Bot 通读并提议修改想法、变体、发现、核验和看板；叫 Bot 做、删除、Markdown 排版；后台命令单独一栏，标明设备和显卡；记录写短、用引用（0118、0119，客户端 0.4.2） | 0023 | 🔶 已上线，分支 `m8/experiment-records` |
| ER-02 | 训练代码里用 SDK 登记指标和事件：不用配置、断网不丢、支持 Python 3.8；事件补全并接上自动处理规则；停止前先保存；`ask` 叫醒 Bot 判断；同一条基线只登记一次；运行详情有事件时间线（0121，客户端 0.4.4） | 0023 §5 | ✅ 已上线（2026-12-26），已合并 main |
| ER-03 | 对比台（全部指标小图、任选两边各一轮逐项对比、导出图片）；实验档案自动填写；基线登记改版；停止并分析；过拟合自动停（迁移 0122） | [0024](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-26），已合并 main |
| ER-04 | 实验记录按用途分工（涨跌图、曲线、明细表、参数与代码）；涨跌按每个指标自己的波动分九级；变体列表带走势与涨跌；全站确认改用自己的窗口 | [0024](specs/0024-training-watch-and-comparison.md) §2、§3 | ✅ 已上线（2026-12-26），已合并 main |
| BS-01 | Bot 提速不降质量：模型的思考带回下一步，长工具结果分段给原文、`result.more` 续读，不再由第二个模型转述 | [0011 §4.8](specs/0011-bot-model.md) | ✅ 已上线（2026-12-26），已合并 main |
| BS-02 | 任务开头的旧报告、资料和请求给原文、可续读，不再逐条转述；运行检查点记录每个工具的耗时 | [0011 §4.8](specs/0011-bot-model.md) | ✅ 已上线（2026-12-26），已合并 main |
| BS-03 | 前台命令超过 2 分钟自动转后台、结束叫醒（客户端 0.4.6）；本地 Agent 开头和工具的长内容给原文、可续读 | [0011 §4.6、§4.8](specs/0011-bot-model.md) | ✅ 已上线（2026-12-26），已合并 main |
| ER-05 | 实验记录一屏看完：一张全指标涨跌图，点一格看曲线，再点看细节，全屏左右并排；变体与父变体只在同轮上比；Bot 提问可跳过，等回答的任务不再占名额；记忆只是被挤出前 40 名时不再清空工具结果 | [0024 §3](specs/0024-training-watch-and-comparison.md)、[m22 §4.4](specs/modules/m22-async-interaction.md)、[0011 §4.8](specs/0011-bot-model.md) | ✅ 已上线（2026-12-26） |
| ER-06 | 实验记录补全：开跑前写预期并自动对照、指标优先级与项目底线、核心代码与上一版对照、SDK 通用专项检测（分组、打乱输入、易混类、其他数值）、分析与去留；滑块选轮次、一键到最佳；全部指标一屏看完（客户端 0.4.7） | [0025](specs/0025-experiment-expectations.md) | ✅ 已上线（2026-12-26），已合并 main |
| Q-01 | 实验队列补全：别的设备的项不挡路、写明为什么在等、失败与中断如实显示、进程没了自动释放显卡、取消与重新排队、worker 重启后自动拉起（客户端 0.4.8） | [m32 §4.5](specs/modules/m32-research-workspace.md) | ✅ 已上线（2026-12-27），已合并 main |
| ER-07 | 实验记录里综合提升的变体整行标绿，想法上写有几个，变体页写明比谁 | [0024 §3.2](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-27） |
| ER-08 | 指标优先级：自己排各类指标的轻重、平均类多算几倍、门槛（样本太少的类别对过才补，由 `mantle.parts` 报的分项算出），按它算综合分 | [0024 §3.2](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-27） |
| ER-09 | 科研自动化程度（标准 / 高度自动化）：没人盯的实验跑完自动分析、记录与文档修订直接写入、每晚 Claude 复核；训练到设定轮次或不再提升时叫 Bot 判断该不该停（SDK `look_at`）；队列显示轮次、多少轮未提升和实际显卡（0125，客户端 0.4.11） | [0026](specs/0026-research-automation.md) | ✅ 已上线（2026-12-27），分支 `m8/automation-level` |
| ER-10 | 看板、基线、实验记录联动：总览页自动列出每条变体，对比哪条基线三处共用，记录里逐条比基线、一键放进看板或登记为基线；单项指标四档重要度，次要的收起来、不计入几好几差；队列每行写综合分和当前最佳；基线页改成卡片 | [0024 §2.1、§3.3](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-28） |
| ER-11 | 自选指标：选哪些就看哪些，总览、基线页、全部指标和两两对比共用；一条基线可以登全一次完整评测（最多 200 项） | [0024 §2.2](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-28） |
| ER-12 | 分组对比表：按论文的三组排（块、行、@K 三层表头），全部指标列出；分组是可改的数据；只列通用指标；选实验时不列后台任务，写标题和综合分 | [0024 §2.3](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-28） |
| ER-13 | 导出论文表（三线表、多层表头，LaTeX / 图片 / Markdown / CSV）；综合分全部比同一个对照，基线页改比选中的基线；平均 / 最佳轮切换；差距按幅度分五档深浅、可关；队列窄面板排版 | [0024 §2.5](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-28） |
| ER-14 | 论文表的列名、默认指标和小数位和论文一致；设置放到预览右边；旧导出不再闪出，不列 epoch 和自记指标；实验族用颜色标签代替 `想法/变体` 路径 | [0024 §2.5](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-28） |
| Q-06 | 旧 worker 下用 `--repo` 提交的训练没有轮次和指标：由设备当前的客户端旁听输出并采集（客户端 0.4.20） | [m32 §4.18.1](specs/modules/m32-research-workspace.md) | 进行中，分支 `m8/run-watch` |
| SD-01 | 设备 SDK 的「全部权限」开关，令牌可读写资料库文档，SDK 加 `document` 命令（客户端 0.4.21） | [m32 §4.18](specs/modules/m32-research-workspace.md) | ✅ 已上线（2026-12-28） |
| SD-02 | 整篇改写不再占满文档的编辑历史；草稿检查认得行内和表格旁的出处，提醒折叠，正文排版显示 | [m32 §4.13](specs/modules/m32-research-workspace.md)、[m19](specs/modules/m19-files-documents.md) | ✅ 已上线（2026-12-29） |
| ER-15 | 基线页列出全部实验并分页，最高和第二高在所有页里一起比 | [0024 §2.1](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-29） |
| ER-16 | 论文表选哪些行改在上面的对比表里勾选，对比表可以按名字搜 | [0024 §2.5](specs/0024-training-watch-and-comparison.md) | ✅ 已上线（2026-12-29） |
| ER-17 | 起点可以是别的想法的变体；综合分拆成本步（比起点）和累计（比对照），记录里排出来路；没填的起点从改动里读 | [0024 §2.6](specs/0024-training-watch-and-comparison.md) | 已实现，待上线（2026-12-29） |
| Q-06 | 后台任务的旧标题自动归档，最近用过的 100 个留在列表里；按名字查变体不再受列表长度限制（超过 500 个后新标题报 404） | [m32 §4.5](specs/modules/m32-research-workspace.md) | 进行中 |
| Q-02 | 队列放置规则与 Bot 规划：有空卡独自用，没有空卡塞得下就共卡；资源（显存、线程、内存、每卡几个）由 Bot 读余量后自己定，立即生效，没规划的自动叫 Bot（客户端 0.4.12） | [m32 §4.5](specs/modules/m32-research-workspace.md) | 已上线（2026-12-27，`studio-0125-5af4e6a6`） |
| Q-04 | 给别人留卡：共用的机器默认留整卡给别人，队列只用其余的卡，SSG3090 留 1 张；队列里每台设备可设用几张（迁移 0126） | [m32 §4.5](specs/modules/m32-research-workspace.md) | 已上线（2026-12-27） |
| Q-05 | 指定设备改成可选设置：排队项去任何一台代码准备好的设备，优先有空卡的；卡空着没人用时叫 Bot 处理 | [m32 §4.5](specs/modules/m32-research-workspace.md) | 已上线（2026-12-28） |
| WR-01 | 科研周报：服务器选题和算数，几个 Bot 分工写，框架图、对比图和 LaTeX 表，每周二 17:00（迁移 0127） | [0027](specs/0027-weekly-report.md) | 已上线（2026-12-29） |
| P-10 | 论文解析的容错：半个字符、坏页、坏图不再让整篇失败，崩溃在日志里写明位置 | [0013 §5.6](specs/0013-paper-import-and-parse.md) | ✅ 已上线（2026-12-26），已合并 main |
| BG-01 | 后台命令：跑完叫醒 Bot，不占着等；对话与实验队列里可见，有日志和停止（0116，客户端 0.4.0） | 0011 §4.6 | 🔶 已上线，分支 `m8/learning-forge` |
| AP-02 | 管理员权限与实验 SDK 像手机一样弹出请求；单次任务上限放进设置（0116） | 0011 §1.4、§4.7 | 🔶 已上线，分支 `m8/learning-forge` |
| W-34 | 群聊里的私聊与唤醒标识、Bot 头像与状态、能看懂且可跳转的通知、动作图标与带头像的 Bot 选择框 | 0015 §5、§5.3、§5.4 | 🔶 分支 `m8/chat-faces-notices` |
| W-17 | 群聊协作（点名、所有人、Bot 间交接、唤醒标识）与对话记忆归属，和多人群合并 | 0015、0016 | 🔶 PR #144，并入 `feat/research-learning-finish`，已上线 |
| W-18 | 文件面板（浏览、图标、预览 / 源代码、下载）；设备默认开放整个文件系统（客户端 0.3.0）；设备卡片精简 | m35 §6.1、0014 §3.1、`docs/development/m4-device-files.md` | 🔶 分支 `feat/research-learning-finish`，已上线 |

### PL 内置工序（已取消）

2026-12-19 所有者修订：内置 AI 即专职 Bot，固定工作以 Bot 的职能任务执行、经验沉淀在 Bot 记忆里，不建独立引擎（见 0007 §3）。原 PL-01…PL-05 与迁移 0080–0081 取消；临时线程并入 W-01 之后的外壳工作。

### 三个工作面的后端实施顺序（给实现者）

**执行清单见 [0006 三个工作面：保持界面不变，实现后端功能](specs/0006-workspaces-backend-handoff.md)**：线上界面（分支 `ui/studio-prototype-align`）冻结，按面板把临时数据来源替换为下列工作项的正式接口，每个 PR 附与 `docs/design/baseline/` 的截图对比。

规格已齐：科研 m32 / m33，学习 m31 / m31a，个人日常 m34，跨工作面 m35。前端外壳 R-14 已在分支 `m8/R-14-workspace-shell` 完成（紧凑标签、标签菜单、小墨、Bot 动态头像与自动化徽标）。后端建议按以下批次推进，每批内的工作项可以并行，每个工作项一个 PR：

1. **地基**：W-01（工作面）、R-01（研究包）、L-01（学习包）、D-01（日常包）。四个包的骨架、契约、fake 和 import-linter 契约先合并，之后各线互不阻塞。
2. **核心数据**：R-02、R-05、R-07；L-02、L-03；D-02、D-03、D-05；W-06。
3. **生成与自动化**：L-04、L-07、L-10、L-11；D-07、D-08；R-15、R-17；W-02、W-03、W-04。
4. **设备侧**：R-06、R-16、P-07、D-09、D-10、W-05（都需要设备客户端改动，集中做一次设备协议版本升级）。
5. **体验与衔接**：R-13、L-05、L-06、L-09、P-04、D-11、D-12、W-07、W-08、W-09，以及 L-15、D-06（跨工作面的进度与引用）。

迁移号严格按 §6 预留；同批多个 PR 时按合并顺序使用，冲突时后合并者顺延并更新 §6。

---

## 4. 模块与里程碑对照

| 模块 | 规格 | 主要里程碑 |
| --- | --- | --- |
| 1 底座 | [m01](specs/modules/m01-substrate.md) | M1（事件）、M2 |
| 2 编译器与蒸馏器 | [m02](specs/modules/m02-context-compiler.md) | M3 |
| 3 代理运行时 | [m03](specs/modules/m03-agent-runtime.md) | M2 |
| 4 能力网络 | [m04](specs/modules/m04-capability-fabric.md) | M1、M5、M6 |
| 5 插件系统 | [m05](specs/modules/m05-plugin-system.md) | M4（面板）、M7 |
| 6 网关与 API | [m06](specs/modules/m06-gateway-api.md) | 全部 |
| 7 工作区界面 | [m07](specs/modules/m07-workspace-ui.md) | M1、M2、M4 |
| 8 机器人、放置、权限 | [m08](specs/modules/m08-bots-placement-permissions.md) | M2、M5 |
| 9 触发器与工作流 | [m09](specs/modules/m09-automation.md) | M5 |
| 10 外部代理 | [m10](specs/modules/m10-external-agents.md) | M3（本地代理记忆，见 m02 §4.7）、M6 |
| 11 私有网络 | [m11](specs/modules/m11-private-networks.md) | M6 |
| 12 离线与同步 | [m12](specs/modules/m12-offline-sync.md) | M4（CRDT）、M6 |
| 13 信任 | [m13](specs/modules/m13-trust.md) | M3 |
| 14 记忆质量 | [m14](specs/modules/m14-memory-quality.md) | M2、M3 |
| 15 升级 | [m15](specs/modules/m15-upgrades.md) | M7 |
| 16 备份与导出 | [m16](specs/modules/m16-backup-export.md) | M7 |
| 17 插件 SDK | [m17](specs/modules/m17-plugin-sdk.md) | M7 |
| 18 唤醒上下文 | [m18](specs/modules/m18-wake-context.md) | M5 |
| 19 文件与文档 | [m19](specs/modules/m19-files-documents.md) | M4 |
| 20 会话管理 | [m20](specs/modules/m20-conversations.md) | M2 |
| 21 任务与触发器面板 | [m21](specs/modules/m21-task-trigger-panels.md) | M2、M5 |
| 22 异步交互 | [m22](specs/modules/m22-async-interaction.md) | M2 |
| 23 文件传输 | [m23](specs/modules/m23-file-transfer.md) | M6 |
| 24 资料库 | [m24](specs/modules/m24-library.md) | M4 |
| 25 横切能力 | [m25](specs/modules/m25-cross-cutting.md) | M2、M4、M5 |
| 26 账户与设备登记 | [m26](specs/modules/m26-accounts-devices.md) | M1 |
| 27 模型网关 | [m27](specs/modules/m27-model-gateway.md) | M2 |
| 28 知识导入 | [m28](specs/modules/m28-knowledge-import.md) | M3 |
| 29 性能与平台 | [m29](specs/modules/m29-performance-platform.md) | 全部 |
| 30 测试 | [m30](specs/modules/m30-testing.md) | 全部 |
| 31 学习面 | [m31](specs/modules/m31-learning-surface.md)、[m31a](specs/modules/m31a-learning-contracts.md) | ML |
| 32 研究工作台 | [m32](specs/modules/m32-research-workspace.md) | M8 |
| 33 论文阅读 | [m33](specs/modules/m33-paper-reader.md) | M8 |

---

## 5. 评审检查点

| 检查点 | 时机 | 内容 |
| --- | --- | --- |
| R-A | M1 阶段 A 完成（A-16 合并后） | 身份全链路、密码学、会话安全、`auth`/`admin` 边界 |
| R-M1 | M1 退出门槛前 | 全代码库评审 + 设备协议与证书 |
| R-M2 … R-M7 | 每个里程碑退出门槛前 | 全代码库评审，重点为该里程碑模块 |
| 即时评审 | 任何触及迁移、RLS、`auth`、`admin`、密钥、加密、设备协议、沙箱的 PR | 合并前评审 |

评审结论写入 `docs/development/review-<检查点>.md`，发现的问题进入本文件对应里程碑作为新工作项。

---

## 6. 迁移编号分配

`0001` 至 `0047` 已合并。后续迁移计划见[详细设计](detailed-design.md) §4.1。新增迁移按合并顺序取下一个可用数字，合并时写回实际编号。`SCHEMA_HEAD`（`mantle.core.roles`）随每个迁移更新。

| 编号 | 内容 | 工作项 |
| --- | --- | --- |
| 0001 | 扩展、租户函数、`scopes` | M0（已冻结） |
| 0002 | `admin` 模式、群组写入策略 | M1.0（已冻结） |
| 0003 | `admin` 函数、属主不可变触发器 | A-00（已冻结） |
| 0004 | `auth` 模式 | A-01（已冻结） |
| 0005 | `events`（分区）、`event_cursors` | A-02 |
| 0006 | `idempotency_keys` | A-03 |
| 0007 | 登录会话的浏览器绑定摘要 | A-08 |
| 0008 | 账户语言和时区偏好 | A-09 |
| 0009 | 待确认邮箱变更令牌 | A-10 |
| 0010 | 一次性通行密钥挑战与外部凭证 ID 唯一约束 | A-13 |
| 0011 | `access_tokens`、`token_grants` | A-14 |
| 0012 | 管理员邀请码管理与账户令牌撤销函数 | A-15 |
| 0013 | `devices`、`device_enrollment_tokens`、`capability_ads` | B-03 |
| 0014 | 当前设备连接、待轮换证书与相关函数 | B-05 |
| 0015 | `device_invitations`、`device_grants`、设备访客策略 | B-07 |
| 0016 | `admin.jobs` 队列与事件分区维护 | C-07 |
| 0017 | 设备邀请领取人的事务租户校验 | B-11 |
| 0018 | `groups`、`group_members` | M2-01 |
| 0019 | `records`、`record_schemas`、`record_versions`、`record_links` | M2-03 |
| 0020 | `memory_items`、`memory_embeddings` | M2-04 |
| 0021 | `refs`、`pins` | M2-05 |
| 0022 | `events.xid`、事件读取水位与游标 | M2-06 |
| 0023 | 中日韩逐字索引函数、记录与记忆全文检索列 | M2-07 |
| 0024 | `provider_accounts`、`admin.models`、`model_enablement` | M2-08 |
| 0025 | `usage_records`（分区）、`usage_hourly`、`quota_windows`、`usage_limits` | M2-10 |
| 0026 | `routing_profiles` | M2-11 |
| 0027 | `admin.role_templates`、`bots` | M2-13 |
| 0028 | `tasks`、`runs`、`steering_messages` | M2-14 |
| 0029 | `conversations`、`threads`、`messages`、`summaries` | M2-16 |
| 0030 | 消息路由标记、作业领取过滤与运行回收查询 | M2-17 |
| 0031 | 摘要覆盖索引、消息修改失效和空闲作业查询 | M2-18 |
| 0032 | 记忆读取策略在每条语句中复用租户上下文 | M2-20 |
| 0033 | `device_folder_grants`、`approvals` | F-01 |
| 0034 | `experiments`、`experiment_metrics` | F-03 |
| 0035 | 限制作业领取候选范围并按主键加锁 | R5 |
| 0036 | 事件、记录版本与会话摘要的来源和信任字段 | M3-01 |
| 0036a | 后台托管模型的用户选择与按日费用预留 | M3-02 |
| 0037 | 情节、情节嵌入与旧会话摘要迁移 | M3-03 |
| 0038 | 上下文追踪与 token 计数校准 | M3-04 |
| 0039 | 记忆层级、谱系和冲突询问 | M3-05 |
| 0040 | 个人评估用例、运行记录和来源清理 | M3-10 |
| 0041 | 导入任务、共享记忆来源、会话来源、撤销索引和删除策略 | M3-08 |
| 0041a | 夜间维护进度、按运行去重的记忆召回和使用计数、墓碑清除条件 | M3-09 |
| 0041b | 全局公开检索评估的按周唯一索引、写入策略和租约校验 | M3-10 |
| 0041c | 个人、项目和机器人工作区布局，范围内名称及默认项唯一约束 | M4-01 |
| 0041d | 个人资料库条目、文件版本、按属主去重的对象及上传会话 | M4-03 |
| 0041e | 与资料库文件一一对应的协同文档及其增量更新 | M4-06 |
| 0041f | 私有文件评论、选区锚点、建议及设备写回恢复记录 | M4-07 |
| 0041g | 办公编辑锁、短期打开记录与按文件版本缓存的 PDF | M4-08 |
| 0041h | 通知、个人通知设置与任务状态转换版本 | M4-10 |
| 0041i | 个人动作日志、逆操作与范围内置顶修订号 | M4-11 |
| 0042 | 全局与个人模板、个人副本和可撤销的设备交接 | M4-12 |
| 0043 | 扩展 F-01 审批、动作和来源快照、过期、加密暂存与单次消费 | M5-01 |
| 0043a | 加密设备作业、跨网关能力和运行设备归属约束 | M5-02 |
| 0044 | 触发器定义、加密触发记录、任务关联及事件消费游标 | M5-03 |
| 0045 | 工作流定义、运行快照、步骤、一次性审批、用量累计和唤醒恢复 | M5-04 |
| 0046 | 加密通知渠道、目标验证、摘要日程及离开游标 | M5-08 |
| 0047 | 设备链路、SSH 别名与最近探测 | M6-03 |
| 0048 | 代理安装清单与独立计量的运行会话 | M6-01 |
| 0049 | 文件传输与已校验分块回执 | M6-05 |
| 0050 | 设备作业派发与离线回执 | M6-04 |
| 0050a | 只读备份角色补齐记录模式与作业序列读取权限 | M7-05 |
| 0050b | 后台传输绑定自有资料库来源及文件版本 | M6-05 |
| 0054 | 预留：研究想法、变体、仓库、链接、计数 | R-01 |
| 0055 | 预留：运行快照与结束原因、测试集评测 | R-02、R-03 |
| 0056 | 预留：实验队列、设备 GPU 状态 | R-05、R-06 |
| 0057 | 预留：发现、论文结论核验、基线 | R-07 |
| 0058 | 预留：研究文档元数据、bot 阅读状态、止损规则 | R-04、R-08 |
| 0059 | 预留：看板、表 / 图快照、周报 | R-09、R-10 |
| 0060 | 预留：论文、块、翻译、标注、阅读位置 | P-01–P-03 |
| 0061 | 预留：学习空间、知识点、联系、资料、学习设置、自校准；`memory_items.kind` 增加 `knowledge` | L-01、L-02 |
| 0062 | 预留：学习内容、章、节、正文修订、笔记 | L-03 |
| 0063 | 预留：生成任务、步骤、审校问题、协作记录 | L-04 |
| 0064 | 预留：图解、板书、音频缓存 | L-07、L-08 |
| 0065 | 预留：复习状态、费曼、面试、掌握度证据 | L-10 |
| 0066 | 预留：标注、修改、补充 | L-06 |
| 0067 | 预留：题目、考核会话、作答、定期考核计划 | L-11 |
| 0068 | 预留：公开站 | L-12 |
| 0069 | 预留：实验事件、自动处理规则与执行记录、项目错误分类 | R-15、R-17 |
| 0070 | 空出（D-02 已用 0054） | — |
| 0071 | 空出（D-04 以任务实现，集合、字段、行已用 0055） | — |
| 0072 | 空出（D-05 已用 0053） | — |
| 0073 | 空出（D-07 直接用 0044 触发器） | — |
| 0074 | 预留：设备代办会话与事件 | D-09 |
| 0075 | 预留：资讯简报、日报 | D-11 |
| 0076 | 预留：工作面、工作面 Bot | W-01 |
| 0077 | 预留：MCP 连接器、工具清单变化 | W-04 |
| 0078 | 预留：记忆敏感度与可读范围、共享空间规则、共享提议 | W-06、W-07 |
| 0079 | 预留：记忆访问审计（按月分区） | W-08 |

> 以上「预留」编号在 `studio/prototype-live` 上已被实际顺延（实际迁移到 0093，下一号 0094）。实际编号与内容见交接文件 §2 的迁移表。

---

## 7. 完成定义

每个 PR：

- [ ] 实现与规格一致；与规格不同的地方已在同一 PR 中更新规格。
- [ ] 新行为有测试：服务逻辑单元测试、存储契约测试（fake 与 PostgreSQL）、HTTP 路由测试；必要时有 Hypothesis 属性测试。
- [ ] 新表：属于 `public` 时调用 `enable_tenant_rls` 与 `protect_owner`，外键为复合键，仓储方法用 `@tenant_query` 注册并有跨租户用例；属于 `auth`/`admin` 时更新白名单测试。
- [ ] 新端点：出现在 OpenAPI，错误使用统一信封与 `ErrorCode`，跨租户返回 404，写端点声明是否幂等，需要二次确认的已标注。
- [ ] 日志、事件、错误响应中没有口令、令牌、验证码、Cookie、密钥。
- [ ] `ruff`、`mypy --strict`、`lint-imports`、单元测试、集成测试、Schemathesis、基准冒烟全部通过。
- [ ] 本路线图中该工作项状态已更新。

每个里程碑：

- [ ] 所有工作项 ✅。
- [ ] 退出门槛逐项验证，记录在 `docs/development/<里程碑>-exit.md`。
- [ ] 评审检查点完成，问题已关闭或明确推迟。
- [ ] 功能开关默认打开。

---

## 8. 待定决定

| 编号 | 问题 | 推荐 | 截止 |
| --- | --- | --- | --- |
| D3 | 双向 TLS 在哪里终止 | Mantle 独立端口直接终止；签名挑战作为代理后备 | B-05 开工前 |
| D5 | M1 Web 界面范围 | 阶段 C 的最小界面（认证、账户安全、设备、管理员） | C-01 开工前 |
| D7 | 设备客户端形态 | Python，本仓库 `device/`，`uv tool install` 分发；单文件打包推迟到 M6 | B-08 开工前 |
| D8 | 设备 CA | 实例生成 Ed25519 CA，密钥在密钥目录；吊销以数据库为准 | B-02 开工前 |
| Q1 | 中文分词 | M2 默认使用 PostgreSQL 逐字短语检索。[三方基准](development/m2-cjk-search.md) | M2-07 已定 |
| Q2 | 嵌入模型 | Qwen3-Embedding-0.6B 本地运行，bge-m3 对照，在中英个人集上确认 | M3-02 |
| Q3 | 办公编辑器 | [Collabora Online（WOPI）](development/m4-office-editor.md)，可选 Compose profile `office` | M4-08 |
| Q4 | 每用户静态加密与服务端搜索的取舍 | M7 决定 | M7-07 |
