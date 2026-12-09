# M1 代码评审：`review/m1`

评审对象：分支 `review/m1`，头提交 `6c7dbe4`（相对 `main` 的 `35c47dd`：37 个提交，231 个文件）。评审日期 2026-12-09。

## 结论

可以合并，但合并前先修复 **R1**（锁定期间泄露口令是否正确）。其余问题可以在合并后作为 M1 收尾工作项处理。

- 托管 CI（Mantle CI）在 `6c7dbe4` 上通过；分支以 `main` 为祖先，可快进合并。
- 覆盖路线图 A-02 至 A-16、B-01 至 B-09、C-01 至 C-07。B-10（真机设备实验室）需要人工完成，不在分支内。
- 规格偏离都已在 `docs/specs/` 中更新并说明（迁移编号、口令格式 v2、拒绝表用 scrypt 摘要、滑块邮件替代流程、管理端 HTTP 约定等），符合 AGENTS.md 的要求。

整体质量高：SQL 全部参数化；新租户表都启用并强制 RLS、带属主不可变触发器和复合外键；登录前的查找全部走固定 `search_path` 的 `SECURITY DEFINER` 函数；秘密比较使用 `compare_digest`；设备端的密钥文件权限、证书校验和 CSR 持有证明都处理得当。

## 发现

### 高

**R1 锁定期间仍校验口令，并以不同响应暴露口令是否正确**

- 位置：`src/mantle/auth/login.py` `LoginService.login`；`src/mantle/substrate/auth.py` `fail_login`、`finish_login`。
- 现象：账户被锁定后，登录请求仍然执行口令校验。口令错误返回 `401 unauthenticated`，口令正确返回 `423 locked`。锁定期间的失败也不会延长锁定。`tests/integration/test_login_store.py` 断言了这一行为。
- 影响：锁定只阻止签发会话，不阻止猜测。攻击者在锁定期间可以继续猜口令，并从 401 与 423 的差异得知猜中；剩下的限制只有滑块（可被自动化）和每个 IPv4 /32 每 15 分钟 50 次（可分散来源）。
- 修复：
  1. 在校验口令之前读取锁定状态；锁定中直接拒绝，不调用 `PasswordHasher.verify`，也不计数。
  2. 锁定中的响应与口令是否正确无关。建议统一为 `423 locked` 加 `Retry-After`（锁定本身已通过邮件告知账户持有人，对已存在账户不构成新的枚举信息）；为避免借此枚举账号，不存在的登录标识在同一标识失败达到 10 次后也返回相同的 423。
  3. 测试：锁定期间用正确和错误口令各请求一次，响应体与状态码逐字节相同，且没有新增失败计数；锁定到期后正确口令可以登录。

### 中

**R2 `GET /v1/auth/session` 每次都轮换 CSRF 令牌**

- 位置：`src/mantle/gateway/routes/login.py` `session_status` → `SessionService.refresh_csrf`；前端 `clients/web/src/api/client.ts`。
- 现象：同一会话打开两个标签页时，一个标签页加载或刷新会话查询就会使另一个标签页的 CSRF 令牌失效；后者的下一次写请求先收到 403，再取令牌（又一次轮换）后重放。跨站的顶层 GET 导航（`SameSite=Lax` 会带 Cookie）也能触发轮换。
- 说明：这是我在 m26 规格里写的要求（“每次调用轮换”），实现照做了。规格本身不合适。
- 修复：CSRF 令牌在会话内保持稳定，只在登录、二次验证、step-up 以及会话轮换时更换；`GET /v1/auth/session` 只返回当前令牌，不修改状态。需要同时更新 m26 §3 端点表。由于数据库只存令牌的哈希，实现方式二选一：每个会话用 HMAC(会话令牌哈希, `token_hmac_key`) 派生 CSRF 令牌（无需存储），或在会话行中加密保存 CSRF 令牌。
- 测试：两个客户端共享会话交替写入，不出现 403。

