# Mantle

Mantle 是独立开发的个人上下文服务器，面向自托管的知识、设备和机器人协作。[设计交接稿](docs/mantle/START-HERE.md)记录完整产品。当前进展见[路线图](docs/roadmap.md)、[M6 设备实验室清单](docs/development/m6-exit.md)和[M7 退出条件](docs/development/m7-exit.md)。

**Mantle 1.0 尚未发布。** 试用前请查看[验收结果](docs/releases/1.0/acceptance.md)、[发布说明草案](docs/releases/1.0/release-notes.md)及[发布检查清单](docs/releases/1.0/checklist.md)。

本仓库使用独立的 `pyproject.toml`、`src/mantle/` 和 CI。这个仓库安排取代交接稿第 3 节的工作区集成建议。Web 客户端位于 `clients/web/`。

## 本机开发

需要 Python 3.12 以上和 uv。构建 Web 客户端需要 Node.js 22.13 或更高版本。使用 PostgreSQL 16 以上及 pgvector 运行完整的数据库测试。

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest tests/unit
```

先运行 `uv run --locked mantle-admin init-secrets`，生成并校验 `MANTLE_SECRETS_DIR` 下的身份密钥，默认路径为 `data/secrets`。`uv run mantle-admin doctor` 检查密钥和数据库角色、迁移状态。随后运行 `uv run mantle-server`，可打开 `http://127.0.0.1:8000/v1/docs`。

`GET /v1/health` 检测进程是否在线。`GET /v1/ready` 要求通过 `MANTLE_DATABASE_URL` 以 `mantle_app` 角色连接 PostgreSQL，且数据库已迁移到代码要求的版本（`mantle.core.roles.SCHEMA_HEAD`，落后时报告 `migrations`），并在 `MANTLE_STORAGE_PATH` 指定的目录中完成写入探测。直接运行时，先创建该目录，默认路径为 `data/storage`。

可信反向代理通过 `MANTLE_TRUSTED_PROXIES` 配置，格式为 JSON CIDR 数组，默认空。日志默认使用 JSON，可设 `MANTLE_LOG_FORMAT=text`。Prometheus 指标默认由独立监听 `127.0.0.1:9090` 提供，修改 `MANTLE_METRICS_BIND` 可更换地址，空值关闭监听。

## 运行开发环境

复制 `.env.example` 为 `.env`，填写四个独立的 URL 安全密码，例如用 `openssl rand -hex 24` 生成。需要 Docker Compose v2。

```sh
uv run --locked mantle-admin init-secrets
docker compose up --build --wait
curl --fail http://127.0.0.1:8000/v1/ready
docker compose down
```

### 分屏工作区

数据库升级至 `0050b` 后，设置 `MANTLE_FEATURES=m1,m2,m3,m4` 并重新构建及启动服务。登录后进入 `/workspace`，可按项目或机器人保存布局。点击面板标签上的箭头可在新窗口独立打开。文件、文档与记录表格可从右侧栏或「面板」打开。详见[工作区布局](docs/development/m4-workspace-layouts.md)和[面板使用与 SDK](docs/development/m4-panel-sdk.md)。

### 机器人操作审批

升级到 `0050b` 后，可在网关和 worker 设置 `MANTLE_FEATURES=m1,m2,m3,m4,m5`。从收件箱打开「待审批」或直接访问 `/approvals`，核对操作目标、来源和截止时间。默认 24 小时后到期。保存长期规则需要再次验证身份。详见[权限模式与审批](docs/development/m5-permissions.md)。在[通知渠道](docs/development/m5-channels.md)（`/inbox/channels`）验证外部目标、选择最低优先级和晨间摘要时间。

[设备作业与租约](docs/development/m5-placement.md)支持按机器人配置选择设备、指定固定设备、断线后从已确认步骤恢复。计算作业需要更新设备客户端并重新连接。创建和设备排序暂用 API，审批可在 `/approvals` 完成。

聊天审批卡或 `/approvals` 页面可展开「用文字回复」。一张卡时可以写「允许一次」或「拒绝」，多项时可写「只批准第一个」。请先核对编号和操作，明确的回复提交后会立即生效。条件、永久授权和不确定的回复保留给本人确认。详见[文字审批与验证](docs/development/m5-approval-replies.md)。

### 自动触发任务

启用 `m2,m5` 后，登录并再次验证身份，可在「自动化」`/automations` 创建、编辑、启停或手动执行定时、事件、缺席、Webhook 和手动触发器。后台进程和网关须使用同一把数据密钥。连续失败五次会自动停用，启用 `m4` 后可在收件箱查看通知。详见[配置示例和验收范围](docs/development/m5-triggers.md)。聊天右侧可查看任务、回答问题和处理审批。点击「自定义侧栏」调整每个机器人的面板。详见[侧栏和自动化](docs/development/m5-panels.md)。

### 持久工作流

在「自动化」进入 `/automations/workflows`，可粘贴或上传 n8n JSON、GitHub Actions 风格 YAML，检查转换结果后确认保存。仅转换[支持的步骤](docs/development/m5-workflow-import.md)，保存与启动分开。M5 的七晚演练与验收范围见[退出记录](docs/development/m5-exit.md)。

