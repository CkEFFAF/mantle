# 0013 论文导入与解析：MinerU 云端 API、设备 GPU 部署，与原型阅读器对齐

> 日期：2026-12-21。读者：接手 P 系列（论文阅读）的开发代理。
> 关系：细化并**取代 [m33](modules/m33-paper-reader.md) §4.1 的路线表**，补充 m33 §2 / §3 的数据与接口增量；其余（重点标注、翻译、批注、问答）仍以 m33 为准。需求编号对照 [0008](0008-research-requirements.md) RS-1-3、RS-1-4、RS-1-9、RS-1-10。
> 界面：**线上界面冻结**，以原型 [`research-workspace.html`](../design/prototypes/research-workspace.html) 的「论文阅读」面板（`readerHtml()`）为准。本文 §2 列出解析结果必须能驱动的每个原型元素；§3 的新增界面只复用原型已有的组件与样式。

## 0. 结论先行

1. 解析路线按顺序选第一条可用的：**arXiv LaTeX 源码 → 设备上的 MinerU（GPU）→ MinerU 云端 API（需用户开启）→ CPU 版面模型 → 失败回退 PDF 查看器**。GROBID 只补题录和参考文献。
2. **MinerU 的两种来源（设备本地、云端 API）共用一个规范化器**。设备只负责运行引擎、上传原始输出包，转换和后处理都在服务器 worker 上完成，保证两条路线产出完全一致的 `paper_blocks`。
3. 云端 API 会把 PDF 交给第三方，**默认关闭**。用户在设置里开启并确认一次后才可用；「自动」模式下是否允许走云端由另一个开关单独控制，默认不允许。
4. 设备 GPU 解析**让位实验队列**，并复用 `device_gpu_status` 的空闲判定（m32 §4.5）。
5. 阅读器只接收规范化后的块，不直接渲染 MinerU 的 Markdown 或 HTML。表格先转成结构化单元格，原始 HTML 一律不进入页面。

## 1. 范围

| 包含 | 不包含 |
| --- | --- |
| 导入入口与导入对话框、解析进度与失败态、设置中的「文档解析」 | 重点标注、翻译、批注、问答（m33 §4.2–§4.4） |
| 路线选择、设备作业 `paper.parse`、MinerU 云端适配器、MinerU 输出规范化 | 论文检索、引用网络 |
| 数据与接口增量、安全、测试与回归集 | 在服务器进程内运行任何解析模型（禁止，见 AGENTS §7） |

## 2. 原型对照：解析结果必须驱动的元素

原型使用写死的 `PAPER` / `FIGS` / `KEYS` 示例数据。接入正式数据后，下表左列的每一项都必须由解析结果或其他已定来源提供，外观保持原型不变。

| 原型元素（`readerHtml()`） | 来源字段（`paper_blocks` / `papers`） | 说明 |
| --- | --- | --- |
| `<h1>` 论文标题 | `papers.title` | 优先取 arXiv 元数据，其次 GROBID，再次首页最大字号的标题块 |
| `paper-meta`：「12 页 · 阅读重点已生成 · 14 处」 | `papers.page_count`、`paper.highlight_state`（m33 §4.2） | 按 0008 RS-1-3，原型中的「研究伙伴已读」改为「阅读重点已生成」。末尾追加一段弱化文字「解析：MinerU · 我的笔记本」，悬停显示路线、设备、引擎版本和耗时（§3.3） |
| 侧栏「目录」：`<span class="tn">3.2</span><span class="tt">Edge-aware gate</span>`，二级缩进 `l2` | `kind=heading`、`section_no`、`level`、`text` | Abstract 没有编号（`section_no` 为空），锚点为 `s-abs`。同节重点彩点来自标注，不来自解析 |
| 正文 `h2/h3.psec`、`id` | `heading.anchor`，例如 `s-3-2` | 锚点规则见 §6.3 |
| 段落 `.pp` 与左侧 `¶n`，`id="s-3-2-p1"` | `kind=para`、`anchor`、`text` | 行内公式保留为 `$…$` 片段，阅读器用 KaTeX 渲染；渲染失败时显示原文 |
| 中文译文 `.zh` | 翻译表（m33 P-02） | 与解析无关 |
| 图 `figure.pfig` + `figcaption`「**图 1** …」+「问这张图」 | `kind=figure`、`media_entry_id`（裁剪图）、`caption`、`number`（「1」） | 原型中的图 1 是 HTML 流程图，正式版改为裁剪图片 `<img>`，容器和图注样式保持不变 |
| 公式 `.peq`，右侧 `.eqn`「(2)」+「问这个公式」 | `kind=equation`、`latex`、`number` | KaTeX 渲染；渲染失败时用 `media_entry_id` 的公式截图 |
| 表 `figure.pfig > table.ptab`，图注在上方 | `kind=table`、`cells`（结构化）、`caption`、`number` | 不保存原始 HTML，见 §6.2。原型中的 `best` 行加粗是示例写法，解析时不推断最优行 |
| 侧栏「图表 3」卡片的缩略图（`figMini`） | 同上 | 图片缩略图、公式 KaTeX、表格前两行 |
| 低置信度块 | `confidence < 0.6` | 显示 m33 §4.1 规定的「可能有误，看原页」，点击后在 PDF 查看器中打开同页（`page`、`bbox`） |
| 参考文献、脚注、页眉页脚、arXiv 侧边戳 | `kind=reference / footnote / chrome` | 不进入正文和目录。参考文献供 `[12]` 引用悬停使用（可后做） |

