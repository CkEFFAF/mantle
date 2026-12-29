# m19 文件、文档与评论

里程碑：M4 · 包：`mantle.files`（含 `mantle.files.documents`）、设备端 `device/src/mantle_device/files.py`、前端查看器 · 依赖：m04（设备能力）、m24、m12（Yjs 同步）、m11（路径，M6 前仅直连设备） · 技术设计：[模块 19](../../mantle/design/technical-design.md#module-19-files-and-documents)

## 1. 范围

浏览与查看设备和资料库中的文件；协同编辑文档；对文件与文档的选区评论与建议；办公文档集成。

## 2. 数据模型

- **0041f** `comments` 保存 `id`、`owner_*`、`target_key`、可空的 `item_id`、`target jsonb`（`{library_item, version}` 或 `{device_id, path, content_hash}` 或 `{document_id}`）、`anchor jsonb`（§4.4）、`thread_root`、`author_kind`、`author_id`、`body`、`kind`（`comment|suggestion`）、`suggestion jsonb`（替换文本及未完成的设备写回意图）、`bot_status`（`pending|replied|cancelled`）、`version`、`status`（`open|resolved|accepted|rejected|orphaned`）、`trust`、时间戳。
- `documents`（0041e，原 0025 已用于用量，评论迁移为 0041f）：`id`、`owner_*`、`library_item_id`、`format`（`markdown|richtext`）、`ydoc_state bytea`（压缩的 Yjs 更新合并状态）、`state_vector bytea`、`seq`、`compacted`、`snapshot_seq`、`snapshot_version_id`、`updated_at`。增量更新表 `document_updates`（`document_id`、`seq`、`update bytea`、`author`），定期压缩进 `ydoc_state`。

## 3. 接口

### 3.1 设备文件服务（能力 `files.read`、`files.write`，经设备协议 `invoke`）

| 操作 | 参数 | 返回 |
| --- | --- | --- |
| `files.list` | `path`、`cursor`、`limit≤1000` | 条目（名称、类型、大小、修改时间）、`next_cursor` |
| `files.stat` | `path`、`hash` | 元数据、`version`，按需流式计算普通文件的 SHA-256（`content_hash`） |
| `files.read` | `path`、`offset`、`length`、可选 `version` | 设备返回 ≤512 KiB 的 Base64 数据、文件总长、版本、偏移与 EOF。HTTP 每次最多 4 MiB，多段必须同一版本。 |
| `files.search` | `root`、`query`、`mode`（`name` 文件名 glob 或 `content` 内容正则）、`limit≤200` | 路径和元数据、`truncated`。内容搜索只读取 ≤10 MiB 的 UTF-8 文本。 |
| `files.write` | `path`、`base_hash`、`transfer_id`、`mode`、`offset` 和分块 `data` | 在同一目录暂存，提交时复核原文件 SHA-256，再原子替换。返回新哈希，冲突返回已有错误码 `version_conflict`。 |
| `files.mkdir` | `path` | 在已有的文件夹里新建一个空文件夹，返回 `path`；已有同名项目返回 `already_exists`。需要协商 `files.mkdir.v1`（客户端 0.4.3 起）。 |

M4-04 继续使用 F-05 的显式授权目录。默认无可访问路径，避免升级自动公开整个家目录。`mantle device exclude` 设置文件或子树排除项，客户端配置与暂存文件始终隐藏。拒绝 `..`、符号链接和 Windows 重解析点。排除项约束文件接口，不改变本机命令的操作系统权限。

v4 帧上限为 1,000,000 字节。网关只向协商 `files.v2` 的设备发送新版操作，将 HTTP 数据按 512 KiB 分片，逐片校验偏移和返回内容。已有 F-05 的浏览、上传与跨设备复制继续可用。详见[设备文件使用说明](../../development/m4-device-files.md)。

### 3.2 HTTP

以 `/v1/devices/{id}/files` 为前缀。`GET ?path=&cursor=&limit=` 分页，`GET /stat?path=&hash=true` 返回 SHA-256，`GET /content?path=&offset=&length=&version=` 返回原始字节和 `X-File-Size`、`X-File-Version`，`POST /search` 接收 JSON。`PUT /content?path=&base_hash=` 接收最多 4 MiB 二进制数据，须显式传 `X-Mantle-Confirm: files.write`。`POST /folder` 接收 `{path, confirm}`，权限、共享边界和记录与写回相同，`confirm` 不为真返回 403；旧客户端返回 409，`details.reason` 为 `files.mkdir.v1`。

`/v1/documents`（创建、打开）；WebSocket 频道 `document:<id>`（Yjs 同步协议：`sync step1/2`、`update`、`awareness`）；评论使用下列接口。

- `GET /v1/comments?target=` 按 `library:<id>`、`document:<id>`、`device:<id>` 取评论，可传文件 `version`，设备须传 `path`。返回当前修订、分页游标和每条评论的定位结果、可接受标志及机器人状态。
- `POST /v1/comments` 传目标、正文及选区或根评论编号二者之一。`replacement` 为空串表示删除选区。`bot_id` 仅允许在新建根评论时单独指定。
- `PATCH /v1/comments/{id}`、`DELETE /v1/comments/{id}?version=` 只允许操作本人的评论。删除根评论时级联删除回复。`POST /v1/comments/{id}/resolve` 解决评论，`accept` 和 `reject` 处理建议。修改均核对评论版本，接受还核对最近看到的 `revision` 和 `start`。写接口支持 `Idempotency-Key`。

### 3.3 Studio 资料库设置（W-09）

`GET /v1/library/overview?workspace_id=&source=all|up|chat&cursor=&limit=` 只接受本人浏览器会话。按文件 ID 递增翻页，每页 1–100 条。只列个人活动范围中从根目录可达的文件，保留文件夹路径。工作面按本人工作面 ID 查域及子域，其他账号的 ID 返回 404。个人根的已用与配额沿用上传账本，历史版本和回收站也可能占用，按 blob 去重。工作面仅统计当前文件大小之和，不返回个人配额。每页统计覆盖所选范围全部文件。

「我上传的」要求资料库文件当前版本的作者为本人且来自浏览器会话。对话附件按同一所有者、同一范围的已完成消息中明确关联的文件 ID 统计，排除归档和临时会话，多个引用只计一份文件。只返回关联会话数，不探查正文、其他范围或群组。两个筛选可以有交集。当前没有稳定的 Bot 生成、设备同步或阅读者来源，不能靠路径、名称或令牌猜测。仅列出已有版本及下载，不开放读者追踪。

## 4. 行为

### 4.1 查看器（M4-05）

文本与代码（语法高亮、大文件按需分页加载）、Markdown（渲染与源码切换）、日志（尾随模式，经设备 `files.read` 轮询或订阅）、PDF（pdf.js）、图片、表格（CSV/TSV、xlsx 只读，虚拟滚动）、Jupyter 笔记本（只读渲染输出）。

资料库预览固定到所选版本。设备预览取得 `files.stat(hash=false)` 的版本，逐次核对返回版本与大小。仅主动跟随设备日志时获取最新版本，每 2 秒重读至多 64 KiB 的尾部，暂停保留已显示内容。超过 64 KiB 的 Markdown 按源码分页，避免跨页语法被误解。表格只显示存储值或公式缓存。具体格式、预览上限和理由见[多格式查看器](../../development/m4-file-viewers.md)。

### 4.2 协同文档（M4-06）

- Markdown 与富文本基于 Yjs（前端 `yjs` + `y-prosemirror`/CodeMirror 绑定）；服务端用 `pycrdt` 合并与持久化。
- 每条更新追加到 `document_updates`；每 200 条或 5 分钟压缩；关闭后生成资料库版本快照。
- 机器人建议和接受操作归 M4-07。直接编辑需要单独授权设计，M4-06 仅允许本人浏览器会话。

M4-06 在个人资料库的当前范围创建独立文件，文档标识等于对应的资料库条目标识。`GET /v1/documents?scope_id=…` 按范围列出，`POST /v1/documents` 创建，`GET /v1/documents/{id}` 打开，`POST /v1/documents/{id}/snapshot` 保存版本。写端点支持幂等键。`documents:<id>` 继续打开旧笔记，协同文档使用 `/d/{id}`。仅本人有效浏览器会话可以订阅实时编辑。整篇读写也接受有 `documents.read`、`documents.write` 的令牌（m32 §4.18）。禁止使用机器人的令牌直接修改正文，建议评论由 M4-07 接入。

`document:<id>` 使用 `/v1/ws` 上的订阅与 `op=document` 帧，`data` 为 Base64 编码的 y-protocols 同步或 awareness 消息。正文只保存在文档表和用户的资料库版本中，在线状态只作瞬时广播。更新按文档顺序追加，首次写入后安排 5 分钟压缩，满 200 条立即压缩。保留乱序更新的原始合并结果，纯删除也须同步。文档状态限制为 384 KiB，防止单个同步消息占满连接队列。离线草稿按用户与文档隔离。退出或关闭后为已提交的改动生成快照，已有同一序号的快照时直接复用。删除资料库条目后拒绝打开和同步，回收站清除时级联删除。资料库禁止通过上传或恢复旧版本覆盖协同文件，避免与在线编辑分叉。

日志达到 2 MiB 也提前压缩。合并状态超过 384 KiB 时，先清掉其中已删除的正文再判断是否超限；还在等待前序更新的改动原样保留，不清理。日志与状态之和超过 384 KiB 时当次写入即压缩。压缩作业只处理本人已有数据，可以合并回收站里的更新，不恢复文件或开放正文。自动保存因对象存储不可用、配额或版本冲突失败时，按属主、文档和序号排队重试。资料库只发布当前 Markdown 正文或符合编辑器结构和标记限制的 ProseMirror JSON。严禁把原始 Yjs 更新、已删除文字或尚未生效的操作放进版本。实现与验证见[协同文档](../../development/m4-collaborative-documents.md)。

### 4.3 办公文档（M4-08）

选型：Collabora Online（WOPI，自托管容器，Compose profile `office`）；Mantle 实现 WOPI 宿主端点（`CheckFileInfo`、`GetFile`、`PutFile`、锁）；访问令牌短期、绑定文件与用户。未部署时 Office 文件只读预览（服务端转换为 PDF，后台作业）。见[选型与部署](../../development/m4-office-editor.md)。

- M4-08 覆盖资料库的 DOCX、XLSX、PPTX、ODT、ODS、ODP。只允许本人已登录的浏览器发起编辑或预览，写请求校验 CSRF。编辑限当前版本。历史版本可读，设备文件仍需逐次确认写回。保留 XLSX 原有表格预览。
- 令牌最长 30 分钟，绑定文件、用户、登录会话、打开记录和读写方式。仅接收来自所配编辑器的有效 WOPI 签名，拒绝过期、注销、未完成 MFA 和只读写入。锁保护保存、上传、恢复和祖先目录变更。编辑期间不允许另存、重命名或跨文件写入。
- 单个源文件与生成的 PDF 各限 32 MiB。可单独启用隔离的 Gotenberg 转换，按不可变版本缓存，计入资料库配额。基础栈未配置转换器时提供原文件下载。办公文件内的批注和修订归编辑器处理，机器人在 Word 内提出可接受修订的旅程仍须单独接入和验收。

### 4.4 评论锚点

- 文本：`{quote, prefix, suffix, start, end, content_hash}`（W3C 文本引用选择器思路）；内容变化后先按位置与哈希定位，失败则按 `quote + prefix/suffix` 模糊匹配（编辑距离 ≤ 10%），再失败为 `orphaned`（保留引用文本）。
- Yjs 文档同时保存 `seq` 和选区的两个 Yjs 相对位置。端点分别关联首尾字符。服务端在副本上验证两端所属的 Yjs 条目标识。选区内部发生编辑时允许继续讨论，只有当前原文仍与引用一致才允许接受。端点被删后不能用另一处相同文字替代。
- 文本按 Unicode 码点计数，普通文件支持最多 1 MiB 的 UTF-8 文本。变更版本后仅当引用在前后两版都唯一、内容精确相同且至少一侧上下文一致时可写回。历史版本只能查看和讨论。富文本替换限同一文本节点，沿用首字样式。
- PDF：页码 + 文本选区或矩形；表格：单元格区域；办公文档：经 WOPI 内置评论，不由 Mantle 锚定。
- 对选区明确选择 `@bot` 触发 `comment.suggest`。仅用户当前范围内可用的原生机器人可处理当前资料库文本和协同文档。请求包含用户评论、选区和前后各最多 32 个字符。任务没有工具和写入正文的权限。失败、取消和建议回复对用户可见。Word 内置评论与修订旅程 6 依赖 M4-08。

## 5. 权限与安全

- 设备文件访问要求属主或有效共享授权，读取和写回分别判断 `files.read`、`files.write`。共享按路径组件检查并传递目录边界，逐片检查授权。PAT 也需对应操作权限。会话写请求需要 CSRF。
- 直接写回按 m08 的 `files.write` 类别要求逐次确认并记录 `permission.decided`，确认缺失返回 403。沿用既有机器人审批，通用规则引擎由 M5 交付。
- 文件内容、评论和机器人回复均为 `untrusted`。评论接口仅供登录会话，按用户隔离。共享设备目录不共享评论。每次访问重新验证路径和权限。只在用户明确指定机器人时发送选区，不向模型发送设备文件。事件只含编号和版本等元数据。
- 设备接受须传 `X-Mantle-Confirm: files.write`。短事务持久化传输编号、前后摘要、尝试编号和 5 分钟租约，释放连接后传输，最后校验尝试编号并保存状态及收据。重试时若设备已有目标摘要，只确认结果。部分暂存按同一传输编号清理后重试。第三种摘要禁止覆盖。详见[恢复说明](../../development/m4-comments.md#设备写回和恢复)。
- 禁止执行 PDF 自带脚本和笔记本代码。PDF 渲染器运行在 `sandbox="allow-scripts"` 的不透明源 iframe，权限仅供本地渲染代码使用。只经 MessagePort 请求已选文件的范围，Worker 启动失败就终止预览，禁止回退到工作区解析。笔记本 HTML 经标签白名单净化，用 `sandbox=""` 的独立 iframe 显示。两类输出均不加载外部内容。

## 6. 性能

1,000 项列表 < 300 ms、文档首页 < 1 s（局域网）；协同编辑更新往返 < 100 ms（同区域）。

## 7. 测试与验收

- 设备文件服务覆盖显式根目录、排除项、链接逃逸、分页与搜索、跨帧范围读取、共享中途撤销、并发写回和冲突草稿。见[测试方法](../../development/m4-device-files.md#验证)。
- 预览覆盖历史版本、UTF-8 跨页、日志轮换与撤权、表格与笔记本、PDF 中文映射和扫描图、解码限制及隔离失败。见[验证步骤](../../development/m4-file-viewers.md#验证)。
- 对唯一引用做随机编辑属性测试，以完整编辑距离矩阵交叉核对近似匹配。重复引用、端点删除、并发接受、跨租户隔离和单连接设备故障恢复见[验证步骤](../../development/m4-comments.md#验证)。
- Yjs：并发编辑收敛（两个客户端 + 服务器重启）；压缩前后状态一致。
- 旅程 6（m30）。

## 8. 工作项

M4-04 至 M4-08。
