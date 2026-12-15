# m11 私有网络、中继与代理视图

里程碑：M6 · 包：`mantle.fabric.paths`、设备端 `device/mantle_device/relay.py` · 依赖：m04、m23、m26 · 技术设计：[模块 11](../../mantle/design/technical-design.md#module-11-private-networks-and-relays)

## 1. 范围

很多计算资源（实验室 GPU 服务器、集群节点）不能直接访问 Mantle 服务器，只能经某台已登记设备（跳板）到达。本模块建立设备图，让服务器经中继与这些机器通信，并把其上的 Web 服务（TensorBoard、Jupyter）安全地呈现给用户。

## 2. 数据模型（迁移 0047）

| 表 | 关键列 |
| --- | --- |
| `device_links` | `id`、`owner_*`、`from_device`、`to_device`（可为空：尚未登记的目标）、`kind`（`lan|ssh|relay`）、`target jsonb`（主机、端口、SSH 配置别名，**不含凭证**）、`status`、`rtt_ms`、`bandwidth_mbps`、`last_probe_at` |

被中继的设备（如 GPU2）仍以普通方式登记，拥有自己的证书与身份；只是其传输连接经跳板设备隧道。

## 3. 接口与行为

### 3.1 加入经中继的设备（旅程 1 后半）

1. 用户在跳板设备（工作站）详情页选择“经此设备添加”，填写 SSH 主机别名（来自跳板的 `~/.ssh/config`）。
2. 跳板设备客户端用本机 SSH 配置与密钥（Mantle 不接触）连接目标，上传设备客户端（或检测已安装），以登记令牌在目标上执行 `mantle device enroll --via <跳板 device_id>`。
3. 目标设备的连接：目标 → 跳板（经 SSH 转发的本地端口）→ 服务器；协议帧内容端到端由目标的 mTLS 会话保护（跳板只转发 TLS 字节，看不到内容）。

### 3.2 路径选择

- 设备图：节点为设备与服务器，边为 `device_links` 与直连。
- 路径代价 = Σ RTT + 传输量 / 瓶颈带宽；放置（m08）与传输（m23）调用 `best_path(a, b)`。
- 探测：每 5 分钟（有活动时每分钟）测量 RTT，传输时被动更新带宽。

### 3.3 代理视图（M6-07）

- `GET /v1/devices/{id}/proxy/{port}/...`：服务器经设备连接（必要时多跳）转发 HTTP 与 WebSocket 到目标设备的 `localhost:<port>`。
- 只允许设备本地策略中登记的端口（如 6006、8888），每个代理会话签发短期令牌（10 分钟，绑定用户、设备、端口），通过独立子路径 Cookie 携带。
- 代理响应在沙箱化 iframe 中显示，`Content-Security-Policy: sandbox allow-scripts allow-forms`，独立源（`proxy.<host>` 子域，配置 `MANTLE_PROXY_ORIGIN`）防止与主站共享 Cookie。

### 3.4 首版部署约束（M6-07）

主站不放开外源框架，使用独立主机名的新标签页。服务端在响应上设置 sandbox，并允许同源脚本请求携带路径 Cookie。此源仅用于属主信任的本机服务，多个视图共享源，禁止注册服务工作线程。链接和会话 Cookie 使用两种签名域，拒绝跨源写入、无有效登录或端口不符的调用。WebSocket 额外校验 Origin 与协商能力，按 [操作说明](../../development/m6-proxy-views.md) 限流并检查登录状态。访客接入前必须隔离不同信任域。

## 4. 行为

接口与行为在 §3 中按流程合并叙述。

## 5. 权限与安全

- SSH 凭证永不离开跳板设备。
- 跳板只转发加密字节；目标身份由其自身证书验证，跳板无法冒充。
- 撤销跳板不撤销目标，但目标随之离线并显示“路径不可用”。
- 代理视图需要设备 `device.proxy` 权限（属主默认有；访客需显式授予）。

## 6. 性能

多跳增加延迟 < 5 ms/跳（局域网）；代理视图 TensorBoard 首屏 < 2 s。

## 7. 测试与验收

- Compose `chaos` profile：三设备拓扑（服务器不可直达目标），模拟器跳板转发；断开跳板后的重连。
- 路径选择单元测试；端口白名单与令牌过期；代理源隔离（主站 Cookie 不发送到代理源）。
- 设备实验室：真实工作站 → GPU 服务器经 SSH 登记并运行作业。

## 8. 工作项

M6-03、M6-07。
