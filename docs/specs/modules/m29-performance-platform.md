# m29 性能目标与平台机制

里程碑：全部 · 包：`mantle.ops`（作业队列、worker、定时器）、`mantle.substrate`（分发器）、`mantle.bench`、`bench/` · 技术设计：[模块 29](../../mantle/design/technical-design.md#module-29-performance-architecture-and-targets)

## 1. 范围

定义性能目标与测量方法，以及三个平台机制：持久作业队列、事件分发器（outbox）、缓存失效。

## 2. 目标

参考硬件：4 vCPU、8 GB、SSD，PostgreSQL 同机。参考负载：20 用户、100 设备、200 机器人、50 个并发运行、每用户 10 万条记忆与 100 万条记录。时间不含模型与供应商延迟，除非注明。

| 路径 | 目标 | 何时纳入基准 |
| --- | --- | --- |
| API 读 / 写 | p95 < 50 ms / < 100 ms | M1 |
| 登录（含 Argon2） | p95 < 400 ms | M1 |
| 设备心跳处理（1,000 连接） | 无丢失，服务器 CPU < 20% | M1 |
| 聊天：界面确认消息 | < 150 ms | M2 |
| 聊天：首 token | 供应商首 token + < 100 ms | M2 |
| 上下文编译 | p95 < 150 ms（热）、< 300 ms（冷） | M3 |
| 记忆检索 | p95 < 80 ms（10 万条/用户） | M2 |
| 触发器触发 → 运行开始 | p95 < 1 s | M5 |
| 事件 → 所有在线客户端 | p95 < 200 ms | M2 |
| 命令面板导航 / 全文搜索 | < 100 ms / p95 < 250 ms | M4 |
| 1,000 项文件列表 / 文档首页 | < 300 ms / < 1 s（局域网路径） | M4 |
| 局域网直传 | ≥ 链路速度 90%，断点续传不重发已验证块 | M6 |
| Web 首次加载 / 交互 | < 1.5 s（壳 < 300 KB 压缩）/ INP < 100 ms | M2 |
| 长线程与表格 | 1 万行 60 fps 滚动 | M4 |
| 服务器空闲内存 | < 500 MB（不含 PostgreSQL） | M1 |
| 设备客户端空闲 | < 50 MB、< 1% CPU | M1 |
| 持续负载 | 每秒 500 个事件；1,000 条 WebSocket | M2 |

## 3. 作业队列（迁移 0016，C-07）

```sql
jobs (id bigint identity PK, lane text CHECK (lane IN ('interactive','background')),
      kind text, owner_id uuid, payload jsonb, priority int DEFAULT 0,
      run_after timestamptz DEFAULT now(), attempts int DEFAULT 0, max_attempts int DEFAULT 10,
      idempotency_key text UNIQUE, locked_until timestamptz, last_error_code text,
      created_at timestamptz DEFAULT now(), completed_at timestamptz)
-- 索引: (lane, run_after, priority DESC, id) WHERE completed_at IS NULL AND attempts < max_attempts
```

- `jobs` 是系统表，放 `admin` 模式，应用经 `SECURITY DEFINER` 函数 `admin.enqueue(...)`、`admin.claim_jobs(lane, limit, lease_s)`、`admin.complete_job(id)`、`admin.fail_job(id, error_code, retry_at)` 访问；负载中只放标识，处理函数自行以对应用户的租户上下文读取数据。
- 领取：`SELECT … FOR UPDATE SKIP LOCKED`，设置 `locked_until = now() + lease`；处理超过租约未完成视为失败重试。每次领取递增 `attempts`，完成与失败必须携带对应次数并在租约仍有效时提交。已完成作业保留七天，期间同一幂等键返回既有作业编号。
- 公平：每轮领取按 `owner_id` 轮转（窗口函数取每个属主前 N 个）。
- 重试：指数退避（5 s 起，×2，最长 1 小时，加抖动）；超过 `max_attempts` 进入死信（`attempts = max_attempts`，`last_error_code` 保留），出现在管理员健康页。
- 处理函数注册表：`ops/jobs.py` 中 `@job_handler("kind")`，处理函数幂等。
- 定时任务：worker 内的定时器（`ops/timers.py`）按 UTC 时间槽入队。M1 每五分钟清理过期挑战与限速窗口，每小时维护当前及未来两个月的事件分区和已完成作业。多实例共享各时间槽的幂等键。已存事件分区和死信保留。

## 4. 事件分发器（M2-06）

- `mantle-server` 内一个后台任务：`LISTEN mantle_events`；收到通知或每 5 s，经 `admin.events_after(cursor)` 取新事件标识，按订阅者推送（WebSocket 中枢、触发器引擎、插件摄取等），推进各消费者游标。
- 至少一次；消费者幂等（以事件 id 去重）。
- 多进程：每个进程各自监听；游标按消费者名区分（`ws:<进程 id>` 的游标不持久，触发器等持久消费者只在一个进程运行，用 PostgreSQL 咨询锁选主）。
- M2-06 替换 M1 事件追加的实例级咨询锁。新游标须覆盖延迟提交、回滚与跨租户并发写入，避免漏读或阻塞所有租户的写事务。

## 5. 缓存

- 进程内缓存：作用域树、成员关系、权限解析、模型目录、编译器稳定前缀、模板层。
- 失效：写入方追加事件后 `NOTIFY mantle_cache, '<kind>:<key>'`；所有进程订阅并删除对应条目。
- 内容哈希缓存：嵌入、文档文本抽取、预览、传输。

## 6. 基准

- `mantle-bench generate|load|run|check`：`load` 以 `COPY` 导入 JSONL（以 `mantle_maintenance` 身份运行，仅限基准数据库）。
- 每个 PR：冒烟规模，硬预算（`bench/budgets.json`），结果作为 CI 产物上传。
- M4-13 通过 Playwright 采样一万行聊天和 CSV 的滚动间隔，并检查可见区挂载行数、引用更新和删除。见[长会话滚动复测](../../development/m4-thread-performance.md)。标准负载和物理屏幕的验收另行进行。
- M4-10 在本机 HTTP 和 PostgreSQL 环境中，个人收件箱有 1,000 条已读记录和 2 条未读记录时，读首页及计数的 20 次请求 p95 小于 250 ms。
- 每晚：参考规模，在固定运行器上；与上一次成功运行比较，超过 10% 失败并开 issue。
- M1 夜间基准由两个租户的 8 个并发写入者提交 1,000 个事件，记录每秒提交事件数和包含提交的追加 p95 时延。M2 验收时纳入每秒 500 个事件的持续负载目标。
- M2 工作区负载使用网关的 Uvicorn 循环选择方式。1,000 条连接订阅期间连续施压 30 秒。证据记录实际循环、写入调度时延与交付结果。[复测记录](../../development/m2-exit.md#持续事件吞吐复测)
- M2-07 的手动夜间基准比较逐字短语、`zhparser` 与 `pg_bigm`。记录标注结果、索引体积、构建耗时和个人租户查询的 p95。[结果与复现](../../development/m2-cjk-search.md)
- CI 守护前 30 条查询的计划（`pg_stat_statements` 采样后 `EXPLAIN` 比较索引使用）。

设备空闲采用[独立设备进程基准](../../development/m7-device-idle.md)。工作集按十进制 MB 记录，取各配置每秒采样最大值，CPU 为单核平均占用。常规 CI 验证连接和按需加载，夜间任务记录平台差异并警告超标。硬预算命令只覆盖两组诊断配置。最终签收还需要各目标平台的默认清单与功能、系统密钥库、直接双向 TLS 和代理签名挑战、长连及重连实测，缺证据时保留待验收。

## 7. 测试与验收

- 队列：并发领取不重复；租约过期重试；公平性；死信；幂等键去重；定时器在模拟时钟下按时入队。
- 分发器：通知丢失时轮询补上；进程重启后从游标继续；咨询锁选主切换。
- 基准：每个里程碑引入的目标在其退出门槛前进入每晚基准并达标。

## 8. 工作项

C-07、B-09、A-16（身份基准）、M2-06，以及各里程碑的基准扩展。
