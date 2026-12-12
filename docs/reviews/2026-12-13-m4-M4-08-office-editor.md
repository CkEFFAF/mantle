# Review, m4/M4-08-office-editor, 2026-12-13

**Reviewed by** GPT-6 Codex，独立审查会话，作者模型未核实

**Scope** 49 个文件，`m4/M4-08-office-editor` 相对 `github/main` 的 `14b8739`，包括 29 个已跟踪文件、19 个新增实现及测试文件和后续补入的部署说明

**Verdict** Approve

## Summary

本次变更新增资料库办公文件的 WOPI 编辑、按版本生成的 PDF 预览及迁移 `0041g`。初审结论为 **Blocked**，原因是编辑器可能收到主站会话 Cookie，旧窗口也可能在下载失败后取得覆盖新版本的权限。实施方在审查期间修正了两项阻塞问题及下列其他问题。对修正后的代码和回归用例做静态复核后，未发现仍需阻止合并的问题。

## 初审发现与复核

下表中的行号对应修正后的文件。

| 初审发现 | 复核结果 |
| --- | --- |
| 🔴 编辑器与主站同名但端口不同时，浏览器会向编辑器发送主站会话 Cookie。 | 已修复。`src/mantle/core/settings.py:155`、`src/mantle/files/office_discovery.py:93` 和 `clients/web/src/features/viewers/office.tsx:71` 均比较主机名。`tests/unit/test_office_transport.py:67` 覆盖同名不同端口和域名尾点。 |
| 🔴 旧窗口下载新版本时，网关在打开对象和传输正文前就更新了可写版本。读取失败后，旧内容可能覆盖较新的保存结果。 | 已修复。`src/mantle/files/office.py:61` 仅在读取完整结束且字节数相符后重新核对当前文件和打开记录，随后才更新版本。`tests/integration/test_office.py:84` 对比中断和完整读取后的加锁结果。 |
| 🟠 已打开的文件被普通上传替换后，旧会话可能读取同名的非 ZIP 内容。 | 已修复。`src/mantle/files/office_metadata.py:63` 对每次快照校验非空文件的媒体类型。`tests/integration/test_office.py:211` 覆盖替换后读取、加锁和准备保存均被拒绝。 |
| 🟠 文件保存可能无限等待请求体，占满普通上传共用的两个名额。 | 已修复。`src/mantle/gateway/routes/office.py:169` 为编辑器单独限制并发。`src/mantle/gateway/routes/wopi.py:141` 将接收时间限制在 120 秒，超时或断开时退出。`tests/unit/test_office_transport.py:114` 核对超时后名额已释放且未暂存。 |
| 🟠 原有回调用例未覆盖个人令牌、强制启用 MFA 和上传期间注销。 | 已补充。`tests/integration/test_office_http.py:106` 先确认个人令牌有普通资料库权限，再核对办公入口拒绝。第 173 行和第 251 行分别覆盖策略收紧与暂存后注销，后者还检查版本数保持不变。 |
| 🟡 版本历史会展示内部消息标记，路线图 Q3 仍把编辑器列为待选。 | 已修复。`src/mantle/files/office.py:137` 沿用默认空版本说明。`docs/roadmap.md:375` 已记录选用 Collabora Online。 |

## Strengths

* 三张新增表均使用强制行级安全、属主不可变触发器和含属主的复合外键。按用户加锁的写事务同时保护编辑器保存、分块上传完成、版本恢复和上级目录变更。
* 预览任务按版本与尝试编号核对结果，迟到的转换无法覆盖重试。清理文件时会一并扣减 PDF 引用。OpenAPI 中原有路径和模型定义保持不变。

## Test coverage

静态检查了签名和密钥轮换、锁状态、内存与 PostgreSQL 双实现契约、HTTP 回调、前端表单和历史 PDF 的用例。审查会话未运行测试、访问外部网络或核验远端合并状态。

真实 Collabora 和 Gotenberg 容器、反向代理与签名互通、真实文件往返保存均待联调。m30 旅程 6 中，机器人在 Word 选区提出可接受修订的能力仍待接入和验收。以上事项不计入本次静态审查通过的范围。
