# m23 文件传输服务

里程碑：M6 · 包：`mantle.transfer`、设备端 `device/mantle_device/transfer.py` · 依赖：m04、m11（路径）、m24（服务器端存储） · 技术设计：[模块 23](../../mantle/design/technical-design.md#module-23-file-transfer-between-bots)

## 1. 范围

在设备之间、设备与服务器之间移动大文件（数据集、检查点、结果）：分块、校验、断点续传，优先局域网直连，必要时经服务器或中继。

## 2. 数据模型（迁移 0049、0050b）

| 表 | 关键列 |
| --- | --- |
| `transfers` | `id`、`owner_*`、`source jsonb`（设备与路径或资料库项）、`dest jsonb`、`size`、`chunk_size`（默认 8 MB）、`manifest_sha256`、`status`（`pending|negotiating|running|paused|verifying|done|failed|cancelled`）、`route`（`direct_lan|direct_overlay|via_server|via_relay`（`direct_overlay` 自 0101））、`bytes_done`、`error_code`、`run_id`、时间戳 |
| `transfer_chunks` | `transfer_id`、`owner_id`、`index`、`sha256`、`verified_at`（只记录已验证块，用于续传） |

## 3. 接口

HTTP：`POST /v1/transfers`、`GET /v1/transfers/{id}`、`POST /v1/transfers/{id}/pause|resume|cancel`。设备协议操作：`transfer.offer`（清单）、`transfer.accept`（缺失块列表）、`transfer.endpoint`（直连地址与一次性令牌）、`transfer.progress`、`transfer.complete`。

后台进度使用详细设计 §6.1 的 `transfers` 频道。为避免按块复制持久事件，使用[易失更新提示](../../development/m6-transfer-service.md#实时进度)，按已提交的传输状态重读最近 100 条。仅当前所有者的浏览器会话可订阅，个人访问令牌及其他用户不能接收该用户的更新。设备帧与浏览器提示分别处理。

## 4. 行为

1. 源端计算清单（块大小与每块 SHA-256，整体哈希为清单的哈希）；大文件边读边算，进度可见。
2. 路由协商：同一局域网（双方报告的子网与可达性探测成功）→ 目标设备开启临时 HTTPS 端点（自签证书，指纹经服务器下发给源端，令牌一次性、绑定传输 id），源端直接推送；否则经服务器中转（服务器流式转发，不落盘，除非目标是资料库）；目标只能经中继到达时走中继路径（m11）。
3. 每块写入临时文件对应偏移并校验；已验证块记录在 `transfer_chunks`，中断后只请求缺失块。
4. 全部完成后校验整体哈希，原子重命名到目标路径（目标已存在时按 `on_conflict: fail|rename|overwrite` 处理，`overwrite` 需要 `files.write` 判定）。
5. 并发：每设备同时最多 3 个传输；块并行度 4。

## 5. 权限与安全

- 源与目标都需要相应的文件读写授权；跨用户传输（访客从共享设备取结果）只能在授权路径内。
- 直连端点只接受该传输令牌，传输结束立即关闭；不监听除报告子网外的接口。
- 服务器中转时不记录内容。

## 6. 性能

局域网直传 ≥ 链路速度 90%；续传不重发已验证块（m29）。

## 7. 测试与验收

- Toxiproxy：中途断开、限速、丢包后续传；块损坏检测与重传。
- 路由选择：同网、不同网、仅中继三种拓扑。
- 1 GB 文件局域网基准（每周）。

### 7.1 分阶段兼容

F-05 兼容入口支持跨设备目录复制。为了防止目录别名覆盖未读源文件，同设备目录复制一律拒绝。拒绝在旧设备无法预检散列时覆盖已有文件。提交回执丢失后优先核验落盘内容，不可确认时返回冲突。旧客户端首次写入可能无法核验，不能报告为已验证。详见[首版约束](../../development/m6-verified-copies.md)。

设备到资料库的首条路径复用 M4 已有授权与上传会话。浏览器前台从自有设备发起带版本的并发范围读取，每批不超过 4 个 2 MiB 请求，组合成一个 8 MiB 上传分块。目标固定为个人资料库根目录的新条目，绑定源 SHA-256。恢复时只跳过服务器已确认且绑定同一整文件摘要的部分，发布前服务端仍复核所有字节。设备端继续验证目录授权。详见[操作与中断恢复](../../development/m6-transfer-service.md#保存到个人资料库)。目标为资料库的后台任务仍需追加设计与迁移。

反向传输使用 `POST /v1/transfers/from-library`。迁移 `0050b` 保留 `0049` 的设备来源，新增互斥的条目与版本来源。`source_device` 为空时，必须通过 `owner_id`、`source_item`、`source_version` 绑定同一用户的 `file_versions`，且只允许 `fail` 和 `rename`。目标设备外键、行级隔离和三任务限额沿用原规则。永久清除对应版本会级联删除该来源的任务和回执。仅浏览器会话可按个人范围创建任务，须提交 CSRF 令牌并确认 `files.write`。为防止内容变更后继续写出旧文件，入队、恢复与每次下发写入前均检查条目可见且版本仍为当前版本。按 m15 保持设备间原有接口与响应结构。`GET /v1/features` 声明 `library_transfers` 后才使用新增的 `GET /v1/transfers/queue/recent` 获取混合队列，资料库来源的查询与控制路径单独使用 `/v1/transfers/from-library/{id}` 前缀。退回 `0050a` 时如有资料库任务，保留原表扩展列并追加限制性行级策略隔离任务与回执，再升级时解除限制。详见[操作与恢复](../../development/m6-transfer-service.md#从个人资料库发送到设备)。

后台单文件传输提供 `fail`、`rename`、`overwrite`。默认拒绝覆盖。`rename` 在容量校验通过并入队后、传输首块前向经过授权的目标设备查询原名和最多 32 个同目录候选名，整体限时 10 秒。只认明确的不存在响应，权限拒绝标为失败，离线和超时暂停等待恢复。最后一个扩展名前附加 ` (n)`，无扩展名的隐藏文件直接追加序号。实际路径随传输记录持久化，续传与校验固定使用该路径。最后仍按禁止覆盖模式原子提交。候选路径若被并发占用则保留现有文件并报告冲突，避免更改已确认的目标或重放不确定的写入。

后台传输以当前设备帧上限为准，每块 512 KiB，持续核对整文件和每个已落盘块。目标必须声明 transfer.v1。优先提供可复查并可暂停的服务器流式中转，已有文件默认拒绝替换。迁移与详细设计编号一致，见[已实现范围和后续验收](../../development/m6-transfer-service.md)。

### 7.2 设备直传（0101，客户端 0.2.0）

两端都声明 `transfer.direct.v1` 时，`POST /v1/transfers` 和机器人的 `device.copy` 先尝试直传，不满 4 MiB 的文件直接走中转。文件内容不经过服务器。

1. 协商：服务器先让目标设备执行 `transfer.open`。目标只在自己的私有 IPv4 地址上各开一个临时 TLS 1.3 端口（跳过容器、虚拟机等虚拟网卡），返回地址、证书指纹和一次性令牌。30 秒无人连接即关闭。
2. 连接：服务器让源设备执行 `transfer.dial`。源同时试所有地址，核对证书指纹后才发令牌，按「同一子网 → 其他私网地址 → ZeroTier / Tailscale」选用，限时 4 秒。都连不上时换成源监听、目标来连，处理 Windows 防火墙拦截入站的情况。
3. 传输：监听方执行 `transfer.serve`。接收方写入与中转相同的暂存文件，落盘后每约 28 MB 或 1 秒上报一批 512 KiB 分块的 SHA-256，服务器记入 `transfer_chunks`。最后仍由 `files.write` 的 `commit` 核对整文件摘要并原子安装。
4. 中断：重新协商并从已确认的位置继续。接收方多写的未确认部分用 `files.write` 的 `rewind` 截掉。两次没有进展，或两端互相连不上，剩余部分经服务器中转。
5. 上限：直传 64 GiB，中转仍为 1 GiB。超过 1 GiB 且无法直传时失败，错误码 `direct_required`，网络恢复后可继续。
6. 权限：每次读写都重新检查设备上的开放目录与授权目录，和中转一致。拒绝公网、回环和链路本地地址。

每次传输实际走的路线记在 `route`，Studio 设备抽屉的「文件」页和独立 Web 的传输列表都会显示。尚未覆盖：IPv6、资料库与设备之间直传、经 SSH 跳板的设备直传、真实千兆局域网的 1 GB 基准。

## 8. 工作项

M6-05。
