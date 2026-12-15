# M7-01 离线核对插件清单

可以用 `mantle-plugin check` 在本机检查[清单 v2](../specs/modules/m05-plugin-system.md)的结构、版本兼容性和声明变化。命令只读取清单，不导入插件、不连接 HTTP 服务、不签名、不安装、不授予权限。无需启用服务器功能开关或连接数据库。

## 试用

在仓库根目录运行以下命令，使用[示例](../../examples/plugins/manifest/mantle-plugin.toml)验证目标版本。

```sh
uv sync --locked
uv run --locked mantle-plugin check examples/plugins/manifest/mantle-plugin.toml --server-version 1.0.0
```

示例兼容 `>=1.0,<2`。输出为单行 JSON，`compatible` 为真，`installed` 为假。示例显式申请 `experiment`，还定义了 `run_metric`，因此 `requested.records` 同时列出两者。把目标换成 `2.0.0` 可验证不兼容结果。省略 `--server-version` 时使用本地安装的 Mantle 包版本，当前开发版 `0.1.0.dev0` 不满足这个范围。

若当前目录下有同一插件的旧版和新版清单，可执行以下命令。

```sh
uv run --locked mantle-plugin check mantle-plugin.toml --previous previous.toml --server-version 1.0.0
```

省略位置参数时默认检查当前目录的 `mantle-plugin.toml`。旧版也须通过结构检查且插件 ID 相同，允许比较降级。此命令仅核对当前清单对目标服务器版本的兼容性。

| 字段 | 含义 |
| --- | --- |
| `requested` | 当前声明的四类权限及自定义记录带来的隐含权限 |
| `changes.added`、`changes.removed` | 相对旧版新增和移除的权限。未给旧版时按空集比较 |
| `changes.changed_schemas` | 增删的记录类型和版本变化的类型。未比较模式内容 |
| `changes.changed_tools` | 增删的工具和动作类别改变的工具 |
| `changes.runtime_changed` | 有旧版时，运行时种类或入口发生变化。输出不包含入口正文 |

## 自动化检查

- 退出码 `0` 表示清单有效且与目标兼容，`1` 表示清单有效但不兼容。两者均输出报告。
- 退出码 `2` 表示参数、文件、声明或比较对象无效。清单错误仅报告问题类别，不回显配置值。
- 回归用例见[清单测试](../../tests/unit/test_plugin_manifest.py)。升级时仍须核对实际授权、模式迁移及发布者签名。权限未增加也不能自动批准升级。

## 尚未覆盖

[Python 插件 SDK](m7-python-plugin-sdk.md)支持离线构建、测试、打包和验签。安装存储与迁移 0051、隔离运行、网络代理、安装批准与撤销、迁移函数和 TypeScript SDK 仍在后续范围。清单检查不验证插件实现或发布者身份。完整交付范围见[平台与发布验收](m7-exit.md)。
