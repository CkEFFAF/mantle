---
name: mantle-chalkboard
description: >
  Mantle 学习面的图解 / 动图 / 板书制作 skill（我们自己的 chalkboarding）。把一个概念做成逐步出现、
  可回放、可交互（选中提问、图中提问、滑块）的教学图。用于：写书时配图、「给我画个图讲讲」、
  图解师职能任务、修改已有图解 spec。产出是一份 spec JSON + 讲解 JSON（或自由素材：手写 SVG、生成图片、HTML、视频）。
---

# Mantle 图解制作

工具都在 `packages/mantle-visuals/`（零依赖，Node ≥ 18）：`node bin/mantle-visuals.js <命令>`。在 Mantle 里，同样的操作也以工具 `learning.visual.*`（服务器 Bot）或设备侧 MCP `mantle.learning.visual.*`（本地 Agent）提供。

## 核心原则

1. **先想后画，永不同一步。** 先写分镜（说什么、每步出现什么），过检查；再成图。分镜错了改一行，成图错了改一天。
2. **一张图只讲一件事。** 面板 ≤ 2，步数 ≤ 8；讲不完就拆成两张。
3. **板上只放图，结论写在讲解里。** 板上文字只能是名字、数字、一行状态（≤ 16 字）。
4. **用日常故事和角色。** 先问：这件事在日常里像什么？主角是谁？（拒绝采样 = 「最好的宠物是 ___」里的猫和狗。）抽象方框箭头是退路。
5. **描，不要凭空画。** 空间感是模型的弱项：用组件和自动布局，不手算坐标；复杂形状用 `trace` 从参考图描出来，或用现成图标。
6. **能自己画就放手画。** 组件讲得清的用组件（好改、能换皮肤、能复用）；需要角色、插画、真实感、连续运动时，直接手写 SVG 动画或生成图片——这是正式格式，不受限制，只在显示时做安全清洗。
7. **动画只写含义。** 步骤里写「出现 / 高亮 / 送过去 / 移动 / 变成 / 消失 / 镜头推近 / 走路径 / 逐个点亮 / 长出来 / 命中 / 错误 / 淡化」，时长和效果由渲染器统一给。每张图至少有一步把动作真的演出来；只有出现和高亮等于幻灯片。

## 流程

### 第 1 步：分镜（`storyboard.json`）

```json
{"idea": "B+ 树按主键查一行只读 3 页",
 "story": "像查字典：先看目录页，再翻到那一章，再找到那一页",
 "recipe": "treeLookup",
 "steps": [{"say": "从根页开始比较", "show": ["根页"]},
           {"say": "到第二层再比较一次", "show": ["第二层"]},
           {"say": "到叶子页找到这个键：一共 3 页", "show": ["叶子层"]},
           {"say": "范围查询顺着叶子链表往右走", "show": ["叶子链表"]}]}
```

`node bin/mantle-visuals.js storyboard storyboard.json` —— 有 error 先改分镜。在 Mantle 里勾了「动图要我批准」时，用户批准的就是这一步。

### 第 2 步：成图

1. **从配方开始**：`node bin/mantle-visuals.js recipe`（列出配方），`recipe treeLookup data.json --out spec.json`。
   - `compare`：同一个输入、两种做法，左右并排同一刻度；
   - `pipeline`：流程一步一步走，当前步高亮；
   - `treeLookup`：在分页树里查一个键，再沿叶子扫范围；
   - `checkEach`：一排候选逐个核对，留下 / 拒绝（采样、投票、过滤）；
   - `overwrite`：两方先后写同一处；`states`：在几个状态之间走；`transfer`：数据在几处之间传；
   - `substitute`：公式代入数字；`curve`：点沿曲线走；`zoom`：先整体再看里面；
   - `swap`：交换、重排；`accumulate`：一项一项加起来。
2. **没有合适的配方**：直接写 spec。组件目录：`node bin/mantle-visuals.js catalog`。
3. **看可用的元素 id**：`node bin/mantle-visuals.js ids spec.json`（步骤里只能引用这里列出的 id，可用范围 `tree.keys[3..7]`、表达式 `tree.l1.p{child(lo)}`）。
4. **检查**：`node bin/mantle-visuals.js check spec.json --explain explain.json`。每个问题都有位置和改法；error 必须改，warn 酌情改。
5. **看图自查**：`node bin/mantle-visuals.js film spec.json --png`（每步的「过程中」和「停下来」，手机大小；只看末尾画面用 `sheet`），打开 PNG 逐步看：
   - 不看字幕，能说出这一步发生了什么吗？和 `story` 对得上吗？
   - 飞的、移动的东西，起点终点对吗？到了之后数值变了吗？
   - 每一步只有一个新东西吗？焦点清楚吗？
   - 有没有重叠、出框、字太小？
   - 末帧单独能讲清全部内容吗（打印与「减少动态效果」只看末帧）？
   - 板上有没有长句、结论、出处？
