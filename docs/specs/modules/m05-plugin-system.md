# m05 插件系统

里程碑：M4（面板契约，首方面板）、M7（插件清单 v2、宿主、沙箱、权限、首方插件） · 包：`mantle.plugins` · 依赖：m01、m07、m08、m17 · 技术设计：[模块 5](../../mantle/design/technical-design.md#module-5-plugin-system)、[Experiments 插件规格](../../mantle/design/experiments-plugin-spec.md)

## 1. 范围

插件扩展 Mantle：记录模式、工具、面板、触发器条件、通知渠道、模型适配器、导入配方。插件不能绕过租户隔离与权限引擎。

## 2. 数据模型（迁移 0038）

| 表 | 关键列 |
| --- | --- |
| `plugin_installs` | `id`、`owner_*`（用户安装，或全局零 UUID 由管理员为全实例安装）、`plugin_id`、`version`、`manifest jsonb`、`granted jsonb`（用户批准的权限）、`enabled`、`config_ciphertext`（插件配置中的秘密，信封加密）、`installed_at` |
| `plugin_storage` | `install_id`、`owner_id`、`key`、`value jsonb`（插件私有键值，配额 10 MB） |

## 3. 接口

### 3.1 清单 v2（`mantle-plugin.toml`）

```toml
id = "org.mantle.experiments"      # 反向域名
version = "1.0.0"
mantle = ">=1.0,<2"
[runtime]  kind = "python" | "wasm" | "http"   ; entry = "experiments:plugin"
[permissions]
records = ["experiment", "run_metric"]         # 可读写的记录种类（插件自定义的种类自动包含）
tools = ["compute.job"]                        # 可调用的能力
network = ["api.wandb.ai"]                      # 出站域名白名单
events = ["run.ended"]                          # 可订阅事件
[[contributes.record_schemas]] ...  [[contributes.tools]] ...  [[contributes.panels]] ...
[[contributes.triggers]] ...  [[contributes.channels]] ...  [[contributes.importers]] ...
```

### 3.2 宿主

- **Python 插件**：在独立进程（`mantle-plugin-host`，每个插件一个进程，非服务器进程）中运行，经 JSON-RPC over Unix socket 与服务器通信；进程以低权限用户、只读根文件系统运行（Compose 中为独立服务容器，seccomp 默认配置），出站网络经服务器代理按白名单放行。
- **WASM 插件**：`wasmtime` 中运行（M7 评估后决定是否首发），只暴露宿主函数。
- **HTTP 插件**：外部服务实现同一 RPC，经签名 Webhook 调用。
- 插件只能通过宿主 API 访问数据：`records.*`、`memory.recall`（只读，需权限）、`events.subscribe`、`storage.*`、`http.fetch`（白名单）、`notify`；每次调用携带调用来源的 `Principal`（插件代表用户行动），由服务器执行与权限检查。

### 3.3 面板

M4-02 以[首方面板 SDK](../../development/m4-panel-sdk.md)统一宿主契约。当前只允许构建时注册的内置组件，不接受清单中的脚本或远程入口。能力检查约束 SDK 调用，数据权限仍由后端逐次校验。

M7 的插件面板为静态资源包，在 `sandbox="allow-scripts"` 的跨源 iframe 中运行，经 `postMessage` 桥接面板 SDK（m17），只能调用清单声明的接口。

## 4. 行为

- 安装：显示权限请求 → 用户批准 → 注册贡献（记录模式迁移以插件命名空间在 `records` 中实现，不建新表）→ 启动宿主进程。
- 升级：新版本权限增加时需重新批准；记录模式变化需提供迁移函数（在宿主中执行）。
- 卸载：停用贡献；数据保留 30 天（可导出），之后删除。
- 健康：宿主崩溃自动重启（退避）；连续失败停用并通知。
- 首方插件：Experiments（实验追踪，按插件规格）、Papers（论文库）作为参考实现（M7-03）。

## 5. 权限与安全

- 插件永不获得数据库连接、秘密原值（除自身配置）、其他插件的数据。
- 工具贡献的动作类别由清单声明，权限引擎按类别判定；插件不能声明低于其实际行为的类别（审阅清单时人工检查，首方商店外的插件显示“未审核”）。
- 插件输出为 `untrusted`。

## 6. 性能

RPC 往返 < 5 ms（本机）；每个 Python 宿主空闲 < 80 MB。

## 7. 测试与验收

- 恶意插件测试集：尝试访问未授权记录种类、超出网络白名单、读取其他用户数据、在面板中访问主站 Cookie —— 全部被拒。
- 安装、升级（权限变化）、卸载、崩溃重启。
- Experiments 插件完成旅程 2 中的实验记录部分。

## 8. 工作项

M4-02、M7-01、M7-03。