**R3 以 `mantle_owner` 为对象的宽泛策略**

- 位置：迁移 0011、0013、0014、0015 中的 `token_prefix_resolution`、`enrollment_claim_*`、`device_identity_lookup`、`device_link_update`、`device_invite_claim`、`device_grant_claim`、`guest_capability_lookup`。
- 现象：这些策略的条件是 `session_user = 'mantle_app'`，对 `mantle_owner` 生效。结果是：**任何**属主为 `mantle_owner` 的 `SECURITY DEFINER` 函数，只要从应用连接调用，就能读到（共享相关的表还能写）所有租户的设备、令牌、邀请与授权。当前每个函数自身的条件是正确的，但以后新增的任何 `mantle_owner` 函数会悄悄继承跨租户访问；目录测试也没有覆盖这些策略。
- 修复（二选一，倾向第一种）：
  1. 新建专用的 `NOLOGIN` 角色（如 `mantle_lookup`），只授予各函数需要的列与行权限，把上述函数的属主改为该角色，策略改为 `TO mantle_lookup`；
  2. 至少在目录测试中固定“非租户策略”的完整清单（表、策略名、角色、命令），新增策略必须显式更新清单并在评审中说明。
- `mantle_redeem_invitation` 没有像访客函数那样检查 `p_grantee = current_setting('mantle.user_id')`，建议补上，作为纵深防御。

**R4 事件追加使用实例级咨询锁**

- 位置：迁移 0005 `mantle_lock_event_append`（`pg_advisory_xact_lock(473241, 1)`，语句级触发器）。
- 现象：任何写事件的事务都持有同一把锁直到提交，所有租户的业务写入因此串行。规格已说明这样做是为了让游标不跳过延迟提交的行。
- 影响：M1 的写入量下没有问题；M2 的目标是每秒 500 个事件（m29），届时会成为瓶颈，长事务还会阻塞所有人。
- 建议：M2-06（分发器）之前改为不需要全局锁的方案：分发器按 `id` 读取时，只推进到“没有更早的进行中事务”的位置（用 `pg_snapshot_xmin(pg_current_snapshot())` 配合在事件行上记录 `xid8`），或者按事务提交顺序写入单独的 outbox 序列。在此之前，把 m29 的事件吞吐基准加入每晚基准，以便看到退化。

### 低

- **R5 作业领取每次都对全部合格作业开窗计算**（`admin.claim_jobs` 的 `eligible` CTE）。积压很多时（M3 的嵌入、导入）每次领取的开销随积压量线性增长。建议在 M3 前先按 `(lane, run_after)` 取有限的候选集（如前 1,000 条），再在其中按属主轮转。
- **R6 邮件替代挑战先消费原挑战再检查限速**（`SliderService.issue_email`）：被限速时原滑块挑战已失效，用户必须重新开始。调换顺序即可。
- **R7 测试依赖同时包含 `httpx` 与 `httpx2`**：只有两个单元测试仍用 `httpx`，统一到一个即可。

## 合并步骤

1. 在 `review/m1` 上修复 R1（单独提交，附测试），CI 通过后从 `review/m1` 开 PR 合并到 `main`。
2. PR #10 至 #14（`m1/A-02`、`A-04`、`A-05`、`A-06`、`B-01`）是这些工作项较早的版本，内容已经以修订后的形式包含在 `review/m1` 中。合并 `review/m1` 后关闭这些 PR 并删除分支，不要单独合并。
3. 合并后按 AGENTS.md 更新 `docs/roadmap.md`：§3 中各项状态；§6 迁移编号表改为实际编号（0007 登录浏览器绑定 … 0016 作业队列），并把后续预期编号顺延到 0017 起。
4. R2、R3 作为 M1 收尾工作项（建议编号 A-17、B-11）在 M2 开始前完成；R4 放入 M2-06 的范围；R5 放入 M3 之前。
5. B-10 设备实验室需要真机，按 m04 §7 完成并记录到 `docs/development/m1-device-lab.md`。
