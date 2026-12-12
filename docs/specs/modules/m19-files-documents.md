# m19 文件、文档与评论

里程碑：M4 · 包：`mantle.files`（含 `mantle.files.documents`）、设备端 `device/src/mantle_device/files.py`、前端查看器 · 依赖：m04（设备能力）、m24、m12（Yjs 同步）、m11（路径，M6 前仅直连设备） · 技术设计：[模块 19](../../mantle/design/technical-design.md#module-19-files-and-documents)

## 1. 范围

浏览与查看设备和资料库中的文件；协同编辑文档；对文件与文档的选区评论与建议；办公文档集成。

## 2. 数据模型

- **M4-07，迁移号待分配** `comments`：`id`、`owner_*`、`target jsonb`（`{library_item, version}` 或 `{device_id, path, content_hash}` 或 `{document_id}`）、`anchor jsonb`（§4.4）、`thread_root`、`author_kind`、`author_id`、`body`、`kind`（`comment|suggestion`）、`suggestion jsonb`（替换文本）、`status`（`open|resolved|accepted|rejected|orphaned`）、`trust`、时间戳。
- `documents`（0041e，原 0025 已用于用量，评论迁移另行分配）：`id`、`owner_*`、`library_item_id`、`format`（`markdown|richtext`）、`ydoc_state bytea`（压缩的 Yjs 更新合并状态）、`state_vector bytea`、`seq`、`compacted`、`snapshot_seq`、`snapshot_version_id`、`updated_at`。增量更新表 `document_updates`（`document_id`、`seq`、`update bytea`、`author`），定期压缩进 `ydoc_state`。

## 3. 接口

### 3.1 设备文件服务（能力 `files.read`、`files.write`，经设备协议 `invoke`）

| 操作 | 参数 | 返回 |
| --- | --- | --- |
| `files.list` | `path`、`cursor`、`limit≤1000` | 条目（名称、类型、大小、修改时间）、`next_cursor` |
| `files.stat` | `path`、`hash` | 元数据、`version`，按需流式计算普通文件的 SHA-256（`content_hash`） |
| `files.read` | `path`、`offset`、`length`、可选 `version` | 设备返回 ≤512 KiB 的 Base64 数据、文件总长、版本、偏移与 EOF。HTTP 每次最多 4 MiB，多段必须同一版本。 |
| `files.search` | `root`、`query`、`mode`（`name` 文件名 glob 或 `content` 内容正则）、`limit≤200` | 路径和元数据、`truncated`。内容搜索只读取 ≤10 MiB 的 UTF-8 文本。 |
| `files.write` | `path`、`base_hash`、`transfer_id`、`mode`、`offset` 和分块 `data` | 在同一目录暂存，提交时复核原文件 SHA-256，再原子替换。返回新哈希，冲突返回已有错误码 `version_conflict`。 |

M4-04 继续使用 F-05 的显式授权目录。默认无可访问路径，避免升级自动公开整个家目录。`mantle device exclude` 设置文件或子树排除项，客户端配置与暂存文件始终隐藏。拒绝 `..`、符号链接和 Windows 重解析点。排除项约束文件接口，不改变本机命令的操作系统权限。

v4 帧上限为 1,000,000 字节。网关只向协商 `files.v2` 的设备发送新版操作，将 HTTP 数据按 512 KiB 分片，逐片校验偏移和返回内容。已有 F-05 的浏览、上传与跨设备复制继续可用。详见[设备文件使用说明](../../development/m4-device-files.md)。

### 3.2 HTTP

以 `/v1/devices/{id}/files` 为前缀。`GET ?path=&cursor=&limit=` 分页，`GET /stat?path=&hash=true` 返回 SHA-256，`GET /content?path=&offset=&length=&version=` 返回原始字节和 `X-File-Size`、`X-File-Version`，`POST /search` 接收 JSON。`PUT /content?path=&base_hash=` 接收最多 4 MiB 二进制数据，须显式传 `X-Mantle-Confirm: files.write`。

`/v1/documents`（创建、打开）；WebSocket 频道 `document:<id>`（Yjs 同步协议：`sync step1/2`、`update`、`awareness`）；`/v1/comments`（增删改、解决、接受建议）。

## 4. 行为

### 4.1 查看器（M4-05）

文本与代码（语法高亮、大文件按需分页加载）、Markdown（渲染与源码切换）、日志（尾随模式，经设备 `files.read` 轮询或订阅）、PDF（pdf.js）、图片、表格（CSV/TSV、xlsx 只读，虚拟滚动）、Jupyter 笔记本（只读渲染输出）。

资料库预览固定到所选版本。设备预览取得 `files.stat(hash=false)` 的版本，逐次核对返回版本与大小。仅主动跟随设备日志时获取最新版本，每 2 秒重读至多 64 KiB 的尾部，暂停保留已显示内容。超过 64 KiB 的 Markdown 按源码分页，避免跨页语法被误解。表格只显示存储值或公式缓存。具体格式、预览上限和理由见[多格式查看器](../../development/m4-file-viewers.md)。

### 4.2 协同文档（M4-06）

- Markdown 与富文本基于 Yjs（前端 `yjs` + `y-prosemirror`/CodeMirror 绑定）；服务端用 `pycrdt` 合并与持久化。
- 每条更新追加到 `document_updates`；每 200 条或 5 分钟压缩；关闭后生成资料库版本快照。
- 机器人建议和接受操作归 M4-07。直接编辑需要单独授权设计，M4-06 仅允许本人浏览器会话。

M4-06 在个人资料库的当前范围创建独立文件，文档标识等于对应的资料库条目标识。`GET /v1/documents?scope_id=…` 按范围列出，`POST /v1/documents` 创建，`GET /v1/documents/{id}` 打开，`POST /v1/documents/{id}/snapshot` 保存版本。写端点支持幂等键。`documents:<id>` 继续打开旧笔记，协同文档使用 `/d/{id}`。仅本人有效浏览器会话可以编辑或订阅。禁止使用机器人的令牌直接修改正文，建议评论由 M4-07 接入。

`document:<id>` 使用 `/v1/ws` 上的订阅与 `op=document` 帧，`data` 为 Base64 编码的 y-protocols 同步或 awareness 消息。正文只保存在文档表和用户的资料库版本中，在线状态只作瞬时广播。更新按文档顺序追加，首次写入后安排 5 分钟压缩，满 200 条立即压缩。保留乱序更新的原始合并结果，纯删除也须同步。文档状态限制为 384 KiB，防止单个同步消息占满连接队列。离线草稿按用户与文档隔离。退出或关闭后为已提交的改动生成快照，已有同一序号的快照时直接复用。删除资料库条目后拒绝打开和同步，回收站清除时级联删除。资料库禁止通过上传或恢复旧版本覆盖协同文件，避免与在线编辑分叉。

日志达到 2 MiB 也提前压缩。压缩作业只处理本人已有数据，可以合并回收站里的更新，不恢复文件或开放正文。自动保存因对象存储不可用、配额或版本冲突失败时，按属主、文档和序号排队重试。资料库只发布当前 Markdown 正文或符合编辑器结构和标记限制的 ProseMirror JSON。严禁把原始 Yjs 更新、已删除文字或尚未生效的操作放进版本。实现与验证见[协同文档](../../development/m4-collaborative-documents.md)。

### 4.3 办公文档（M4-08）

选型：Collabora Online（WOPI，自托管容器，Compose profile `office`）；Mantle 实现 WOPI 宿主端点（`CheckFileInfo`、`GetFile`、`PutFile`、锁）；访问令牌短期、绑定文件与用户。未部署时 Office 文件只读预览（服务端转换为 PDF，后台作业）。选型结论写入 `docs/development/m4-office-editor.md`。

### 4.4 评论锚点

- 文本：`{quote, prefix, suffix, start, end, content_hash}`（W3C 文本引用选择器思路）；内容变化后先按位置与哈希定位，失败则按 `quote + prefix/suffix` 模糊匹配（编辑距离 ≤ 10%），再失败为 `orphaned`（保留引用文本）。
- Yjs 文档：使用 Yjs 相对位置，天然随编辑移动。
- PDF：页码 + 文本选区或矩形；表格：单元格区域；办公文档：经 WOPI 内置评论，不由 Mantle 锚定。
- 对选区 `@bot` 触发机器人任务，上下文包含选区引用与周围内容；机器人以建议回复（旅程 6）。

## 5. 权限与安全

- 设备文件访问要求属主或有效共享授权，读取和写回分别判断 `files.read`、`files.write`。共享按路径组件检查并传递目录边界，逐片检查授权。PAT 也需对应操作权限。会话写请求需要 CSRF。
- 直接写回按 m08 的 `files.write` 类别要求逐次确认并记录 `permission.decided`，确认缺失返回 403。沿用既有机器人审批，通用规则引擎由 M5 交付。
- 文件内容为 `untrusted`。
- 禁止执行 PDF 自带脚本和笔记本代码。PDF 渲染器运行在 `sandbox="allow-scripts"` 的不透明源 iframe，权限仅供本地渲染代码使用。只经 MessagePort 请求已选文件的范围，Worker 启动失败就终止预览，禁止回退到工作区解析。笔记本 HTML 经标签白名单净化，用 `sandbox=""` 的独立 iframe 显示。两类输出均不加载外部内容。

## 6. 性能

1,000 项列表 < 300 ms、文档首页 < 1 s（局域网）；协同编辑更新往返 < 100 ms（同区域）。

## 7. 测试与验收

- 设备文件服务覆盖显式根目录、排除项、链接逃逸、分页与搜索、跨帧范围读取、共享中途撤销、并发写回和冲突草稿。见[测试方法](../../development/m4-device-files.md#验证)。
- 预览覆盖历史版本、UTF-8 跨页、日志轮换与撤权、表格与笔记本、PDF 中文映射和扫描图、解码限制及隔离失败。见[验证步骤](../../development/m4-file-viewers.md#验证)。
- 锚点：随机编辑序列下的重定位属性测试（未被删除的引用文本必须找到）。
- Yjs：并发编辑收敛（两个客户端 + 服务器重启）；压缩前后状态一致。
- 旅程 6（m30）。

## 8. 工作项

M4-04 至 M4-08。
