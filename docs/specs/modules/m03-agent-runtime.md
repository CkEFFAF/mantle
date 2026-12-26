# m03 代理运行时

里程碑：M2 · 包：`mantle.runtime` · 依赖：m27（模型）、m01（底座）、m02（编译器，M3 前用简化版）、m08（机器人与权限）、m22（运行与监督器） · 技术设计：[模块 3](../../mantle/design/technical-design.md#module-3-agent-runtime-and-model-router)

## 1. 范围

把机器人定义绑定到作用域、模型与工具，执行工具循环。Octopus 的 harness 不迁移：本模块实现一个精简的、可测试的工具循环。

| 版本 | 内容 |
| --- | --- |
| M2 | 工具循环、工具注册表、底座工具、流式事件、安全点、取消、检查点；M3 前用“最近轮次 + 置顶 + 简单检索”的临时上下文 |
| M3 | 接入编译器（m02）与蒸馏（运行结束时） |
| M5 | 权限引擎接入每次工具调用（M2 先只允许只读与 `record.write`、`memory.write`） |
| M6 | 外部代理作为运行后端（m10） |

## 2. 数据模型

运行与任务在 m22（`tasks`、`runs`）。本模块不新增表；工具调用与结果以消息（m20）和事件记录。

## 3. 接口

```python
class Tool(Protocol):
    name: str                         # 小写点分，如 "memory.recall"
    description: str
    parameters: JsonSchema
    action_class: ActionClass         # m08
    async def __call__(self, call: ToolContext, args: dict) -> ToolResult

class ToolRegistry(Protocol):
    def for_run(self, bot: Bot, run: Run) -> list[Tool]   # 核心 ∪ 插件 ∪ 能力，按机器人 tools 列表过滤

class AgentRuntime(Protocol):
    def execute(self, run: RunHandle) -> AsyncIterator[RunEvent]
    async def deliver_steering(self, run_id, message: SteeringMessage) -> None
    async def interrupt(self, run_id) -> None
    async def cancel(self, run_id) -> None
```

`RunEvent`：`token`、`reasoning`、`tool_call`、`tool_result`、`message`（完整助手消息）、`progress`、`question`（向用户提问，等待回复）、`checkpoint`、`done`、`error`。

M2 核心工具：`memory.recall`、`memory.remember`、`records.query`、`records.get`、`records.put`、`tasks.update`（标题、描述、进度、下一步）、`messages.post`（向会话或其他机器人）、`refs.open`、`ask_user`。

## 4. 行为

### 4.1 工具循环

1. 构建上下文（M3 前：角色指令、置顶项、最近 20 轮、`memory.recall` 前 5 条，加兄弟运行摘要）。
2. 调用模型（`profile = bot.model_profiles.chat` 或任务指定），流式转发事件。
   回答的输出上限（思考也占这个额度）按模型窗口给：窗口的四分之一，最少 1,024，最多 8,192 token。回答因上限被截断时，运行在同一条消息里接着写，最多接 4 次，并把上限放宽到再加窗口的十分之一（不超过 32,768）；思考占满、没有正文时要求直接给答案。仍写不完就在末尾注明「先写到这里」，始终没有正文则按失败结束，不当作完成。
3. 若有工具调用：逐个校验参数（JSON Schema）→ 权限检查（m08）→ 执行（超时默认 60 s，可按工具配置）→ 结果截断到 8,000 token 并写入消息。
4. **安全点**：每次模型调用前、每个工具调用后。安全点处理：检查取消与中断、注入转向消息、写检查点（消息游标、待办工具调用）。
5. 重复直到模型给出无工具调用的回复，或达到上限（每运行默认 30 轮、每轮 8 个工具调用、总 token 预算按机器人限额）。

### 4.2 取消与中断

- 取消：立即取消模型流；运行中的工具得到 10 s 宽限后强制取消；保留部分输出与摘要；状态 `cancelled`。
- 中断：在下一个安全点停止并进入 `waiting(on=user)`，上下文保留。
- 暂停：写检查点后释放资源，状态 `paused`；恢复时从检查点继续（重新编译上下文，不重放历史）。

### 4.3 错误

模型错误由网关故障转移处理。全部绑定失败时分两种：暂时性故障（供应商出错、断流、限流、熔断）由运行在 2、8、20、40 秒后自动再问，已经写出的部分保留并接着写，等待中用户说话或停止立即生效，成功一次后重新计数；凭证被拒、没有绑定、请求被拒等不重试。仍不行 → 运行 `failed`，错误码与面向用户的说明写入任务，说明区分「服务暂时没有响应」和「检查模型设置」；工具异常 → 作为工具结果返回模型（不含异常消息，只含类型与工具给出的安全说明），连续 3 次同一工具失败则停止运行。

## 5. 权限与安全

- 每次工具调用都有动作类别；M5 之前，非 `read`、`record.write`、`memory.write` 的工具不对原生机器人开放。
- 工具结果按来源标注信任级别（m13）；外部内容进入上下文即标记会话污染（M3）。
- 工具不能取得秘密原值，只能用句柄。

## 6. 性能

除模型时间外，每轮开销 < 50 ms；工具结果写入异步不阻塞下一次模型调用。

## 7. 测试与验收

- 用确定性假模型（脚本化的工具调用序列）测试循环：多轮、并行工具调用、参数校验失败、工具超时、上限触发。
- 转向只在安全点生效；取消与中断的时机；暂停恢复后结果一致。
- 录制回放的端到端：一个真实适配器格式下完成“检索 → 写记录 → 回复”。

## 8. 工作项

M2-15、M2-17（与 m22 共同）、M3-02 接入、M5-01 接入。
