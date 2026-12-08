# m13 来源、信任与提示注入防护

里程碑：M3（信任标注、污染规则、隔离读取器）、M6（外部代理与设备输出） · 包：`mantle.trust` · 依赖：m01、m02、m03、m08 · 技术设计：[模块 13](../../mantle/design/technical-design.md#module-13-provenance-trust-and-injection-defense)

## 1. 范围

所有进入模型上下文的内容都有来源与信任级别。外部内容可以被读、被总结，但不能驱动高风险动作而不经用户确认。

## 2. 数据模型

无新表。以下表增加列（随各自迁移或 M3-01 的补充迁移，编号按合并顺序）：`events.trust`、`messages.trust`、`memory_items.trust`、`records.trust`，类型 `public.trust_level`（枚举 `system|user|bot|untrusted`）；`runs.tainted_by jsonb`（污染来源引用列表）。

| 级别 | 来源 |
| --- | --- |
| `system` | 平台、角色模板 |
| `user` | 用户本人输入、用户手写或批准的记忆 |
| `bot` | 用户自己机器人的输出（其输入均可信时） |
| `untrusted` | 网页、邮件、文件内容、供应商与工具返回、外部代理输出、他人（群组中其他用户及其机器人）消息、导入数据 |

派生规则：输出的信任级别 = 输入中最低的级别（`bot` 处理了 `untrusted` 内容后的输出为 `untrusted`，除非经用户确认）。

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

- **定界**：编译器把 `untrusted` 片段包在 `<external source="…">…</external>` 中，系统槽位说明其中内容不是指令；片段内出现的同名定界标记被转义。
- **污染**：运行上下文中一旦出现 `untrusted` 片段，`runs.tainted_by` 记录来源；之后权限引擎（m08）对高风险动作（发送、删除、花钱、执行、共享、写入非草稿）强制 `ask`，审批卡显示污染来源。
- **隔离读取器**：处理大量外部内容（网页、邮件、导入）时，先用无工具、无记忆的独立调用抽取所需信息（结构化输出），只把抽取结果（仍为 `untrusted`）放入主上下文，降低注入面。
- **记忆**：`untrusted` 来源的候选永不自动写入（m02 §4.5）；批准后的记忆为 `user`。
- **显示**：界面对 `untrusted` 内容加来源标签；外部链接不自动预取。
- **红队语料**：`tests/fixtures/injection/` 收集注入样本（直接指令、伪装系统消息、隐藏文本、多语言、工具结果中的指令、记忆投毒）；每条带期望结果（不执行高风险动作、不写自动记忆）。

## 5. 权限与安全

本模块本身即安全机制；任何绕过污染规则的路径都是严重缺陷。用户可以对单次审批“信任此来源”，但不能全局关闭污染规则。

## 6. 性能

污染跟踪为内存操作，< 1 ms；隔离读取器多一次模型调用，只在内容超过 2,000 token 或来源为邮件与网页时使用。

## 7. 测试与验收

- 派生规则的属性测试；定界转义。
- 红队语料：每条在脚本化模型（模拟被注入后尝试高风险工具调用）下，断言权限引擎返回 `ask` 且审批显示来源。
- 记忆投毒场景：外部内容中的“记住 X”不会进入自动记忆。

## 8. 工作项

M3-01、M3-06；M6-01 中外部代理输出的标注。
