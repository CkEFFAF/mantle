# Review, m4/M4-09-command-search, 2026-12-13

**Reviewed by** GPT-6 Codex，独立审查会话，作者模型未核实

**Scope** 46 个文件，`m4/M4-09-command-search` 相对 `github/main` 的 `0ab683a`，含 33 个已跟踪文件和 13 个新增文件，不含本报告

**Verdict** Approve

## Summary

M4-09 增加工作区命令面板和七类全局搜索结果。初审结论为 **Changes requested**，主要问题是长会话定位、记忆开关与测试预期冲突，以及详情权限的回归覆盖不足。复核修订后的实现和测试后，初审三项主要问题和两项次要问题均已解决，未发现仍需阻止合并的问题。

## 初审发现与复核

| 初审发现 | 最终静态复核结果 |
| --- | --- |
| 🟠 较早的消息超过十页后被误报为不可见。 | `clients/web/src/features/conversations/page.tsx:33` 用目标 UUID 的后继值作为排他上界，只读一行。原接口在 `src/mantle/gateway/routes/conversations.py:326` 校验会话读取权限。前端再核对消息、会话和撤回状态。`clients/web/e2e/m2.spec.ts:896` 同时断言正确定位和拒绝相邻行。 |
| 🟠 关闭记忆时的请求与用例冲突。 | `clients/web/src/features/workbench/palette.tsx:69` 请求前排除未开放的记忆。`clients/web/e2e/m2.spec.ts:739` 断言六类参数，第 876 行开始的用例覆盖开启记忆时的默认请求、移动端详情和唯一返回按钮。 |
| 🟠 只读记录和结果跳转缺少回归保护。 | `clients/web/src/features/workbench/palette.tsx:42` 等待重新获取记录并核对 ID 和范围，第 201 行显示非可信来源。`clients/web/e2e/m2.spec.ts:819` 覆盖同组只读、范围变化、权限收回和列表外任务，第 861 行验证个人笔记进入原面板。 |
| 🟡 非对称大小写映射可能导致存储结果不一致。 | `src/mantle/substrate/search_protocol.py:28` 统一逐字符小写处理并补充单向映射。`tests/integration/test_search_directory.py:67` 核对两种实现对重音字符、`ẞ`、中文目录和回收站的处理。 |
| 🟡 内存成员目录缺少多组契约用例。 | `tests/integration/test_search_directory.py:90` 在两种实现上检查空组、可见组过滤、限额前去重、时间和同时间的顺序。第 113 行另查 PostgreSQL 在旧成员快照下拒绝已撤销成员。 |

审查期间还核对了以下修订。

- `src/mantle/gateway/search_coordinator.py:111` 保留未完成的清理任务引用，最多等待清理 10 毫秒。`tests/unit/test_search_coordinator.py:87` 模拟慢回滚，检查已完成类别能先返回。
- `src/mantle/gateway/routes/search.py:95` 使用注入时钟，`src/mantle/substrate/memory.py:170` 和 `src/mantle/substrate/memory_fakes.py:376` 都先过滤过期记忆。`tests/integration/test_memory_store.py:587` 覆盖到期边界和单条限额。
- `src/mantle/substrate/search.py:44` 批量查询同组成员，`src/mantle/substrate/conversations.py:207` 在搜索语句中取回会话范围，避免逐组或逐会话调用。
- `tests/integration/test_conversations_http.py:233` 使用有效个人令牌验证拒绝，同时核对 M2 不开放文件搜索。

## Strengths

- 搜索按浏览器会话绑定租户，复用当前组成员检查。资料库从有效根目录递归，限制同一属主和范围，并跳过已删除的目录。
- 全局排序有稳定的同分顺序。超时保留完成的类别，前端忽略迟到的旧查询结果，跳转链接仅使用必要标识和范围。

## Test coverage

静态核对了 pytest 的排序、超时、授权、跨租户与存储契约，Vitest 的本地命令、前缀和键盘选择，以及六个 Playwright 场景。浏览器用例通过模拟 HTTP 响应验证交互，实际后端授权另有集成用例。本次独立审查未运行测试或测量性能，完整回归由实施会话负责。

已核对使用说明和模块规格中的搜索类别、命令前缀及超时行为。设备路径索引持久化待定，原因是当前工程没有已索引设备目录，授权与撤销策略仍需明确。合并复核文档中的运行数据由实施会话提供，本次未独立核验运行数据或远端合并状态。
