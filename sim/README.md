# Mantle 本地模拟器

在项目根目录启动两个独立的模拟服务。服务仅监听回环地址。所有响应都是固定样本或用请求生成的合成内容，可以离线运行。

```powershell
uv run uvicorn sim.provider:app --host 127.0.0.1 --port 8011
uv run uvicorn sim.device:app --host 127.0.0.1 --port 8012
```

## 模型供应商

聊天接口接受 `model`、文本 `messages` 和可选的 `response_format`。响应包含用量和模拟限流响应头，也支持 `json_object`。历史用量和余额使用固定样本。OpenCode Go 配额使用供应商文档公开的响应结构。[OpenCode Go 用量文档](https://opencode.ai/docs/console/go/#usage)

| 方法和路径 | 样本内容 |
| --- | --- |
| `POST /v1/chat/completions` | 合成模型回复和 token 用量 |
| `GET /v1/organization/usage/completions` | 固定的组织用量分桶 |
| `GET /user/balance` | DeepSeek 余额明细 |
| `GET /inference/go/v1/usage` | OpenCode Go 五小时、每周和每月用量窗口 |
| `POST /inference/go/openai/v1/chat/completions` | OpenCode Go 路径下的合成聊天回复 |

## 设备连接

用 WebSocket 连接 `ws://127.0.0.1:8012/device/v4`，按顺序发送以下文本帧。每个帧收到一个 `ack`，其中 `event` 是帧的 `type`，`device_id` 是连接声明的设备 ID。M0 帧供测试连接、心跳和库存交换，设备注册和证书属于 M1。

```jsonl
{"type":"connect","version":4,"device_id":"sim-laptop"}
{"type":"inventory","os":"windows","capabilities":["file.read"]}
{"type":"heartbeat"}
```

## 录制与回放

`FakeModelGateway` 根据请求生成固定响应。`RecordReplayModelGateway` 按规范化请求的 SHA-256 存储成功的响应。测试可读取 `recordings` 快照并用 `RecordReplayModelGateway(recordings=...)` 在后续运行中回放。回放缺少样本时抛出 `RecordingNotFound`。传入带网络能力的网关会启用录制，CI 应传入假网关或已有的合成样本。
