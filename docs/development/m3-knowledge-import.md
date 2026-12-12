# M3-08 历史导入与验证

## 在自己的实例中试用

数据库升级到 `0041`，为网关和 `mantle-worker` 同时配置 `MANTLE_FEATURES=m1,m2,m3` 和同一个私有的 `MANTLE_STORAGE_PATH`。Compose 中两个进程共用 `storage` 数据卷。若使用反向代理，请检查它的请求体大小和超时配置。单个上传文件最大 2 GiB，网关还需要暂存 multipart 数据的空间。不要把存储目录映射到静态文件服务。

1. 登录后打开“记忆 → 导入”或 `/imports`，选择 ChatGPT 或 Claude 的 ZIP，或下文的 JSONL 包。通过密码或第二因素确认后才开始上传。相同账号再次上传相同内容会返回已有任务，移除旧任务的数据后可以重新导入。
2. 打开 `/imports/{id}` 查看数量、时间范围、前 20 个会话和跳过原因。可以把源项目映射到自己现有的活跃项目，其余归入个人范围。页面可取消勾选预览会话。API 还可按原 ID 排除其他会话。日期按 UTC 计算，包含起点，不含终点，按条目开始时间筛选。
3. 试导入会实际写入筛选后的前 20 个会话。检查记忆、情节与原文后继续。确认全量沿用同一筛选条件和检查点，不会再次写入样本。要改范围，请先移除样本再上传。
4. 停止操作保留已完成的批次。移除操作分批删除本次导入的数据和历史快照，保留后来由用户改写的正文和仍有其他来源的偏好。任务页会报告实际写入数量、跳过项和本地文本提取次数。

## 输入与旧库

JSONL 文件首行是清单，每个后续对象独占一行。附件只保留引用。示例使用虚构内容。

```jsonl
{"format":"mantle-import/v1","recipe":"mantle"}
{"type":"source","id":"example"}
{"type":"conversation","id":"c1","title":"Vega","project":"lab","at":"2026-01-01T09:00:00Z","messages":[{"id":"q","role":"user","text":"我喜欢用三个例子说明结论。"},{"id":"a","role":"assistant","text":"收到。","parent":"q"}]}
{"type":"memory","id":"pref","text":"默认使用公制单位。","fact_kind":"preference"}
{"type":"document","id":"note","project":"lab","text":"示例项目的实验记录。"}
```

Octopus 导出命令只读访问旧库，不连接目标实例。通过受保护的环境为该进程设置 `MANTLE_OCTOPUS_DSN`，使用只读的旧库账号。命令也接受 `--dsn`，避免在进程参数或终端历史中放密码。请明确提供旧账户的数字 ID，输出到私有目录中的新文件。

```sh
uv run --locked mantle-admin import octopus --user-id 7 --output example.jsonl
```

- 支持 Octop 1.x 的 PostgreSQL 表 `users`、`threads`、`thread_messages`、`agents`、`devices`。按单一属主在同一只读快照中读取。会话按消息序号排列，机器人指令与建议模板写成不可执行的笔记，未注销设备只生成重新登记提示。不会迁移认证数据、授权、工具或工作目录。
- 上述五张表不含独立记忆。使用 `--memory-source` 和 `--report` 可以从 PostgreSQL 记忆服务取出有效条目并生成私有核对报告。也可将已有导出转成 `memory` 行。导入时均为 `tentative`。详见 [Octopus 迁移演练、核对与限制](m3-octopus-migration.md)。
- 输出包仍含个人历史。正则脱敏覆盖常见口令字段、密钥与令牌，无法保证所有私密文本都被识别。上传前请审阅，验证完毕后按本机的数据保留要求处置。

## 后台处理与故障恢复

解析和本地推理在工作进程执行。预览持有脱敏后的中间文件，原上传文件在成功解析后清理。终态清理作业删除两者。未确认的预览会占用磁盘，停止或移除任务可释放空间。进程在文件创建与数据库提交之间硬退出时可能留下孤立临时文件。文件只按系统生成的任务 ID 命名。

工作进程可配对设置 `MANTLE_LOCAL_MODEL_URL` 与 `MANTLE_LOCAL_MODEL`，只连接工作进程可见的本机回环地址。无模型或结构化输出无效时改用本地原文摘取。预览耗时由消息数、条目数和是否启用模型粗估，实际耗时取决于硬件和历史内容。助手文本可作为情节证据，提取记忆必须回指用户原话。任务不会调用托管模型、设备或通用对话写入器。

每批最多 500 条消息。检查点、数据、事件和下一批作业在一个事务内提交。重复作业按任务版本失效。移除失败后可重试，长时间停留在移除中可按最新版本重新安排。按导入移除请用 `DELETE /v1/imports/{id}/data?version=…`。旧的记忆谱系撤销只处理记忆，遇到多来源偏好会返回冲突。

## 复测

使用项目隔离的 PostgreSQL 集成测试环境，禁止对业务库执行下面的测试。

```sh
uv run --locked pytest tests/unit/test_importer.py tests/integration/test_imports.py tests/integration/test_octopus_export.py
uv run --locked pytest tests/integration/import_load.py -s
```

本机的 Windows 合成压测包含 10,000 个会话、200,000 条短消息。解析用时 10.10 秒，含解析的全部 400 个批次用时 133.47 秒。通过系统进程峰值工作集计数器观测到 181,764,096 字节。计时从创建任务开始，含队列、数据库写入和本地文本摘取，不含网络上传、外部模型推理、异步向量化、夹具创建或清理。Linux 脚本另用进程峰值常驻内存检查 500 MB 上限。

旅程 5 测试上传合成 ChatGPT ZIP，确认预览并创建真实机器人任务。测试模型依据收到的提示词回答，断言实际输入包含来源标记、可在运行记录中查到引用且追踪接口没有回传原文。浏览器测试另行验证上传、二次验证、映射、排除、试导入、继续和移除。

另见[合并前复核](review-m3-08-knowledge-import.md)。