**空状态（线上现状）**：未打开论文时显示「打开一篇论文」，统一使用 `uiState('empty', …)` 组件，按钮为「导入论文」（§3.1）。

## 3. 界面（复用原型组件，不新增视觉语言）

### 3.1 导入入口与对话框

入口：

- 论文阅读面板空状态的「导入论文」按钮；
- 左栏「阅读」分组标题右侧的「+」；
- 资料库中 PDF 条目的「在论文阅读中打开」；
- 群聊中出现 arXiv 链接时，研究伙伴可以调用 `paper.import` 提议导入。该调用只创建待确认项，由用户在「待处理」里确认后才导入。

对话框直接复用原型「学习 → 导入材料」对话框的结构与样式（`lmbox` / `lmh` / `seg2 impsrc` / `drop2` / `impbtns`，见原型 `/* 导入 */` 段）：

```
┌ 导入论文 ───────────────────────────────── × ┐
│ [链接] [文件] [资料库]                         │   ← seg2 impsrc
│                                                │
│ 链接：arXiv 编号 / arxiv.org 链接 / DOI / PDF 链接 │
│ 文件：拖入 PDF 或 LaTeX 源码包（.tar.gz / .zip） │   ← drop2
│ 资料库：PDF 条目单选列表（已导入的置灰并标「已导入」） │
│                                                │
│ 解析方式  自动（推荐）▾   将使用：我的笔记本 · MinerU │   ← 一行弱化说明
│ ⚠ 云端解析会把 PDF 上传到 MinerU 服务（opendatalab）│   ← 仅当所选/自动结果为云端
│                                                │
│ 归入项目 [3DSSG ▾]                 [取消] [导入] │   ← impbtns
└────────────────────────────────────────────────┘
```

- 「解析方式」下拉：自动（推荐）/ 设备（逐台列出在线且声明了 `paper.parse` 的设备，后附引擎名）/ MinerU 云端 / 服务器 CPU。未在设置里开启的选项置灰，悬停时说明原因。
- 「将使用：…」由服务器的 `POST /v1/papers/route-preview` 返回（§7.2），前端不自行判断路线。
- 去重：arXiv 编号、DOI 或文件 SHA-256 已存在时，「导入」按钮变为「打开已有」。
- 大小：文件 ≤ 50 MB（与 m33 §5 对 arXiv 源码的限制一致）；云端路线额外要求 ≤ 200 页（§5.4）。

### 3.2 解析中与失败（在论文阅读面板内）

解析期间，面板显示论文标题、`paper-meta`，下方是阶段列表，复用原型 `ol.steps` 样式。列表下面放骨架屏（`uiState('loading', …)`，见 `clients/studio/src/app.js`）：

| 阶段 `parse_stage` | 显示文字 | 附加 |
| --- | --- | --- |
| `queued` | 排队中 | — |
| `waiting_gpu` | 等待 GPU 空闲（实验队列优先） | 按钮「改用云端」（未开启时隐藏）、「改用 CPU」 |
| `fetching` | 下载论文 | — |
| `parsing` | 正在解析 · MinerU · 我的笔记本 · 第 7 / 12 页 | 页数进度仅在引擎提供时显示，没有时只显示阶段名 |
| `normalizing` | 整理章节、图表与公式 | — |
| `ready` | 进入正文 | 研究伙伴的重点标注随后排队（m33 §4.2），不阻塞阅读 |
| `failed` | `uiState('error', 原因)` | 按钮「用 PDF 查看」「换一种方式重试」（打开与 §3.1 相同的「解析方式」选择） |

失败原因只显示固定文案（§5.5 的枚举映射），不显示第三方或引擎返回的原始文本。

阶段变化通过实时事件 `paper.parse.updated` 推送（§7.3），不轮询。阅读队列（左栏「阅读」）中的条目同时显示状态胶囊：`queue` 样式显示「解析中」，`f-open` 样式显示「解析失败」。

