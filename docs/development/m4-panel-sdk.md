# M4-02 首方面板与 SDK

## 使用

沿用[工作区布局](m4-workspace-layouts.md)的功能开关，数据库升级至最新迁移。M4-02 本身没有新增迁移。网关和 Web 需一同升级，旧网关无法保存新增的面板标识。工作区启用 M2 和 M4，记忆另需 M3。

在 `/workspace` 的右侧快捷栏或「面板」中选择工具。标签上的箭头可以打开独立窗口。下表中的 `<uuid>` 代表小写标准 UUID。独立链接和布局都只记录标识，浏览器在挂载面板前重新读取目标。

| 面板 | 入口 | 操作 |
| --- | --- | --- |
| [资料库](m4-library.md) | `/p/library`、`/library` | 浏览当前范围的服务端文件，分块上传，管理版本和回收站。 |
| [文件](m4-device-files.md) | `/p/files`、`/p/files:<uuid>`、`/files/:deviceId` | 选择个人设备，在线时浏览授权目录、上传、下载或复制。支持 `files.v2` 时可分页、搜索和按原文件版本写回。 |
| 文档 | `/p/documents`、`/p/documents:<uuid>` | 新建或打开协同文档。仍可新建和修改纯文本笔记，首行用作笔记标题。 |
| 记录表格 | `/p/records`、`/p/records:<uuid>` | 按类型和文本检索、翻页、查看字段及来源信任提示。笔记可转到文档视图。 |
| 对话 | `/p/chat:<uuid>` | 打开当前范围内可访问的对话。 |
| 其他 | `/p/overview`、`/p/tasks`、`/p/experiments`、`/p/usage`、`/p/devices`、`/p/memory` | 沿用各自的服务、权限及功能开关。 |

个人工作区的布局范围为空，记录和固定项使用 `user:<当前用户 UUID>`。项目和机器人使用自己的完整范围标识。独立链接用 `?scope=` 指定经过 URL 编码的范围。记录列表不展开子范围。文件面板沿用账号级的 F-05 设备访问权限，不包含命令执行和机器人授权界面。

笔记草稿按工作区和笔记分开，保存在当前工作台内存中。在同一工作台切换标签后可以继续编辑，刷新页面或退出登录会丢失未保存内容。保存重试复用同一幂等键。编辑时按原版本提交，冲突时保留输入并禁止覆盖。可复制需保留的文字，确认放弃当前修改后载入最新版本。

在详情中选择「固定到上下文」或「取消固定」时会弹出确认对话框。固定项使用范围内的引用，后续会话按已有知识边界读取。选择「发起会话」时，未固定的记录需要先确认固定，取消后停止。确认固定后即使取消创建会话，固定项仍会保留。首条消息只预填记录标识和请求，不复制正文。创建会话后可继续编辑，需手动发送。

## 接入首方面板

1. 从 [src/panels/index.ts](../../clients/web/src/panels/index.ts) 引入类型和 React 适配器。在 [registry.tsx](../../clients/web/src/panels/registry.tsx) 静态声明 `PanelDefinition` 的标识、翻译键、图标、组件、参数模式、能力和尺寸。按需加载组件。快捷栏、面板列表、链接和布局树使用相同的注册表。
2. 参数模式仅有 `none`、`uuid`、`optional-uuid`。新增可保存的标识时同步修改 [布局契约](../../src/mantle/substrate/layouts_protocol.py)、两个存储实现及跨用户测试。保存和替换布局会检查非活动标签。设备须归本人且未撤销，记录须归本人并精确匹配范围，笔记链接还要求类型为 `note`。无权限、已丢失或类型不符的目标返回 404，格式错误返回 422。
3. 通过 `usePanel()` 取得范围、尺寸、主题、语言、参数和服务。`usePanelParams()` 读取参数，`useRecords(kind, text)` 返回游标分页查询，`usePanelEvents` 随组件注销。非 React 模块可用 `moduleComponent` 适配 `mount(element, context)`，返回清理函数。上下文切换时释放旧订阅。宽度小于 360 像素时优先 `glance`，360 至 600 使用 `docked`，宽面板和独立窗口优先 `full`，缺少对应尺寸时回退到声明的尺寸。
4. `api` 通过现有 OpenAPI 客户端发请求。按需声明 `records.read`、`notes.write`、`library.read`、`library.write`、`devices.read`、`files`、`memory.read`、`events`、`pin`、`session`、`open`。`pin` 和 `unpin` 接收带类型的目标，`openSession` 支持机器人、草稿与固定项，`openPanel` 仅接受已注册标识。宿主提供 `confirm`。内置代码处于同一信任域，网关仍逐次执行访问控制。
5. 订阅使用 `events(filter, receive)`，返回带 `unsubscribe()` 的句柄。工作台复用用户频道，仅分发当前用户、当前范围的事件类型和合法记录标识。工作区接收 `trusted` 或 `internal` 的 `ui.focus` 后先读取记录，校验所有者和范围，再把笔记路由到文档、其他类型路由到记录表格。独立窗口保持原目标。本项实现接收侧，没有新增机器人发送工具。

## 后续边界与验证

已有笔记使用记录服务的 `note` 类型，保留标签与原有标识。设备文件服务见 [M4-04](m4-device-files.md)。文件和资料库面板共用[多格式查看器](m4-file-viewers.md)。[协同文档](m4-collaborative-documents.md)由首方面板按 `library.read` 和 `library.write` 能力列出、创建，使用独立的 `/d/<uuid>` 编辑页。外部插件不能动态注册脚本或 URL。第三方沙箱、跨窗口消息桥和独立发布的插件 SDK 见 [m05](../specs/modules/m05-plugin-system.md) 和 [m17](../specs/modules/m17-plugin-sdk.md)。

- 在仓库根目录运行 `uv run pytest tests/integration/test_layouts.py tests/integration/test_tenant_isolation.py`，使用测试数据库验证存储实现、非法参数、跨账号与跨范围拒绝。
- 在 `clients/web` 运行 `npm test` 与 `npm run e2e:m2 -- --grep "panel SDK"`。浏览器测试使用合成接口，覆盖草稿、版本冲突、固定确认、事件路由、布局恢复、移动文件浏览、中英文和无障碍检查。
- 真实后端联测可在独立测试实例登录后新建并修改笔记，从记录表格打开、固定和取消固定。将文档标签保存为默认布局，在新浏览器会话中重新登录，检查最新版本和活动标签。
