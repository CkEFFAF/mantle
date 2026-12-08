# m04 能力网络与设备协议 v4

里程碑：M1（协议、连接、库存、能力广告）、M5（作业与放置接入）、M6（中继、文件服务、代理） · 包：`mantle.fabric`、`packages/mantle-protocol`、`device/` · 依赖：m26（证书、设备表）、m01（事件） · 技术设计：[模块 4](../../mantle/design/technical-design.md#module-4-capability-fabric)、[规格 0002](../0002-m1-device-protocol.md)

## 1. 范围

| 版本 | 内容 |
| --- | --- |
| M1 | 协议 v4 帧与会话、设备连接服务、在线状态、库存上报与刷新、能力广告推导、设备 API、设备客户端（登记、连接、库存、服务模式） |
| M5 | `compute.job`、`shell.exec` 能力调用与作业运行记录、取消、对账；放置引擎接入（m08） |
| M6 | `files.*`（m19）、`agent.*`（m10）、`relay`（m11）、离线 outbox（m12）、传输（m23） |

## 2. 数据模型

M1 表见 m26 §2.2（`devices`、`device_enrollment_tokens`、`capability_ads`）。`capability_ads`：`(device_id, owner_*, capability, version int, attributes jsonb, policy jsonb, health text ok|degraded|unavailable, updated_at)`，主键 `(device_id, capability)`。

## 3. 接口

### 3.1 协议 v4（`packages/mantle-protocol`）

- 传输：WebSocket（`wss://<host>:<device_port>/device/v4`），二进制消息，MessagePack 编码。
- 帧：`{"t": <type>, "id": <uint，发送方递增>, "re": <回复的帧 id，可选>, "p": <payload>}`。
- 定义为 Pydantic 模型（共用于服务端、模拟器、设备客户端），带往返属性测试。

| 方向 | `t` | 负载 |
| --- | --- | --- |
| D→S | `hello` | `versions: [4]`、`features: [...]`、`client_version`、`device_id` |
| S→D | `welcome` | `version`、`features`（交集）、`heartbeat_s`（默认 25）、`server_time` |
| S→D | `challenge` | `nonce`（32 字节），仅签名挑战模式 |
| D→S | `proof` | `signature = Ed25519(nonce ‖ device_id ‖ server_time)` |
| D→S | `inventory` | `full: bool`、`hash`、`data`（类别见 m26 技术设计表）、`excluded: [类别]` |
| D↔S | `ping` / `pong` | `ts` |
| S→D | `renew` | 证书即将到期；D→S 以 `renew_csr`（`csr`）回复，S→D `renewed`（`certificate_pem`） |
| S→D | `revoked` | 随后以关闭码 4401 断开 |
| D↔S | `error` | `code`（与 HTTP `ErrorCode` 同一枚举）、`message` |
| S→D | `invoke`（M5） | `op`、`args`、`run_id`、`lease_epoch` |
| D→S | `result` / `progress` / `log`（M5） | 对应 `invoke` 的 `re` |

关闭码：4400 帧格式错误；4401 身份无效或已撤销；4406 版本不兼容；4408 心跳超时；4409 被同一设备的新连接替换；4429 重连过频。

### 3.2 服务端（`mantle.fabric`）

```python
class DeviceRegistry(Protocol):               # substrate/devices_protocol.py
    async def get(self, ctx, device_id) -> Device | None
    async def list(self, ctx, *, include_shared: bool) -> list[Device]
    async def set_status(self, device_id, status, at) -> None     # 连接服务调用，无租户上下文，经 SECURITY DEFINER 函数
    async def store_inventory(self, device_id, inventory, hash, at) -> None
    async def replace_capabilities(self, device_id, ads: list[CapabilityAd]) -> None

class ConnectionHub(Protocol):                 # mantle.fabric.hub
    async def send(self, device_id, frame) -> None
    def is_online(self, device_id) -> bool
    async def disconnect(self, device_id, code: int) -> None
```

设备连接服务运行在 `mantle-server` 进程内，监听 `MANTLE_DEVICE_PORT`（默认 8443），uvicorn 的独立 `Server` 实例，`ssl_cert_reqs=CERT_REQUIRED`，CA 为设备 CA。签名挑战模式（`MANTLE_DEVICE_AUTH=challenge`）在普通 HTTPS 端口 `/device/v4` 上运行，设备在 `hello` 后完成 `challenge/proof`。

### 3.3 HTTP

`GET /v1/devices`（自有 + 共享，共享的带 `shared_by` 与授权摘要）、`GET /v1/devices/{id}`、`GET /v1/devices/{id}/inventory`、`GET /v1/devices/{id}/capabilities`、`GET /v1/devices/{id}/events`、`PATCH /v1/devices/{id}`（名称、标签）。

### 3.4 设备客户端 CLI（`device/`，包名 `mantle-device`，命令 `mantle`）

| 命令 | 行为 |
| --- | --- |
| `mantle device enroll --server URL --token T [--name N] [--exclude 类别,...] [--yes]` | 生成密钥（系统密钥库，后备 0600 文件），采集并显示库存，确认后提交，保存证书与服务器信息到 `~/.config/mantle/` |
| `mantle device status` | 显示登记信息、证书到期、连接状态 |
| `mantle device inventory [--json]` | 本地采集预览 |
| `mantle device run` | 前台运行连接：指数退避重连（1 s 起，最长 60 s，加抖动）、心跳、库存刷新（启动时与每 24 小时）、证书续期 |
| `mantle device forget` | 删除本地凭证（不通知服务器；撤销在服务器端做） |

提供 systemd user unit、launchd plist、Windows 计划任务示例（`device/packaging/`）。设备客户端**不得**导入 `mantle`（服务端），只依赖 `mantle-protocol`（import-linter 契约）。

## 4. 行为

- 握手：TLS 校验客户端证书 → 证书序列号对应的设备存在且未撤销、未过期 → `hello` 版本协商（无交集 → 4406）→ `welcome`。同一设备新连接到来时旧连接以 4409 关闭。
- 在线状态：收到 `welcome` 后 `online`；连续 3 次心跳间隔没有任何帧 → `offline`（4408）；状态变化写 `device.online`/`device.offline` 事件并推送 `devices` 频道。
- 库存：完整上报时整体替换；差量上报按类别替换；哈希相同则只更新时间戳；变化写 `device.inventory_changed`。
- 能力推导（M1 规则）：有 NVIDIA/AMD GPU → `compute.job{gpu, vram_gb, cuda|rocm}`；有 Docker/Podman → 属性 `containers`；有 Slurm → `scheduler.slurm`；总是 → `files.read`、`shell.exec`（策略默认 `ask`）；有桌面会话 → `desktop.view`；检测到适配器目录中的代理 → `agent.acp|agent.cli`（M6 起启用）。设备本地策略只能收紧。
- 撤销与授权变更立即推送到连接服务（进程内回调，多进程时经 `NOTIFY`）。
- 永不在服务器进程执行设备任务。

## 5. 权限与安全

- 设备只凭证书身份；证书只在登记与续期时签发。
- 库存中不采集文件列表、浏览历史、个人文档；用户可排除类别，排除列表随上报保存。
- 访客只能看到被授权设备的 `device.view` 范围（名称、状态、能力摘要），看不到库存细节，除非授权包含 `device.manage`。
- 帧大小上限 1 MB（大数据走传输服务 m23）。

## 6. 性能

设备客户端空闲 < 50 MB 内存、< 1% CPU；服务器维持 1,000 个设备连接，心跳处理不丢失；握手 p95 < 200 ms（局域网）。

## 7. 测试与验收

- 协议：每种帧的往返属性测试；非法帧 4400；版本协商；关闭码。
- 连接服务：有效证书、错误 CA、过期、已撤销、同设备双连接、心跳超时、撤销后断开与重连拒绝。
- 库存：三平台采集函数用夹具输出测试（`device/tests/fixtures/`）；差量与完整上报；排除类别。
- 能力推导规则表驱动测试。
- 模拟器：升级为协议参考实现，1,000 个模拟设备基准（B-09）。
- 真机：Linux（带 NVIDIA GPU）、macOS、Windows 各一台登记并在线 24 小时（B-10），结果写入 `docs/development/m1-device-lab.md`。

## 8. 工作项

B-01、B-05、B-06、B-08、B-09、B-10；M5-02；M6 各项。