### 3.3 解析来源说明

`paper-meta` 末尾的「解析：MinerU · 我的笔记本」悬停后显示：路线、设备名、引擎与版本、耗时、页数，以及「重新解析…」链接（权限同 `papers.write`）。重新解析后 `structure_version + 1`，标注按 m33 §4.2 重新定位。

### 3.4 设置 → 模型 → 文档解析

在 settings v2 的「模型」页供应商卡片之后，增加一个小节「文档解析」，沿用供应商卡片与右侧抽屉的样式（`clients/studio/src/settings.js` 的 v6 卡片）：

- **MinerU 云端** 卡片：状态（未配置 / 正常 / 密钥无效 / 今日额度用尽）、今日已解析页数。抽屉内的字段：API Token（只写；页面只显示掩码）、模型（`vlm` 推荐 / `pipeline`）、启用开关。首次启用时弹出确认框：「开启后，你选择云端解析的论文会上传到 MinerU（mineru.net）处理，结果下载回 Mantle。」确认后写入同意记录（§8）。
- **自动模式顺序**：设备 → 云端 → CPU，可拖动调整，另有一个开关「自动模式下允许使用云端」（默认关）。
- **设备引擎** 不在这里配置。设备卡片的「能力」里列出该设备声明的解析引擎、版本和显存，并提供「安装 MinerU」或「指向已有 MinerU 服务」两个操作（§4.3）。

## 4. 路线与选择

### 4.1 路线

| 顺序 | 路线 `parser` | 在哪里跑 | 适用 |
| --- | --- | --- | --- |
| 1 | `latex` | 服务器 worker（只做文本处理，不编译） | arXiv 编号、链接或用户上传的源码包。保持 m33 §4.1 的结论：结构与公式完全正确 |
| 2 | `mineru_device` | 用户设备（笔记本独显、实验室 GPU 服务器） | 任意 PDF；GPU 空闲时才执行 |
| 3 | `mineru_cloud` | 服务器 worker 调用 mineru.net | 用户已开启；PDF ≤ 200 页、≤ 200 MB |
| 4 | `pdf_layout` | 用户设备；无可用设备时用服务器 worker | 兜底。PyMuPDF layout（ONNX，CPU） |
| + | `grobid` | 设备容器或 `MANTLE_GROBID_URL` | 与上述结果合并，补题录和参考文献 |

### 4.2 选择算法（服务器，确定性）

输入：用户在对话框中的选择 `route`（`auto` 或具体路线）、文件类型、页数、设置、设备能力与 GPU 状态。

- 有 LaTeX 源码时始终先走 `latex`。失败后，若同时有 PDF，再按下面的规则选路线。
- `route` 为具体路线时只走该路线；不可用时立即返回 `409 route_unavailable` 和原因，不静默改用其他路线。
- `route=auto` 时，按用户设置的顺序逐项检查：
  - 设备：在线，声明了 `paper.parse` 且包含 `mineru` 引擎，显存 ≥ 引擎声明的 `min_vram_mb`，`max_pages` ≥ 页数。即使 GPU 当前忙，只要满足这些条件也选中它，作业进入 `waiting_gpu`。
  - 云端：已开启、账户状态不是 `invalid`、「自动模式下允许使用云端」为开，页数与大小在限制内。
  - CPU：总是可用。
- 回退（只在 `auto` 时发生）：
  - 设备作业 10 分钟没有回执，或设备离线，转下一条路线。
  - `waiting_gpu` 超过用户设置的最长等待时间（默认 2 小时，可设为「一直等」），转下一条路线。
  - 云端返回额度用尽或密钥无效，转下一条路线，同时在设置卡片上显示相应状态。
  - 每次回退都记入 `parse_attempts`（§7.1），阅读器的来源说明中可以看到。

### 4.3 设备 GPU 让位

- 派发器把 `paper.parse` 视为最低优先级：实验排队项到来时，未开始的解析作业让位；正在执行的作业跑完当前论文后再让出 GPU。
- 只在 `research_queue_protocol.idle(status)` 为真的 GPU 上开始作业。若该设备同时是实验节点，解析作业也遵守项目的 GPU 预留设置。
- 解析作业不占实验队列的位置，也不出现在实验队列面板中。设备卡片的「进行中」里显示「解析论文 · 第 7 / 12 页」。

### 4.4 PDF 里的公式（迁移 0103，已实现）

PDF 没有公式的源码。分两种处理：

