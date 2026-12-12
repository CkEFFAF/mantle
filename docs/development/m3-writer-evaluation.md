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

## M3-05 实际模型回放

[录制文件](../../tests/fixtures/memory/writer-recording.jsonl)保留全部 60 次本地推理的 JSON 回复，包含错误判断和空操作。每个样本只向模型提供固定情节和该作用域内仍有效的候选，最多一条。候选检索使用固定二维向量，隔离嵌入模型的差异。这个实验不衡量向量检索质量。每个快照只有一条消息，直接从已入队的情节开始。真实的多轮触发和多消息引用由独立的作业集成测试与单元测试覆盖。

| 指标 | 结果 |
| --- | --- |
| 新增精确率、召回率 | 16/18（88.9%）、16/16 |
| 取代精确率、召回率 | 6/6（100%）、6/8 |
| 错误改动已确认记忆 | 0 |
| 命中预期询问 | 4/6 |
| 完整匹配 | 50/60，中文 26/30，英文 24/30 |

同一组回复首次回放得到 45/60。一条历史描述被写成当前事实，部分转述变成了用户已确认的语气。现在写入器依据引用原文识别回顾和举例，单条助手建议以原文询问，保留原始回复不变。仍有两次错误新增，一次把已经到期的安排作为新事实，另一次把校准记录补充作为新结果。两条待取代的暂定流程带有不可信来源，整次比较按最低信任处理，保留旧内容。另有两条应询问是否停用的规则被提议为取代。

本轮对同一套公开用例做过提示和规则调试，结果是回归基线。它没有衡量新业务数据上的泛化能力。个人查询、LongMemEval 和 Octopus 重放由 M3-10 跟踪。

### 重放与复现

在专用测试数据库运行以下命令。CI 不启动模型。测试逐条核对请求指纹、租约、实际谱系与待答问题的正文、取代链和已确认正文，最后对实际结果计分。对新事实、偏好变化、矛盾询问和无需写入的情节另做逐条断言。上下文测试检查跨项目与机器人泄露，写入器测试检查工具和助手的投毒文本。

```sh
uv run --locked pytest -q tests/unit/test_context_compiler.py tests/unit/test_memory_writer.py
uv run --locked pytest -q -s tests/integration/test_memory_writer_replay.py tests/integration/test_memory_writer_store.py
```

本地模型使用 Qwen3-8B Q4_K_M，权重 SHA-256 为 `d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785`。设备为 RTX 3060 Laptop，llama.cpp b13171，Vulkan。不同推理后端可能生成不同回复。新录制写到独立文件，原始录制的请求指纹由同版本提示和固定快照重建。新录制在调用时记录指纹。

```sh
llama-server --model qwen3-8b-q4_k_m.gguf --alias qwen3-8b --host 127.0.0.1 --port 63328 \
  --device Vulkan1 --gpu-layers 99 --ctx-size 4096 --flash-attn on \
  --cache-type-k q8_0 --cache-type-v q8_0 --batch-size 128 --ubatch-size 64 --parallel 1 \
  --reasoning on --reasoning-format deepseek --reasoning-budget 160 --temp 0 --seed 17705 --no-ui
uv run --locked python -m sim.record_writer --url http://127.0.0.1:63328 \
  --model qwen3-8b --output /tmp/mantle-new-recording.jsonl
```

只归一化实际新增、更新、取代和询问的正文。为新录制每行的 `meanings` 填入从实际正文到独立语义标签的映射。无正文的操作留空。保留归属、时态和否定，不能根据期望操作回填结果。复查后替换录制文件运行回放。回复、引用顺序、作用域、提示和正文的变化都必须重新核验。
