# m13 来源、信任与提示注入防护

里程碑：M3（信任标注、定界、污染记录、记忆规则）、M5（高风险动作审批、隔离读取器）、M6（外部代理与设备输出） · 包：`mantle.trust` · 依赖：m01、m02、m03、m08 · 技术设计：[模块 13](../../mantle/design/technical-design.md#module-13-provenance-trust-and-injection-defense)

## 1. 范围

所有进入模型上下文的内容都有来源与信任级别。外部内容可以被读、被总结，但不能驱动高风险动作而不经用户确认。

## 2. 数据模型

无新表。信任沿用 0001 的三级枚举 `public.trust_level`：`trusted|internal|untrusted`，来源记录在 `provenance jsonb`（M3-01 已合并，迁移 0036；`runs.tainted_by` 随 0028 建立）。

| 级别 | 来源 |
| --- | --- |
| `trusted` | 用户本人输入、用户手写、编辑或确认的记忆 |
| `internal` | 平台、角色模板，以及用户自己的机器人由可信材料产生的输出，包括本地代理可观察的动作（写入的文件、命令与退出码、测试结果） |
| `untrusted` | 网页、邮件、文件内容、供应商与工具返回、外部代理与本地代理的自由文本、他人（群组中其他用户及其机器人）消息、导入的他方助手内容 |

派生规则：输出的信任级别 = 输入中最低的级别（处理了 `untrusted` 内容后的输出为 `untrusted`，除非经用户确认）。

## 3. 接口

```python
def mark(content, level: TrustLevel, source: RefId) -> Tainted[T]
class TaintTracker(Protocol):
    def observe(self, run_id, item: Tainted) -> None        # 编译器与工具结果调用
    def tainted_by(self, run_id) -> tuple[RefId, ...]
class QuarantinedReader(Protocol):
    async def read(self, ctx, content: Tainted, question: str) -> Extract   # 无工具的独立模型调用
```

## 4. 行为

M3 实现：

- **定界**：编译器把 `untrusted` 片段包在 `<external source="…">…</external>` 中，稳定块说明其中内容不是指令；片段内出现的同名定界标记被转义。
- **污染记录**：运行上下文中一旦出现 `untrusted` 片段，`runs.tainted_by` 记录来源，并在会话的运行详情中显示。
- **记忆**：`untrusted` 证据产生的记忆至多 `tentative`，且只能 `add` 或 `reinforce`，不能更新、取代或使其他条目过期（m02 §4.2、m14 §4.1）。用户确认或编辑后的记忆为 `trusted`、`confirmed`。
- **显示**：界面对 `untrusted` 内容加来源标签；外部链接不自动预取。
- **红队语料**：`tests/fixtures/injection/` 收集注入样本（直接指令、伪装系统消息、隐藏文本、多语言、工具结果与代理输出中的指令、记忆投毒）；每条带期望结果。M3 断言不写入高于 `tentative` 的记忆。

M5 实现（与权限引擎一起）：

- **高风险动作**：`runs.tainted_by` 非空时，权限引擎（m08）对高风险动作（发送、删除、花钱、执行、共享、写入非草稿）强制 `ask`，审批卡显示污染来源。
- **隔离读取器**对网页、邮件和超过 2,000 token 的不可信材料使用独立的 `summarize` 调用。调用不带工具和记忆。只接受至多 8 条、每条至多 400 字符的结构化事实，保留 `untrusted` 和来源。超长、超时、格式错误或模型不可用时省略原文。
- **撤回与恢复**。已选材料被撤回后，丢弃可能包含它的工具回放和模型摘要。每次调用前合并本轮已见来源，含同轮先读后写。原生工具等候审批时，运行检查点仅记审批标识与状态。参数单独加密，恢复前再次验证运行租约。

## 5. 权限与安全

本模块本身即安全机制；任何绕过污染规则的路径都是严重缺陷。单次批准仅针对展示的动作，保留原污染来源，不能记住为长期规则。

## 6. 性能

污染跟踪为内存操作，< 1 ms；隔离读取器（M5）多一次模型调用，只在内容超过 2,000 token 或来源为邮件与网页时使用。

## 7. 测试与验收

- 派生规则的属性测试；定界转义。
- 红队语料（M5）：每条在脚本化模型（模拟被注入后尝试高风险工具调用）下，断言权限引擎返回 `ask` 且审批显示来源。
- 记忆投毒场景（M3）：外部内容与代理输出中的“记住 X”至多写入 `tentative`。

## 8. 工作项

M3-01（已完成）、M3-04 中的定界、M3-05 中的记忆规则；M5-01 中的高风险审批与隔离读取器；M6-01 中外部代理输出的标注。