- **行内变量**（`research/paper_inline.py`）：不用模型。PDF 保存了每个字符的字号、基线和字体，足以判断哪些是符号、哪些是上下标。`gi` 里下沉的 i 存成 `$g_{i}$`。拿不准的保留原文。段落、图注都适用。作者写的美元符号存成 `\$`，不会误开公式。重音（`\hat`、`\bar`、`\tilde`）、花括号和求和号上的上下限、上下标自带的上下标、花体字母也按位置和字体还原；旧 TeX 字体里读成字母的求和号、积分号、范数竖线会换回原符号。行内分式和根号的范围仍可能不完整。
- **独立公式**（`research/formulas.py`）：解析时先截图，账户保存了 SimpleTex 令牌时再识别成 LaTeX（标准模型，并发 3、每篇最多 150 秒、置信度低于 0.6 不采用；对方限流时最多试 6 次；重新解析时同一张图沿用上次结果，不再发送）。只发送公式那一小块图片，不带标题、账户或正文。结果去掉末尾编号，拒绝带链接、定义类命令或括号不配平的内容。截图始终保留：可切换「原图」对照，LaTeX 画不出来时自动显示截图。识别失败的公式保持图片，论文照常可读。
- 令牌按账户加密存放在 `public.paper_settings`（`sealed_json`，绑定用户），`GET/PUT /v1/papers/formula-key` 只返回是否已设置，不进账户导出。被拒绝时 `parse_attempts` 记 `{"route":"formulas","result":"key_rejected"}`，阅读器提示更换。
- 「设置 → 模型 → 其他 API 服务」列出 SimpleTex、arXiv 和 Cloudflare（m02 §4.6），各有状态和「测试」按钮。`POST /v1/papers/services/{formulas|arxiv}/test` 需要浏览器会话和 CSRF，返回 `ok / unset / invalid / busy / unreachable`；测试只发送服务器画的一条示例公式，或请求一个公开论文页面，不含用户内容。MinerU 云端（§5）接入后也列在这里。
- 实测（DDPM，服务器 CPU）：17 个独立公式识别 16 个，共 35.5 秒。

## 5. MinerU 云端 API 适配器（服务器 worker）

> API 事实核对于 2026-12-21（mineru.net「精准解析 API」文档，v4）。实现前必须重新核对，并录制回放用的样例；与本节不一致时以官方文档为准，并在 PR 中更新本节。

### 5.1 流程

只用「文件上传」方式，不把 Mantle 的对象链接交给第三方。这样不暴露内部地址，也避开文档中提到的「GitHub、AWS 等境外链接会超时」。

1. worker 从资料库读取 PDF（`entry_id`），计算 SHA-256 和页数。
2. `POST https://mineru.net/api/v4/file-urls/batch`，请求头 `Authorization: Bearer <token>`，请求体为 `{"files":[{"name":"<paper_id>.pdf","data_id":"<job_id>"}],"model_version":"vlm|pipeline","enable_formula":true,"enable_table":true,"is_ocr":<无文字层时 true>,"language":"en"}`。返回 `data.batch_id` 和 `data.file_urls[0]`。字段放在批次级还是文件级，以实现时的文档为准。
3. 对 `file_urls[0]` 发起 `PUT` 上传原始字节，**不设置 Content-Type**。上传后由对方自动提交，不需要再调用提交接口。
4. 轮询 `GET https://mineru.net/api/v4/extract-results/batch/{batch_id}`，退避间隔 2 s → 4 s → 8 s → 15 s（之后保持 15 s），总时长上限 20 分钟。`state` 取值为 `waiting-file | pending | running | converting | done | failed`。`extract_progress.extracted_pages / total_pages` 写入 `parse_progress`，用于 §3.2 的页数进度。
5. 状态为 `done` 时下载 `full_zip_url`，**只允许**配置项 `MANTLE_MINERU_RESULT_HOSTS` 白名单中的主机名，且必须是 https，大小 ≤ 300 MB。之后交给 §6 的规范化器处理。
6. 不使用 `callback`。回调需要对公网开放入站端点，轮询更保守。

不使用无需 Token 的「Agent 轻量 API」：它只返回 Markdown，没有块结构、坐标和图片，无法驱动 §2。

### 5.2 账户与密钥

- 复用供应商账户存储（`substrate/providers*`），新增适配器 `mineru`。Token 用 `data_key` 以 AES-GCM 加密，并记录 kid；网页和设备永远拿不到明文。
- `mineru` 账户**不参与模型路由**：在 `providers_protocol.Adapter` 中单独归为 `document_parse` 用途，模型选择逻辑必须排除它，并有测试证明。
- 账户类型沿用 `user | instance`。管理员可以配置实例级账户，但每个用户仍需自己完成 §3.4 的开启确认才能使用。
- 「检查」按钮调用一次只读请求（查询一个不存在的批次号）：返回认证错误（`A0202` token 错误、`A0211` 过期）时标记为 `invalid`，其他响应标记为 `ok`。实现时若发现官方有更合适的探活方式，可以替换。

