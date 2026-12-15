# m12 离线与同步

里程碑：M4（文档协同的 Yjs 同步）、M6（设备离线：本地缓存、outbox、纪元围栏） · 包：`mantle.sync`、设备端 `device/mantle_device/outbox.py` · 依赖：m01、m04、m08（租约）、m19 · 技术设计：[模块 12](../../mantle/design/technical-design.md#module-12-offline-and-sync)

## 1. 范围

设备会断网、休眠、换网络。设备上运行中的作业要在离线期间继续，并在恢复连接后可靠地把结果交回，不重复、不覆盖更新的状态。服务器是唯一权威；没有多主同步。

## 2. 数据模型（迁移 0050）

实施说明见[离线作业回执](../../development/m6-device-sync.md)。本阶段先开放 `run.progress`、`run.result`。每项必须携带 `run_id` 和服务器签发的 `dispatch_id`，校验设备、步骤与纪元。缓存限于派发状态，其他写入和业务数据缓存仍为设计目标。采用迟到结果只追加用户事件与采用时间，保留原任务历史。

| 表 | 关键列 |
| --- | --- |
| `sync_epochs` | `owner_*`、`resource`（`run:<id>`、`document:<id>` 等）、`epoch int`、`holder_device`、`updated_at` |
| `device_outbox_receipts` | `owner_id`、`device_id`、`seq bigint`、`received_at`、`result`（`applied|duplicate|fenced|rejected`）；主键 `(device_id, seq)` |

设备端：SQLite（`~/.local/share/mantle/device.db`）中的 `outbox(seq, kind, payload, epoch, created_at, attempts)` 与 `cache(key, value, etag, expires_at)`。

## 3. 接口

设备协议帧（v4 扩展特性 `outbox`）：D→S `outbox.batch {items: [{seq, kind, epoch, payload}]}`；S→D `outbox.ack {results: [{seq, result, error_code?}]}`。`kind`：`run.progress`、`run.result`、`run.log_chunk`、`record.put`、`file.written`、`usage.report`。

## 4. 行为

- **写入**：设备上的作业产生的状态更新全部先写本地 outbox（事务），在线时立即发送，离线时累积（上限 1 GB 或 100 万条，超出时日志块按最旧丢弃并记录丢弃计数，结果与记录永不丢弃）。
- **发送**：按 `seq` 顺序分批（≤ 256 条或 1 MB）；服务器对每条：`(device_id, seq)` 已存在 → `duplicate`；`epoch` 小于资源当前纪元 → `fenced`（该设备已失去租约，结果作为“孤儿结果”保存供用户查看，不改变任务状态）；否则应用并记录回执。设备收到 ack 后删除。
- **纪元围栏**：租约过期重新放置时纪元 +1（m08 §4.2）；原设备恢复后的写入被围栏；用户可在任务页对孤儿结果选择“采用”（作为新的用户动作，生成新事件）。
- **缓存**：设备缓存它运行作业所需的只读数据（任务描述、记录、文件引用），带 `etag`；离线时使用缓存，恢复后校验。
- **文档**　[M4-06](../../development/m4-collaborative-documents.md) 使用 Yjs 状态向量在 `/v1/ws` 交换差量。在线鉴权并打开文档后，允许在连接中断时编辑。IndexedDB 按登录用户和文档标识分开存储。会话失效或权限撤销后界面隐藏正文，保留离线草稿。重新打开须通过服务端元数据校验。浏览器存储不可用时提示用户保持在线。只有服务端确认更新后才显示已同步。该路径独立于设备 outbox。
- **时钟**：设备时间戳只作参考；服务器以接收时间排序，并保存设备时间用于显示。

## 5. 权限与安全

outbox 项以设备身份提交，服务器按设备当前授权检查（授权在离线期间被撤销 → `rejected`）。

## 6. 性能

恢复连接后 1 万条 outbox 在 30 s 内上报完成（局域网）。[本机回放基准](../../development/m6-device-sync.md#一万条回执的本机基准)使用同一时间预算单独跟踪 SQLite、v4 帧和数据库处理时间。局域网另行计入设备认证、重连和网络传输。

## 7. 测试与验收

- 故障注入：作业运行中断网 → 继续运行 → 恢复后结果到达且只应用一次；断网期间租约过期并在另一设备重跑 → 原设备结果被围栏。
- 重复发送、乱序 ack、设备在 ack 前崩溃（重发后为 `duplicate`）。
- 不变量（m30 §5）：没有作业被启动两次；没有部分写入。

## 8. 工作项

M4-06（文档部分）、M6-04。
