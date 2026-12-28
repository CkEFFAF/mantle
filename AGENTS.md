# AGENTS.md — Mantle 开发约定

本文件给在本仓库工作的编码代理（Codex、Claude Code 等）和人类贡献者。开始任何工作前按顺序阅读：

1. [`docs/roadmap.md`](docs/roadmap.md)：做什么、顺序、状态、完成定义。**路线图取代 `docs/development/` 下的早期计划文件。**
2. [`docs/system-design.md`](docs/system-design.md)：系统设计与现行约定；与 `docs/mantle/design/technical-design.md` 冲突时以它为准。
3. [`docs/detailed-design.md`](docs/detailed-design.md)：M2–M7 的完整设计（数据模型与确定的迁移编号、API、实时协议、事件与作业目录、核心流程、安全模型、实施顺序）；与模块规格冲突时以它为准。
4. 当前工作项引用的 [`docs/specs/modules/`](docs/specs/modules/README.md) 模块规格，以及 `docs/specs/000N-*.md` 中的细化规格。
5. 涉及 Bot（专职 Bot、工具、MCP、skill、记忆、设备、本地 Agent 执行）时：先读 [`docs/specs/0011-bot-model.md`](docs/specs/0011-bot-model.md)；学习内容（图解、动图、板书）的制作环境见 [`docs/specs/0012-learning-content-harness.md`](docs/specs/0012-learning-content-harness.md)；群聊点名、Bot 间交接与唤醒标识见 [`docs/specs/0015-group-collaboration.md`](docs/specs/0015-group-collaboration.md)；几个 Bot 分工合作见 [`docs/specs/0022-teamwork.md`](docs/specs/0022-teamwork.md)；对话记忆的归属与标识见 [`docs/specs/0016-conversation-memory.md`](docs/specs/0016-conversation-memory.md)。多个 Bot 审一份内容（审议院）见 [`docs/specs/0018-review-council.md`](docs/specs/0018-review-council.md)；实验记录、轮次与把研究内容交给 Bot 见 [`docs/specs/0023-experiment-records.md`](docs/specs/0023-experiment-records.md)。剩余工作与交接见 [`docs/handoff/2026-12-19-remaining-work.md`](docs/handoff/2026-12-19-remaining-work.md)。
6. 做科研 / 学习 / 个人日常工作面时：先读 [`docs/specs/0007-workspaces-architecture.md`](docs/specs/0007-workspaces-architecture.md)（内置 AI / 外置 AI / 契约优先，高于 0006），再读对应工作面的逐面板需求 [`0008` 科研](docs/specs/0008-research-requirements.md) / [`0009` 学习](docs/specs/0009-learning-requirements.md) / [`0010` 个人日常](docs/specs/0010-daily-requirements.md)，以及 [`docs/specs/0006-workspaces-backend-handoff.md`](docs/specs/0006-workspaces-backend-handoff.md)。**线上界面冻结**，以 `ui/studio-prototype-align` 为基线、`docs/design/prototypes/research-workspace.html` 为原型，只把数据接到正式后端。

## 1. 命令

```sh
uv sync --locked
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run lint-imports
uv run pytest tests/unit
uv run pytest tests/integration          # 需要 Docker（Testcontainers）或 MANTLE_TEST_* 数据库
docker compose up --build --wait         # 需要 .env 与 uv run mantle-admin init-secrets
```

全部通过才能提交 PR。CI（`.github/workflows/mantle-ci.yml`）还会运行 Compose 栈、Schemathesis、基准冒烟、gitleaks、pip-audit 和 CodeQL。

依赖变更：修改 `pyproject.toml` 后运行 `uv lock`，同时提交 `uv.lock`；新依赖必须有上界（`>=x,<y`）。

## 2. 工作流程

- 一个路线图工作项一个 PR，分支名 `m<里程碑>/<编号>-<描述>`。PR 描述列出工作项编号、实现了规格的哪些部分、偏离规格的地方。
- 规格有空缺或矛盾时：选择与系统设计一致、最保守（更安全、更少暴露）的方案，在 PR 中更新规格并在描述里说明。不要静默猜测。
- 不得删除、跳过、标记 xfail 或放宽已有测试与检查来让 CI 通过。
- 合并后更新 `docs/roadmap.md` 中该项状态。
- 在别的设备上读日志、跑离线分析、传文件，用 `mantle device sdk job`（`job run "做什么" --device 名称 [--ram GB] -- 命令`、`job put`、`job get`），看训练曲线用 `mantle device sdk run metrics 想法/变体 --key 'val/*'`，都要先设 `MANTLE_SCOPE`。标题写清在做什么。不要把这类脚本当实验用 `queue submit` 提交，不要为读实验数据直连线上数据库，不要在输出里打印密钥。
- 开发实验（不是开发 Mantle 本身）时，实验代码只在代码中心的仓库里改：`mantle device sdk machine clone 仓库 目录` 取工作副本，开分支、提交、推送，再用 `mantle device sdk queue submit 想法/变体 --repo 仓库 --commit HEAD --workdir . --cmd "python …"` 提交，哪台 GPU 设备有空就在哪台跑。不拷整棵代码树，不在 GPU 设备上直接改代码，不把机器路径写进代码或启动脚本。见 m32 §4.18.1。
- 提交信息：`<type>(<area>): <summary>`，type 为 `feat`、`fix`、`refactor`、`test`、`docs`、`ci`、`chore`。