### 5.3 网络与资源

- 出站主机白名单：`mineru.net`（API）+ `MANTLE_MINERU_RESULT_HOSTS`（结果下载）+ 上传链接所在的主机（取自 `file_urls` 的主机名，并要求它匹配配置项 `MANTLE_MINERU_UPLOAD_HOSTS`）。拒绝重定向到白名单以外的主机；拒绝解析到私网或环回地址（SSRF 防护）。
- 云端解析作业单用户并发 ≤ 2，实例并发可配置。

### 5.4 限制（官方文档）

单文件 ≤ 200 MB、≤ 200 页；每个账户每天 1000 页享有最高优先级，超出部分降低优先级；另有每日任务数上限（错误码 `-60018`）。**超过 200 页的 PDF 不走云端**，`auto` 时直接跳过这条路线。不做分段上传后拼接，因为拼接处的锚点和跨页段落难以保证。

### 5.5 错误映射（只存枚举，不存第三方原文）

| 情况 | `parse_error` | 界面文案 | `auto` 时 |
| --- | --- | --- | --- |
| A0202 / A0211 | `provider_auth` | MinerU 密钥无效或已过期，请到设置更新 | 回退；账户标记 `invalid` |
| -60018 或额度类错误 | `provider_quota` | MinerU 今日额度已用完 | 回退 |
| `state=failed` | `provider_failed` | MinerU 未能解析这份 PDF | 回退 |
| 轮询超时 | `provider_timeout` | MinerU 处理超时 | 回退 |
| 结果包不合规（§6.1） | `bundle_invalid` | 解析结果不完整 | 回退 |
| 合理性检查不通过 | `sanity_failed` | 解析结果不可靠，已改用 PDF 查看 | 回退；全部路线失败后进入 `failed` |

`err_msg`、`trace_id` 等第三方文本不写日志，也不返回给前端。日志只记录枚举值、`batch_id` 的哈希和耗时。

### 5.6 局部损坏不影响整篇（2026-12-26，P-10）

PDF、TeX 和模型都会给出不规范的文字。原则是：坏一个字丢一个字，坏一页缺一页，坏一张图缺一张图，正文照常可读。

- **文字**（`paper_blocks.clean`）：U+FFFF 以上的字符（如数学斜体 𝑜）在 PDF 里是两半 UTF-16，读取时拼成一个；落单的一半换成 `\ufffd`；控制字符去掉。解析进程写结果前、服务器入库前、Bot 交译文和重点时都做一次。乱码仍由合理性检查拦下（`garbled`）。
- **页**：单页读取出错时跳过，页码记入 `parse_attempts[].skipped_pages`，阅读器顶部写明缺哪几页。超过一半的页损坏则整篇失败（`pdf_invalid`）。
- **图**：裁切、解码或压缩出错时只缺这张图。LaTeX 路线出现任何异常都改读 PDF。
- **锚点**：重复的编号不会撞名（两个「1」加一个「1.b」）。
- **失败要有记录**：解析进程出错时，日志写异常类型和代码位置（`UnicodeEncodeError paper_worker.py:263`）或退出码，不写异常消息和论文内容，也不返回前端。结果被存储拒绝时记为失败，不会一直停在「解析中」。

## 6. MinerU 输出规范化（设备与云端共用）

代码位置：`src/mantle/research/paper_parse/mineru.py`（纯函数：输入原始结果包，输出块列表），由解析作业调用。不访问网络，不读取环境变量。

### 6.1 结果包校验

- zip 安全：条目数 ≤ 5000，解压总量 ≤ 1 GB，单文件 ≤ 100 MB，拒绝绝对路径、`..` 和符号链接，只解压到 worker 的临时目录。
- 必须包含结构化内容列表：优先读取 `*_content_list.json`（3.x 和云端的命名）或 `structured_content.json` / Content List V1（4.x 的命名）；坐标与页码取自 middle JSON（`*_middle.json`、`layout.json` 或 `middle_json.json`）。**只有 Markdown 时视为 `bundle_invalid`**。
- 版本差异由适配器吸收：文件名与字段名按上面的候选顺序探测，并把识别结果记入 `parse_route.bundle_format`。每支持一种格式，回归集中至少要有一个对应的录制样例。

### 6.2 类型映射

