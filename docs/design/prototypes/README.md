# Mantle 交互原型

- `research-workspace.html`：完整单文件原型（与 https://claude.ai/artifact/1YqTv6pj6EkKFUAuKevufL 第 23 版一致）。浏览器直接打开即可，不依赖网络。
- `src/`：原型各模块的源码片段，按加入顺序拼进 HTML 的同一个 IIFE（JS 插在 `/* ---------- 自由布局：` 之前，CSS 插在最后一个 `</style>` 之前）。改原型时改这里，再重新拼装；同名标识符和 CSS 类会冲突（见各文件顶部注释）。

| 文件 | 内容 |
| --- | --- |
| layout.js / layout.css | 自由布局、面板分组与标签 |
| reader*.js / css | 论文阅读器（目录、图表、阅读重点、批注、就地问答） |
| exp*.js / css | 实验记录、队列、看板、基线、周报 |
| learn*.js / css | 学习收纳、阅读器、生成工坊、图解动画、知识网、考核 |
| life*.js / css | 个人日常：日历、目标、待办、收件箱、集合、例程、设备代办、日报 |
| mgmt*.js / css | 设置（按工作面）、Bot、自动化、通道、连接器、管理 |
| mem2.js / css | 记忆：层级、谱系、冲突、共享空间、审计 |
| xm.js | 小墨助手：气泡与小窗 |
| tabs.css | 紧凑标签栏 v2 |
| cm.js / extra.js | 公共组件与杂项 |

规格见 `docs/specs/modules/m31*`、`m32`、`m33`、`m34`、`m35`。
