# m27 模型供应商、用量与路由

里程碑：M2 · 包：`mantle.models`（服务、适配器、路由）、`mantle.substrate.models*`（存储） · 依赖：m01、m06、m29（作业队列）、m25 §25.3（告警） · 技术设计：[模块 27](../../mantle/design/technical-design.md#module-27-model-providers-usage-and-routing)

## 1. 范围

服务器上的所有模型调用都经过模型网关：保管凭证、按档案选择模型、执行限额、记录用量、对账、故障转移。外部代理自带登录的用量单独上报（m10）。

| 版本 | 内容 |
| --- | --- |
| M2 | 供应商账户与信封加密、模型目录、适配器（OpenAI 兼容通用、OpenAI、DeepSeek、OpenCode Go、Anthropic）、流式、用量记录与小时汇总、配额窗口、用户限额、路由档案与故障转移、令牌桶、用量卡片 API |
| M3 | 嵌入档案（`embed`）与批量；可延后任务的峰谷调度 |
| M6 | 本地模型（`model.local` 经设备访问） |
| 之后 | 其余直连供应商与聚合商适配器（按需，作为插件） |

## 2. 数据模型（迁移 0016、0017）

| 表 | 关键列 |
| --- | --- |
| `provider_accounts` | `id`、`owner_*`（用户，或全局零 UUID 表示实例账户）、`adapter`、`label`、`base_url`、`credential_ciphertext`、`credential_nonce`、`dek_wrapped`、`kek_id`、`allowed`（jsonb：允许的机器人与项目）、`status`（`ok|invalid|unreachable`）、`last_checked_at`、`masked_hint`（如 `sk-…3f9a`） |
| `models`（`admin` 模式，全局目录） | `adapter`、`model`、`info`（上下文窗口、最大输出、输入输出类型、工具、结构化输出、推理控制、缓存）、`prices`（带生效日期的数组）、`refreshed_at` |
| `model_enablement` | `owner_*`、`account_id`（复合外键）、`model`、`enabled` |
| `usage_records`（按月分区） | `id bigint`、`ts`、`owner_*`、`account_id`、`model`、`bot_id`、`scope_id`、`task_id`、`run_id`、`input_tokens`、`cached_tokens`、`output_tokens`、`reasoning_tokens`、`cost_estimate numeric(14,6)`、`currency`、`rate_period`（`standard|peak|off_peak`）、`provider_cost`、`latency_ms`、`first_token_ms`、`outcome`（`ok|error|rate_limited|cancelled`）、`request_id` |
| `usage_hourly` | 按 `(owner_id, account_id, model, bot_id, scope_id, hour)` 汇总：tokens、cost、requests |
| `quota_windows` | `account_id`、`owner_*`、`kind`（`rolling_5h|daily|weekly|monthly|balance|rpm|tpm`）、`limit_value`、`used_value`、`unit`（`usd|cny|tokens|requests|percent`）、`resets_at`、`source`（`provider|mantle|user`）、`status`（`ok|near|limited`）、`observed_at` |
| `usage_limits` | `id`、`owner_*`、`target`（jsonb：`{bot|project|workflow|account|model: id}`）、`period`（`day|week|month|task`）、`amount`、`unit`、`action`（`warn|ask|pause|switch`）、`switch_profile` |

实例账户（全局属主）对用户可见性由 `allowed` 控制，读取经 `SECURITY DEFINER` 函数 `public.mantle_instance_accounts(p_user uuid)`。

## 3. 接口

```python
class ModelGateway(Protocol):                         # 已有骨架，扩展
    async def complete(self, ctx, req: ModelRequest) -> ModelResponse
    def stream(self, ctx, req: ModelRequest) -> AsyncIterator[StreamEvent]   # token、reasoning、tool_call、usage、done
    async def embed(self, ctx, req: EmbedRequest) -> EmbedResponse

@dataclass(frozen=True)
class ModelRequest:
    profile: str                     # chat|reasoning|fast|vision|long-context|summarize|distill|classify|embed
    messages: tuple[ModelMessage, ...]
    tools: tuple[ToolSpec, ...] = ()
    response_format: Literal["text", "json_object"] | JsonSchema = "text"
    max_output_tokens: int | None = None
    deferrable: bool = False
    attribution: UsageAttribution    # bot、scope、task、run
    sticky_key: str | None = None    # 同一会话尽量保持同一模型

class ProviderAdapter(Protocol):     # mantle.models.adapters.*
    name: str
    async def list_models(self, account) -> list[ModelInfo]
    async def complete(self, account, binding, req) -> ModelResponse
    def stream(self, account, binding, req) -> AsyncIterator[StreamEvent]
    async def fetch_usage(self, account) -> list[QuotaWindowObservation]      # 可选
    def price(self, model, usage, at: datetime) -> Cost                       # 含峰谷
    def parse_rate_limits(self, headers) -> RateLimitObservation
```

HTTP：`/v1/providers`（↑ 创建、修改、删除）、`POST /v1/providers/{id}/test`、`GET /v1/models`、`PATCH /v1/models/{account}/{model}`、`GET /v1/usage?group_by=bot|project|model|provider&from=&to=`、`GET /v1/usage/windows`、`POST /v1/usage/windows/refresh`、`GET /v1/usage/schedules`、`/v1/usage/limits`（增删改查）、`GET/PUT /v1/routing`。WebSocket 频道 `usage`：`window.updated`、`limit.reached`。

实例目录由管理员维护。管理员可在模型页通过 `PUT /admin/v1/models/{adapter}/{model}` 登记模型 ID 和能力，需要近期二次确认。登记沿用现有价格历史，供应商连接测试返回的模型名称可用来填写 ID。用户管理自己账户下模型的启用状态与路由。两个模型写入路径都支持含斜杠的模型 ID。

**OpenCode Go 目录自动同步。** 服务商公开自己的模型列表和能力，实例不再逐个登记。读取 `/v1/models` 时若目录超过 6 小时未更新，就在后台重读一次（失败后至少间隔 10 分钟）；「测试连接」成功后立即重读。只访问固定的官方地址，不带任何凭据，因此某个用户的账号或自定义地址不会影响其他用户。规则：

- 只收 `type: chat` 且支持 Chat Completions、Messages 或 Responses 接口的模型；接口记在 `info.api`，适配器按它选择请求格式。嵌入、判定模型和只有 Gemini 原生接口的模型不收。
- 能力和窗口以服务商为准，覆盖手工登记的值；价格历史不变。
- 新出现的模型标 `discovered`：可以选用，自动选择时排在原有模型之后。
- 服务商声明会用内容训练的模型标 `training`：不参与自动选择，只能由用户点选，界面写明「内容会被用于训练」。
- 服务商不再列出的模型标 `retired`，从列表和路由中移除；重新出现即恢复。

用户明确选定的模型没有 JSON 模式时照常使用：请求按普通文本发送，网关从回答中取出 JSON 对象，由调用方校验。自动选择仍只用支持 JSON 的模型。生成请求的读取超时为 120 秒，连接测试为 15 秒。

### Studio 设置用量（W-09）

`GET /v1/usage/overview?period=14d|month&workspace_id=<uuid>` 仅限本人浏览器会话。缺省统计本人最近 14 个 UTC 自然日（含今天），也可选当月。返回区间总计、按日（补空日）、工作面、Bot 与模型的分组，另列当月累计。只读取模型网关小时账本，调用数含失败，Token 取输入加输出，缓存与推理子集不再加算。费用按原币种分别返回十进制字符串，缺价调用只计入次数、Token 和 `unpriced`。这里的估算不替代供应商对账。

工作面筛选遵循 m35 §4.1 的预算归属，按当前成员或工作面域及子域匹配，同面去重。未匹配的调用归入未分配。跨面成员可同时计入多个工作面，全局总计只算一次。工作面参数先按所有者核验，不可见返回 404。筛选先于全部统计，不在工作面筛选下显示全局限额。普通 `usage.read` 令牌仍使用原分组接口，不能从本接口推断工作面成员关系。

## 4. 行为

### 4.1 凭证

- 信封加密：每个用户一个数据密钥（DEK，AES-256-GCM），以实例数据密钥（KEK，`MANTLE_SECRETS_DIR/data_key`，按 kid 选择版本）包装；凭证密文的 AAD 为 `account_id`。
- 只有模型网关解密；凭证从不出现在日志、事件、错误、模型上下文中；响应只返回 `masked_hint`。
- 保存时测试（调用列表或最小请求），失败仍保存但状态为 `invalid`。

#### Studio 设置中的模型卡片（0094）

- 云端卡片来自 `GET /v1/providers` 和 `GET /v1/models`，按账号 ID 与适配器关联。内置地址以网关适配器为准。个人账号支持添加、按版本修改、撤销和重读。实例账号的连接配置只读。模型开关只改变当前用户的选择，写入后重读目录。供应商返回但实例目录未登记的模型单独标注，不能通过个人开关登记。
- 抽屉保存名称、HTTPS Base URL 和密钥。留空密钥保留原值，更换地址要求重新输入密钥，避免向新地址发送原密钥。兼容站点必须提供地址。官方适配器留空地址按网关默认值处理。只在新增或变更连接后测试，改名不触发外部请求。测试与获取模型列表均调用已保存账号的 `POST /v1/providers/{id}/test`。验证失败保留已保存配置并展示网关返回的状态。
- 写前核对当前浏览器身份，遵守 CSRF、近期验证和版本冲突处理。密钥和验证凭据不进入持久化存储。切换账号不重放写入。配置与月度限额是独立请求，部分成功时重读并单独提示。
- 「用途」逐项对应路由档案：`chat`、`reasoning`、`fast`、`long-context`、`vision` 供对话、Bot、工作面和限额切换选用，`summarize`、`distill`、`classify` 由网关后台使用。每项可选一个主模型和一个备用。超过两个或带条件的档案只读显示「高级路由」。清空即 `DELETE /v1/routing/{profile}`，此时网关在已启用模型中自动选择。月度上限只编辑单条、仅限该账号的已有月度货币规则，沿用币种与超限动作，新建规则在「用量与上限」进行。峰谷和滚动额度由 `GET /v1/usage/cards` 提供。账号备注存为 `provider_accounts.note`（0100，只给本人看，不发给供应商）。管理员可在模型列表里直接登记供应商返回的新模型并声明能力。没有语音服务和嵌入模型配置接口，对应控件不显示。
- 本地卡片仅枚举未撤销的自有设备，按设备清单的 `agents_models` 授权显示 Ollama 检测结果。检测到程序不证明模型可调用。设备端通过 `MANTLE_DEVICE_LOCAL_MODEL` 与 `MANTLE_DEVICE_LOCAL_MODEL_URL` 显式启用，经 `model.complete` 提供推理。设备端回环地址、模型名和运行配置的远程读写协议待定，禁止将本地地址作为云端供应商保存。

### 4.2 适配器要点

- **OpenAI 兼容（通用）**：`/v1/chat/completions`（流式 SSE）、`/v1/models`；读取 `x-ratelimit-*` 头。
- **DeepSeek**：同上；峰谷时段表作为带生效日期的版本化数据（工作日 UTC 01:00–04:00 与 06:00–10:00 为高峰，中国法定节假日除外；其余为低谷半价）；余额 `GET /user/balance`。
- **OpenCode Go** 使用 `/inference/go/openai/v1/chat/completions`，并发送 Mantle 的 User-Agent 和当前会话的稳定标识。配额从 `GET /inference/go/v1/usage` 的 `usage` 读取 5 小时滚动、每周、每月窗口，映射已用百分比、状态和重置时间。兼容原先提供 `windows` 字段的自定义网关。Extra Usage 缺失时显示未知。Mantle 单独按每日预算估算花费。[OpenCode Go 文档](https://opencode.ai/docs/console/go/#usage) · [请求地址](https://opencode.ai/docs/console/harnesses)
- **Anthropic**：Messages API，提示缓存字段。

### 4.3 路由

- 档案 → 有序绑定列表；绑定条件：所需能力、费用上限、最低配额余量（如 OpenCode Go 5 小时窗口 > 90% 时跳过）、避开高峰、允许的项目。
- 配置级联：实例 → 用户 → 项目 → 机器人 → 任务；用户可在任一级钉住具体模型。
- 粘性：同一 `sticky_key` 优先沿用上次的绑定（保持供应商缓存）。
- 熔断：每个 `(account, model)` 维护错误率与延迟；连续 5 次错误或 1 分钟错误率 > 50% 打开 30 秒；半开放行一个请求。
- 故障转移：错误、429、配额耗尽 → 下一个满足能力的绑定；每个回复标注实际模型。
- 令牌桶：每 `(account, model)`，按限速头更新；不足时排队（最长等待可配置，默认 30 s），超时返回 `rate_limited`。
- 可延后请求（`deferrable`）：在高峰或配额将尽时入作业队列，等低谷或重置。

### 4.4 用量与对账

- 每次调用写 `usage_records`（含失败与取消）；每小时汇总作业。
- 供应商用量轮询：有活动时每 5 分钟，否则每小时，出错退避；调用后从响应头和体立即更新。
- 每个数字附来源与时效（“供应商，2 分钟前” / “Mantle 估算”）。
- 用户限额：调用前检查（预估费用），达到时执行动作；`ask` 生成审批（M5 之前视为 `pause` 并通知）。
- M5-04 按任务关联的运行 ID 共享 `max_tokens`。请求前按消息正文、工具和调用参数的 UTF-8 字节数及输出上限预扣，未指定输出上限时普通模型请求显式设置 1024。预扣失败后立即拒绝调用并标记运行停止。实际输入与输出 token 在写入用量的同一事务中累加到运行，缓存和推理子项不重复计数。此估算不保证与供应商计费完全一致。
- 当前网关进程对同一属主串行检查限额。请求结束后在同一把锁内持久化用量，再释放预扣。多进程共享预扣是分布式部署的后续门槛。显式路由也会跳过已禁用的模型。

### 4.5 用量卡片

- OpenCode Go 卡片：三个供应商窗口（百分比、距重置时间）、Mantle 计算的每日窗口、按模型的用量、Extra Usage 状态、峰谷说明（Go 无时段定价时明确显示“无”）。
- DeepSeek 卡片：当前高峰/低谷（用户时区）与距下次切换时间、当日 24 小时条、余额（总额、赠送、充值，按币种）、日/周/月花费对预算、按近期平均花费计算的可用天数。
- 数据新鲜度（2026-12-22）：`GET /v1/usage/cards` 发现额度超过 5 分钟没更新、或某个窗口已经重置时，先向供应商抓一次再返回（每个账户最多等 8 秒，失败返回旧数据）；`fresh=true`（面板里的「刷新」）把 5 分钟缩短为 30 秒。顶栏常驻 Go 的三个窗口（5h、周、月）。已过期的窗口不显示旧百分比。
- 资源面板可自定义（2026-12-22）：每个模型账户、每台有 GPU 的设备都能单独显示、隐藏和排序，选择记在本浏览器。没有接入的供应商不占位置；一个账户都没有时才显示「接入账户」。没有额度窗口的账户显示本月估算费用（没有价格时显示 token 数）。
- GPU 一栏有项目数据时用项目数据，否则用设备最近一次测到的占用。0.2.2 之前的客户端不会上报负载，服务器用固定命令 `nvidia-smi` 查询显卡（30 秒内不重复），见 0014 附录 B。

## 5. 权限与安全

- 实例账户只对 `allowed` 中的用户可用；用户账户只对属主（及其限定的机器人、项目）可用。
- 新建、修改、删除账户需二次确认。
- 供应商返回内容视为 `untrusted`（m13）。

## 6. 性能

网关开销（不含供应商）< 10 ms；首 token 增加 < 100 ms；用量写入异步批量（不阻塞流式）。

## 7. 测试与验收

- 每个适配器的录制回放契约测试（含流式、错误、限速头、用量接口格式变化时测试失败并回退到估算）。
- 定价：峰谷边界、节假日、生效日期切换的表驱动测试；历史用量按当时价格计价。
- 路由：条件过滤、熔断状态机、故障转移顺序、粘性、令牌桶等待与超时。
- 限额：每种动作；并发调用下不超额（预扣）。
- 对账：供应商与 Mantle 数字的差异标记；退出门槛“用量与供应商报告误差在 2% 以内”用模拟器与一次真实账户人工核对。
- 凭证：密钥不出现在任何日志与响应（日志扫描）。

## 8. 工作项

M2-08 至 M2-12；M3 的嵌入与峰谷调度；M6 本地模型。
