# m17 插件 SDK 与开发工具

里程碑：M7 · 位置：`packages/mantle-plugin-sdk`（Python）、`clients/plugin-sdk`（TypeScript） · 依赖：m05、m06 · 技术设计：[模块 17](../../mantle/design/technical-design.md#module-17-plugin-sdk-and-trust)

## 1. 范围

让第三方（以及 Mantle 自己的首方插件）以类型安全的方式编写插件、面板与外部集成。

## 2. Python SDK

[Python SDK 与离线命令](../../development/m7-python-plugin-sdk.md)已覆盖声明、构建、内存测试和开发包。可运行示例见[hello](../../../examples/plugins/hello/hello.py)。

```python
from mantle_plugin import Context, Plugin, on_event, record_schema, tool
from pydantic import BaseModel


@record_schema("greeting", version=1)
class Greeting(BaseModel):
    text: str


@tool("hello.greet", action_class="record.write")
async def greet(ctx: Context, name: str) -> str:
    await ctx.records.put("greeting", "latest", {"text": name})
    return name


@on_event("run.ended")
async def finished(ctx: Context, event: dict[str, str]) -> None:
    await ctx.storage.put("last_run", event["id"])


plugin = Plugin(Greeting, greet, finished)
```

- 为避免不同插件的声明混在一起，每个入口显式列出所用贡献。构建器只检查单个 Python 模块中的直接声明与宿主调用，不导入插件。权限检查保留运行时责任。
- `Context` 提供类型化的异步客户端。`mantle_plugin.testing.FakeHost` 提供独立存储和可断言的调用记录。开发阶段把只读记忆检索和通知分别映射到工具权限 `memory.recall` 和 `notify`，不自动授予任何宿主权限。

## 3. TypeScript SDK

- [`@mantle/sdk`](../../../clients/plugin-sdk/README.md) 与 Web 使用同一网关契约生成。首批提供 20 个已核对个人令牌权限的 JSON 操作。构建时仅导出明确列出的路由、传递引用的模型和 Bearer 认证定义，防止把浏览器专用接口当作令牌接口。两项创建要求调用方显式传入幂等键。默认不自动重试、不发送 Cookie、不跟随重定向。二进制接口与完整公开契约仍待收口。
- `@mantle/panel-sdk`（M7-02，沿用 [M4-02 首方面板](../../development/m4-panel-sdk.md)的范围、参数和主题语义）：面板侧桥接（`usePanelParams`、`useRecords(kind, query)`、`invokeTool`、`openRef`、`theme` 令牌），以及 React 组件的少量基础样式。

## 4. 开发工具

| 命令 | 作用 |
| --- | --- |
| `mantle-plugin check [path] [--server-version VERSION] [--previous PATH]` | M7-01 已实现[离线清单校验与权限比较](../../development/m7-plugin-manifest.md) |
| `mantle-plugin new <id> [--panel]` | 已实现 Python 项目和可选静态面板模板 |
| `mantle-plugin build [project] [--check]` | 已实现静态生成和核对清单 |
| `mantle-plugin dev --server URL --token PAT` | 待实现。本地运行宿主并以开发模式安装到个人实例（热重载，仅安装者可见） |
| `mantle-plugin test` | 已实现。单独进程运行受信任的本地 unittest 用例 |
| `mantle-plugin pack`、`verify` | 已实现 `.mpk` 开发格式 v1，支持显式未签名开发模式或 Ed25519 签名和发布者指纹核对 |

## 5. 兼容性

- SDK 遵循语义化版本；清单 `mantle` 字段声明兼容的服务器版本，宿主拒绝不兼容插件。
- 宿主 API 版本化（`/plugin-api/v1`）；废弃字段保留至少一个次版本并在开发模式输出警告。

## 6. 安全

签名包的公钥在安装时显示指纹；未签名包只能以开发模式安装。

## 7. 测试与验收

SDK 自身单元测试；示例插件（`examples/plugins/hello`）在 CI 中构建、打包、安装到 Compose 栈并调用工具；Experiments 与 Papers 插件使用 SDK 构建。

## 8. 工作项

M7-02。
