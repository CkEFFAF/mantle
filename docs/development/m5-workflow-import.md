# M5-09 工作流导入

网关与 worker 使用同一数据库、密钥及功能列表。升级至 `0046`，按需启用 `MANTLE_FEATURES=m1,m2,m3,m4,m5`。本项复用 `0045` 的工作流表和执行引擎。

## 在网页试跑

1. 打开「自动化」的「工作流」，进入 `/automations/workflows`。点击「导入工作流」并选择格式。输入框为空时可直接填入示例，也可以粘贴内容或选择 UTF-8 文件。请先移除密钥、凭证和隐私内容。
2. 如果包含任务或审批，选择要绑定的本人机器人。点击「检查并预览」，按提示重新验证身份。逐项查看转换结果。位置编号从 1 开始，按源文件的实际顺序计数。任何错误都会阻止整份保存。
3. 确认保存后查看工作流详情。启动会产生一条新的实际运行。计时、任务、审批和通知沿用原引擎的权限、租约、取消与恢复规则。打开运行链接即可重看该次进度，关联任务和审批可从步骤中直接打开。
4. 示例等待三秒后向收件箱发送一条通知。步骤完成表示已持久入队。外发渠道仍需[单独验证](m5-channels.md)。

## 支持范围

| 输入 | 支持 | 整体拒绝的例子 |
| --- | --- | --- |
| n8n JSON | 单个 `n8n-nodes-base.manualTrigger`，按 `connections.main` 连成单链。显式时长的 `wait` 支持正整数秒、分、小时、天。忽略无操作连接节点 `noOp` 和独立说明 `stickyNote` | 禁用节点、凭证、脚本、动态表达式、未知节点、分叉、非零端口、断链和循环 |
| GitHub Actions 风格 YAML | 省略触发器或使用无参数的 `workflow_dispatch`。作业内步骤顺序执行，无依赖的并列作业变为并行分支。后继层必须完整等待上一层。省略运行器，或使用 `ubuntu-latest`、`mantle` 作为格式标记 | 其他触发器、环境变量、自托管运行器、第三方动作、条件、矩阵、部分汇合、未知依赖和循环 |
| 字面指令 | `run: sleep 3` 转为三秒等待。单条静态 `echo` 转为 Mantle 收件箱纯文本通知 | 组合命令、插值、重定向或其他 Shell 逻辑。不会调用 Shell |
| Mantle 声明式扩展 | `mantle.task`、`mantle.approval`、`mantle.notify`、`mantle.wait` 使用 n8n 的 `parameters`。YAML 写成 `uses: mantle/task@v1` 等，参数放在 `with` 下 | 外部机器人 ID、任意动作、仓库下载、外部服务凭证 |

扩展是转换器识别的本地标记。任务接收 `title` 和可选的 `description`，审批接收 `summary`，通知接收 `text`，等待接收 `seconds`。导入后统一由用户手动启动，不迁移外部计划和活动状态。输入最多 128 KiB，最多 128 个节点。YAML 不解析对象构造器，拒绝锚点、别名、显式标签、合并键和多文档。两个格式均拒绝重复键，转换后仍须通过 M5-04 的图校验。网关读取请求时限制 JSON 信封大小，允许每个源字节最多六个转义字节及额外 4 KiB。超限返回 413。每个网关进程最多同时转换两份输入，繁忙返回 429。

```yaml
name: 核对实验结果
on: workflow_dispatch
jobs:
  pause:
    steps:
      - run: sleep 3
  check:
    steps:
      - uses: mantle/approval@v1
        with: {summary: 请核对实验输出}
  report:
    needs: [pause, check]
    steps:
      - uses: mantle/notify@v1
        with: {text: 核对完成}
```

## API 与回归

两个 POST 端点均要求本人的近期浏览器认证和 CSRF。服务端返回不可缓存的预览。导入文件只参与内存转换，定义表保存转换后的图。确认和启动分开使用新的幂等键。网络中断时同一意图重用原键。浏览器在当前登录用户的内存缓存中按预览摘要保留尚未收到确认的键。重开导入区并再次预览相同内容可复用该键，刷新整个页面或重新登录后请先查看列表，避免重复创建。

- `POST /v1/workflows/import` 接收 `format`（`n8n` 或 `github_actions`）、字符串 `source` 与可选 `bot_id`。返回 `definition`、`digest` 和 `issues`。不支持时前两者为空，诊断只含位置与错误类别。
- `POST /v1/workflows/import/confirm` 接收原输入与预览的 `digest`，使用 `Idempotency-Key`。摘要绑定格式、输入、机器人和转换结果，用于检查内容一致性。摘要不授予任何权限。服务端再次转换并在保存事务复查权限。图变化或转换失败返回 422，找不到本人资源返回 404。成功时返回编号、版本，来源为 `import`。
- 单元测试 `tests/unit/test_workflow_import.py`。真实网关和 PostgreSQL 验证见 `tests/integration/test_workflow_api.py`。浏览器流程见 `clients/web/e2e/m2.spec.ts`。
