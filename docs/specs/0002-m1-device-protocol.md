# M1 设备协议 v4 核心

状态为待评审。依据[架构运行拓扑](../mantle/architecture.md#3-runtime-topology)、[模块 26](../mantle/design/technical-design.md#module-26-accounts-sessions-and-device-enrollment)与 [API WebSocket 约定](../mantle/design/api-reference.md)。

- 设备通过 WebSocket 和 MessagePack 建立 v4 会话。网关使用双向 TLS 验证设备证书，通过可信代理终止 TLS 时使用设计约定的签名挑战。设备通过已验证身份上报库存和能力，心跳推进在线状态。
- 服务绑定每条连接到登记时的设备和拥有者。库存首次登记、每次启动和每日刷新，变更产生事件。撤销关闭会话并拦截重连。协议版本不兼容与连接过期均要有明确反馈。
- 验收覆盖已登记设备连接、错误身份、无效或撤销证书、身份与库存关联、断线后的状态变化及重连。模拟器验证协议状态流，三台真实设备验证部署后行为。
