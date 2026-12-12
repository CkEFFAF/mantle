# M3-02 本地模型与嵌入

M3 默认使用 Qwen3-Embedding-0.6B 的 1,024 维向量。ONNX Runtime 在独立的 CPU 进程中运行，网关和作业进程通过 Unix 套接字访问它。写入记忆及修改正文时，向量作业与正文在同一事务提交。已有向量按模型筛选，缺少向量或模型暂不可达时仍可使用全文检索。

## 启动嵌入进程

在 Linux 上准备 ONNX 图、图引用的权重文件和 tokenizer。下面的 Compose 配置从 `MANTLE_EMBEDDING_WEIGHTS_DIR`（默认 `./data/embedding`）读取 `model.onnx`、`tokenizer.json` 及同目录的权重文件。导出的模型文件放到该目录后，设置 `MANTLE_FEATURES=m1,m2,m3`。[Qwen3 ONNX 导出](https://huggingface.co/Qdrant/Qwen3-Embedding-0.6B-onnx) · [BGE-M3 ONNX 导出](https://huggingface.co/BAAI/bge-m3/tree/main/onnx)

```sh
docker compose -f compose.yaml -f compose.m3.yaml up --build --wait
```

直接运行时，网关和作业进程设置同一个绝对路径 `MANTLE_EMBEDDING_SOCKET`，并使用与嵌入进程相同的操作系统用户。套接字目录只允许该用户写入。

```sh
uv run --locked --extra embed mantle-embed \
  --model Qwen/Qwen3-Embedding-0.6B \
  --weights ./data/embedding/model.onnx \
  --socket "$PWD/data/embedding/run/mantle.sock"
```

使用 BGE-M3 对照时，将两个进程的 `MANTLE_EMBEDDING_MODEL` 和嵌入进程的 `--model` 设为 `BAAI/bge-m3`，并使用对应权重。新旧模型的向量可以共存，查询使用当前模型。M3-09 负责重新嵌入已有记忆。

## 本地摘要与写入模型

服务器优先调用同一用户已登记、在线且声明 `model.complete` 的设备。设备侧配置 `MANTLE_DEVICE_LOCAL_MODEL_URL` 与 `MANTLE_DEVICE_LOCAL_MODEL` 后重新连接。接口使用 Ollama 或 llama.cpp 的 OpenAI 兼容路径。URL 只接受数字回环地址和端口，例如 `http://127.0.0.1:11434`。模型名称由设备配置决定。

服务器 CPU 模型用 `MANTLE_LOCAL_MODEL_URL` 与 `MANTLE_LOCAL_MODEL` 配置，选择与网关同一网络命名空间内的回环地址。它在设备模型不可用时处理 `summarize` 和 `distill`。没有可用模型时，摘要作业每分钟重试一次，并保留失败重试额度。

Ollama 守护进程应以 `OLLAMA_NO_CLOUD=1` 启动。Mantle 会拒绝显式选择 Ollama 云模型的名称。回环地址内的代理和模型别名由设备或服务器操作者管理。[Ollama 本地模式](https://docs.ollama.com/faq#how-do-i-disable-ollamas-cloud-features)

## 托管回退

将数据库升级到 `0036a`，并启用 M3。管理员在模型目录登记 OpenAI 带日期的模型快照，勾选 JSON，填写官方上下文上限和每百万词元的标准档美元价格。选用遵守 `max_completion_tokens` 的文本模型。预算在输入侧统一按登记的未缓存费率计算，应用侧金额会随供应商费率、折扣和账单政策变化而与发票不同。模型目录中的价格需要随官方费率更新。[OpenAI 模型目录](https://developers.openai.com/api/docs/models) · [Chat Completions 请求参数](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

用户添加直连官方接口的个人 OpenAI 账户，在「设置 → 模型 → 托管模型回退」选一个模型并保存。该选项默认关闭，开启后仅在本地模型不可用时为摘要与记忆蒸馏发送文本。页面显示当日已使用或预留金额。到达 0.50 USD 上限时，后台作业继续等待本地模型或下一个 UTC 日。重新选择「关闭」并保存即可停止新的托管请求。

## 模型评估

本次验证覆盖 CPU 工作进程的接口、后台嵌入、模型隔离和设备到本机模型的回退。Qwen3 和 BGE-M3 的最终对照需要在同一 CPU 上使用中英个人集，记录召回@10、nDCG@10、单查询延迟、吞吐和进程内存。默认模型暂沿用 CC 设计中的 Qwen3。

写入器在 60 条中英合成情节上比较了 1.7B Q8_0、4B Q8_0 和 8B Q4_K_M。三次回放均未错误取代已确认记忆。只有 Qwen3-8B Q4_K_M 同时达到新增与取代精确率门槛且通过独立场景检查，作为本轮写入器推荐配置。选择依据、延迟与局限见[写入器对照](m3-writer-evaluation.md#m3-02-写入模型对照)。嵌入模型的对照仍需在独立中英文个人集上完成。