通过 `/v1/workflows` 定义任务、等待、并行分支和审批。运行期间可以查看步骤、发信号或取消。打开 `/approvals` 处理一次性审批，启用 `m4` 后可在收件箱查看通知正文。后台进程重启后会继续处理到期的步骤。详见[工作流示例、限制与回滚](docs/development/m5-workflows.md)。

### 唤醒后接续任务

启用 `m2,m5` 后，机器人在触发、重试或恢复等待时会读取一份简报，核对上次进度、作用域内的新事件、可用设备和限额。已有会话会显示一条唤醒提示。启用 `m4` 后可在收件箱查看延后的问题。详见[跨夜接续和夜间通知](docs/development/m5-wake.md)。

### 命令面板与搜索

在工作区按 `Ctrl+K` 或 `⌘K`，手机上点「搜索」。直接输入关键词可查会话消息、记录、记忆和资料库文件等。输入 `>` 选择动作，`@` 查机器人和同组成员，`#` 查任务，`/` 查资料库路径。按方向键选择，回车打开。设备文件仍在对应设备的「文件」面板里搜索。详见[快捷键与搜索范围](docs/development/m4-command-search.md)。

### 收件箱

登录后从工作区导航或命令面板打开「收件箱」（`/inbox`）。支持按来源和优先级分组、稍后提醒和跨午夜免打扰。展开通知可选择任务、确认记忆变更或审批设备操作。网关和 worker 需要同时启用 `m2,m4`。详见[通知设置与操作范围](docs/development/m4-inbox.md)。

### 动作日志

登录后可从工作区的「动作」或命令面板打开 [动作日志](docs/development/m4-action-history.md)（`/actions`）。按操作者和范围筛选，核对记录、记忆、资料库文件、置顶或机器人设置后撤销。目标已经变化时，系统保留最新版本。设备命令和设备文件写入请求只留摘要。

通过[模板库与工作交接](docs/development/m4-continuity.md)（`/templates`）复用机器人、布局和提示词，查看工作流与记录结构草稿。从工作区、会话、任务或资料库发起交接，可为机器人创建任务，或生成自己的设备上能打开的布局链接。

### 资料库

登录后打开 `/library`，也可以在工作区右侧选择「资料库」。支持分块续传、文件夹和链接、按版本下载、恢复旧版本和 30 天回收站。默认存储在本地，可改用私有 S3 存储桶。网关和 worker 需要共享暂存目录。详见[配置与验收说明](docs/development/m4-library.md)。

### 设备文件

升级并重启设备客户端，在设备上运行 `mantle device allow PATH` 指定允许访问的目录。打开「文件」面板，选择在线设备，可按文件名或正文搜索、分段下载、编辑 UTF-8 文本或替换文件。写回前会核对原文件版本。共享目录和冲突处理见[设备文件使用说明](docs/development/m4-device-files.md)。

### 文件预览

在资料库文件或历史版本旁点击眼睛图标，在设备文件旁点击「预览」。可查看文本、代码、Markdown、日志、PDF、图片、表格和 Jupyter 笔记本。设备日志支持跟随、暂停和恢复。文件大小限制和兼容格式见[多格式查看器](docs/development/m4-file-viewers.md)。

### 协同文档

在「文档」面板选择「新建文档」，创建 Markdown 或富文本。用同一账号在其他设备打开同一链接即可同步编辑。已经打开的页面可在断线时继续写，恢复连接后自动合并。点击「保存版本」可在资料库下载当前正文。原有笔记继续保留。详见[使用方法与离线限制](docs/development/m4-collaborative-documents.md)。

### 办公文件

在资料库里预览 Word、Excel、PowerPoint 和 OpenDocument 文件。配置 Collabora 后，可在当前版本选择「在线编辑」，保存后从版本历史查看或恢复内容。Excel 的在线编辑在文件管理菜单里。只需要 PDF 预览时，可单独启用转换服务。两项服务默认关闭，详见[办公文件配置与验收](docs/development/m4-office-editor.md)。

### 选区评论

在协同文档或文本文件中选择原文，打开「评论」即可回复、解决讨论或提出替换建议。PDF 支持框选，表格可用 Shift 扩大选区。对当前资料库文本或协同文档，可以指定机器人提出修改。接受前会显示原文和替换内容，设备写回须另行确认。详见[选区、权限与恢复](docs/development/m4-comments.md)。

### 历史导入

启用 M3 后从记忆面板进入 `/imports`，先预览并试导入少量会话。支持 ChatGPT、Claude 和 Mantle 导入包。Octopus 旧库可按账号只读导出，在已完成的任务页[核对旧库记忆](docs/development/m3-octopus-migration.md)。配置方式、格式、撤销规则和验证范围见[知识导入说明](docs/development/m3-knowledge-import.md)。

### 备份与恢复

