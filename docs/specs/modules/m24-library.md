# m24 资料库与对象存储

里程碑：M4 · 包：`mantle.library`、`mantle.substrate.blobs` · 依赖：m01、m19、m29 · 技术设计：[模块 24](../../mantle/design/technical-design.md#module-24-library)

## 1. 范围

服务器端存放的文件：上传、附件、导入源文件、生成的产物、文档快照。设备上的文件留在设备上（m19 经设备文件服务访问），只有用户明确“加入资料库”才复制。

## 2. 数据模型（迁移 0024）

| 表 | 关键列 |
| --- | --- |
| `blobs` | `sha256`（主键之一）、`owner_id`、`size`、`media_type`、`storage_key`、`encrypted bool`、`kid`、`refcount`、`created_at`；主键 `(owner_id, sha256)`（按属主去重，不跨用户去重以避免存在性泄露） |
| `library_items` | `id`、`owner_*`、`scope_id`、`parent_id`（文件夹）、`name`、`kind`（`folder|file|link`）、`current_version_id`、`tags text[]`、`trust`、`source jsonb`、`version`、`deleted_at` |
| `file_versions` | `id`、`owner_*`、`item_id`（复合外键）、`blob_sha256`、`author`、`message`、`created_at` |

索引：`library_items (owner_id, scope_id, parent_id, name)` 唯一（未删除时）。

## 3. 接口

```python
class BlobStore(Protocol):
    async def put(self, owner_id, stream, *, media_type, expected_sha256=None) -> BlobRef
    async def open(self, owner_id, sha256, *, range=None) -> AsyncIterator[bytes]
    async def delete_unreferenced(self, older_than) -> int
```

后端：本地文件系统（默认，`MANTLE_DATA_DIR/blobs/<前两位>/<sha256>`）与 S3 兼容存储（`MANTLE_S3_*`）。

HTTP：`/v1/library`（列表、创建文件夹、移动、重命名、删除到回收站、恢复）、`POST /v1/library/upload`（分块上传：`init` → `PUT part` → `complete`，单块 8 MB，支持续传）、`GET /v1/library/{id}/content`（支持 `Range`）、`GET /v1/library/{id}/versions`、`POST /v1/library/{id}/versions/{v}/restore`。

## 4. 行为

- 上传先写临时区并流式计算哈希；完成时校验大小与哈希，原子移动；同属主同哈希复用 blob（`refcount++`）。
- 媒体类型由内容嗅探（不信任客户端声明），危险类型（HTML、SVG）下载时 `Content-Disposition: attachment` 与 `X-Content-Type-Options: nosniff`。
- 可选加密（M7 每用户密钥启用后）：AES-256-GCM 分块加密，`kid` 记录密钥版本。
- 回收站保留 30 天；引用计数为零的 blob 由每日作业清理（宽限 24 小时）。
- 配额：每用户存储上限（实例设置，默认 50 GB）；超出拒绝上传 `quota_exceeded`。
- 文本类文件在写入后入队抽取文本与生成预览（内容哈希缓存，m29 §5），供搜索与编译器使用。

## 5. 权限与安全

- 所有表 RLS；blob 读取必须经由可读的 `library_items` 或其他持有引用的对象（消息附件、导入任务），不能凭哈希直接访问。
- 文件名规范化（NFC，禁止 `/`、控制字符，长度 ≤ 255 字节）。

## 6. 性能

上传与下载吞吐受磁盘或 S3 限制，服务器开销 < 5% CPU/100 MB/s；列表 1,000 项 < 300 ms。

## 7. 测试与验收

BlobStore 契约测试（本地与 S3 用 MinIO 容器）；分块续传、哈希不符、并发上传同一内容；引用计数与清理；跨租户凭哈希访问 `404`；配额。

## 8. 工作项

M4-03。