| MinerU 项（content list） | → `paper_blocks.kind` | 处理 |
| --- | --- | --- |
| `text` 且带 `text_level ≥ 1` | `heading` | 从文本前缀拆出编号（`3.2 Method` → `section_no=3.2`、`text=Method`）；`level` 由编号深度决定，没有编号时取 `text_level`。「Abstract」「References」「Acknowledgments」识别为无编号标题 |
| `text` | `para` | 行内公式规范为 `$…$`；跨栏、跨页段落拼接由后处理完成 |
| `equation`（行间） | `equation` | `latex` 去掉外层 `$$`；末尾 `\tag{n}` 或紧随其后的「(n)」作为 `number`；同时保存公式截图到资料库对象 |
| `image` | `figure` + 图注 | 图片文件 → 资料库对象（`media_entry_id`，同一论文目录下、私有）；`image_caption` 拼成图注，从「Figure 3 / Fig. 3 / 图 3」中取 `number`；`image_footnote` 并入图注末尾 |
| `table` | `table` + 图注 | `table_body`（HTML）用白名单解析器转成 `cells: [[{text, colspan, rowspan, header}]]`，只允许 `table/thead/tbody/tr/th/td` 和 `colspan/rowspan`，单元格文本去掉标签；**不保存原始 HTML**。解析失败时退回为表格截图（`media_entry_id`），并设 `confidence=0.4` |
| 页眉、页脚、页码、`discarded` | `chrome` | 不进入正文 |
| 脚注 | `footnote` | — |
| References 节内的条目 | `reference` | 有 GROBID 结果时由 GROBID 结构替换 |

`page` 取 `page_idx + 1`；`bbox` 按页面尺寸归一化为页坐标（与 PDF 查看器 M4-05 的坐标系一致）。

### 6.3 锚点（稳定，供引用、批注、学习出处使用）

- 摘要：`s-abs`；标题：`s-` + 编号中的点换成连字符（`3.2` → `s-3-2`）。无编号标题按出现顺序编为 `s-u1`、`s-u2`……
- 段落：`<所在节锚点>-p<n>`，n 从 1 开始在节内计数（例如 `s-3-2-p1`），与原型的 `¶n` 一致。
- 图、表、公式：`fig-<number>`、`tab-<number>`、`eq-<number>`；没有编号时用 `fig-u<序号>`。
- 同一论文内锚点重复时，追加 `-b`、`-c`。锚点只由结构决定，与路线无关。同一篇论文分别走 LaTeX 和 MinerU，若结构一致，锚点必须一致（回归集要检查）。

### 6.4 后处理与检查

规范化之后，按 m33 §4.1 的「统一后处理」与「合理性检查」执行（标题重排、段落拼接、chrome 分离、公式边界、特殊字形、置信度）。MinerU 块的初始 `confidence`：VLM 模型取 0.9，pipeline 取 0.8；后处理每修正一次扣 0.1，最低 0.3。

## 7. 数据与接口增量（相对 m33）

### 7.1 迁移

编号使用交接文件 §2 迁移表中当时的下一号（2026-12-21 时为 **0095**），并同时更新 `SCHEMA_HEAD`。所有表遵守 AGENTS §4（`owner_*`、RLS、`protect_owner`、索引以 `owner_id` 开头、复合外键、`@tenant_query`、跨租户用例）。

- `papers`：
  - `parser` 的取值改为 `latex | mineru_device | mineru_cloud | pdf_layout`（m33 原定的 `grobid | pdf_text` 不再作为主路线；GROBID 只记在 `parse_route.merged`）。
  - 新增字段：`source_sha256 text`；`page_count int`；`parse_stage`（§3.2 的枚举）；`parse_progress jsonb`（`{done,total}`）；`parse_error`（§5.5 的枚举，可空）；`parse_route jsonb`（`{route, device_id?, engine, engine_version, model_version?, bundle_format?, duration_ms, merged:[…]}`）；`parse_attempts jsonb`（每次尝试的路线、结果枚举和耗时，最多 10 条）。
  - 新增唯一约束 `(owner_id, source_sha256)`（非空时）。
- `paper_blocks`：新增 `number text`、`caption text`、`cells jsonb`（仅 table）、`confidence real`、`source text`（路线）。
- 云端同意记录：`paper_parse_consents`（`owner_*`、`provider='mineru'`、`accepted_at`、`revoked_at`），或使用现有的用户设置存储，二者择一，以审计和撤销最简单为准。

### 7.2 HTTP

