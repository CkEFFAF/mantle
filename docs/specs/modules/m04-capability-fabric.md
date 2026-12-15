# m04 能力网络与设备协议 v4

里程碑：M1（协议、连接、库存、能力广告）、M5（作业与放置接入）、M6（中继、文件服务、代理） · 包：`mantle.fabric`、`packages/mantle-protocol`、`device/` · 依赖：m26（证书、设备表）、m01（事件） · 技术设计：[模块 4](../../mantle/design/technical-design.md#module-4-capability-fabric)、[规格 0002](../0002-m1-device-protocol.md)

## 1. 范围

M6-06 增加可选的 `guest.v1`。仅当设备本地选择按摘要固定的访客镜像和 Docker 时声明。专用的 `guest.job` 和 `guest.finish` 调用都要求操作 ID 与帧内 `run_id` 一致。短作业与连接绑定，禁止通过普通交互命令、离线作业或宿主机执行路径降级。授权、范围和限制见[访客沙箱](../../development/m6-guest-sandbox.md)。

| 版本 | 内容 |
| --- | --- |
| M1 | 协议 v4 帧与会话、设备连接服务、在线状态、库存上报与刷新、能力广告推导、设备 API、设备客户端（登记、连接、库存、服务模式） |
| M5 | `compute.job`、`shell.exec` 能力调用与作业运行记录、取消、对账；[放置引擎接入](../../development/m5-placement.md)（m08） |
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
| S→D | `challenge` | `nonce`（32 字节）、`server_time`，仅签名挑战模式 |
| D→S | `proof` | `signature = Ed25519(nonce ‖ device_id ‖ server_time)` |
| D→S | `inventory` | `full: bool`、`hash`、`data`（类别见 m26 技术设计表）、`excluded: [类别]` |
| D↔S | `ping` / `pong` | `ts` |
| S→D | `renew` | 证书即将到期；D→S 以 `renew_csr`（`csr`）回复，S→D `renewed`（`certificate_pem`） |
| S→D | `revoked` | 随后以关闭码 4401 断开 |
| D↔S | `error` | `code`（与 HTTP `ErrorCode` 同一枚举）、`message` |
| S→D | `invoke`（M5） | `op`、`args`、`run_id`、`lease_epoch` |
| D→S | `result`（M5） | 对应 `invoke` 的 `re`，负载为 `ok`、成功时的可选 `data` 或失败时的 `error` |
| D→S | `progress`（M5） | 对应 `invoke` 的 `re`，负载为 `percent`（0–100）与可选 `message` |
| D→S | `log`（M5） | 对应 `invoke` 的 `re`，负载为 `ts`、`level`（`debug`、`info`、`warning`、`error`）与 `message` |
| S→D | `agent.run` 简报（M3，特性 `brief.v1`） | 需要同时协商 `invoke.v1`、`call.v1` 和设备声明的 `acp`。仅运行时携带租约代次的调用能传 `brief` 和 `fallback_brief`。使用授权目录编译前预检，编译后重新核对目录并消费单次许可，发送前检查连接和有效期。设备核对 ACP 协议版本，按实际加载结果选择一份简报，返回 `resumed`。代理模式由设备本地配置决定。 |
| D→S | `call`（M3，特性 `call.v1`） | 对应正在运行的 `invoke` 的 `re`，负载为 `tool`（如 `memory.recall`）与 `args`；启用 M2、M3 且设备协商 `invoke.v1` 和 `call.v1` 才开放。只接受授权 ACP 运行发出的 `agent.run`，运行租约代次由网关从调用上下文取得。设备、连接与运行都须有效，工具目录与实际调用使用相同校验。返回结果前复核机器人版本，授权变更时丢弃旧结果。`memory.remember` 与机器人版本和运行租约校验在同一事务，提交前重新检查有效期。每个连接最多 8 个并发，调用结束、超时、取消或连接断开时取消未完请求 |
| S→D | `call_result`（M3，特性 `call.v1`） | 对应 `call` 的 `re`，负载为 `ok`、成功时的 `content`（按 UTF-8 编码计不超过 64 KiB，外部内容保留转义和完整定界符）或失败时的 `error` |

关闭码：4400 帧格式错误；4401 身份无效或已撤销；4406 版本不兼容；4408 心跳超时；4409 被同一设备的新连接替换；4429 重连过频。

- `mantle_protocol` 可独立安装，`encode_frame` 和 `decode_frame` 处理一条完整的二进制消息。帧大小最多 1,000,000 字节。映射键使用 UTF-8 文本，拒绝重复键、MessagePack 扩展、非有限浮点值和过深或过大的容器。`args`、结果 `data` 及库存分类内容使用 JSON 类型。
- `id`、`re`、`lease_epoch` 和时间值使用 uint64。时间为 UTC Unix 毫秒，设备与运行标识使用小写规范 UUID 字符串。省略 `re` 表示此帧未引用其他帧。递增顺序和引用是否指向正确请求由连接层校验。
- `hello` 可报告其他版本，`welcome` 使用协商后的 v4。格式有效但没有共同版本时返回 4406。挑战帧提前携带待签时间，以便在欢迎帧之前验证身份。签名材料按 32 字节 nonce、16 字节 UUID、8 字节大端无符号时间顺序拼接，`proof.signature` 是 64 字节二进制。签名与验证属于连接服务。
- 续期请求和撤销通知用空负载。`csr` 和 `certificate_pem` 分别是单个 PEM 请求和证书文本。设备错误码与 HTTP 错误码通过仓库测试保持一致。
- 库存按 `system`、`processor_memory`、`storage`、`accelerators`、`environment`、`browsers`、`agents_models`、`display_power`、`network` 分类。`data` 将类别映射到记录对象，`excluded` 中的类别不出现在 `data`。`hash` 使用小写 SHA-256 十六进制，采集端的库存规范化与求哈希规则在 B-06 实现。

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

设备连接服务运行在 `mantle-server` 进程内，监听 `MANTLE_DEVICE_HOST` 和 `MANTLE_DEVICE_PORT`（默认 8443）。独立的 TLS WebSocket 监听器直接读取经 TLS 校验的客户端证书，使用 `CERT_REQUIRED` 和实例的设备 CA。服务端证书和私钥由 `MANTLE_DEVICE_TLS_CERT` 与 `MANTLE_DEVICE_TLS_KEY` 配置。签名挑战模式（`MANTLE_DEVICE_AUTH=challenge`）在普通 HTTPS 端口 `/device/v4` 上运行，设备在 `hello` 后完成 `challenge/proof`。

签名输入依次为 32 字节 nonce、16 字节设备 UUID、8 字节大端序 UTC Unix 毫秒时间戳。`proof.re` 指向本次挑战。连接使用 25 秒心跳，三个间隔无消息则关闭。同一设备 60 秒内最多建立 8 次连接。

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
- 上报的哈希覆盖合并后的完整库存和排除列表。设备记录、库存和能力广告在同一事务中更新，旧连接无法覆盖新连接的报告。接口按设备属主返回库存和事件。
- M5-02 使用现有帧的 `re` 关联调用、进度和结果。双方协商 `jobs.v1` 且调用带正纪元才能执行 `compute.job`。仅有 CPU 的设备通过协商提供默认询问的计算能力。显式广告中的拒绝和不可用状态优先。`shell.exec` 只接受指定设备的作业。只回传作业进度、退出码、超时与耗时，旧版 F-01 交互命令仍可返回输出。原始参数、标准输出、错误输出均不进入审计。取消沿用 `invoke.cancel`。过期响应只写 `outbox.fenced` 的标识及纪元，持久离线回执归 m12。
- 能力推导（M1 规则）：有 NVIDIA/AMD GPU → `compute.job{gpu, vram_gb, cuda|rocm}`；有 Docker/Podman → 属性 `containers`；有 Slurm → `scheduler.slurm`；总是 → `files.read`、`shell.exec`（策略默认 `ask`）；有桌面会话 → `desktop.view`；检测到适配器目录中的代理 → `agent.acp|agent.cli`（M6 起启用）。设备本地策略只能收紧。
- 撤销与授权变更立即推送到连接服务（进程内回调，多进程时经 `NOTIFY`）。
- 连接记录保存当前连接 ID；替换后，旧连接无法再更新在线状态或续期。跨进程通知由接收进程复查登记和连接状态后处理。
- 续期证书先登记为待启用，设备持新证书或新密钥重新完成认证后，服务器原子替换原凭证和连接。续期响应中断时，原证书在有效期内仍可重连并重试。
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
