# m07 工作区界面（Web 客户端）

里程碑：M1（工程、认证、账户、设备、管理员页）、M2（聊天、任务卡片、用量）、M4（布局、面板 SDK、查看器、移动） · 位置：`clients/web/` · 依赖：m06（OpenAPI、WebSocket）、各领域 API · 技术设计：[模块 7](../../mantle/design/technical-design.md#module-7-workspace-ui)、原型 `docs/mantle/prototype/`

## 1. 范围

唯一的第一方客户端是 Web（桌面与移动浏览器，PWA）。原型定义视觉与交互；本规格定义工程结构与各里程碑页面。

## 2. 技术栈与工程（C-01）

| 项 | 选择 |
| --- | --- |
| 框架 | React 19 + TypeScript（strict）+ Vite |
| 路由 | TanStack Router（类型安全路由） |
| 数据 | TanStack Query；API 客户端由 OpenAPI 生成（`openapi-typescript` + `openapi-fetch`），`npm run gen:api` 从 `/openapi.json` 快照生成，快照提交到仓库，CI 检查是否过期 |
| 实时 | 自写 WebSocket 客户端（m06 协议）：重连、频道订阅、序号补齐，事件写入 Query 缓存 |
| 样式 | CSS 变量设计令牌（从原型提取到 `src/design/tokens.css`）+ CSS Modules；不引入大型组件库，基础组件自建于 `src/ui/`（基于 Radix 原语保证无障碍） |
| 状态 | 服务器状态全部在 Query；本地界面状态用 React 状态与 Zustand（布局） |
| 国际化 | `i18next`，`zh-CN`、`en` |
| 测试 | Vitest + Testing Library（组件）、Playwright（端到端与 axe）、MSW（接口模拟） |
| 质量 | ESLint（typescript-eslint strict）、`tsc --noEmit`、构建体积预算（初始壳 < 300 KB gzip，CI 检查） |

目录：`src/app`（路由与壳）、`src/api`（生成客户端与 hooks）、`src/realtime`、`src/ui`（基础组件）、`src/features/<domain>`（页面与领域组件）、`src/panels`（面板）、`src/design`、`src/i18n`、`e2e/`。

服务：生产构建由 `mantle-server` 提供。资源文件使用 `StaticFiles`、内容哈希文件名和长缓存，`index.html` 不缓存。CSP 保持 `default-src 'self'`，无内联脚本。每次返回页面时生成独立的样式 nonce，授权 Radix 对话框插入滚动锁样式。

## 3. 页面

### 3.1 M1

| 页面 | 路由 | 要点 |
| --- | --- | --- |
| 注册 | `/signup` | 邀请码（按注册策略）、邮箱、口令强度提示、滑块验证（采集轨迹点，m26 规则）、邮箱验证提示 |
| 登录 | `/login` | 口令 → 必要时滑块 → 二次验证（TOTP、恢复码、通行密钥）；锁定提示含剩余时间 |
| 验证与重置 | `/verify`、`/reset` | 令牌来自邮件链接 |
| 首位管理员 | `/setup` | 只在无用户时可达 |
| 账户安全 | `/settings/security` | 会话列表与撤销、口令修改、TOTP 设置与恢复码、通行密钥、个人访问令牌（创建时只显示一次） |
| 设备 | `/devices`、`/devices/:id` | 列表（自有、共享）、在线状态实时更新；登记弹窗（step-up 后生成令牌与一行安装命令）；详情（库存、能力、事件）；邀请与授权管理 |
| 管理员 | `/admin` | 注册策略、邀请码、用户列表（禁用、重置二次验证）、健康页 |

敏感操作（撤销全部会话、删除设备、创建令牌）弹出 step-up 对话框，复用一个组件。

账户安全页从 `GET /v1/me/mfa` 获取 TOTP 是否启用、通行密钥的名称及使用时间，以及当前账户是否必须完成二次验证设置。口令登录后的待设置会话可读取此接口。响应不包含凭证内容或恢复码。

M1 设备列表和详情在页面可见时每 5 秒重新读取在线状态。M2-06 提供事件中枢后可改为订阅。设备登记和共享链接的单次凭据从 URL 片段读取，仅在内存中保留。共享来宾页按现有授权显示设备视图，只有具备 `device.manage` 的来宾可管理名称和读取库存。

### 3.2 M2

聊天面板（流式渲染、Markdown 与代码高亮、引用块、工具调用折叠显示、选项按钮、`@`/`#`/`/` 补全）、任务卡片与机器人侧栏（m21）、机器人创建向导（角色模板）、供应商与模型页、用量页（含 OpenCode Go 与 DeepSeek 卡片，m27 §4.5）。长线程用虚拟列表（`@tanstack/react-virtual`）。

启用 `m1,m2` 后，登录用户在 `/` 进入工作台。服务器通过 `GET /v1/features` 告知客户端工作台是否可用，并提供 `/c/:id`、`/tasks`、`/bots/new`、`/bots/:id/settings`、`/settings/providers`、`/settings/models`、`/usage` 的直接访问。M1 单独启用时沿用账户与设备页面。

桌面工作台沿用原型的导航栏、会话栏和内容区。移动宽度使用底部导航，在总览页访问会话与机器人。每个会话在工作区打开期间保留自己的草稿与回复引用。消息发送失败后，重试沿用同一个幂等键，编辑草稿后使用新键。

WebSocket 订阅当前会话和 `user` 频道。会话频道按游标回放消息增量。缺少基线或收到 `resync` 时重新读取 HTTP 快照。访问被撤销后，客户端清除该会话内容与草稿并返回总览。任务状态按事件刷新，连接中断时定期重新读取。

### 3.3 M3

记忆浏览与编辑、审阅队列、导入向导、上下文解释调试面板。

### 3.4 M4

- 布局系统（迁移 0026 `layouts`：`owner_*`、`name`、`tree jsonb`）：分割、标签组、拖放、保存布局、独立面板链接（`/p/<panel>?…`）。
- 面板契约：`PanelDefinition {id, title, icon, component, params schema, capabilities}`；首方面板（聊天、任务、文件、文档、记录表格、用量、设备）迁移到此契约；插件面板（M7）在沙箱 iframe 中按同一契约加载（m05）。
- 查看器（m19）、命令面板（m25 §25.2）、收件箱（m25 §25.3）、移动视图（m25 §25.8）。

## 4. 行为约定

- 所有写请求带幂等键（客户端生成 UUIDv7）。
- 错误码到界面文案的映射集中在 `src/api/errors.ts`；`step_up_required` 自动弹出 step-up 后重试一次。
- 乐观更新只用于可回滚的操作（置顶、已读、排序）；其余等待服务器确认。
- 断线：顶部状态条显示；恢复后按频道序号补齐，失败则整体刷新该查询。

## 5. 权限与安全

- 会话 Cookie 由服务器设置（`__Host-mantle_session`，HttpOnly，`SameSite=Lax`），前端不接触会话令牌；登录与二次验证响应返回的 `csrf_token` 只保存在内存中（刷新页面时经 `GET /v1/auth/session` 重新获取），每个写请求带 `X-CSRF-Token`（m06、m26）。
- 渲染用户与模型内容时禁止 `dangerouslySetInnerHTML`；Markdown 渲染使用白名单（无原始 HTML）；外部链接 `rel="noopener noreferrer"`。
- `untrusted` 内容显示来源标签（m13）。

## 6. 性能

见 m29：首次加载 < 1.5 s，INP < 100 ms，1 万行 60 fps；路由级代码分割。

## 7. 测试与验收

- 组件测试覆盖表单校验与错误映射；滑块组件的轨迹采集。
- Playwright：M1 旅程（注册 → 登录 → 二次验证 → 登记设备 → 邀请 → 撤销）、axe 零严重问题、移动视口冒烟。
- Web CI 的 M2 浏览器测试覆盖消息失败重试、草稿恢复、对话选择、WebSocket 回放和重新同步、任务控制、用量卡片、模型启停以及移动视口。
- 视觉对照：关键页面与原型截图人工比对（每里程碑一次，记录在 PR）。

## 8. 工作项

C-01 至 C-05、M2-19、M3-04（界面）、M4-01、M4-02、M4-05（界面）、M4-13。
