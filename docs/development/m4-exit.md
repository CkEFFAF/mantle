# M4 退出验收

2026-12-13 · 应用基线 [main@047a2d5](https://github.com/CkEFFAF/mantle/commit/047a2d590f2e38f00dd2165706255b3a9ef2a54e) · 数据库迁移头 `0042`

**状态为待验收。** [路线图](../roadmap.md)中 M4 的 13 个工作项均有合并记录。旅程 6 仍缺实现，真实资料、物理设备和参考负载也尚未完成验证。保留现有功能开关默认值。

## 端到端旅程

| [m30](../specs/modules/m30-testing.md) | 已有证据 | 仍需完成 |
| --- | --- | --- |
| 5 · 导入、审阅与召回 | [导入测试](../../tests/integration/test_imports.py)用合成 ChatGPT ZIP 依次验证预览、确认、导入和原生机器人任务。检查了模型输入中的来源、运行引用和追踪接口。浏览器覆盖文件选择、映射、排除与撤销 | 在隔离环境对经授权的真实导出复测，核实排除范围及召回引用。[导入步骤](m3-knowledge-import.md)和 M3-10 的个人查询与 Octopus 配对回放分别跟踪 |
| 6 · Word 选区评论与修订 | [原生文档锚点与建议](m4-comments.md)、[WOPI 打开、锁、写回及预览](review-m4-08-office.md)分别有测试 | [编辑器内的批注和修订](m4-office-editor.md)尚未与机器人接通。需实现并在真实编辑器中对选区评论、收到机器人修订、接受、保存和重新打开，核对正文和版本。还需验证丢锁及撤权时无法写回 |
| 移动端补验 | [四个入口、草稿隔离、普通文件只读、独立协同文档编辑和安装](m4-mobile-pwa.md)已有浏览器覆盖。生产构建在隔离 Edge 配置中通过安装资格、断网提示和恢复检查 | 分别在 iOS 和 Android 实际安装，验证启动、系统键盘与旋转、退出后切换账号。Windows 模拟断网曾遇临时网关退出超时，补测的事件循环与原环境差异见[复核](review-m4-13-mobile.md) |

## 性能

下表区分局部测量和整体验收。此前各工作项的记录保留原始环境和测试范围。[m29](../specs/modules/m29-performance-platform.md) 的参考配置为 4 vCPU、8 GB、SSD 与同机 PostgreSQL，参考负载包括 20 个用户、100 台设备、200 个机器人、50 个并发运行，每用户 10 万条记忆与 100 万条记录。

| 指标与目标 | 已测结果 | 尚缺证据 |
| --- | --- | --- |
| 命令面板导航 < 100 ms | 本机回环网关切页 30 次，最大 88 ms，p95 为 78.2 ms。独立生产预览使用固定接口，切页 p95 为 21 ms | 真实设备和参考负载 |
| 全文搜索 p95 < 250 ms | [两轮本机服务端小样本](review-m4-09-command-search.md) 分别为 8.7 和 11.2 ms，不含前端防抖及渲染 | 大规模数据、各类别完整率和超时率 |
| 千项文件列表 < 300 ms | [资料库数据库查询](m4-library.md)一次为 15.2 ms，[设备本地列目录](m4-device-files.md)约 126 ms | 从浏览器打开至局域网列表可用的全程 |
| 文档首屏 < 1 s，更新往返 < 100 ms | 已有[双客户端合并、重连和持久化](m4-collaborative-documents.md)测试 | 两台设备实测打开到首段正文可见、增量发出到对应确认的耗时 |
| 万行聊天与表格 60 fps | [同机滚动对照](m4-thread-performance.md)中，聊天超过 25 ms 的间隔从 206/540 减至 0/540。生产预览复测两者分别为 3.5 和 6.6 ms（回调间隔 p95） | 无头浏览器回调频率可高于屏幕刷新率，仍需真机连续滚动记录 |
| Web 首屏 < 1.5 s，压缩壳 < 300 KB，INP < 100 ms | 壳 gzip 后 203,353 字节。清 HTTP 缓存、禁用 Service Worker 后，15 次会话列表和导航可见的中位数 479 ms，范围 463–899 ms | 现场首次打开与真实交互 INP。命令面板的局部计时不能代表 INP |

**搜索超时待调查。** 本轮 Windows 全量集成测试中，一次普通全局搜索在 346.6 ms 后返回部分结果，触发[未超时断言](../../tests/integration/test_search_directory.py)。定向重跑该文件 8 项通过，20 次搜索 p95 为 9.0 ms。随后全量重跑 509 项通过，搜索 p95 为 13.7 ms。随后单独重复该用例 10 轮，每轮 20 次普通请求均返回完整结果，各轮 p95 为 7.7–11.7 ms。每轮还验证了模拟单类超时仍能返回其他类别。保留原有超时、性能预算和完整性断言。尚未确定首次超时的原因。

**资料库上传 CPU 未达标。** [m24](../specs/modules/m24-library.md) 目标为 100 MB/s 下低于 5%。[Linux CI 记录](https://github.com/CkEFFAF/mantle/actions/runs/49045638249)使用 uvloop、回环网关与本地存储，上传和下载各 256 MiB，按四核折算分别为 9.48% 和 1.06%。[此前 Windows 记录](m4-library.md)分别为 15.7% 和 3.1%。两者均为归一化估计。传输完整性检查通过，上传仍需优化，并在参考机限速复测。

## 复现移动端计时

在 `clients/web` 下按[生产预览步骤](m4-thread-performance.md#复现)构建并启动服务，将测试进程的 `MANTLE_WEB_E2E_URL` 指向该回环预览地址。执行下列命令。

```sh
npm run e2e:m2 -- --grep "repeated keyboard navigation|long mobile conversations|viewer virtualizes CSV" --reporter=list
```

[命令面板用例](../../clients/web/e2e/m2.spec.ts)在 390 × 844 手机视口中按 Ctrl+K，输入任务或收件箱对应名称并按回车，交替切换各 15 次。逐次断言焦点、输入框重置、选中命令、弹窗关闭、路由、页内控件和唯一的活动标签。测试输出摘要并附带 `mobile-commands` JSON 原始样本。在共享运行器上，交互断言决定用例是否通过，耗时单独记录。

[浏览器计时](../../clients/web/e2e/shortcut-sample.ts)从按键事件开始。打开面板时，等到输入框可见并获得焦点。切页时，等到路径和选中标签均指向目标页面，且页面控件可见。两种操作都再等待一次动画回调。记录不含等待远端搜索或整页数据全部返回的时间。两次测量均使用 Windows 无头 Edge，p95 取每组 30 项升序排列后的第 29 项。

| 环境 | 打开面板 p95 | 进入页面 p95 |
| --- | ---: | ---: |
| 中文生产构建、本机网关、临时 PostgreSQL、合成账号 | 20.3 ms | 78.2 ms |
| 英文生产预览、Playwright 固定接口 | 13.7 ms | 21.0 ms |

## 后续与待定

- R-M4 整库评审待 Claude 完成。现有逐项复核、[后端 CI](https://github.com/CkEFFAF/mantle/actions/runs/49061556398) 和 [Web CI](https://github.com/CkEFFAF/mantle/actions/runs/49061556371) 分别覆盖各自范围。
- [设备路径索引](m4-command-search.md)需确定保存、共享和撤权规则。[设备旧版恢复](m4-action-history.md)需确定保留期与磁盘限额。两项均不默认将本地内容同步至云端。
- [工作流模板](m4-continuity.md)目前是可复用草稿，执行归 M5。外部 Web Push 归 M5-08。M4 验收不代替后续里程碑。
