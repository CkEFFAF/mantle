# m24 资料库与对象存储

里程碑：M4 · 包：`mantle.files`、`mantle.substrate.library` · 依赖：m01、m19、m29 · 技术设计：[模块 24](../../mantle/design/technical-design.md#module-24-library)

## 1. 范围

服务器端存放的文件：上传、附件、导入源文件、生成的产物、文档快照。设备上的文件留在设备上（m19 经设备文件服务访问），只有用户明确“加入资料库”才复制。

M4-03 覆盖用户显式上传、文件夹和链接。聊天附件、导入、产物和协同文档在各自接入时复用此服务，不自动复制已有内容。[配置和验证](../../development/m4-library.md)列明当前支持的范围。

## 2. 数据模型（迁移 0041d）

原稿的 0024 已用于供应商账户。按[详细设计](../../detailed-design.md)将四张表追加在 0041c 之后，保留模板的 0042。

| 表 | 关键列 |
| --- | --- |
| `blobs` | `sha256`（主键之一）、`owner_id`、`size`、`media_type`、`storage_key`、`encrypted bool`、`kid`、`refcount`、`zero_since`、`extracted_text`、`preview`、`created_at`；主键 `(owner_id, sha256)`（按属主去重，不跨用户去重以避免存在性泄露） |
| `library_items` | `id`、`owner_*`、`scope_id`、`parent_id`（文件夹）、`name`、`kind`（`folder`、`file` 或 `link`）、`current_version_id`、`tags text[]`、`trust`、`provenance jsonb`、`version`、`deleted_at`、`trash_root` |
| `file_versions` | `id`、`owner_*`、`item_id`（复合外键）、`blob_sha256`、`author`、`message`、`created_at` |
| `upload_sessions` | `owner_*`、`id`、`scope_id`、`parent_id`、`name`、`size`、`part_size`、`received`、`expected_sha256`、`item_id`、`expected_version`、`expires_at`、`prepared_sha256`、`completed_id` |

索引：`library_items (owner_id, scope_id, parent_id, name)` 唯一（未删除时）。

## 3. 接口

```python
class BlobStore(Protocol):
    async def put(self, user: UUID, file: Prepared) -> None: ...
    async def open(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]: ...
    async def delete(self, user: UUID, sha: str) -> None: ...
```

默认存放在 `MANTLE_STORAGE_PATH/blobs/<owner_id>/<前两位>/<sha256>`，也可配置 S3 兼容私有桶（`MANTLE_S3_*`）。服务层统一做分块组装和哈希校验，只把核验后的临时文件交给存储后端。引用计数和过期判定依赖数据库，由服务在属主事务内检查，后端仅删除指定对象。

HTTP：`/v1/library`（列表、创建文件夹、移动、重命名、删除到回收站、恢复）、`POST /v1/uploads`、`GET/DELETE /v1/uploads/{id}`、`PUT /v1/uploads/{id}/parts/{n}`（单块 8 MiB，末块可更小）、`POST /v1/uploads/{id}/complete`（采用详细设计的独立上传资源，补充查询和取消以支持续传）、`GET /v1/library/{id}/content`（支持 `Range`）、`GET /v1/library/{id}/versions`、`POST /v1/library/{id}/versions/{v}/restore`。

## 4. 行为

- 上传会话有效 24 小时。写入临时区时记录每块 SHA-256，组装时校验各块、总长度和可选整文件摘要。本地原子移动，S3 在完整上传成功后发布版本。相同属主下同哈希复用对象，按版本计引用。
- [M4-06 协同文档](../../development/m4-collaborative-documents.md)关联的文件由编辑器生成版本。普通上传覆盖和恢复历史版本均返回冲突，避免覆写尚在合并的改动。仍允许下载历史快照、移动、重命名、移入回收站和从回收站恢复。
- 普通文件恢复历史内容会创建新版本，`author.restored_from` 保存来源版本。移动、删除、恢复和上传新版本都校验条目版本。删除目录后按 `trash_root` 整组恢复，保留先前独立删除的子项。
- 媒体类型由内容嗅探（不信任客户端声明），危险类型（HTML、SVG）下载时 `Content-Disposition: attachment` 与 `X-Content-Type-Options: nosniff`。
- 可选加密（M7 每用户密钥启用后）：AES-256-GCM 分块加密，`kid` 记录密钥版本。
- 回收站保留 30 天；引用计数为零的 blob 由每日作业清理（宽限 24 小时）。
- 配额：每用户存储上限（实例设置 `MANTLE_LIBRARY_QUOTA_BYTES`，默认 50 GB）；超出拒绝上传 `quota_exceeded`。
- `text/plain` 在发布后由 worker 抽取前 1 MiB 并缓存前 4 KiB 预览，按属主与哈希复用。目录搜索可匹配名称和当前版本的已抽取文本。文本始终视为 `untrusted`，编译器接入时沿用来源与信任标记。

## 5. 权限与安全

- 所有表 RLS；blob 读取必须经由可读的 `library_items` 或其他持有引用的对象（消息附件、导入任务），不能凭哈希直接访问。
- 文件名规范化（NFC，禁止 `/`、控制字符，长度 ≤ 255 字节）。

## 6. 性能

上传与下载吞吐受磁盘或 S3 限制，服务器开销 < 5% CPU/100 MB/s；列表 1,000 项 < 300 ms。

## 7. 测试与验收

BlobStore 契约测试（本地与 S3 用 MinIO 容器）；分块续传、哈希不符、并发上传同一内容；引用计数与清理；跨租户凭哈希访问 `404`；配额。

## 8. 工作项

M4-03。

## 9. 分布式存放（迁移 0105、0120）

云服务器硬盘有限，原件可以放到用户自己的设备上，服务器只留缓存。没有选设备时行为与之前完全一样。

- **存放**：用户在设置 → 资料库选择存放设备与目录，份数 1–3，默认 2。原件以 SHA-256 命名写入设备，写完由设备重算哈希核对。每 7 天复查一次，缺失或损坏的份数重新补齐。
- **职责**（0120）：选中的设备里一台是**主存**，其余是**备份**。主存放全部文件，占份数里的一份；备份占剩下的份数，关机不算故障，上线后补齐。云服务器只是**缓存**，不算份数。GPU 服务器不会被默认选中。读取顺序：缓存 → 主存 → 备份。
- **缓存**：服务器缓存默认上限 2 GB，按最近使用淘汰，并始终留出 5 GB 磁盘余量。主存没有核对成功、或份数没有补齐的文件不会从服务器清掉。20 MB 以内的文件常驻服务器（缺了会自动取回），设备都离线也能打开；更大的 30 天没打开就清掉，超过上限时也先清大的。
- **读取**：缓存里没有的文件从在线设备取回，按哈希核对后再返回。超过 8 MB 的边取边给；整份读取时同时存进缓存，设备只上传一次；只读一段时，等这一段给完再取整份，不和读取抢带宽。持有它的设备都不在线时返回 `503`，界面说明文件在哪台设备上。
- **选文件夹**：可以选还不存在的文件夹，设备写第一个文件时新建；现有路径打不开时停在最近的上一级，不报死。写入被拒时区分「设备没有允许」和「没有权限」。
- **配额**：先比较服务器额度，超出后再看所选设备的容量。
- **接口**：`GET/PUT /v1/library/storage` 查看与修改设备、份数和缓存上限；`/v1/library/{id}/copies` 查看单个文件的存放位置。
- **数据**：`library_storage`、`library_hosts`、`blob_copies`，均为租户表并启用 RLS；`blobs.cached` 标记服务器上是否还有原件。
- **设备端**：需要协商 `files.v2` 与 `files.delete.v1`（客户端 0.3.5 起，用于清理不再引用的副本）。
- **限制**：份数为 1 时，设备损坏即丢失文件。服务器备份只包含缓存中的文件。已有文件离开服务器后，不能直接降级到 0104，须先取回全部原件。
