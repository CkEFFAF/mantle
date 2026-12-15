# M5-04 持久工作流

## 启用与试跑

先备份并迁移到 `0045`。网关和 worker 使用同一版本、数据库与数据密钥，设置 `MANTLE_FEATURES=m1,m2,m3,m4,m5`，再启动两个进程。工作流路由依赖 `m2,m5`，工作流通知由 `m4` 收件箱投递。需要按工作流限制 token 时，使用单个网关进程。多台 worker 通过 PostgreSQL 咨询锁选主。

使用本人的浏览器会话。所有写请求携带当前 `X-CSRF-Token`，并要求近期身份验证。创建、启动和发信号时，各生成一个新的 UUID 作为 `Idempotency-Key`。遇到网络超时，使用原键和原请求体重试同一次操作。

1. 向 `POST /v1/workflows` 发送下方定义。返回的 `id` 和 `version` 用于启动运行。
2. 向 `POST /v1/workflows/{id}/runs` 发送 `{"version":1,"inputs":{}}`，保留响应里的运行 ID。
3. 通过 `GET /v1/workflow-runs/{run_id}` 查到 `release_gate` 正在等待后，向 `POST /v1/workflow-runs/{run_id}/signal` 发送 `{"node_id":"release_gate","attempt":1,"name":"release","payload":{"ok":true}}`。
4. 计时和信号两个分支均结束后才执行通知。查看收件箱的「工作流进展」及运行的 `steps`、`stop.reason`。无信号时 10 分钟后等待失败。可提前调用 `POST /v1/workflow-runs/{run_id}/cancel` 取消。

```json
{
  "name": "等待发布确认",
  "graph": {
    "nodes": [
      {
        "id": "prepare",
        "kind": "parallel",
        "branches": [
          [{"id": "cooldown", "kind": "wait", "seconds": 3}],
          [{"id": "release_gate", "kind": "wait", "signal": "release",
            "condition": "signal.ok == true", "timeout_seconds": 600}]
        ]
      },
      {"id": "ready", "kind": "join"},
      {"id": "report", "kind": "notify", "text": "发布条件已满足，请复核。"}
    ]
  }
}
```

`GET /v1/workflows` 列出定义，`GET /v1/workflows/{id}` 读取图。使用 `PATCH /v1/workflows/{id}` 和 `{"version":1,"enabled":false}` 停用，或使用 `DELETE /v1/workflows/{id}?version=1` 删除。版本不匹配或信号过期返回 409，跨属主读取返回 404。修改和删除都不改变已启动的运行。

## 节点与约束

节点按列表顺序执行。单个图最多 128 个唯一节点、8 层嵌套、展开 512 步，图大小不超过 64 KiB，启动输入和信号载荷各不超过 16 KiB。步骤的 `attempt` 是该节点在本次运行里第几次到达，重放不会增加它。

| 节点 | 用法 |
| --- | --- |
| `task` | 指定 `bot_id` 与 `task_template`，至少提供 `title`。创建关联任务，等到任务完成。把输入和先前步骤结果作为不可信上下文，任务继续执行机器人的权限、模型和设备策略。 |
| `tool` | `tool` 只允许 `records.get`，`args` 提供本人记录的 `record_id` 和 `field`。输出限 2 KiB 内的标量。写入、设备等动作走任务和权限检查。 |
| `wait` | 三选一使用 `seconds`、具名 `signal`、记录 `metric`。后两者允许 `timeout_seconds`。信号条件可读取 `signal`、`inputs` 和 `steps`。 |
| `approval` | 提供 `bot_id` 与 `summary`。在 `/approvals` 由本人一次性批准或拒绝，默认 24 小时过期。不给设备授权，也不写永久规则。 |
| `branch` | 通过受限 CEL 条件 `condition` 从 `if_true`、`if_false` 选择分支，决定随步骤保存。 |
| `parallel` 和 `join` | 2 到 12 个非空分支，紧接一个汇合节点。分支任务可并行，账本按运行串行推进。 |
| `loop` | `body` 最多执行 `max_iterations` 轮（1 到 100）。每轮开始前检查可选的 `until` 条件、记录指标和总停止条件。 |
| `notify` | 将 `text` 作为纯文本发送到收件箱。步骤完成表示已持久入队。收件箱暂停时等待恢复投递。 |

## 停止和故障处理

- `graph.stop` 可组合带时区的 `deadline`、`max_tokens` 和 `metric`。指标提供 `record_id`、`field`、`op`（`gte`、`lte`、`gt`、`lt`、`eq`）与数值 `value`。到达全局停止条件后正常结束并记录原因，未完成的关联任务和审批随之取消。拒绝审批、等待超时和子任务失败都会结束运行并记录失败原因。
- 预算覆盖经模型网关并归属本次工作流任务的调用。按 [m27](../specs/modules/m27-model-gateway.md) 在用户锁内共享在途预扣，请求估算超过可用余额时即使尚有余额也会停止。实际输入和输出 token 随用量记录同事务累加，后台只读当前运行行。供应商实际计量可能高于估算，跨网关进程的预扣尚未共享。
- 运行固定加密的图和输入快照，步骤按 `(workflow_run_id, node_id, attempt)` 去重。等待中的任务、审批、指标及预算通常每秒检查一次。纯计时等待按下次到期时间入队。只有信号且未设置超时时可一直等待，期间可以手动取消。
- 状态、关联对象、事件和下一次唤醒在一个事务里提交。进程中断后，worker 重领过期作业。重试耗尽时，持有锁 `(473241,12)` 的进程每批最多领取 100 个待清理作业，换新作业 ID 后按修订执行。当前修订以 `wake_exhausted` 失败并取消待办，旧修订安全跳过。清理本身再次耗尽时延迟一分钟再试。
- [M5-07](m5-panels.md) 提供任务与触发器面板。工作流使用上面的结构化图，已接通 [M5-08 通知渠道](m5-channels.md)与 [M5-09 工作流导入](m5-workflow-import.md)。

## 验证与回滚

用例见 [状态机](../../tests/unit/test_workflows.py)、[模型网关](../../tests/unit/test_model_router.py)、[事务与真实队列](../../tests/integration/test_workflow_store.py)、[浏览器身份 API](../../tests/integration/test_workflow_api.py) 和 [收件箱](../../clients/web/e2e/m2.spec.ts)。外部模型使用模拟响应，重启测试通过重建引擎和 worker、注入事务故障和过期租约覆盖重放路径。

暂停新启动操作，等待在途运行结束或由本人取消，检查收件箱投递并再次备份。停止相关服务后才能降级到 `0044`。迁移遇到未结束的运行会拒绝降级。降级会移除定义、运行、步骤和工作流审批，清除现有任务的运行关联。需要恢复历史时请从备份还原。
