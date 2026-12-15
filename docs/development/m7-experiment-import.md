# M7-03 训练日志导入

不调用 SDK 的训练脚本也会写日志。本项让 Python SDK 把这些日志导入为实验运行，属于[插件规格](../mantle/design/experiments-plugin-spec.md)中的日志摄取部分。只改 SDK，不改服务器与数据库；导入使用现有的 `POST /v1/experiments` 与指标接口，令牌需要 `experiments.write`。

## 使用

```sh
python -m mantle_sdk import runs/exp7/metrics.jsonl --project 3dssg --config runs/exp7/config.json
python -m mantle_sdk import out/trainer_state.json --project nlp --name bert-ft --follow --pid 4242
```

## 行为

- 格式：JSON Lines、带表头的 CSV/TSV、Hugging Face `trainer_state.json`。默认按文件名判断（`.jsonl`、`.ndjson`、`.log`、`.csv`、`.tsv`、`trainer_state.json`），其他文件按首字符判断，也可用 `--format` 指定。
- 每条记录为一步。步数取自 `step`、`global_step`、`iteration` 或 `iter` 中第一个非负整数值；缺省时沿用 SDK 的自动步数，显式非法步数会使导入失败。字符串、时间戳类字段（`timestamp`、`time`、`wall_time` 等）和 `_` 开头的字段不作为指标；嵌套值展平为 `a/b`。无法解析的行和列数不符的 CSV 行计数后跳过。
- `--follow`：按 `--poll` 间隔（默认 2 秒）继续读取新追加的内容。未写完的最后一行等写完再读；结束时读取没有换行的最后一行。文件被截断或替换时从头读取。`trainer_state.json` 在修改后整体重读，只记录新增条目；遇到正在重写的不完整文件时下次再读。
- `--pid`：目标进程退出后停止跟随。进程检查不向目标发送信号；Windows 上用 `OpenProcess`，因为 `os.kill` 在 Windows 上会终止进程。
- 运行名默认取日志所在文件夹名。结束时以 `finished`（或 `--status`）关闭，读取出错时以 `failed` 关闭，摘要中记下来源文件名。

## 可靠性与限制

命令按批同步等待服务器确认，不使用训练线程的丢弃队列。指标名、步数、数值或键数不合法、服务器拒收、最终训练状态不完整、没有有效记录、禁止 SDK 或手动中断时退出非零。已创建的运行尽力标记为失败。先前确认的点会保留，重新执行会创建新运行。记录数表示已提交的输入行数，同一步同一指标在服务端覆盖。

单行和 CSV 记录最多 1 MiB，训练状态最多 64 MiB。跟随时检查文件标识及已读尾部，PID 退出后再读一次。轮询之间被覆盖的内容无法保证找回。训练状态按 log_history 追加，历史改写请新建导入。

## 验证

[导入测试](../../tests/unit/test_mantle_sdk_ingest.py)覆盖步数与字段选择、三种格式与自动判断、坏行计数、跟随时半行等待与末行读取、`trainer_state.json` 重写与半写状态、命令行端到端（创建、配置、标签、指标、结束状态与参数校验），以及进程存活检查。

## 后续

TensorBoard 事件文件（需要 protobuf 解析）、经设备作业自动导入、编译器槽位与实验启动。
