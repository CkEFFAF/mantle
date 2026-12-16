# Review, m7/M7-05-restore-reconnect, 2026-12-16

**Reviewed by**: GPT-6.2-Sol (author on Codex GPT-6 primary)
**Scope**: 15 files, branch vs base `7ce65c0` 至 `efe79d3`
**Verdict**: Approve

## 复核结论

复核了 `github/main` 的 `7ce65c0` 至冻结提交 `efe79d3`。初审两项主要问题和一项次要问题均已修复，本轮未发现新的合并问题。

- 临时源库与目标库补齐了正式引导的数据库和 `public` 模式权限设置。建库后以及目标库恢复并升级后，断言应用和备份角色可连接、`PUBLIC` 无数据库连接及临时表权限、应用和备份角色无 `public` 模式的创建权限。参见 [isolated_postgres.py](../../tests/integration/isolated_postgres.py#L13) 和 [test_backup_reconnect.py](../../tests/integration/test_backup_reconnect.py#L234)。
- 恢复网关启用 `m6`。模拟端持原证书通过双向 TLS 连接，确认协商了 `outbox`，重放源库已接收的作业结果，核对回复编号、回执序号与 `duplicate`，并再次查询原结果。参见 [test_backup_reconnect.py](../../tests/integration/test_backup_reconnect.py#L137) 和 [恢复后重放](../../tests/integration/test_backup_reconnect.py#L306)。
- 周度工作流的 PR 触发路径加入了 Compose、引导脚本、迁移与共用夹具。参见 [weekly.yml](../../.github/workflows/weekly.yml#L8)。
- 登录用例在源库使用实例原有的密码 pepper 计算密码哈希，并使用实例数据密钥加密动态验证码种子。恢复后通过网关验证密码阶段的会话仍受限制，提交动态验证码后核对账号与会话状态。参见 [test_backup_reconnect.py](../../tests/integration/test_backup_reconnect.py#L86)。

- 最终提交以应用角色在两个租户事务内执行同一条仅按条目 ID 筛选的查询。所属租户可读到当前版本，其他租户得到空结果。该断言直接验证恢复库的行级策略，成功报告包含对应检查字段。参见 [test_backup_reconnect.py](../../tests/integration/test_backup_reconnect.py#L289)。

作者记录的 Windows 专项复测为 11 项通过，详见发布验收记录。此次复核检查冻结差异、相关调用和文档，未执行数据库、测试或工作流。新主机、真实设备、经确认的旧快照和实例定时告警仍按发布清单验收。

## 初审记录

初审冻结范围为 `7840b6e` 至 `0520e63`，结论为 `Changes requested`。以下保留原始发现。

### Summary

这批变更新增每周合成备份恢复演练，记录旧库迁移、文件恢复、旧设备证书和作业回执的验证结果。用例在恢复前清理临时源库和原服务目录，并通过真实网关验证有效证书的心跳及撤销设备的拒绝行为。空库引导权限和设备回执重放仍缺少与验收描述一致的验证。

### Major

#### 🟠 临时源库和目标库使用了比部署宽松的权限，`tests/integration/isolated_postgres.py:26`

**Problem**: 新建库只为 `mantle_app` 和 `mantle_backup` 授予连接权限。生产引导同时撤销 `PUBLIC` 在数据库上的 `CONNECT` 和 `TEMPORARY`，并设置 `public` 模式权限。演练对源库和目标库都跳过这些步骤，参见 [migrations/bootstrap.sh](../../migrations/bootstrap.sh#L32)。恢复直接连接到预建库，`pg_restore` 不带 `--create`，数据库级权限继续沿用目标库的引导配置。

**Why it matters**: 例如，演练中的应用角色仍可经 `PUBLIC` 权限创建临时表。若迁移或恢复后的应用读写依赖这类权限，演练仍可能通过，管理员照手册引导的新库则可能失败。每周报告无法证明生产引导施加的库级权限与恢复兼容。

**Suggested fix**: 建议让临时源库和目标库复用生产引导的库级 SQL，或显式同步该权限清单。恢复并升级后，核对预期角色仍能连接、`PUBLIC` 无默认连接和建临时表权限，以及应用角色继续受租户隔离约束。

#### 🟠 回执重放绕过恢复后的设备网关，`tests/integration/test_backup_reconnect.py:198`

**Problem**: `duplicate` 来自直接调用 `PostgresDeviceSync.receive`。目标网关仅启用 `m1`、`m2`、`m4`，复用的 `_hello` 发送空能力列表，旧证书连接实际只交换了欢迎和心跳。生产网关只有启用 `m2` 和 `m6` 才注册回执处理器，设备还必须协商 `outbox`，参见 [device_links.py](../../src/mantle/gateway/device_links.py#L221) 和 [links.py](../../src/mantle/fabric/links.py#L870)。

**Why it matters**: 即使恢复后设备无法协商离线同步，或者网关对重复结果返回错误的协议响应，演练仍能产生 `receipt_preserved_and_deduplicated: true`。验收记录将回执重放与旧证书重连放在同一流程，容易被理解为设备端到端已验证。

**Suggested fix**: 建议启用 `m6`，让保留原证书的模拟端声明作业和离线同步能力，通过同一连接重放已入库的作业结果，断言对应 `OutboxAckFrame` 的消息编号、序号与 `duplicate` 状态。如本轮只验仓储，则建议在报告字段与验收文档中明确该层级。

### Minor

#### 🟡 Compose 与引导脚本变更没有触发周度流程的 PR 验证，`.github/workflows/weekly.yml:8`

**Problem**: PR 路径过滤遗漏 `compose.yaml` 和 `migrations/bootstrap.sh`，但该流程依赖两者启动临时集群。常规 CI 虽运行同一个恢复用例，使用的是 Testcontainers 夹具，并以独立步骤启动完整 Compose 栈。

**Why it matters**: Compose 端口映射、角色口令或引导行为改动可能只破坏周度任务的建库、连接或者清理，直到定时任务执行才被发现。

**Suggested fix**: 建议在 PR 路径过滤中加入这两个基础文件，随演练扩展同步维护直接依赖的测试夹具和网关入口路径。

### Strengths

- 先验备份还原的实际旧迁移版本，再升级并检查迁移头。源库关闭并删除，原文件目录也已清理，目标库故意从空库起步。
- 网关真实监听回环双向 TLS，覆盖无证书申请、已撤销证书的拒绝关闭码及仍有效的原证书心跳。工作流为每次运行生成临时口令，仅上传去除敏感内容的摘要。

### Test coverage

静态审查核对了真实 PostgreSQL 备份、恢复、版本升级、文件字节与摘要、两类证书拒绝和连接所有权的断言。文件拒绝断言调用的仓储查询带有显式 `owner_id` 谓词，若要把结果作为文件行级策略的独立证据，建议在目标库用应用角色直接执行仅按条目 ID 的负向查询。网关上的回执协商与回执响应、生产引导的库级权限以及周度任务在 Compose 依赖变更后的启动边界见上述问题。本轮未运行数据库、测试或工作流。