6. **交互预览**：`node bin/mantle-visuals.js player spec.json --explain explain.json`，浏览器打开生成的 HTML：播放、重来、滑块、点选提问、图中提问都能试。
7. 最多改 3 轮。仍有 error 时停下，把问题写清楚交回去，不要硬交。

### 第 3 步：讲解（`explain.json`，m31a §3.4）

六部分 + 自测，`steps` 与图的步数一一对应：

```json
{"what": "为什么按主键查一行只要几毫秒？",
 "legend": [["hi", "这一步读的页"], ["o", "命中的键"]],
 "steps": ["…", "…", "…", "…"],
 "myths": ["「B+ 树快是因为比较次数少」——…", "「哈希索引总是更快」——…"],
 "remember": "矮胖的树 + 有序的叶子链表 = 少 IO + 能范围查。",
 "quiz": {"q": "把查找 id 拖到 28，一共读几页？", "a": "还是 3 页。"}}
```

## spec 速查

```json
{"renderer": "1", "title": "…", "skin": "paper | chalk", "chalk": "tidy | rough | shaky",
 "params": [{"id": "lo", "label": "查找 id", "min": 1, "max": 30, "default": 15},
            {"id": "range", "label": "范围查询", "kind": "bool", "default": true},
            {"id": "algo", "label": "算法", "kind": "choice", "options": ["哈希", "B+ 树"], "default": 1}],
 "components": [{"id": "tree", "type": "pagetree", "levels": [...], "chain": true}],
 "layout": {"type": "beside | row | column | grid", "items": ["a", {"type": "column", "items": ["b", "c"]}]},
 "tips": {"tree.l0.p0": "根页常驻内存"},
 "steps": [{"say": "字幕", "show": ["…"], "hi": ["…"], "path": ["a", "b"], "scan": "tree.chain",
            "grow": ["bars"], "o": ["…"], "x": ["…"], "dim": ["…"], "pause": true,
            "ask": {"q": "下一步读哪一页？", "answer": ["tree.l1.p1"], "hint": "…", "explain": "…"}}]}
```

- 动作：`"send":[{"from":"row.r0c1","to":"mem","text":"10"}]`（值飞过去，到达才变）、`"move":[{"id":"me","to":"s1"}]`、`"morph":[{"from":"a","to":"b"}]`、`"hide":["a"]`、`"camera":"page"`（最后一步用 `"all"`）；文字和数值写 `{step < 3 ? 10 : 9}` 会自己过渡。
- `story` 写在 spec 最前面：`{idea, example, beats:[{who, does, change}]}`，一拍一步。
- `show` 新出现（线条画出、元素淡入）；`hi` 当前焦点（同时一组）；`path` 流动高亮 + 探针；`scan` 逐个点亮；`grow` 柱 / 热力 / 像素长出来；`o` / `x` 命中 / 错误（之后一直保持）；`dim` 退到背景。
- 图例颜色只用角色：`q`（发问方）`k`（被比较方）`v`（被取走的内容）`o`（结果）`hi`（焦点）`x`（错误）`mut`（背景）`teal`。
- 对比的两张图给同一个 `max`，保证同一刻度。
- `ask`：播放到这一步会停下，让学习者在图里点答案；答案线索（这一步的 hi / path / o）在作答前自动隐藏。

## 选风格：不设限

先想内容适合什么样子，再选 `skin`（`node bin/mantle-visuals.js styles` 列出全部）。一本书可以混用：

- `paper` 纸面：精确示意、数据图。
- `chalk` 黑板：推导、公式、讲课感（见下一节）。
- `whiteboard` 白板：系统设计、讨论。
- `notebook` 笔记本：故事、日常类比。
- `ink` 水墨：人文、哲思、小墨口吻。
- `blueprint` 蓝图：架构、硬件、流程。
- 都不合适就自定义：`"theme": {"base": "paper", "colors": {"hi": "#…"}, "background": {"kind": "dots"}, "hand": true}`。