## 3. 代码结构（必须遵守）

- 包边界由 import-linter 强制，规则见系统设计 §3.1。功能包之间不互相导入。
- 每个领域的标准文件布局见系统设计 §3.2：
  - `src/mantle/substrate/<domain>_protocol.py`：记录类型、`Protocol`、领域错误。
  - `src/mantle/substrate/<domain>.py`：PostgreSQL 实现，**SQL 只写在这里**。
  - `src/mantle/substrate/<domain>_fakes.py`：内存实现，行为一致。
  - `src/mantle/<package>/service.py`：业务逻辑，只依赖契约。
  - `src/mantle/gateway/routes/<domain>.py`：HTTP 路由，在 `create_app` 中装配。
- 新的契约模块要加入 `pyproject.toml` 中 import-linter 的 `ignore_imports` 白名单（`mantle.** -> mantle.substrate.<domain>_protocol`）。
- 时间只从注入的 `Clock` 取，id 只从注入的 `IdSource` 取；不要直接调用 `datetime.now()`、`uuid4()`。
- 异步测试写成 `async def`（`asyncio.run` 在测试中被 ruff 禁用）。

## 4. 数据库规则（违反即为严重缺陷）

- 新的租户数据表放在 `public`，并且：
  - 有 `owner_kind public.owner_kind NOT NULL`、`owner_id uuid NOT NULL`；
  - 迁移中调用 `enable_tenant_rls("<table>")` 与 `protect_owner("<table>")`，并 `GRANT` 应用需要的权限给 `mantle_app`；
  - 索引以 `owner_id` 开头；
  - 指向其他租户表的外键使用包含 `owner_id`（必要时含 `owner_kind`）的复合外键；
  - 仓储的每个公开方法用 `@tenant_query` 注册，并在 `tests/integration/test_tenant_isolation.py` 的 `TENANT_READS`（或对应的写入用例集）中添加跨租户用例。
- 只在登录前需要的身份数据放 `auth` 模式，只有 `src/mantle/substrate/auth.py` 可以引用它；实例级设置放 `admin` 模式，只能通过 `SECURITY DEFINER` 函数访问。
- SQL 只能使用参数（`$1`）；禁止用 f-string、`%`、`+`、`.format` 拼接语句（`tests/unit/test_repository_rules.py` 会检查）。确需动态的列名，用固定字典映射到完整语句。
- 迁移只追加，编号见路线图 §6；每个迁移必须可降级；更新 `mantle.core.roles.SCHEMA_HEAD`。已合并的迁移不得修改。
- 应用只以 `mantle_app` 连接；不得在应用代码中使用 `mantle_owner`、`mantle_maintenance`、`mantle_backup`。

## 5. 安全规则

- 跨租户访问一律返回 `404 not_found`。
- 口令用 Argon2id + pepper；令牌、验证码、恢复码只存 HMAC 或哈希；秘密数据用 `data_key` 以 AES-GCM 加密，并记录密钥标识（kid）。
- 日志、事件、错误响应中不得出现口令、令牌、验证码、Cookie、密钥、请求体或异常消息。日志使用 `logging`，由 `gateway.telemetry` 统一过滤；不要自己格式化敏感对象。
- 所有比较秘密值的地方使用 `hmac.compare_digest`。
- 新的权限判定、二次确认、限速要求在规格中写明，并有测试证明被拒绝的路径。
- 不引入网络调用到测试：模型、供应商、邮件一律使用 `sim/`、录制回放或 fake。

## 6. 测试要求

- 每个存储：一个契约测试文件，用 `@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))` 对两个实现运行同一组用例。
- 每个服务：用 fake 存储的单元测试，覆盖成功、每个错误分支、权限拒绝。
- 每个端点：路由测试，覆盖认证缺失、权限不足、跨租户、校验失败、成功。
- 并发敏感的操作（首位管理员、单次令牌、限速计数、租约）有并发测试。
- 新的性能敏感路径加入 `bench/budgets.json`。

## 7. 不要做的事

- 不要修改 `docs/mantle/`（设计交接稿，只读）；需要改变设计时更新 `docs/system-design.md` 或模块规格。
- 不要引入 Redis、消息代理、ORM 会话模式或新的数据库。
- 不要在服务器进程中执行用户代码或设备任务（放置永远不回退到服务器进程）。
- 不要放宽 CI、mypy、ruff、import-linter 的配置。
- 不要提交 `.env`、密钥文件、`data/` 目录。
