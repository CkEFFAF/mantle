# Review, m7/M7-06-migration-rollback, 2026-12-16

**Reviewed by**: GPT-6.2-Sol (author on Codex GPT-6 primary)
**Scope**: 12 files, m7/M7-06-migration-rollback vs github/main
**Verdict**: Approve

## Summary

最终复核范围为基线 `80004ccdfd0ed0e305c2eed825ce9a7616eb9095` 至固定树 `f8e83fd250e73f59f0be8c3f7ff3facf942bf013`。变更在真实 PostgreSQL 的 Alembic 事务结束前注入版本写入错误，验证三次迁移失败后的持久状态和随后重试。发布文档将本轮结论限于合成库的单次事务，并保留升级程序、正式快照及设备更新的验收缺口。初审指出的周度工作流触发路径和验收证据缺口均已修复。

## Strengths

- 断言同时匹配 PostgreSQL 错误类型、版本表与测试约束，能够排除连接、权限或其他约束错误。
- 用新连接比较版本、表结构、两张表的 RLS 状态和数据视图，并保留正常路径作为对照。演练与发布材料明确保留正式升级与回退待验项。

## Test coverage

静态复核。已检查首次升级的 DDL、保留资料库数据的降级策略、再升级的策略移除，以及任何一次预期错误后重试成功的断言。故障报告在一次性数据库清理完成后写入，周度 CI 还要求正常测试与恢复演练通过。已核对提交中的脱敏报告记录了三次回滚，验收记录标明 Windows、PostgreSQL 16、测试基线和与最终树一致的测试文件对象 ID。本次评审未运行测试或数据库。三次注入的范围以带数据的迁移路径为限，空资料库来源的降级分支、跨版本部署与已提交升级后的自动回退需要各自的验证。
