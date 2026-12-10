# M2 退出验收

2026-12-10 · 基线 `main@935eaacf` · M2-20

| 验收项 | 结果与证据 |
| --- | --- |
| 多机器人同时工作 | 旅程 7 使用正式 Web 构建、回环网关和临时 PostgreSQL。第一个机器人有三个活动任务时，另一个机器人能独立回复并完成任务。 |
| 旅程 7 的任务选择与并发限制 | 三个活动任务均出现在澄清选项里。用户选中的任务接收原消息。第四项排队，取消其中一项后队首进入运行，其它活动任务继续。 |
| 模拟供应商用量对账 | 同一批 10 次请求中有 9 次正常结算。两侧输入 10,800、缓存 1,800、输出 2,700、推理 180 token，金额均为 0.0297 USD，差异为 0%。 |
| 真实供应商用量对账 | 待提供同一账户、同一时间范围的脱敏对账数据。参考 [m27 §7](../specs/modules/m27-model-gateway.md#7-测试与验收)。 |
| 持续事件负载 | Linux 参考环境以生产事件循环完成 30 秒负载，三轮均在每秒 549.03–550.01 条，交付 p95 为 22.37–28.61 ms。每轮 1,000 条连接收齐 330,000 帧。Windows 30 秒复测为每秒 418.54 条，交付 p95 44.54 ms，收齐全部帧。[同机对照与夜间验收](https://github.com/CkEFFAF/mantle/actions/runs/48523267526) |
| 记忆检索 | 临时 PostgreSQL 中每租户十万条记忆，正文检索含访问元数据更新的 p95 为 75.46 ms。迁移 0032 让读策略按语句复用租户设置，保留个人、群组和全局的行级隔离。M2-07 已完成扩展对比，默认保留逐字短语检索。[三方基准](m2-cjk-search.md) |
| Web 性能 | 正式构建首屏包体 gzip 后 178,120 字节，低于 300 KB 预算。本机 Edge 用模拟供应商分轮测量，每轮发送八条消息。会话历史刷新合并后，被取消的历史请求从 21 次降到 0 次。最终候选的发送确认最长为 55.9 ms，模拟供应商首段响应就绪到首次显示为 44.93–86.43 ms。真实用户 INP 待测。 |
| 评审 | 本轮独立代码复核发现显式路由选择已禁用模型，以及用量落库前释放预扣两处问题。已修正并增加回归。迁移 0032 和事件分发另经独立复核。R-M2 的 Claude 整库评审待确认。 |

## 持续事件吞吐复测

旧压测在 pytest 已启动的默认异步循环里运行网关。Linux 上 Mantle 的 Uvicorn 入口会自动选用已安装的 `uvloop`。压测现在使用相同的选择方式，继续检查每秒至少 500 条提交、交付 p95 低于 200 ms、送达完整性和租户隔离。[Uvicorn 事件循环](https://uvicorn.dev/concepts/event-loop/)

同一台 4 vCPU Linux 运行器上，两个循环各交错运行三轮。每轮由 8 个写入者按每秒 550 次的计划速率提交持续 30 秒的负载，四个进程维持 1,000 条认证连接。以实际提交时间计算吞吐。

| 循环 | 持续吞吐（条/秒） | 交付 p95 | 调度滞后 p95 | 循环线程平均 CPU 时间 |
| --- | ---: | ---: | ---: | ---: |
| `uvloop` | 549.03–550.01 | 22.37–28.61 ms | 5.43–63.14 ms | 17.61 s |
| Python 内置 `asyncio` | 528.43–549.34 | 28.08–38.02 ms | 150.08–1,567.40 ms | 19.54 s |

六轮都达标，`uvloop` 的 CPU 时间少约 10%。独立的 Linux 夜间任务也达到每秒 550.01 条、交付 p95 23.29 ms。历史上每秒 429.39 条的低值保留在记录中，六轮对照尚不足以确定当时的成因。[六轮 JSON 与运行器信息](https://github.com/CkEFFAF/mantle/actions/runs/48523267526#artifacts) · [历史波动](https://github.com/CkEFFAF/mantle/actions/runs/48516211354)

## 供应商兼容性

OpenCode Go 使用官方的聊天、模型和配额地址。配额解析覆盖 5 小时、每周与每月窗口。回归样本按公开接口结构构造，Extra Usage 字段缺失时显示未知。聊天请求使用 Mantle 的 User-Agent 与同一会话的稳定标识。[OpenCode Go 用量](https://opencode.ai/docs/console/go/#usage) · [客户端地址](https://opencode.ai/docs/console/harnesses)

真实对账需要相同的 UTC 时间段、账户、模型和币种。应保留请求计数、供应商报告的 token 和费用，以及对应的 Mantle 汇总。OpenCode 的标价和实际扣减是两种金额，比较估算花费时以对应的标价口径匹配。两侧金额均为零时检查相等。其它样本计算 `abs(实际值 − 供应商报告值) / 供应商报告值`，门槛为 2%。[OpenCode 费用字段](https://opencode.ai/docs/console/api/inference#cost) · [DeepSeek 用量口径](https://api-docs.deepseek.com/quick_start/token_usage/)

## 复现

先在 `clients/web` 执行 `npm ci`、`npm run build` 和 `npx playwright install chromium`，再从仓库根目录运行下列命令。测试使用隔离的 PostgreSQL 和模拟供应商。

```sh
uv run --locked pytest tests/integration/web_m2_journey.py -s
uv run --locked pytest tests/integration/event_delivery_load.py tests/integration/memory_recall_load.py -s
```

夜间工作流保留浏览器证据和基准 JSON。合并验收使用 PR 候选版本对应的 Linux 运行结果。M2 的默认启用须等路线图的退出条件齐备。[PR #39](https://github.com/CkEFFAF/mantle/pull/39)
