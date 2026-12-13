# M4-03 资料库与文件版本

## 使用

在工作区右侧或「面板」中打开「资料库」。也可以直接打开 `/library` 或 `/p/library`。链接可带 `?scope=…` 选择本人有权访问的项目或机器人，默认进入个人范围。设备上的原文件继续由「文件」面板管理。

1. 新建文件夹，进入目录后上传文件或保存网页链接。管理菜单可以改名、编辑标签和移动。选择「移动」后进入目标目录，再确认放置。当前目录可搜索文件名和已抽取的正文。
2. 上传时可以暂停并继续。若刷新了页面，在同一标签页和目录重新选择同一个文件。浏览器逐块比对已接收的摘要，只补传缺块。遇到同名同大小但内容已变更的文件，请取消旧会话后再选文件。浏览器只在会话存储中记录以范围和文件信息摘要为键的上传 ID。
3. 选择文件的管理菜单，点击「上传新版本」。历史版本可单独下载。恢复旧版本会追加一个版本，保留之后的修改记录。恢复来源保存在 `author.restored_from`。
4. 删除会将目录及现存内容移入回收站。30 天内可恢复到原目录或根目录。若目标已有同名项，先移动或改名再恢复。删除文件夹前已单独移入回收站的文件仍需单独恢复。

## 部署

先备份数据库与存储，再按同一提交构建网关、worker 和 Web。执行 `uv run --locked alembic upgrade head` 或使用 Compose 的迁移服务。本次新增 `0041d`。设置 `MANTLE_FEATURES=m1,m2,m3,m4` 并重启服务。资料库要求 m1、m2 和 m4，m3 仅用于记忆等功能。

| 配置 | 含义 |
| --- | --- |
| `MANTLE_STORAGE_PATH` | 默认 `data/storage`。Compose 为 `/var/lib/mantle/storage`，网关和 worker 共用 `storage` 卷。 |
| `MANTLE_LIBRARY_QUOTA_BYTES` | 每账号上限，默认 50,000,000,000 字节。按有引用的不同对象计算用量，历史版本与回收站也保留引用。上传时校验待传字节并在发布时复核。 |
| `MANTLE_S3_ENDPOINT` | 可选的 S3 兼容服务 HTTPS 源地址，不带路径或凭据。仅本机回环允许 HTTP。 |
| `MANTLE_S3_BUCKET`、`MANTLE_S3_ACCESS_KEY`、`MANTLE_S3_SECRET_KEY` | 与 endpoint 同时配置，使用预先创建的私有桶。凭据由部署环境提供，授权限定到该实例所需的读写、分段上传与删除。 |
| `MANTLE_S3_REGION` | 默认 `us-east-1`，使用 SigV4 和路径式寻址。 |

未设置 S3 时，最终文件放在 `blobs/<owner_id>/<前两位>/<sha256>`。S3 对象使用相同的键。切换后端前应暂停写入和清理作业，复制并校验已有对象，再一并更改网关与 worker 的配置。修改环境变量不会搬迁已有数据。

本地存储按属主和 SHA-256 确定目标路径。Windows 上多个请求同时提交相同内容时，先完成的请求发布对象。后续请求遇到文件已存在或拒绝替换，会核对目标是否为普通文件、文件句柄是否仍指向同一对象、大小和 SHA-256 是否一致。验证失败时保留失败状态，不发布新版本。每个成功的版本仍单独计入引用。

两种后端都需要可持久化的共享暂存目录 `library-parts/`。为分块和组装中的完整临时文件留足磁盘空间。反向代理的请求体上限应能容纳 8 MiB 的分块，完成请求的超时应覆盖组装、校验及对象上传。禁止将暂存路径和存储桶直接提供给浏览器。

## API 与故障恢复

