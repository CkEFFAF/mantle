# m10 外部代理

里程碑：M6 · 包：`mantle.agents`、设备端 `device/mantle_device/agents/` · 依赖：m04、m08、m13、m22、m23 · 技术设计：[模块 10](../../mantle/design/technical-design.md#module-10-external-agents)

## 1. 范围

把用户设备上已安装的编码代理（Claude Code、Codex CLI、Gemini CLI、OpenCode 等）作为机器人的运行后端：Mantle 负责委派、权限、隔离、可见性与交付，代理负责编码。代理使用其自带的登录与配额，用量单独上报。

## 2. 数据模型（迁移 0048）

| 表 | 关键列 |
| --- | --- |
| `agent_installs` | `id`、`owner_*`、`device_id`（复合外键）、`adapter`、`version`、`tier`（`acp|cli|terminal`）、`auth_status`（`ok|needs_login|unknown`）、`detected_at` |
| `agent_sessions` | `id`、`owner_*`、`run_id`、`install_id`、`workspace jsonb`（仓库路径、分支、工作树路径）、`external_session_id`、`status`、`usage jsonb`（代理报告的 token、费用、配额） |

`bots.runtime jsonb`：`{kind: "external", adapter, device_policy, isolation: "worktree"|"container"|"none", delivery: "branch"|"pr"|"patch"}`。

### 首版兼容边界

保留 `kind=acp` 机器人配置。绑定设备本地选择启动命令、层级与交付方式，网关不得传入命令行。发现只确认本地程序可见性，禁止自动下载、登录或收集命令参数。终端层仅支持 POSIX 输出，交付为本机分支或补丁。对于当前设备创建的非空补丁，设备所有者可在近期验证身份后，主动从已完成的会话将经摘要校验的文件保存至个人资料库。资料库保留不可信来源标记，上传不自动执行。取回走 `POST /v1/devices/{device_id}/agents/sessions/{session_id}/patch`，要求浏览器 CSRF 与 `agent.patch.v1`。对同一设备的并发取回返回 409。详见[补丁操作](../../development/m6-agent-sessions.md#将补丁保存到个人资料库)。工作树隔离适用于可信的已安装代理，不能代替来宾沙箱。详见[代理会话范围](../../development/m6-agent-sessions.md)。

## 3. 接口

### 3.1 适配器目录（`agents/catalog.toml`，随设备客户端发布）

每个条目：`adapter`、`detect`（命令与版本正则）、`tier` 优先顺序、`acp`（启动命令）、`cli`（非交互命令模板、输出格式 `stream-json|jsonl|text`）、`auth_check`、`permission_map`（代理自身审批事件 → Mantle 动作类别）、`usage_parser`。

### 3.2 三级集成

| 级别 | 方式 | 能力 |
| --- | --- | --- |
| ACP | Agent Client Protocol（JSON-RPC over stdio）：`initialize`、`session/new`、`session/prompt`、`session/update` 流、`session/request_permission` | 结构化流、工具调用可见、权限请求转为 Mantle 审批、取消 |
| CLI | 非交互模式（如 `--output-format stream-json`） | 结构化输出；权限由预先授予的允许列表决定 |
| 终端 | PTY 中运行交互界面，输出流转发到网页终端面板 | 仅可见与人工接管；不解析 |

设备协议操作：`agent.start`、`agent.prompt`、`agent.cancel`、`agent.permission_reply`、事件 `agent.update`。

### 3.3 设备侧 MCP 服务器（M6-02）

设备客户端在本地暴露 MCP 服务器（stdio，注入给代理），提供 Mantle 工具：`mantle.memory.recall`、`mantle.records.query|put`、`mantle.tasks.update`、`mantle.ask_user`、`mantle.files.share`（经传输服务）。调用经设备连接回到服务器，以运行主体身份执行并受权限引擎约束。

## 4. 行为

- 发现：设备上线与每日库存时检测适配器，结果写 `agent_installs` 与能力广告 `agent.<adapter>`。
- 委派：任务交给外部代理机器人 → 放置（m08，需对应能力）→ 准备工作区：`worktree` 隔离（`git worktree add` 到 `~/.mantle/worktrees/<run>`，新分支 `mantle/<task-slug>`）→ 启动会话，初始提示 = 任务描述 + 唤醒包或编译上下文摘要 + 交付要求。
- 提权：代理权限请求 → m08 判定（代理输出视为 `untrusted`，因此高风险动作一律 `ask`）→ 审批（m09）→ 回复代理。CLI 级别无法逐次请求时，只授予任务开始时用户确认的允许列表。
- 交付：完成时提交到分支；`pr` 模式经设备上的 `gh` 或服务器 GitHub 集成开拉取请求；`patch` 模式生成补丁存资料库。结果消息含差异摘要、测试结果（若代理报告）、链接。
- 交接给服务器：笔记本将休眠时（设备报告）可把工作区推到远端分支，由常驻服务器设备上的同一适配器继续（旅程 3）。
- 用量：解析代理输出的用量写入 `agent_sessions.usage` 并作为 `usage_records`（`account_id` 为空、`source=agent`）展示，不计入 Mantle 供应商费用。

## 5. 权限与安全

- 代理进程以设备用户身份运行，只在工作区目录内；`container` 隔离时挂载工作区只读外加输出目录。
- 代理的凭证留在设备上，Mantle 永不读取。
- 代理输出、提交信息、拉取请求内容全部 `untrusted`。
- 访客在共享设备上使用代理时，只能在访客沙箱（M6-06）中运行。

## 6. 性能

委派到代理首个输出 < 5 s（不含代理启动自身耗时）；流式转发延迟 < 200 ms。

## 7. 测试与验收

- 假 ACP 代理（`sim/acp_agent.py`）覆盖完整协议：流、权限请求、取消、崩溃。
- 每个目录适配器的检测与输出解析用录制样本测试。
- 工作区隔离：并发两个任务在同一仓库互不干扰；清理。
- 旅程 3（m30）。

## 8. 工作项

M6-01、M6-02、M6-06（与 m26 共同）。

### M6-01 逐次提权约束

设备只报告请求号、标题、动作类别和有限的路径，不上传原始参数。运行时按不可信输入检查代理提权和具体动作，拒绝规则优先。获准的操作只可执行一次，不产生目录授权。网页搜索和公开网页按 `web.read` 判定，默认不逐次询问，仍留记录（[0020 §7](../0020-agent-led-learning.md)）。审批关联设备、机器人版本、任务、运行和租约纪元，有效期不超过 15 分钟。收到设备终止等待的消息或运行结束即取消待批请求。见[逐次审批](../../development/m6-agent-permissions.md)。

### M6-01 本地交付范围

安装目录和会话计量采用 0048。任务每次启动分配单独的会话，运行中会话在同一租约纪元内唯一，父运行停止或更换纪元时撤销旧会话。设备目录探测不执行陌生程序，因此不能据此判定已登录或准确版本。重复调用与机器人委派共用运行路径。

CLI 和终端目前只支持预先安装的固定摘要离线容器。用户在启动前逐次确认读取工作树和回复，清单进入审批指纹，设备按相同清单限制只读挂载并禁用网络。通用宿主程序无法由网关可靠限制其动作，因此暂不接受这类 CLI。ACP 原有的目录授权和逐次提权继续有效。当前范围与后续项目见[设备代理目录与会话](../../development/m6-agent-sessions.md)。

### M6-02 运行约束

原有工具名沿用。M6 新增写入、提问和分享工具需要 M5 权限引擎和活动的任务租约。提问时结束当前轮并在聊天中等待，保护设备断线期间的状态。文件分享使用已登记的两台自有设备并禁止覆盖。详细行为和参数见[设备侧 MCP](../../development/m6-agent-mcp.md)。
