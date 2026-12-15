# Mantle TypeScript 客户端

`@mantle/sdk` 是面向外部脚本的 ESM 客户端。使用单独签发的个人访问令牌（PAT），让服务端按所属用户、操作和作用域核准每个请求。适用于 Node.js 22.13 及以上。不要在前端页面、插件面板或版本库保存令牌。

## 构建与试用

在仓库根目录执行以下命令。SDK 和 Web 复用已锁定的生成器和同一份网关 OpenAPI。独立包无运行时依赖，尚未发布到 npm。

```sh
npm --prefix clients/web ci
npm --prefix clients/web run build:sdk
npm --prefix clients/plugin-sdk test
cd clients/plugin-sdk
npm pack --ignore-scripts
```

在独立的 Node.js 项目安装生成的压缩包。构建脚本只存在于源码仓库中。示例从调用进程获取令牌，运行前通过本地秘密管理工具注入这两个变量。域名只填写实例源地址，省略路径与尾部查询参数。

```ts
import { createClient } from '@mantle/sdk'

const origin = process.env.MANTLE_ORIGIN
const token = process.env.MANTLE_PAT
if (!origin || !token) throw new Error('Missing local Mantle configuration')

const client = createClient({ origin, token })
const { user_id } = await client.me()
const scope = 'user:' + user_id
const tasks = await client.tasks({ query: { scope, limit: 10 } })
console.log(tasks.length)
```

上述示例需要本人根作用域的 `account.read` 和 `tasks.read`。任务列表不指定作用域时需要个人根递归权限。最小化授权范围，令牌到期或撤销后重新签发。可选的 `fetch` 参数仅供受信任的传输实现使用，它可以读取请求中的令牌。

## 接口范围

| 授权操作 | 客户端方法 |
| --- | --- |
| `account.read` | `me` |
| `devices.read` | `devices`、`device`、`inventory`、`capabilities`、`deviceEvents` |
| `files.read` | `files`、`stat`、`searchFiles` |
| `tasks.read` | `tasks`、`task`、`taskRuns`、`run` |
| `records.read` | `records`、`record`、`recordHistory` |
| `records.write` | `createRecord`，仍受记录类型限制 |
| `memory.recall` | `memories`、`recall` |
| `memory.write` | `remember` |

设备和文件接口要求令牌在本人根作用域 `user:<本人 UUID>` 拥有相应的 `devices.read` 或 `files.read`。只授予项目子路径无法访问设备。还须满足设备归属、访客共享和授权目录等检查。

`deviceEvents` 将事件 ID 与非空的 `next_cursor` 返回为十进制字符串。分页时直接把它传给 `query.after`，不要先转为数字。输入也接受非负安全整数。包中的 OpenAPI 保留服务端整数格式，TypeScript 类型反映客户端转换后的值。

参数分为 `path`、`query`、`body` 和可选的 `signal`。声明来自筛选后的 `@mantle/sdk/openapi.json`，构建时只包含这些操作和它们引用的模型。公开导出 `components`、`operations` 和 `paths` 类型。响应按静态类型交给调用方，客户端不做完整的运行时模型验证。功能开关、用户可见范围和授权由实例决定。

两个创建操作都要求显式传入 `idempotencyKey`，使用 1 至 128 个非空格可打印 ASCII 字符，不含逗号。同一操作因响应丢失重试时，在 24 小时内复用相同的键和请求体。请在调用前保存本次操作的随机键。下一次独立写入使用新键。客户端不自动重试写入。

```ts
const request = {
  idempotencyKey: crypto.randomUUID(),
  body: { scope, type: 'note', body: { text: 'Notebook ready' } },
}
const record = await client.createRecord(request)
```

只接受规范化的 HTTPS 源地址。HTTP 仅允许本机回环。请求禁用 Cookie、缓存与重定向。服务端返回错误时，`MantleError` 只提供 HTTP 状态与已知错误码。网络错误状态为 0，取消请求抛出 `AbortError`。同一用户缺少授权时可收到 403，跨租户访问不可见数据时收到 404。

## 兼容性与限制

本包供外部集成使用。二进制内容、浏览器管理操作、插件安装、面板桥与其他未核对的路由均不在当前客户端内。变更接口时，先刷新 Web 的网关契约并复核[显式操作清单](../web/scripts/generate-sdk.mjs)，再构建并运行压缩包测试。平台进度见 [M7 验收](../../docs/development/m7-exit.md)。