- 浏览器写操作沿用 CSRF 校验。PAT 对资料库内容分别需要 `library.read` 或 `library.write`，查询上传进度也需要写权限。所有操作重新校验当前属主和活动范围。JSON 写入支持 `Idempotency-Key`，重发相同请求可使用原键。
- `POST /v1/uploads` 提交 `scope_id`、`name`、`size` 和可选 `parent_id`、`expected_sha256`。写入已有文件时同时传 `item_id` 和当前条目 `version`。会话有效期为 24 小时。
- `PUT /v1/uploads/{id}/parts/{n}` 从 1 开始，以二进制发送 8 MiB 分块，最后一块按剩余长度发送。可附 `X-Part-SHA256`。同编号只有内容相同时可重发。空文件直接完成。
- `GET /v1/uploads/{id}` 查询 `received` 和 `completed_id`。`POST /v1/uploads/{id}/complete` 校验大小和摘要后发布。若回执丢失，可以复用原会话再调用完成接口。`DELETE /v1/uploads/{id}` 取消未完成的会话。
- `GET /v1/library` 按范围和目录分页。`GET /v1/library/{id}/content` 支持 `?version=<版本 UUID>` 与单段 `Range`，有效范围返回 206，无效或多段返回 416。只允许经可读条目下载。类型按内容判断，下载统一使用 `attachment`、`nosniff` 和沙箱响应头。
- 并发修改返回 409，刷新条目后再决定是否提交。配额不足返回 413 和 `quota_exceeded`。存储不可用返回 503，此时保留会话以便稍后重试。

## 后台维护与验证

发布纯文本版本后，`library.extract_text` 读取前 1 MiB，`library.preview` 读取前 4 KiB。缓存按属主和哈希复用，来源标记为 `untrusted`。`library.purge_trash` 在删除满 30 天后释放版本引用。`library.gc_blobs` 清理过期会话、残留分块和零引用满 24 小时的对象。作业按属主和到期后的下一个 UTC 零点合并，实际物理删除取决于 worker 运行情况。

- `uv run --locked pytest -q tests/unit/test_library.py` 验证文件名、链接、媒体识别、存储失败和本地对象读写。并发用例覆盖八路写入同一对象、已有读者持有文件、同大小异内容和目标缺失。GitHub 的 [MinIO 检查](../../.github/workflows/mantle-library.yml)另起隔离容器，用同一契约测试 S3 后端。
- 使用隔离的 PostgreSQL 测试库运行 `uv run --locked pytest -q -s tests/integration/test_library.py`。覆盖续传、去重、范围下载、权限隔离、版本与清理。开发机上 1,000 条列表查询一次实测为 15.2 ms，目标为 300 ms。上传的 CPU 开销仍高于目标，测量方法见下文。
- 在 `clients/web` 执行 `npm run e2e:m2 -- --grep library`，验证桌面连续丢失分块和完成回执时仍只上传一次内容，以及删除确认、恢复和无障碍检查。[M4-13](m4-mobile-pwa.md) 加入窄屏只读检查，包括将待确认的删除从宽屏切换到窄屏。

### 传输测量

运行 `uv run --locked pytest -q -s tests/integration/library_transfer.py`，需要独立空测试库或 Testcontainers。测试在本机回环地址启动网关并预热，另起客户端上传 32 个 8 MiB 分块，提交后下载并核对整文件哈希。上传计时从创建会话到发布成功，包含临时文件落盘、哈希校验与组装。输出同时列出耗时、吞吐和网关进程 CPU 秒数，排除独立的 PostgreSQL 与客户端进程。

开发机一次预热后的测量如下。网关按接收顺序直接写入分块，超过 256 个片段时合并后续片段，限制片段列表的内存占用。

| 方向 | 通过 HTTP 传输 256 MiB | 网关 CPU 时间 | 折算到四核、100 MB/s |
| --- | --- | --- | --- |
| 上传 | 117.1 MB/s | 1.688 秒 | 15.7% |
| 下载 | 226.7 MB/s | 0.328 秒 | 3.1% |

折算值为 CPU 秒数除以按 100 MB/s 传输同等数据所需的四核总 CPU 秒数。Windows 本地磁盘上传仍高于 5% 目标，下载低于目标。该值是归一化估算，仍需在参考硬件上用限速负载实测。CI 单独记录 Linux 测量值，校验完整性，保留 `below_cpu_budget` 标记以区分功能通过和性能达标。

## 后续范围

[协同文档](m4-collaborative-documents.md)单独生成当前正文的版本。可以下载历史版本，新增内容请从文档编辑器写入。普通上传与旧版本恢复不能覆盖协同文件，以免在线编辑状态和文件版本分叉。[设备文件服务](m4-device-files.md)可直接读写授权目录。当前和历史版本可用[多格式查看器](m4-file-viewers.md)只读预览。已有聊天附件、导入源不会自动复制。可选的每用户内容加密随 M7 密钥管理交付。详见 [m24](../specs/modules/m24-library.md) 和[路线图](../roadmap.md)。
