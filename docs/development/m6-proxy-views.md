# M6-07 代理视图

在设备上运行的 TensorBoard、Jupyter 等网页服务，可以从 Mantle 在浏览器中打开，无需开放端口或建立隧道。本项实现 [m11 §3.3](../specs/modules/m11-private-networks.md)，覆盖 HTTP 和 WebSocket，不需要新迁移，数据库为 `0046`。

## 部署与使用

1. 为代理视图准备一个独立主机名，例如 `proxy.mantle.example`，与 `MANTLE_PUBLIC_URL` 和 `MANTLE_OFFICE_URL` 的主机名都不同，并让它指向同一网关。设置 `MANTLE_PROXY_ORIGIN=https://proxy.mantle.example`。未设置时，打开视图返回 409 `proxy_disabled`。
2. 在设备上允许端口：`mantle device proxy allow 6006`（`disallow` 取消，`list` 列出）。
3. 在设备页面的「打开本机网页服务」中输入端口，页面会在新标签页打开该服务。

## 行为

- `POST /v1/devices/{id}/proxy-sessions` 以 `{"port": 6006}` 调用，需要浏览器会话。设备不属于本人时返回 404，离线时返回 503，设备客户端过旧（没有 `proxy.v1`）时返回 409 `device_unsupported`。成功时返回代理源上的链接和过期时间。
- 链接中的能力令牌有效 10 分钟，以 HMAC 密钥环签名，绑定用户、设备、端口和发起的登录会话。首次请求把它换成只在该视图路径（`/v1/devices/{id}/proxy/{port}/`）有效的 `HttpOnly`、`Secure`、`SameSite=Lax` Cookie，并重定向到不带令牌的地址。之后每次请求重新核对登录会话（登出、会话撤销或缺少必需的 MFA 时立即失效）、设备归属和在线状态；剩余不足 8 分钟时续期，因此闲置 10 分钟后视图失效。
- 请求经设备连接到达设备的 `127.0.0.1:PORT`（`proxy.http`），只能使用设备本地允许的端口。转发的请求去掉逐跳头、`X-Forwarded-*`、`Forwarded`、`X-Real-IP` 以及 Mantle 的 Cookie；请求体不超过 512 KiB。超过一个帧（512 KiB）的响应留在设备上 2 分钟，由网关用 `proxy.read` 分块读取并流式返回；单个响应不超过 64 MiB。
- 响应去掉服务自带的 CSP、`X-Frame-Options`、HSTS 和跨源许可头，加上 `Content-Security-Policy: sandbox …; frame-ancestors 'self'`、`Referrer-Policy: no-referrer`、`X-Content-Type-Options: nosniff`。服务设置的 Cookie 去掉 `Domain`，`Path` 改为该视图路径；与 Mantle Cookie 同名的 Cookie 被丢弃。
- 主机名隔离：代理主机名只提供代理视图，其余路径一律 404；代理视图路径在其他主机名上一律 404，因此即使拿到链接，实例源也不会呈现设备页面。

## 与规格的偏离

- 视图在新标签页打开，而不是嵌入 iframe。实例页面的 CSP 只允许同源框架；新标签页不需要放宽它。
- m11 要求 `sandbox allow-scripts allow-forms`。此处加上 `allow-same-origin` 等：没有它，页面的请求成为不透明源，带不上视图 Cookie，TensorBoard 无法加载数据。隔离由独立主机名提供，主站 Cookie 不会发送到代理源。同一用户的多个视图共用代理源，彼此可访问；它们都属于同一属主。
- WebSocket 需要双方协商 `proxy.ws.v1`。客户端只连接允许的回环端口，拒绝跳转，支持 Jupyter 内核子协议和文本、二进制帧。单条消息上限 512 KiB，每设备最多 16 个连接。对于支持路径前缀的服务，先执行 `mantle device proxy allow 8888 --mounted`，再将 Jupyter 的 `ServerApp.base_url` 配置为 `/v1/devices/<设备 UUID>/proxy/8888/`。HTTP 和 WebSocket 都会保留此前缀。未设置 `--mounted` 时转发至本机根路径。到期时需重新连接。

## 验证

- [设备测试](../../device/tests/test_proxy.py)：端口白名单、头部过滤与 Host 改写、分块读取、POST、畸形请求、端口无服务。
- [单元测试](../../tests/unit/test_device_proxy.py)：能力令牌的设备、端口、时效与密钥轮换，篡改与错误密钥，主机名隔离中间件，头部与 Cookie 过滤，配置校验。
- [集成测试](../../tests/integration/test_device_proxy_http.py)：未登录、离线、他人设备、端口校验、实例源拒绝视图、无 Cookie、Cookie 交换与重定向、页面与安全头、大响应分块、端口绑定、登出后失效。

## 后续

真实 Jupyter 与 TensorBoard 首屏计时、经中继的多跳设备（M6-03）、访客的 `device.proxy` 权限（M6-06）。