`mantle-admin backup create --storage <离线存储路径> --to <目录>` 以只读的 `mantle_backup` 角色转储数据库，按内容去重复制存储文件，并用备份口令加密秘密目录；`mantle-admin restore --storage <新存储路径> --from <目录>` 在新引导的空数据库上以单个事务恢复。需要 PostgreSQL 16 客户端工具。详见[实例备份与恢复](docs/development/m7-backup-restore.md)。[每周隔离演练](docs/development/m7-backup-restore.md#每周隔离演练)使用一次性测试库和协议模拟端验证升级与原证书重连，线上备份需单独安排。

升级前可使用 `mantle-admin upgrade --dry-run --from <备份目录> --work-dir <工作目录>` 检查待升级库、备份、实例密钥和可用空间。该命令只读，参见[升级预检](docs/development/m7-upgrade-preflight.md)。

### 本地邮件

在 `.env` 中启用示例的 `MANTLE_SMTP_HOST=mailpit`、`MANTLE_SMTP_FROM` 和 `MANTLE_SMTP_SECURITY=plain`，再运行 `docker compose --profile mailpit up --build --wait`。在 `http://127.0.0.1:8025` 查看捕获的邮件。SMTP 端口只在 Compose 网络内可用。

使用外部 SMTP 中继时，设置 `MANTLE_SMTP_HOST` 与 `MANTLE_SMTP_FROM`。默认使用 STARTTLS 和 587 端口，`MANTLE_SMTP_SECURITY=tls` 使用直接 TLS 和 465 端口。可通过 `MANTLE_SMTP_PORT` 覆盖端口。中继需要认证时，同时设置 `MANTLE_SMTP_USERNAME` 与 `MANTLE_SMTP_PASSWORD`。未配置主机时，注册审批和重置链接由管理员处理。

启用 M1 通行密钥时，将 `MANTLE_PUBLIC_URL` 设为浏览器使用的 HTTPS origin。通行密钥与这个主机名绑定。本地开发可设置 `http://localhost:8000` 并使用同一地址访问。

设备端的安装、登记和后台运行方式见 [Mantle 设备客户端](device/README.md)。

Web 客户端位于 `clients/web`。运行 `npm ci` 后可用 `npm run dev` 开发，默认代理仓库根目录启动的本地网关。运行 `npm run build` 后，启用 `m1` 的网关从 `clients/web/dist` 提供界面。可用 `MANTLE_WEB_DIR` 指定其他构建目录。

启用设备登记和连接时，用 `uv run mantle-admin init-device-ca` 初始化实例 CA，将 `MANTLE_FEATURES` 设为 `m1`，并配置 `MANTLE_PUBLIC_URL` 与设备可访问的 `MANTLE_DEVICE_ENDPOINT`。双向 TLS 模式独立监听 `MANTLE_DEVICE_HOST` 和 `MANTLE_DEVICE_PORT`，使用 `MANTLE_DEVICE_TLS_CERT` 和 `MANTLE_DEVICE_TLS_KEY` 中的公网服务端证书及其私钥。反向代理部署可设置 `MANTLE_DEVICE_AUTH=challenge`，将 `/device/v4` 的 HTTPS WebSocket 请求转发给主网关。

数据库初始化时创建四个角色：`mantle_owner` 运行迁移，`mantle_app` 供应用使用，二者都受强制行级安全约束；`mantle_maintenance` 不能登录、可绕过行级安全，只能由 `mantle_owner` 通过 `SET ROLE` 切换，用于跨租户的数据迁移（见 `migrations/rls.py` 的 `maintenance()`）；`mantle_backup` 只读并可绕过行级安全，供 `pg_dump` 备份。更改密码时也要更新数据库角色，因为初始化只在新数据库卷上运行。`mantle-worker` 在 M0 提供进程入口，任务调度在后续里程碑实施。

使用 `uv run pytest tests/integration` 运行数据库隔离套件。有 Docker 时测试可以启动临时 PostgreSQL，也可以用 `MANTLE_TEST_ADMIN_DATABASE_URL`、`MANTLE_TEST_MIGRATION_DATABASE_URL`、`MANTLE_TEST_DATABASE_URL`、`MANTLE_TEST_BACKUP_DATABASE_URL` 指向可供测试重置的数据库。模拟器和基准分别见 [sim](sim/README.md) 和 [bench](bench/README.md)。

## M6 设备网络

七项功能均已有可测试的实现。已支持[经跳板首次登记](docs/development/m6-device-links.md#经跳板首次登记)，代理交接与远端 PR 仍在开发，设备实验室的三个验收旅程尚未通过，详见[交付与验收清单](docs/development/m6-exit.md)。

升级至 `0050b` 后启用 `MANTLE_FEATURES=m1,m2,m3,m4,m5,m6`，从设备列表进入 `/network`。参阅[已登记设备的 SSH 中继](docs/development/m6-device-links.md)、[代理视图](docs/development/m6-proxy-views.md)、[逐次提权](docs/development/m6-agent-permissions.md)、[外部代理会话](docs/development/m6-agent-sessions.md)、[设备 MCP](docs/development/m6-agent-mcp.md)、[离线作业回执](docs/development/m6-device-sync.md)、[共享设备访客沙箱](docs/development/m6-guest-sandbox.md)、[后台传输](docs/development/m6-transfer-service.md)和[跨设备复制](docs/development/m6-verified-copies.md)。
