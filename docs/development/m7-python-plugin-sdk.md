# M7-02 Python 插件开发与离线打包

[Python SDK](../../packages/mantle-plugin-sdk/) 提供插件声明、异步调用接口和内存测试宿主。工具命令由 Mantle 开发环境提供。Python 3.12 及以上可独立安装 SDK wheel，编写和测试插件时无需安装服务器。

## 从示例开始

在仓库根目录运行。示例会在当前目录新建 `org.example.hello`，若目录已存在则停止。去掉 `--panel` 即可只生成 Python 文件和清单。

```sh
uv sync --locked
uv run --locked mantle-plugin new org.example.hello --panel
uv run --locked mantle-plugin build org.example.hello --check
uv run --locked mantle-plugin test org.example.hello
uv run --locked mantle-plugin pack org.example.hello --unsigned --output hello-dev.mpk
uv run --locked mantle-plugin verify hello-dev.mpk --allow-unsigned
```

也可以直接使用[仓库示例](../../examples/plugins/hello/)。`hello.greet` 向 `greeting` 写入一条问候，`run.ended` 把运行标识存入插件私有存储。示例用例覆盖正常写入和未获批准时拒绝写入。

`check`、`build`、`pack`、`verify` 不导入插件模块，也不联网。**只有对自己信任的项目使用 `test`**。它会在当前用户权限下执行项目代码，子进程使用独立解释器和精简环境，仍能访问本机文件与网络。测试只加载项目根目录的 `test_plugin.py`，使用标准库 `unittest`，超时 60 秒。失败、零用例或存在跳过时返回非零。严禁将测试命令用作服务端安装或隔离运行的入口。

## 生成并核对清单

`build` 默认将新的完整 TOML 写到标准输出，`--output PATH` 只创建新文件。新建项目、清单和包时，先在同一目录写完临时文件，再通过硬链接发布。请选用支持硬链接的文件系统。保留原清单做差异审核，确认后再更新。不要将标准输出重定向到输入文件。使用 `--check` 验证当前清单的贡献与源码一致，`test` 和 `pack` 在执行前也会检查。版本范围和升级差异见[离线核对](m7-plugin-manifest.md)。

```sh
uv run --locked mantle-plugin build org.example.hello --output proposed.toml
uv run --locked mantle-plugin check proposed.toml --previous org.example.hello/mantle-plugin.toml
```

静态构建目前采用以下约定。

- 在 `mantle-plugin.toml` 中指定单个顶层 Python 模块与入口，如 `hello:plugin`。清单、源码、测试文件和单个面板的大小各不超过 256 KiB。入口使用 UTF-8。
- 从 `mantle_plugin` 显式导入装饰器与 `Plugin`。每个贡献只标注一个 SDK 装饰器。用 `from pydantic import BaseModel` 导入基类，记录类直接继承它并序列化为对象。处理器为不含 `yield` 的协程，首个位置参数为 `Context`，工具的其余参数可按名称传入。事件处理器必须能用 `(ctx, event)` 调用。用 `plugin = Plugin(Greeting, greet, finished)` 按顺序登记，声明必须逐个列出，不接受隐式扫描全局对象、动态注册、重名定义或重复订阅。
- 自动生成 `record_schemas` 和 `tools`，保留其他贡献及原权限。记录版本、工具名和动作类别使用字面量。调用上下文时直接写出目标，不对其取别名。检测工具不会为补足缺口自动增加权限。静态分析仅用于发现常见声明错误，无法证明运行时行为安全。
- 使用 `uv build --wheel packages/mantle-plugin-sdk` 构建独立包。将它安装到自己的 Python 环境后，可运行 `python -m unittest discover -s examples/plugins/hello`。

## 在本机验证权限

每个 `FakeHost` 实例只模拟一个用户的一次安装。默认不授予外部能力，测试用例可以显式提供 `records`、`tools`、`events`、`network`。隐含的自定义记录声明也需要向测试宿主显式授权。可在 `host.calls` 断言成功调用及参数快照。返回对象与存储隔离。

| 异步调用 | 声明与测试数据 |
| --- | --- |
| `ctx.records.get/put/list` | 记录类型须已声明，或由插件贡献。可用 `plugin.validate_record` 单独验证模型 |
| `ctx.tools.invoke` | `permissions.tools` 中的名称，结果由 `host.tool_results` 提供 |
| `ctx.events.subscribe`、`@on_event` | `permissions.events` 中的事件，`plugin.dispatch` 在回调前检查订阅 |
| `ctx.memory.recall`、`ctx.notify` | 分别声明工具 `memory.recall`、`notify`。前者返回预置的 `host.memories`，后者只记入 `host.notifications` |
| `ctx.http.fetch` | 声明准确域名，预置完整 HTTPS 地址对应的 `host.responses`，不发送请求 |
| `ctx.storage.get/put/delete` | 私有存储，默认按紧凑 UTF-8 JSON 计算 10 MiB 配额 |

内存宿主只模拟被明确授权的调用。生产的授权、动作等级判定、用户身份与租户隔离仍须由服务端执行。

## 发布者校验

开发包需要显式选择 `--unsigned`。验签默认拒绝没有独立信任依据的包。已有专用的 Ed25519 PKCS#8 PEM 测试密钥时，可执行以下命令，将示例路径和指纹换为自己的值。密钥文件存放在项目外，POSIX 下仅限所有者读取。请用独立渠道确认发布者公钥指纹。

```sh
uv run --locked mantle-plugin pack org.example.hello --key /path/to/signing.pem --output hello.mpk
uv run --locked mantle-plugin verify hello.mpk --fingerprint "$EXPECTED_SHA256" --server-version 1.0.0
```

指纹为 32 字节原始公钥的 SHA-256，使用 64 位小写十六进制。`verify` 返回 0 表示内容、信任选项和目标版本匹配，1 表示指纹未匹配、未给出相应信任选项或版本不兼容，2 表示输入无效或签名校验失败。未签名模式不会接受签名损坏或指纹未知的签名包。校验过程不解压至磁盘，也不会安装或批准插件。

当前 `.mpk` 使用开发格式 v1。ZIP 总大小上限为 1 MiB。仅包含规范化清单、单个入口源码、声明后才包含的 `panel.html`、`checksums.json` 及可选 `signature.ed25519`。文件按名称排序、无压缩、固定时间与文件属性。校验和索引记录格式版本和每个载荷文件的 SHA-256。签名文件由 32 字节公钥与 64 字节签名拼接，签名内容为 `mantle.mpk.v1`、一个零字节和规范化索引。验证时拒绝非规范归档、重复路径、未知成员及清单与源码不一致的包。打包前请自行检查源码和面板，避免将秘密写入其中。

## 待完成

`--panel` 只生成静态示例。外部集成可使用 [TypeScript 客户端](../../clients/plugin-sdk/README.md)。面板桥接、远端开发模式、真实安装与撤销、Compose 宿主调用仍待完成。首发信任策略、升级与兼容性将在安装流程中复核。见[平台与发布验收](m7-exit.md)。