| 方法与路径 | 说明 |
| --- | --- |
| `POST /v1/papers` | 请求体包含以下之一：`{entry_id}`、`{arxiv_id}`、`{url}`（arXiv、DOI 或 PDF 链接，服务器下载，受 m33 §5 白名单与大小限制）、`{object_id}`（刚上传的资料库对象）；可选 `route`（`auto | device:<id> | mineru_cloud | pdf_layout`）、`scope_id`。重复时返回 `200` 和已有论文，`created=false` |
| `POST /v1/papers/route-preview` | 请求体同上（不创建论文），返回 `{route, device?, reason?, options:[{route, available, reason}]}`，供对话框的「将使用」和下拉置灰使用 |
| `GET /v1/papers/{id}/parse` | 返回阶段、进度、路线、尝试记录、错误枚举 |
| `POST /v1/papers/{id}/reparse` | 请求体 `{route}`，权限 `papers.write`。重新解析期间旧结构保持可读 |
| `POST /v1/papers/{id}/parse/reroute` | 请求体 `{route}`，用于 `waiting_gpu` 时的「改用云端」「改用 CPU」 |
| `GET/PUT /v1/settings/paper-parse` | `{auto_order:[…], allow_cloud_in_auto, max_gpu_wait_min, cloud:{account_id, model_version, enabled}}`；开启云端时必须带 `consent:true`，否则返回 `422` |

所有路由：认证缺失 401，权限不足 403，跨租户 404，校验失败 422。

### 7.3 事件与作业

- 事件 `paper.parse.updated`：`{paper_id, stage, progress?, route?, error?}`，经现有实时通道只推送给属主。事件中不包含正文。
- 作业类型：`paper.parse`（服务器 worker，负责编排）、设备作业 `paper.parse`（0050 设备作业，§8.2）、`paper.parse.cloud`（worker 内的云端子步骤）。超时与回退由编排作业统一处理。

## 8. 设备上的 MinerU（GPU 部署）

### 8.1 能力广告

设备客户端在 `capability_ads` 中声明：

```json
{"paper.parse": {
  "engines": [{"name": "mineru", "version": "4.4.x", "mode": "kit-cli|local-api",
               "tiers": ["standard", "advanced"], "min_vram_mb": 8192}],
  "gpu": [{"index": 0, "model": "RTX 4060 Laptop", "vram_mb": 8188}],
  "max_pages": 300}}
```

只声明真正可运行的引擎：设备客户端启动时执行一次 `mineru version --json` 自检（以实际安装版本的命令为准），自检失败就不声明。

### 8.2 执行

1. 服务器经设备作业下发：PDF 的一次性下载链接（有效期 15 分钟，只能使用一次）、一次性结果上传链接、`engine`、`tier`、超时（默认按页数 × 20 s，最少 5 分钟）。
2. 设备在受控的工作目录中以**子进程**运行引擎，有超时，并在作业被取消时终止整个进程树。不向引擎传递任何 Mantle 凭据。
3. 设备把引擎的**原始输出目录**打包成 zip 上传（不在设备上做转换），并回执 `{engine_version, duration_ms, pages}`。服务器用 §6 的规范化器处理，与云端路线走完全相同的代码。
4. 进度：引擎能输出页数进度时，设备每 5 秒回报一次；不能时只回报阶段。

### 8.3 安装与部署方式（写进设备客户端的帮助文档）

> 以下命令对应 MinerU 4.x（2026-12-21 核对）。4.x 替换了 3.x 的 `mineru -p … -b …` 和 `mineru-api`。实现时请固定一个具体版本，并把调用方式写进设备客户端的引擎配置，不要在代码里假设旧命令。

- **方式 A：由设备客户端安装（笔记本、单机）**。设备卡片上的「安装 MinerU」在设备客户端管理的独立 venv 中执行：
  - `uv venv --python 3.12 <data>/engines/mineru`
  - `uv pip install "mineru>=4.0,<5"`
  - `mineru-kit models download --tier standard`（首次下载约 2–3 GB）

  安装进度显示在设备卡片中；安装失败不影响其他能力。
- **方式 B：指向已有的本地 MinerU 服务（实验室 GPU 服务器）**。管理员在服务器上以 systemd 或容器方式运行 `mineru-kit api-server --host 127.0.0.1 --port 8000 --tier standard`，该机器上的设备客户端在「指向已有 MinerU 服务」中填写 `http://127.0.0.1:8000`。**只允许环回地址**，不允许局域网或公网地址，避免把论文发到其他机器。模式记为 `local-api`。
- **硬件**：没有 GPU 时 MinerU 可以在 CPU 上运行，但很慢。设备只在检测到 GPU 时才声明 `mineru`；CPU 机器走 `pdf_layout`。VLM 档位按官方要求的显存（参考值 ≥ 8 GB）填写 `min_vram_mb`。
- **许可**：设备客户端**不捆绑** MinerU 及其模型，由用户自行安装。实现前请核对当前版本的 LICENSE（早期版本为 AGPL-3.0，新版本 README 写的是基于 Apache 2.0 并附加条件的自有许可），并在 PR 中写明结论。

### 8.4 CPU 与笔记本（2026-12-22 实测）

