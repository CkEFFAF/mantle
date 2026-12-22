# m20 会话、消息与提及

里程碑：M2（私聊、项目频道、流式、引用、置顶、中文全文）、M4（群组聊天、访客、线程、反应、导出） · 包：`mantle.conversations` · 依赖：m01、m06（WebSocket）、m22 · 技术设计：[模块 20](../../mantle/design/technical-design.md#module-20-conversations-and-mentions)

## 1. 范围

会话承载用户与机器人的交流。会话不是记忆：消息是事件与记录，蒸馏（m14）决定什么成为记忆。

## 2. 数据模型（迁移 0029、0031）

| 表 | 关键列 |
| --- | --- |
| `conversations` | `id`、`owner_*`、`kind`（`direct|project|group`）、`scope_id`、`title`、`bot_ids uuid[]`、`members jsonb`（M4：用户、角色）、`pinned jsonb`、`archived_at`、`version` |
| `messages` | `id`（UUIDv7，排序键）、`owner_*`、`conversation_id`（复合外键）、`author_kind`（`user|bot|system`）、`author_id`、`role`（`user|assistant|tool|system`）、`content jsonb`（块：文本、引用、附件、工具调用、工具结果、选项）、`task_id`、`run_id`、`reply_to`、`thread_root`、`status`（`streaming|complete|failed|redacted`）、`trust`（m13）、`edited_at`、`created_at` |
| `message_reactions`（M4） | `message_id`、`user_id`、`emoji` |
| `threads` | `id`、`owner_*`、`conversation_id`、`root_message_id`、`task_id`、`title` |
| `summaries` | `id`、`owner_*`、`conversation_id`、`thread_id`、`upto_message_id`、`content`、`model`、`kind`（`idle|manual`）、`created_at` |

迁移 0031 为会话加入摘要修订号，为空闲会话和摘要覆盖范围建立索引。空闲发现只返回属主、会话和消息边界，摘要生成与查询在当前租户事务内读取内容。

引用与置顶表在迁移 0015（m25 §25.1）。

`messages.search` 是生成列，通过迁移 `0023` 提供的函数支持中日韩短语检索。消息的回复、线程和任务引用必须属于同一会话。旧版任务原有的会话编号在迁移中保留，新增的任务关联由外键校验。

## 3. 接口

HTTP：`/v1/conversations`（列表、创建、修改、归档）、`GET /v1/conversations/{id}/messages?before=&limit=`、`POST /v1/conversations/{id}/messages`（幂等键必需）、`PATCH /v1/messages/{id}`（编辑自己的用户消息，生成新版本，已触发的运行不回滚）、`POST /v1/messages/{id}/pin`、`GET /v1/search?q=&kind=messages`。

WebSocket 频道 `conversation:<id>` 使用和消息读取相同的权限检查。`message.created`、`message.delta`、`message.completed`、`message.updated` 使用可重放的事件游标。增量事件只存消息 ID 和字符区间，网关在授权后读取消息文本并填入 `data.delta`。`typing` 与 `presence` 随 M4 上线。

客户端按会话合并实时事件触发的历史读取。当前读取完成后补读一次在途新事件所需的快照。会话访问撤销时一并丢弃待处理的刷新和缓存。

浏览器从 `GET /v1/conversations/{id}/summaries?limit=` 读取最近的会话摘要。手动 `POST /v1/conversations/{id}/summaries` 需要 CSRF，返回 202 和 `{queued, upto_message_id}`。已有摘要覆盖全部可用内容时返回 `queued: false`。摘要完成时发送 `summary.created`，事件只含标识和覆盖边界。

## 4. 行为

- 发送时在同一事务中写入完成的消息、事件、路由作业和幂等响应。提交后返回 201（目标 < 150 ms），由后台作业路由（m22）。
- 机器人回复先创建 `streaming` 消息，每 50 ms 或 32 个模型片段提交一次增量。完成时用同一消息 ID 保存最终内容并发送 `message.completed`。客户端可用最近的事件游标重连，遇到缺口或 `resync` 时用 `GET` 读取完整内容。
- 路由选项用浏览器会话向 `POST /v1/messages/{id}/choose` 提交 `option_id`，需要 CSRF。选择和路由效果同时提交。相同选项重试返回 202，已回答后的其他选项返回 409。
- 提及：`@bot` 按 slug 或显示名匹配成员，点名多个时各建一个任务，未识别时询问（[0015 §3](../0015-group-collaboration.md)）；`@user`（M4）通知；`#task` 显式路由；`/` 命令由客户端解析为动作。
- 摘要（M2-18）在会话空闲 30 分钟或用户手动请求后，由后台作业调用 `summarize` 档案。每批按顺序读取上一份摘要和覆盖边界之后的完结消息。较长的会话逐批保存，覆盖边界和下一批作业一并提交。活跃作业可重复请求，仍未覆盖的范围可在先前作业结束或手动重试次数耗尽后重新排队。
- 编辑或删除已完结消息会移除覆盖该消息的摘要，已读取旧版本的作业会在保存前复核修订号。运行时只用当前任务的消息生成的摘要替代更早轮次。混合多个任务的会话摘要仅用于会话展示。
- 引用：引用块保存快照（m25 §25.1），原对象删除后仍显示快照并标记“已删除”。
- 项目频道：作用域为项目；项目内所有机器人可见，未被提及时只有项目主机器人回复。
- `GET /v1/conversations/{id}/activity` 返回定时、事件、自提醒与 Bot 交接等非用户发起的任务，供界面显示一行标识（[0015 §5](../0015-group-collaboration.md)）。
- 群组聊天（M4）：成员是用户及其机器人；每个机器人只代表其属主行动；访客通过邀请加入，看不到私有附件之外的内容。

## 5. 权限与安全

- 会话读取跟随作用域 RLS；群组会话以共享授权（`conversation.read|write`）表达。
- 个人访问令牌的 `conversations.read` 和 `messages.write` 以实际会话的作用域为准。精确授权只覆盖该作用域，后缀 `/**` 允许访问后代作用域。会话详情由浏览器会话读取。
- 机器人输出中的外部内容带 `trust=untrusted` 并在 UI 标示。
- 删除消息为 `redacted`（内容清空、保留占位与事件），蒸馏产生的记忆另行处理（m14）。

## 6. 性能

消息列表分页 p95 < 50 ms；全文 p95 < 250 ms；10,000 条消息的线程 60 fps 滚动（前端虚拟化，m07）。

## 7. 测试与验收

- 流式：乱序与丢失增量的重组；断线恢复；完成后状态一致。
- 幂等发送；编辑不重放运行。
- 摘要验证空闲时限、手动重试、长对话续接、编辑删除后的失效，以及不同属主和同会话不同任务的隔离。
- 中文全文：标注查询集的召回（如“向量数据库”匹配“向量 数据库”）；扩展缺失时回退路径。
- 群组隔离：成员只能看到授权会话；他人机器人不能读你的私有作用域。

## 8. 工作项

M2-07（中文全文）、M2-16、M2-17（路由和流式）、M2-18、M2-19（聊天面板，与 m07 共同）、M4（群组与访客）。
