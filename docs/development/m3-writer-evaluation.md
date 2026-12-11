# M3 写入器评估用例

仓库提供 60 条合成标注情节，中英各 30 条。样本均为符合写入条件的已结束运行，按用例时间重放。每组覆盖新增、追加证据、更新、取代、过期、询问和无需写入。标注比较实际执行的操作与待确认提议。 [用例](../../tests/fixtures/memory/writer-cases.jsonl)

运行评估时，使用固定快照的写入器处理每条情节，再将实际提交或发出询问的操作记录为 JSON Lines。每行包含用例的 `id` 和 `operations` 数组。新增、更新和取代的 `meaning` 来自对实际写入文字的独立归一化。引用目标使用输入里的记忆标识；无需写入时提交空数组。

```sh
uv run --locked mantle-eval run writer \
  --cases tests/fixtures/memory/writer-cases.jsonl \
  --replay /path/to/writer-replay.jsonl
```

命令只输出汇总指标。按实际提交计算的新增和取代精确率须各达到 0.85，对已确认记忆的错误替换须为零。待确认提议单独统计。报告列出两种操作各自的期望数、提交数、召回率和按语言分组的完整匹配数。遗漏、重复或未知用例会使运行失败。

`meets_operation_thresholds` 只反映上述精确率与错误替换门槛。比较写入模型时，结合实际回放覆盖情况与尚待接入的场景测试一并评估。

本次用例与评分器面向 M3-05 的录制回放。模型运行与选型、场景用例门槛、个人集、LongMemEval 和 Octopus 重放仍由 M3-02 与 M3-10 跟踪。
