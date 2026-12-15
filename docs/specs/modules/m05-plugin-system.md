# m05 插件系统

里程碑：M4（面板契约，首方面板）、M7（插件清单 v2、宿主、沙箱、权限、首方插件） · 包：`mantle.plugins` · 依赖：m01、m07、m08、m17 · 技术设计：[模块 5](../../mantle/design/technical-design.md#module-5-plugin-system)、[Experiments 插件规格](../../mantle/design/experiments-plugin-spec.md)

## 1. 范围

插件扩展 Mantle：记录模式、工具、面板、触发器条件、通知渠道、模型适配器、导入配方。插件不能绕过租户隔离与权限引擎。

## 2. 数据模型（预留迁移 0051）

| 表 | 关键列 |
| --- | --- |
| `plugin_installs` | `id`、`owner_*`（用户安装，或全局零 UUID 由管理员为全实例安装）、`plugin_id`、`version`、`manifest jsonb`、`granted jsonb`（用户批准的权限）、`enabled`、`config_ciphertext`（插件配置中的秘密，信封加密）、`installed_at` |
| `plugin_storage` | `install_id`、`owner_id`、`key`、`value jsonb`（插件私有键值，配额 10 MB） |

## 3. 接口

### 3.1 清单 v2（`mantle-plugin.toml`）

M7-01 首先实现[离线校验与差异报告](../../development/m7-plugin-manifest.md)。[示例清单](../../../examples/plugins/manifest/mantle-plugin.toml)只含声明，测试直接读取该文件。

```toml
id = "org.mantle.examples.study"
version = "1.0.0"
mantle = ">=1.0,<2"

[runtime]
kind = "python"
entry = "study:plugin"

[permissions]
records = ["experiment"]
tools = ["compute.job"]
events = ["run.ended"]
network = []

[[contributes.record_schemas]]
name = "run_metric"
version = 1

[[contributes.tools]]
name = "study.compare"
action_class = "read"

[[contributes.panels]]
name = "study.summary"
```

**离线输入约定**

- 只读最多 256 KiB 的 UTF-8 TOML 常规文件，拒绝符号链接和各层未知字段。文件名沿用 `mantle-plugin.toml`。v2 指清单结构，`version` 表示插件版本。
- `id` 使用至少两段的小写反向域名，以字母开头。插件版本遵循 SemVer。服务器兼容范围 `mantle` 使用非空 PEP 440 约束，逗号连接各条件，不接受 `===`。显式给定的预发布和开发版本按实际版本比较。
- 按[详细设计](../../detailed-design.md)插件运行时 Q4 的范围接受 `python` 与 `http`。Python 入口形如 `package.module:object`，使用非关键字 ASCII 标识符。HTTP 入口要求小写 `https://` 前缀、ASCII 地址和已逐项声明的主机名，不含凭据、端口、查询或片段。网络权限仅接受完整小写域名，拒绝 IP 字面量、通配符和本地主机名。域名语法校验不能证明目标可访问或安全，实际出站仍须由宿主逐次执行网络策略。
- `permissions` 可声明 `records`、`tools`、`events` 和 `network`。每类最多 128 项且名称唯一。报告中的记录权限取显式声明与自定义记录类型的并集，去重后最多 256 项。记录、工具、事件和各类贡献的名称只接受点分隔的小写字母、数字和下划线，每段以字母开头。记录权限和记录类型名遵循现有记录 API 的 64 字符上限，其他名称最多 100 字符。
- `contributes` 可声明 `record_schemas`、`tools`、`panels`、`triggers`、`channels`、`importers`。每类最多 128 项，`name` 在同类内唯一。记录声明另需正整数 `version`，工具声明另需权限引擎支持的 `action_class`。目前只校验这些元数据，尚未加载模式正文或注册贡献。

### 3.2 宿主

- **Python 插件**：在独立进程（`mantle-plugin-host`，每个插件一个进程，非服务器进程）中运行，经 JSON-RPC over Unix socket 与服务器通信；进程以低权限用户、只读根文件系统运行（Compose 中为独立服务容器，seccomp 默认配置），出站网络经服务器代理按白名单放行。
- **WASM 插件**：按详细设计推迟到 1.0 之后，当前清单校验拒绝此运行时。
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
