# M7-05 实例备份与恢复（第一部分）

`mantle-admin backup` 与 `mantle-admin restore` 为已停止写入的本地存储实例生成可校验的备份，并恢复到新主机。本部分实现 [m16](../specs/modules/m16-backup-export.md) §3、§4 的离线命令与本地目录目的地。定时备份、目的地表与 S3/SFTP、每周恢复演练、用户导出与账户删除在后续部分实现。

## 备份内容

| 部分 | 方式 |
| --- | --- |
| 数据库 | `pg_dump --format=custom`，以 `mantle_backup`（只读、`BYPASSRLS`）连接，包含 `public`、`auth`、`admin` 全部模式 |
| 文件 | 显式指定的 `--storage` 下的文件按 SHA-256 存入目的地 `objects/`，多次备份共享同一对象只存一份；进行中的上传（`library-parts`）不备份。本命令拒绝 S3 配置，远程对象备份待实现 |
| 秘密目录 | 打包后以 AES-256-GCM 加密，密钥由备份口令经 Argon2id 派生（`t=3`、`m=64 MiB`）。口令不保存，至少 12 个字符 |
| 清单 | `manifest.json` 记录版本、`SCHEMA_HEAD`、各部分 SHA-256 与文件列表，`manifest.sha256` 校验清单本身 |

使用 PostgreSQL 的可重复读事务，将同一快照交给 `pg_dump` 和 `public.blobs` 引用查询。源库版本与工具不符时停止。连接信息经 libpq 环境变量传给 PostgreSQL 工具，口令不出现在进程参数中。请给备份目录设置仅管理员可读写的权限。数据库与文件未加密，校验和不能证明来源。仅从可信备份恢复。实例配置、入口证书与轮换策略须单独保管。

## 备份

先停止网关、worker 与其他写入进程，保持 PostgreSQL 在线。`--storage` 必填，指向实例实际使用的本地目录。Compose 默认使用名为 `storage` 的具名卷。可在停机后从原服务容器的 `/var/lib/mantle/storage/.` 导出到独立空目录，再用此目录备份。不要用主机默认的 `data/storage` 代替。核对配置、文件数量与卷标识，缺目录或库中有引用而本地缺文件都会报错。

需要与服务器同为 16 版的 PostgreSQL 客户端工具（`pg_dump`、`pg_restore`）：更新版本的 `pg_restore` 会写出 16 版不认识的设置。命令依次在 `MANTLE_PG_BIN`、`/usr/lib/postgresql/16/bin` 与 `PATH` 中查找，版本不符时直接报错。

```sh
export MANTLE_BACKUP_DATABASE_URL=postgresql://mantle_backup:...@127.0.0.1:5432/mantle
export MANTLE_BACKUP_PASSPHRASE='...'   # 另行保管；丢失后秘密目录无法恢复
uv run --locked mantle-admin backup create --storage /srv/mantle-storage --to /srv/mantle-backups
uv run --locked mantle-admin backup list --from /srv/mantle-backups
uv run --locked mantle-admin backup verify --from /srv/mantle-backups
```

`--without-secrets` 跳过秘密目录。须另行备份并恢复原始 `password_pepper`、`data_key`、`token_hmac_key`、历史密钥和设备 CA，否则可能无法校验登录密码、解密凭据和 MFA、验证原有会话或识别设备。

逐个核对已引用对象的路径、哈希及长度，缺失或改变则停止。未完成的运行对列表不可见。并发备份独立暂存，共用对象只发布一次，其他运行核对获胜对象的摘要后再复用。在本地 POSIX 文件系统以目录锁串行核对和重命名，Windows 使用禁止覆盖的同目录重命名。读取已发布对象遇到短暂占用时只重试打开操作，累计等待上限 310 毫秒。备份失败时删除这次运行的目录，已复制的存储对象留给下次运行复用。

## 恢复到新实例

1. 在新主机上运行 `migrations/bootstrap.sh`（Compose 首次启动 `postgres` 时自动执行），只创建角色、数据库和 `vector` 扩展，**不要**运行迁移。
2. 停止网关与作业进程，为 `--storage` 与 `MANTLE_SECRETS_DIR` 准备两个独立可重命名的空目录，均与备份目录分开。不要直接指定挂载点。
3. 以 PostgreSQL 超级用户恢复（保留函数所有者 `mantle_maintenance` 等原有所有权需要超级用户）。先暂存并验证文件与密钥，再发布目录，最后以单事务恢复数据库。命令正常捕获到数据库失败会撤回目录。断电、进程被杀或数据库提交结果未知时，须检查三处状态，另建空目标重试。

```sh
export MANTLE_RESTORE_DATABASE_URL=postgresql://postgres:...@127.0.0.1:5432/mantle
export MANTLE_BACKUP_PASSPHRASE='...'
uv run --locked mantle-admin restore --storage /srv/new-storage --from /srv/mantle-backups [--run RUN_ID]
```

4. 运行迁移（`docker compose up` 中的 `migrate` 服务会自动执行），把数据库升级到当前代码版本，然后启动 Mantle。对 Compose，先将已恢复的存储内容放入目标空卷，再按原配置挂载历史密钥。启用了设备的部署可叠加 `-f compose.device-ca.yaml`，为网关挂载原 CA。此文件不更改设备监听地址与认证方式，需恢复原入口配置。验证原证书重连前保持演练待验收。

## 验证

- [单元测试](../../tests/unit/test_backup.py)：秘密密封、文件去重、损坏与篡改检测、错误口令、非空秘密目录、口令长度、归档路径穿越、恢复时只跳过引导创建的扩展。
- [集成测试](../../tests/integration/test_backup_restore.py)：真实 `pg_dump`/`pg_restore` 备份迁移后的数据库，恢复到新建库后逐表比对行数与迁移版本，应用角色仍受行级安全约束。另一项检查 `mantle_backup` 能读取全部表。
- 迁移 `0050a` 补上 `admin.record_schemas` 与序列 `admin.jobs_id_seq` 对 `mantle_backup` 的读取权限；此前 `pg_dump` 会因它们失败。

## 后续

- 目的地与运行记录表（`admin.backup_destinations`、`admin.backup_runs`）、每日定时备份与保留策略、S3/SFTP 目的地。
- 每周恢复演练作业与 `verified_at`；worker 镜像加入 PostgreSQL 16 客户端。
- 用户导出（`POST /v1/me/export`）、导入往返与账户删除冷静期。
- 独立 Compose 环境的旧库迁移和原证书连接演练。当前集成用例仅验证了同版本数据库、文件与密钥往返，以及原证书能通过恢复后 CA 的身份校验。