MinerU 4.4 的 `basic` 模式能在纯 CPU 上运行，不要求 GPU。2 核、4 GB 内存的机器上，DDPM 第 3 页（31 个公式）用时 97.7 秒，内存峰值 2.4 GB，连续多页会继续上涨。识别质量好，但云服务器上不划算，因此服务器不部署 MinerU，独立公式走 §4.4。设备引擎的优先顺序是：空闲的 GPU 服务器、带 NVIDIA 显卡的笔记本、内存 8 GB 以上设备的 CPU。

## 9. 安全

- 论文内容和解析结果属于属主私有，跨租户访问返回 404。MinerU 输出的所有文本都是不可信内容（m13），只作为数据渲染（文本转义、KaTeX 使用 `trust:false`、表格只用白名单结构），不作为指令执行。
- 云端上传前必须有有效的同意记录。每次上传写一条审计事件 `paper.parse.external_upload`（`paper_id`、页数、提供方），不记录内容。撤销同意后，新作业不能再走云端；已排队的云端作业取消并按 `auto` 规则回退。
- 设备作业的下载和上传链接都是一次性的、短时效的，并且绑定作业 id；结果包大小 ≤ 300 MB。设备只能处理分派给自己的作业。
- 任何路线都不在网关或服务器进程中运行模型或用户代码；`pdf_layout` 的服务器兜底在 worker 进程中执行，并有 CPU 时间上限。

## 10. 测试与验收

- **规范化器单测**（核心）：用录制的结果包作为样例，放在 `tests/fixtures/papers/mineru/`。至少包括 3DSSG（CVPR'20）、SceneGraphFusion（CVPR'21）两篇论文的云端 `vlm` 包和设备 4.x 包各一个，以及一个只有 Markdown 的包（必须判为 `bundle_invalid`）。检查章节召回、顺序错误数、图表数、公式数和锚点，并与 LaTeX 路线对照（m33 §4.1 回归集）。
- **zip 安全**：路径穿越、符号链接、解压炸弹、超大单文件，全部必须拒绝。
- **云端适配器**：在 `sim/` 中实现假 mineru 服务（覆盖上传、各个状态、done、failed、认证错误、额度错误、超时、重定向到白名单外主机）。测试不访问网络。
- **路线选择**：用表驱动测试覆盖 §4.2 的全部分支：指定路线不可用时返回 409，`auto` 的每种回退，GPU 忙时进入 `waiting_gpu`，实验到达时让位，云端未同意时被拒。
- **路由测试**：§7.2 的每个端点覆盖 401 / 403 / 跨租户 404 / 422 / 成功；`PUT settings` 缺少 `consent` 时返回 422。
- **存储契约测试**：fake 与 PostgreSQL 各跑一遍。新增读取加入 `TENANT_READS`。
- **并发**：同一 PDF 并发导入只产生一篇论文；同一解析作业不会被两台设备同时领取。
- **e2e（Studio）**：导入对话框三种来源、「将使用」预览、云端警示条、解析阶段与骨架屏、失败态的两个按钮、空状态，深浅色都要覆盖。
- **基准**：`bench/budgets.json` 加入规范化器（12 页论文 < 2 s）和 `route-preview`（p95 < 100 ms）。

## 11. 工作项与顺序

在 roadmap P 系列中细化如下。所有者此前把论文阅读排在功能开发最后（交接文件 §5），若所有者要求提前，按这里的顺序执行：

| 编号 | 内容 | 依赖 |
| --- | --- | --- |
| P-01 | 存储与导入接口（§7.1、§7.2 的 `POST /papers`、`route-preview`、`parse`）、编排作业、LaTeX 路线、`pdf_layout` 兜底、统一后处理、回归集 | — |
| P-08（新） | MinerU 规范化器（§6）+ 云端适配器（§5）+ 设置「文档解析」与同意记录（§3.4） | P-01 |
| P-07 | 设备 `paper.parse`：能力广告、安装与本地服务两种方式、派发与让位、结果包上传（§8） | P-08 规范化器 |
| P-04 | 阅读器接入正式数据（§2 全表）+ 导入对话框、解析阶段与失败态（§3.1–§3.3） | P-01 |

之后按 m33 继续 P-02、P-03、P-05、P-06。

## 12. 待所有者确认（实现时先按「推荐」做）

1. 「自动模式下允许使用云端」默认关闭。推荐保持关闭：上传第三方必须是用户明确的选择。
2. 实例级 MinerU 账户是否允许所有用户共用额度。推荐允许，但每个用户需要单独确认同意，用量按用户记录。
3. 等待 GPU 的默认上限为 2 小时。推荐保持，用户可改为「一直等」。
