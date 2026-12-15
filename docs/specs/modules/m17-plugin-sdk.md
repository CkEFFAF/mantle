# m17 插件 SDK 与开发工具

里程碑：M7 · 位置：`packages/mantle-plugin-sdk`（Python）、`clients/plugin-sdk`（TypeScript） · 依赖：m05、m06 · 技术设计：[模块 17](../../mantle/design/technical-design.md#module-17-plugin-sdk-and-trust)

## 1. 范围

让第三方（以及 Mantle 自己的首方插件）以类型安全的方式编写插件、面板与外部集成。

## 2. Python SDK

```python
from mantle_plugin import Plugin, tool, record_schema, on_event, Context

plugin = Plugin()


@record_schema("experiment", version=1)
class Experiment(BaseModel):
    name: str
    status: Literal["planned", "running", "done"]
    metrics: dict[str, float] = {}


@tool("experiments.log_metric", action_class="record.write")
async def log_metric(ctx: Context, experiment_id: str, name: str, value: float) -> None: ...


@on_event("run.ended")
async def on_run_ended(ctx: Context, event) -> None: ...
```

- `Context` 提供宿主 API（m05 §3.2）的类型化客户端；所有调用异步。
- 生成清单：`mantle-plugin build` 从装饰器收集贡献生成 `mantle-plugin.toml` 的 `contributes` 部分并校验权限声明覆盖实际使用。
- 测试工具：`mantle_plugin.testing.FakeHost`（内存实现宿主 API，可断言调用），无需运行服务器。

## 3. TypeScript SDK

- `@mantle/sdk`：OpenAPI 生成的公开 API 客户端（与 Web 客户端同源生成），用于外部集成与脚本；个人访问令牌认证。
- `@mantle/panel-sdk`（M7-02，沿用 [M4-02 首方面板](../../development/m4-panel-sdk.md)的范围、参数和主题语义）：面板侧桥接（`usePanelParams`、`useRecords(kind, query)`、`invokeTool`、`openRef`、`theme` 令牌），以及 React 组件的少量基础样式。

## 4. 开发工具

| 命令 | 作用 |
| --- | --- |
| `mantle-plugin check [path] [--server-version VERSION] [--previous PATH]` | M7-01 已实现[离线清单校验与权限比较](../../development/m7-plugin-manifest.md)。其余命令属于后续 SDK 计划 |
| `mantle-plugin new <id> [--panel]` | 模板项目（Python + 可选面板） |
| `mantle-plugin dev --server URL --token PAT` | 本地运行宿主并以开发模式安装到个人实例（热重载，仅安装者可见） |
| `mantle-plugin test` | 运行插件测试（FakeHost） |
| `mantle-plugin pack` | 生成签名包（`.mpk`：zip + 清单 + 校验和 + 可选签名） |

## 5. 兼容性

- SDK 遵循语义化版本；清单 `mantle` 字段声明兼容的服务器版本，宿主拒绝不兼容插件。
- 宿主 API 版本化（`/plugin-api/v1`）；废弃字段保留至少一个次版本并在开发模式输出警告。

## 6. 安全

签名包的公钥在安装时显示指纹；未签名包只能以开发模式安装。

## 7. 测试与验收

SDK 自身单元测试；示例插件（`examples/plugins/hello`）在 CI 中构建、打包、安装到 Compose 栈并调用工具；Experiments 与 Papers 插件使用 SDK 构建。

## 8. 工作项

M7-02。
