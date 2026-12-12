# M3-10 评估基线与回放

## 当前结论

| 验收 | 观测结果 | 状态 |
| --- | --- | --- |
| 公开会话检索 | 120 道问题，前五召回率 68.4583%，111 题至少覆盖一个证据会话，56 题覆盖全部证据会话 | 首次基线已建立 |
| 个人召回 | 需本人提前写好的 100 条独立查询，前五召回率至少 80% | 待验收 |
| Octopus 提示长度 | 需 50 个已导入会话，Mantle 每轮输入 token 中位数至少降低 30% | 待验收 |
| 回答质量 | 每个会话抽一轮，人工比较 50 轮，Mantle 胜与平合计不少于负 | 待验收 |

写入器评分及场景测试沿用[写入器用例](m3-writer-evaluation.md)。以上各项单独验收。合成用例用于验证算法、权限和边界，不计入用户的个人查询或真实盲评。

## 公开检索

使用 [LongMemEval 官方项目](https://github.com/xiaowu0162/LongMemEval) 发布的[清洗版 S 数据](https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/tree/98d7416c24c778c2fee6e6f3006e7a073259d48f)。在仓库根目录执行以下命令即可本地复测。只在首次获取数据时运行 fetch，它不会覆盖现存文件。输出目录 `data/` 已被 Git 忽略。

```sh
uv run --locked mantle-eval fetch longmemeval --output data/evals/longmemeval_s_cleaned.json
uv run --locked mantle-eval run longmemeval --dataset data/evals/longmemeval_s_cleaned.json
```

文件大小为 277,383,467 字节，SHA-256 为 `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`。下载、离线命令和后台进程均验证该文件。原始基准和题目不提交到仓库。命令输出单个 JSON 汇总。退出码 0 表示达到门槛，1 表示未达门槛或个人样本不足，2 表示输入无效。

1. 固定协议 `longmemeval-s-120-v1`。排除 ID 以 `_abs` 结尾的拒答题和同题内会话编号重复的样本。将其余题目按官方六个类别分组，按问题 ID 的 SHA-256 升序各取前 20 题。原始文件按流读取两遍，首遍选题，次遍逐题评分。
2. 仅用提问和每个会话内按顺序拼接的消息正文排序。对英文单词和数字做小写归一，使用 BM25（k1 为 1.2，b 为 0.75）取最多 40 个会话。将它们作为同范围、同时间的情节交给 Mantle 的 `rank_candidates` 和 `mmr`，复用显式召回的排序和去重。检索器看不到标准答案、证据标注和上游会话 ID。
3. 每题取前五名与标准证据会话的交集，除以该题证据会话总数，再对 120 题等权平均。结果保留至百万分之一。另列至少命中一次和完全覆盖的题数。此分数只衡量会话检索，不能推断生成答案的正确率、个人集表现或嵌入模型质量。
4. 本次把 `0a31e30` 的排序实现作为首个固定参考，结果为 684583 ppm。CLI 和定时工作进程实测一致。这里没有更早版本的同口径结果。后续发行可将此前同协议命令输出保存到私有路径，用 `--previous data/evals/previous.json` 比较。数据摘要、题数与协议须匹配。下降恰好 2 个百分点仍通过。跨版本复测后更新固定参考值并在评审中说明，失败的分数不能自动成为下一次的参考。

## 每周运行

升级到迁移 `0041b`，启用 `m3`，为所有工作进程设置 `MANTLE_LONGMEMEVAL_PATH` 指向同一份已验证文件的绝对路径。默认不开启。使用 Compose 时，先下载至上面的默认位置，再在现有 Compose 命令中加入 `-f compose.eval.yaml`。该覆盖文件只给工作进程挂载只读数据文件。原有 `m1,m2,m3` 功能开关仍需启用。

每周一 UTC 03:00 将不含用户 ID 的 `eval.run` 加入后台队列，重启补投最近到期的一周。评估使用单独队列消费者和后台线程，运行期间不持有数据库事务。文件缺失、摘要不符等异常按作业重试策略处理。回退超出门槛时仍保存 `passed=false`，避免重复运行相同的失败样本。全局 `eval_runs` 仅记录周、协议、参考值、时间与汇总。每周一条，结果不进入个人接口。参见[权限复核](review-m3-10-baselines.md)。

设置上述环境变量后，使用可销毁的集成数据库即可运行 `uv run --locked pytest tests/integration/weekly_longmem.py -s`，覆盖定时投递、真实检索、领取和写入。Windows 本地 PostgreSQL 16 验证中，领取后计算至提交前耗时 32.84 秒。该命令不下载数据。

## 个人查询

在[记忆面板](m3-personal-evaluations.md)添加问题并运行评估。原正例汇总继续包含自动采集样本。单独验收只取手写查询，忽略大小写，合并空白，同一问题只计当次有效样本中 ID 最大的一条。跨分页去重。历史汇总缺少新字段时需重跑。去重检查无法证明问题在语义上独立，最终还需本人确认这些问题的来源。

可将 `GET /v1/evals/runs` 列表中的一条已完成结果保存到本地，再运行 `uv run --locked mantle-eval run personal --report data/evals/personal-result.json`。该命令读取 `metrics.independent` 和 `metrics.independent_hits`，不需要导出问题正文。

## Octopus 配对回放和盲评

数据边界为已导入的同一账号的 50 个不同会话。旧端在 Octopus-public 自己的环境用原提示构造代码重建消息，保留旧端提交号及模型实际接收的消息数组。Mantle 录制相同轮次的 `CompileRequest`、已编译消息和回答。只收取两个系统使用同一回答模型的记录。本工具消费这些本地录制，不连接旧库、不导入 Octopus 依赖。现有历史导出只有用户与助手消息，无法单独复原当时的系统提示、工具上下文或回答模型。

录制文件是 UTF-8 JSONL，每行一轮，每个会话可以有多轮。输入包括以下字段。

| 字段 | 内容 |
| --- | --- |
| `session_id`、`turn_id` | 同一导入账号内稳定的会话及轮次标识，组合不可重复 |
| `octopus_revision`、`model` | 40 位小写十六进制的旧仓库提交号，以及双方共用的回答模型标识，整批一致 |
| `octopus_messages` | 旧端真实消息数组，须包含系统消息，末条用户正文与当轮问题相同 |
| `mantle_request`、`mantle_messages` | [编译输入](../../src/mantle/context/protocol.py)的 JSON 表示及实际发送的 role、content 消息数组。工具重新运行当前编译器，编译结果与录制不一致时拒绝评分 |
| `octopus_answer`、`mantle_answer` | 同轮两份回答原文 |

准备本地 tokenizer.json 和路径配置，例如在私有目录 `data/evals/` 中保存 `paired.json`。路径以配置文件所在目录为基准。

```json
{
  "replay": "paired.jsonl",
  "tokenizer": "tokenizer.json",
  "ballot": "review.jsonl",
  "key": "review.key"
}
```

```sh
uv run --locked --extra eval mantle-eval blind octopus --config data/evals/paired.json
uv run --locked --extra eval mantle-eval run octopus --config data/evals/paired.json
```

两条命令之间由评审人仅在 `review.jsonl` 每行的 `choice` 填入 `left`、`right` 或 `tie`。问题和回答依然可能包含个人内容。录制、评审文件和随机密钥均保留在私有目录，评审人不应看到原始录制或密钥。准备命令每会话随机抽一轮，随机分配左右位置，并把选票与整批输入绑定。重复票、空票、漏票、改写回答或更换数据均会使评分失败。

长度按全部配对轮次计算。对两边消息数组用同样的紧凑 JSON 序列化，键排序，保留 Unicode。使用同一个本地分词器，关闭截断、补齐和额外特殊 token。分别求输入长度中位数，再用 1 减去两者之比。这一口径只比较消息输入，不涵盖供应商额外计费或消息数组之外的工具定义。质量只看 50 轮人工判断。两项都达标才通过。回放工具能核对输入一致性，无法独立证明录制来源、导入真实性或评分者身份。