素材也不设限：组件、**自己手写的 SVG**（带 `id` 的元素自动成为可逐步出现、可点选提问的部件，`parts` 给出它们的框）、**生成图片**（先写 `prompt` 占位，`needs` 列出待生成的图，用你自己的图像工具生成后上传，填 `src`；`hotspots` 让图上的区域参与步骤）。范例：`freeform-parts`（笔记本风格里的手绘细胞，部件逐个讲）、`generated-image`（待生成的插画 + 热点）。

## Mantle 黑板风格（`"skin": "chalk"`）

我们自己的黑板，不是绿板木框：深藏青底、淡淡的方格线、圆角卡片；粉笔白线条带颗粒和轻微重描，框角略微出头；中文用楷体手写（霞鹜文楷优先），公式与拉丁字母用粉笔衬线体。

- **板面结构**：左上角黄色手写标题（`title`，`board_title: false` 可关）；底部一行衬线公式（`formula`）；最下一行黄色小结（`note`，一句话串起旧知识）。逐步字幕可用 `captions: false` 关掉，让板面只留图、公式和小结。
- **老师的记号**代替变色：`hi` = 黄色**开口圈**（首尾不相接）；`o` = 青绿**框**（如「输出」）；`x` = 红色**叉**；`dim` = 被擦过的**模糊残影**。
- **旁注**：`label` 加 `"role": "note", "ring": true` 得到粉色椭圆圈住的旁注（如「÷ √dₖ」）。
- **矩阵**在黑板上是一整块粉笔方格：`title`（上方，如「Q」「Kᵀ」）、`note`（下方灰字，如「n 个词 × dₖ 维」）、`aspect`（格子宽高比）；`heatmap` 的格子是金色 / 灰色内嵌小方块，深浅按数值（对比时给同一个 `max`）。
- 参考范例：`examples/attention-board.json`（缩放点积注意力）。

## 配音讲解

- 每一步写一句口语化的 `narrate`（比字幕长一点、像老师在讲，1–2 句，≤ 140 字）；没写就读 `say`。
- 用 `cues` 让「说到哪儿圈到哪儿」：`{"word": "对角线", "hi": ["A.r1c1"]}`，词必须是这句配音里的原文。
- 符号会自动转读法（√dₖ → 根号 d k、Kᵀ → K 转置），不用自己改。
- `node bin/mantle-visuals.js narration spec.json` 看每一步读什么、多长、从第几秒开始；`player` 生成的页面点「🔊 讲解」试听（浏览器语音；在 Mantle 里会用语音 API）。
- 范例：`examples/attention-board.json`（每步配音 + 三个提示词）。

## 交互（学习者能做什么）

- 点选元素（Shift 多选）或拖框选中 → **问这个**（带上图名、第几步、字幕、选中元素、讲解对应步，交给学习教练）、**加批注**、**看它在哪一步出现**、**复制引用**。
- 图中提问（`step.ask`）、滑块 / 开关 / 选项按钮（来自 `params`）、悬停提示（`tips`）、← → 换步、空格暂停、Esc 取消。
- 在 Mantle 里，宿主页面接收 `postMessage`：`mantle.visual.ask`、`mantle.visual.note`、`mantle.visual.answer`、`mantle.visual.select`、`mantle.visual.copy`。

## 自由素材（不限制）

- **手写 SVG**：组件 `{"type": "svg", "markup": "<svg viewBox=…>…<animate …/>…</svg>"}`，可以和其他组件一起按步出现。动画用 `<animate>` / `<animateTransform>` / `<animateMotion>`；脚本、事件属性、外部链接会在显示时被去掉。
- **图片**：先上传为资产（`mantle.learning.asset.put`），再用 `{"type": "image", "src": "asset:<id>", "alt": "…"}`。
- **HTML 动画 / 视频**：作为整张图提交，附 3 张关键帧截图和讲解；只在沙箱里播放。
- 描图：`node bin/mantle-visuals.js trace picture.png --size 32` 输出 `bitmap` 组件的 `rows`。

## 导出

- `frames spec.json --fps 12 --dir out/`：逐帧 SVG，转 PNG 后 `ffmpeg -framerate 12 -i f%05d.png out.mp4`。在设备上做，服务器不跑无头浏览器。

## 范例

`examples/`：`freeform-parts`（手写 SVG 部件 + 笔记本风格）、`generated-image`（生成图片 + 热点）、`attention-board`（Mantle 黑板风格的缩放点积注意力）、`bptree-lookup`（树查找 + 图中提问 + 提示）、`rejection-sampling`（猫和狗，黑板皮肤）、`attention-scaling`（同一刻度的热力图对比，带讲解）、`freeform-svg`（Agent 手写的 SVG 动图放进步骤）。
