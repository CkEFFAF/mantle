# m16 备份、恢复、导出与数据密钥

里程碑：M7（M1 提供基础的 `pg_dump` 脚本） · 包：`mantle.ops.backup`、`mantle-admin backup|restore|export` · 依赖：m24、m29、`mantle_backup` 角色 · 技术设计：[模块 16](../../mantle/design/technical-design.md#module-16-backup-restore-and-export)

## 1. 范围

实例级备份与恢复（管理员）、用户级导出与导入（数据可携带）、可选的每用户数据密钥。

## 2. 数据模型（迁移 0039、0040）

| 表 | 关键列 |
| --- | --- |
| `admin.backup_destinations` | `id`、`kind`（`local|s3|sftp`）、`config jsonb`、`credential_ciphertext`、`retention jsonb`（如保留 7 日、4 周、6 月） |
| `admin.backup_runs` | `id`、`destination_id`、`started_at`、`ended_at`、`status`、`size`、`manifest_sha256`、`schema_head`、`error_code`、`verified_at` |
| `user_keys`（0040，租户表） | `owner_*`、`kid`、`wrapped_dek`（以 KEK 包装，或以用户口令派生密钥额外包装）、`mode`（`server|passphrase`）、`created_at`、`retired_at` |

## 3. 实例备份

- 内容：数据库（`pg_dump -Fc`，以 `mantle_backup` 角色，含全部模式）、blob 存储（增量：按 sha256 只上传新对象）、秘密目录（**单独加密**：备份口令派生密钥 Argon2id + AES-GCM，口令不保存在服务器）、配置文件、清单（版本、`SCHEMA_HEAD`、各部分哈希）。
- 计划：默认每日 03:00（实例时区）由定时器入队；保留策略按目的地配置。
- 一致性：数据库转储与 blob 清单在同一快照点（先记录 blob 列表再转储；恢复时以数据库引用为准，缺失 blob 报告）。
- **恢复演练**（每周作业或手动）：在临时数据库中恢复最新备份，运行迁移到当前 head、目录与隔离测试子集，成功则写 `verified_at`；失败告警。

## 4. 恢复

`mantle-admin restore --from <destination|path> [--at RUN_ID]`：在新主机或空实例上；验证清单 → 恢复秘密（需备份口令）→ 恢复数据库 → 恢复 blob → 迁移到当前版本 → 启动。设备在恢复后用原证书重连（设备 CA 与秘密一同恢复），无需重新登记（旅程 8）。

## 5. 用户导出与导入

- 导出（0099，已实现）：`GET /v1/me/export/size` 给出条数和大小，`GET /v1/me/export`（近期验证）边读边生成 zip 直接下载，不建作业、不留下载链接、服务器不存副本。内容是本人全部租户表的 JSONL、资料库当前文件和 `manifest.json`。每张租户表都必须登记在 `account_export_protocol.EXPORTED` 或 `NOT_EXPORTED`（后者写明原因，如凭证、设备证书、可重建的索引），由集成测试强制。读不到的文件写进清单，不中断下载。
- 导入（同一或另一 Mantle 实例）：作为 m28 的 `mantle` 配方，冲突时生成新 id 并保留原 id 映射。
- 删除账户（0099，已实现）：`POST /v1/me/delete` 需近期验证并重新输入用户名，7 天后由 worker 执行，期间可登录并用 `POST /v1/me/delete/cancel` 撤销。唯一的管理员、仍是某群组唯一拥有者时返回 409 并说明原因。到期先删对象存储，再由 `mantle_purge_account` 逐表删除租户与身份数据。对象存储失败时保留数据，下次再试。

## 6. 每用户数据密钥（可选，M7-07）

- `server` 模式：DEK 由实例 KEK 包装；防护目标是备份与对象存储泄露。
- `passphrase` 模式：DEK 另以用户口令派生密钥包装，服务器在用户会话期间内存持有解包的 DEK；后台作业（蒸馏、触发器）在用户离线时无法访问加密内容，界面明确说明此限制。
- 加密范围：消息内容、记忆内容、记录正文、资料库 blob；元数据（时间、作用域、种类）不加密以支持查询；全文与向量索引在 `passphrase` 模式下不可用于加密字段（说明搜索受限）。
- 密钥轮换：新 `kid` 包装新写入，后台作业重新加密旧数据。

## 7. 权限与安全

- 备份目的地凭证与秘密备份口令永不写日志；备份文件对象存储路径不可猜测。
- 导出需要 step-up。结果直接返回给本人的浏览器，不经过邮件。
- `mantle_backup` 角色只读，只用于备份作业进程。

## 8. 测试与验收

- 恢复演练作为 CI 每周任务（Compose）：备份 → 销毁 → 恢复 → 设备模拟器以原证书重连 → 数据一致。
  当前[每周隔离演练](../../development/m7-backup-restore.md#每周隔离演练)在同一运行器中使用 Compose 数据库、临时本地文件系统、真实网关和协议 v4 模拟端。现阶段覆盖合成旧库迁移、密码与动态验证码登录、原证书和撤销状态、跨租户隔离、文件校验与设备协议回执去重。独立主机和实例级定时作业保留为单独的验收项。
- 导出包格式的模式测试；导出 → 导入往返等价（除 id 外）。
- 加密模式：密文中不含明文（扫描）；`passphrase` 模式下后台作业正确报告“需要用户在线”。

## 9. 工作项

M7-05、M7-07。
