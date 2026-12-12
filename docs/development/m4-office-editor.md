# M4-08 办公文件编辑与只读预览

## 使用

资料库支持 DOCX、XLSX、PPTX、ODT、ODS、ODP。点击预览图标可查看按版本生成的 PDF。Excel 保留原有表格查看器，从「管理」进入「办公文件」。需要编辑时，在当前版本选择「在线编辑」。关闭前请在编辑器中保存，回到资料库展开「版本历史」核对。历史 PDF 只读，恢复历史版本会生成新版本。

单个源文件、写回文件与转换结果各限 32 MiB。编辑会话最长 30 分钟，过期前界面显示本地保存截止时间。账号注销、停用或登录会话过期会提前结束访问。编辑器锁默认 30 分钟，异常退出时可等锁到期再尝试其他写入。旧版二进制 DOC、XLS、PPT 和启用宏的格式不在支持范围内。

## 选型

采用 [Collabora Online](https://sdk.collaboraonline.com/24.04/CO-SDK-manual.pdf#page=47) 的 WOPI 接口。Mantle 保存资料库的原文件和版本，编辑器负责文件格式、协作、批注和内置修订。[CODE](https://www.collaboraonline.com/code/) 镜像用于开发联调。生产部署需另行评估服务版本、容量、支持和许可。

只读预览使用 [Gotenberg 的 LibreOffice 转换接口](https://gotenberg.dev/docs/libreoffice/convert)。只有后台工作进程请求固定内网地址。容器没有宿主机端口和外网出口，也不挂载资料库、密钥或数据库目录。[转换服务配置](https://gotenberg.dev/docs/configuration) 限制外部获取和宏。网关将 PDF 当作附件，浏览器在原有隔离查看器中渲染。

## 部署组合

先按仓库说明准备基础栈、数据库、密钥和构建后的 Web，启用 `MANTLE_FEATURES=m1,m2,m4`。原有功能列表应保留。基础栈不启动可选容器，未启用预览时仍可下载原件。

**只启用预览**。将 `MANTLE_OFFICE_URL` 留空。用以下命令叠加 [Compose 配置](../../compose.office.yaml)，它会同时在网关与 worker 设置 `MANTLE_OFFICE_PREVIEW_ENABLED=true`。已有自托管 Collabora 的实例也可以直接指定 `MANTLE_OFFICE_URL`，无需再启动 CODE。

```sh
docker compose -f compose.yaml -f compose.office.yaml up --build --wait
```

**同时启用 CODE**。为编辑器准备独立的 HTTPS 域名。浏览器按主机名共享 Cookie，同一域名使用不同端口仍会被拒绝。下列示例使用保留测试域名，实际值必须由部署方控制。编辑器和浏览器都要能连接 Mantle，网关也要能通过受信的 HTTPS 连接编辑器。不要使用路径前缀。

```dotenv
MANTLE_PUBLIC_URL=https://mantle.example.test
MANTLE_OFFICE_URL=https://office.example.test
MANTLE_OFFICE_HOST=office.example.test
MANTLE_OFFICE_WOPI_HOST=https://mantle.example.test:443
MANTLE_OFFICE_PORT=9980
```

1. 按 [Collabora 签名密钥说明](https://sdk.collaboraonline.com/CO-SDK-manual.pdf#page=68) 在受控环境用 `coolconfig generate-proof-key` 为本实例生成密钥对，安全放入已忽略的 `data/office/proof_key` 和 `data/office/proof_key.pub`。保证容器内服务用户可读、其他无关用户不可读。配置将它们只读挂到 `/etc/coolwsd/`，缺文件时启动失败。不要复用 Mantle 的密钥。
2. [反向代理](https://sdk.collaboraonline.com/CO-SDK-manual.pdf#page=35) 在同机终止 TLS，只将编辑器域名转发到 `127.0.0.1:9980`。支持 WebSocket，保留 Host 和协议。限制 WOPI 宿主为上面的单一来源。Mantle 的代理需保持 `/wopi/` 的原始路径、查询串、方法和签名头。文件请求应允许 32 MiB。仅记录路由和结果，关闭原始 URL、查询串、请求体、Cookie、签名头及授权数据的日志、追踪和错误采集。
3. 启动下列配置。核对 `GET /hosting/discovery` 返回编辑器自身来源的 `cool.html` 操作和带公钥的 `proof-key`。禁止把密钥、回调 URL 或访问令牌贴入工单。
4. 如需停止新编辑，待已打开文档保存后清空 `MANTLE_OFFICE_URL` 并更新网关。停用转换时在网关和 worker 同时关闭预览配置，保留存储与数据库。不要删除卷。

```sh
docker compose -f compose.yaml -f compose.office.yaml --profile office config --quiet
docker compose -f compose.yaml -f compose.office.yaml --profile office up --build --wait
```

## 请求与版本约束

- 浏览器用 `GET /v1/office` 查看已配置能力。`POST /v1/library/{id}/office` 接收 `version` 和 `mode`（`view` 或 `edit`）。仅登录会话可调用，要求 CSRF，拒绝 PAT。响应不缓存、不进入幂等重放。编辑器地址从有大小限制的 discovery 解析，只接受固定来源的对应格式操作，不跟随重定向。浏览器用[表单 POST](https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/online/hostpage) 向编辑器 iframe 传递短期令牌和毫秒截止时间。
- 每次回调验证签名令牌中的用户、会话、文件、打开记录和读写权限，复核登录状态、MFA、文件是否仍可读以及 [WOPI Proof](https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/online/scenarios/proofkeys)。签名原文使用配置的公开来源及原始路径和查询串，允许 20 分钟时差。discovery 缓存 5 分钟，支持新旧签名公钥交接。编辑器缺公钥或签名时拒绝访问。令牌仅出现在启动响应、发给受信编辑器的表单和编辑器回调参数中。
- `GET /wopi/files/{id}` 返回 CheckFileInfo，`GET …/contents` 固定下载版本。`POST /wopi/files/{id}` 支持 [LOCK、替换锁](https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/rest/files/lock)、GET_LOCK、REFRESH_LOCK 和 UNLOCK。`POST …/contents` 用 [PUT](https://learn.microsoft.com/en-us/microsoft-365/cloud-storage-partner-program/rest/files/putfile) 写回，冲突时返回 409 和当前锁。只查元数据或中途断开下载不会取得覆盖新版本的权限。不支持另存和重命名。
- 写入先检查锁和版本，传输时不占用数据库连接。每个网关进程最多同时接收两个办公文件写回，读取请求体超过 120 秒返回 408，释放单独的编辑上传槽位。发布前重验登录和锁，在同一属主事务内检查版本、配额和内容摘要。相同内容不新增版本。上传覆盖、还原、移动、删除和上级文件夹操作也受锁约束。迁移 `0041g` 对 `office_locks`、`office_handles`、`office_previews` 启用强制 RLS、属主保护和复合外键。
- `POST …/office/preview` 提交不可变版本，`GET …/office/preview?version=…` 查询状态，`GET …/office/preview/content?version=…` 支持 Range。`office.convert_pdf` 只携带文件、版本、尝试 ID。重复请求复用任务，失败或等待超过 10 分钟后可显式重试，迟到结果无法覆盖重试。PDF 按属主计入配额，永久清理时释放引用。

## 验收边界

本地协议测试使用临时 RSA 密钥、合成文件和离线替身，见[复核记录](review-m4-08-office.md)。真实联调需在隔离的测试栈逐项核验以下内容。

1. 仅开转换服务，上传三类真实 Office 文件，核对中文字体、分页、表格与幻灯片，上传新版本后仍能查看旧版。
2. 启用 CODE，验证双向 TLS、WebSocket、签名密钥、锁刷新、断网恢复和再次打开后的保存结果。同步检查反向代理与服务日志不含签名、令牌或原文。
3. Word 内选区批注、机器人回复修订并接受属于旅程 6。尚未接入机器人与编辑器内置修订间的桥接，保留待定。设备文件继续逐次确认写回，自动保存如何获得这项确认也留待决定。
