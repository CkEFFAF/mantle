# M7-05 实例备份与恢复（第一部分）

`mantle-admin backup` 与 `mantle-admin restore` 在停机或运行中的实例上生成可校验的备份，并恢复到新主机。本部分实现 [m16](../specs/modules/m16-backup-export.md) §3、§4 的离线命令与本地目录目的地。定时备份、目的地表与 S3/SFTP、每周恢复演练、用户导出与账户删除在后续部分实现。

## 备份内容

| 部分 | 方式 |
| --- | --- |
| 数据库 | `pg_dump --format=custom`，以 `mantle_backup`（只读、`BYPASSRLS`）连接，包含 `public`、`auth`、`admin` 全部模式 |
| 文件 | `MANTLE_STORAGE_PATH` 下的文件按 SHA-256 存入目的地 `objects/`，多次备份共享同一对象只存一份；进行中的上传（`library-parts`）不备份。使用 S3 的实例由对象存储自身的版本与复制负责 |
| 秘密目录 | 打包后以 AES-256-GCM 加密，密钥由备份口令经 Argon2id 派生（`t=3`、`m=64 MiB`）。口令不保存，至少 12 个字符 |
| 清单 | `manifest.json` 记录版本、`SCHEMA_HEAD`、各部分 SHA-256 与文件列表，`manifest.sha256` 校验清单本身 |

文件列表先于数据库转储生成，因此转储引用的文件在备份开始时都已存在。连接信息经 libpq 环境变量传给 PostgreSQL 工具，口令不出现在进程参数中。目的地目录与文件权限为仅所有者可读写。

## 备份

需要与服务器同为 16 版的 PostgreSQL 客户端工具（`pg_dump`、`pg_restore`）：更新版本的 `pg_restore` 会写出 16 版不认识的设置。命令依次在 `MANTLE_PG_BIN`、`/usr/lib/postgresql/16/bin` 与 `PATH` 中查找，版本不符时直接报错。

```sh
export MANTLE_BACKUP_DATABASE_URL=postgresql://mantle_backup:...@127.0.0.1:5432/mantle
export MANTLE_BACKUP_PASSPHRASE='...'   # 另行保管；丢失后秘密目录无法恢复
uv run --locked mantle-admin backup create --to /srv/mantle-backups
uv run --locked mantle-admin backup list --from /srv/mantle-backups
uv run --locked mantle-admin backup verify --from /srv/mantle-backups
```

`--without-secrets` 跳过秘密目录；这样恢复后设备需要重新登记，会话与令牌全部失效。

先列出存储文件再转储数据库（m16 §3）。列出后被删除的文件直接跳过，因为稍后的转储已不再引用它；复制中途改变的文件使本次备份失败。备份失败时删除这次运行的目录，已复制的存储对象留给下次运行复用。

## 恢复到新实例

1. 在新主机上运行 `migrations/bootstrap.sh`（Compose 首次启动 `postgres` 时自动执行），只创建角色、数据库和 `vector` 扩展，**不要**运行迁移。
2. 停止网关与作业进程，确认 `MANTLE_STORAGE_PATH` 与 `MANTLE_SECRETS_DIR` 为空。
3. 以 PostgreSQL 超级用户恢复（保留函数所有者 `mantle_maintenance` 等原有所有权需要超级用户）。整个数据库恢复在一个事务内完成，失败不留下部分数据。

```sh
export MANTLE_RESTORE_DATABASE_URL=postgresql://postgres:...@127.0.0.1:5432/mantle
export MANTLE_BACKUP_PASSPHRASE='...'
uv run --locked mantle-admin restore --from /srv/mantle-backups [--run RUN_ID]
```

4. 运行迁移（`docker compose up` 中的 `migrate` 服务会自动执行），把数据库升级到当前代码版本，然后启动 Mantle。设备 CA 与秘密随备份恢复，设备用原证书重连。

## 验证

- [单元测试](../../tests/unit/test_backup.py)：秘密密封、文件去重、损坏与篡改检测、错误口令、非空秘密目录、口令长度、归档路径穿越、恢复时只跳过引导创建的扩展。
- [集成测试](../../tests/integration/test_backup_restore.py)：真实 `pg_dump`/`pg_restore` 备份迁移后的数据库，恢复到新建库后逐表比对行数与迁移版本，应用角色仍受行级安全约束。另一项检查 `mantle_backup` 能读取全部表。
- 迁移 `0050a` 补上 `admin.record_schemas` 与序列 `admin.jobs_id_seq` 对 `mantle_backup` 的读取权限；此前 `pg_dump` 会因它们失败。

## 后续

- 目的地与运行记录表（`admin.backup_destinations`、`admin.backup_runs`）、每日定时备份与保留策略、S3/SFTP 目的地。
- 每周恢复演练作业与 `verified_at`；worker 镜像加入 PostgreSQL 16 客户端。
- 用户导出（`POST /v1/me/export`）、导入往返与账户删除冷静期。
- 恢复后报告数据库引用但备份中没有的存储对象（m16 §3：列出文件后、转储前新增的上传）。这需要在 substrate 中按 `library_files.storage_key` 查询，随定时备份一起实现。
