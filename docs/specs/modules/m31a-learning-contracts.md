# m31a 学习面契约：JSON 结构

本附录是 [m31](m31-learning-surface.md) 的一部分，定义 JSON 列、接口请求体与生成产物的结构。实现时为每个结构写 JSON Schema（放在 `src/mantle/learning/schemas/`），服务写入前校验，前端用同一份 Schema 生成 TypeScript 类型。示例取自原型。

## 1. 块与句（`learn_sections.blocks`）

### 1.1 块

`blocks` 是块数组，判别字段 `t`：

| `t` | 字段 | 说明 |
| --- | --- | --- |
| `p` | `s: Sentence[]`（1–8 句） | 段落 |
| `fig` | `visual_id`、`caption`（≤80）、`idea?`（要画什么） | 图解卡（§3） |
| `cmp` | `title`、`start`、`a: {h, steps[1–4], end}`、`b: {h, steps[1–4], end}` | 对比图：同一起点、两条路径 |
| `flow` | `title`、`steps: [[标题 ≤20, 说明 ≤60], …]`（2–6） | 流程图 |
| `list` | `items: string[]`（2–8，每项可含 `[[ ]]`） | 编号列表（规则、参数档位） |
| `sum` | `text`（≤120） | 小结 |
| `note` | `text`（≤200） | 易错 |
| `step` | `text`（≤40） | 讲解的一步，标题写这一步得出什么（0020 §9） |
| `table` | `title?`、`head`（2–6 列）、`rows`（1–12 行，每格 ≤80） | 对照表 |
| `code` | `title?`、`lang?`、`text`（≤2000 字、≤40 行） | 代码或命令 |
| `ans30` | `text`（≤300） | 面试怎么答（30 秒） |
| `board` | `lesson_id` | 板书（§4） |
| `rel` | `refs: [{kind, id}]` | 相关研究链接芯片 |

```json
{"t": "cmp", "title": "两种索引查 id BETWEEN 15 AND 25", "start": "范围查询",
 "a": {"h": "哈希索引 · 只能等值查", "steps": ["算 15 的哈希", "跳到一个桶", "16、17… 每个都要重新算"], "end": "退化成全表扫描"},
 "b": {"h": "B+ 树 · 顺着叶子走", "steps": ["从根读 3 页", "找到 15 所在的叶子", "沿链表读到 25"], "end": "3 次 IO + 顺序读"}}
```

### 1.2 句与出处

```json
{"sid": "s_7f3a", "text": "读一页就是一次[[n_k4|磁盘 IO]]，比在内存里比较一次键慢几个数量级。",
 "cite": {"kind": "source", "source_id": "…", "range": [1820, 1876], "quote": "磁盘随机读一次约 10ms 量级……"}}
```

- `sid`：节内唯一、修订间稳定（修改只改文本不换 `sid`；新增句生成新 `sid`）。
- `text` ≤ 300 字；术语写作 `[[node_id|显示文字]]`，`node_id` 必须属于同一属主。
- `cite`：恰好一种，或 `{"kind": "unsourced"}`：

| `kind` | 字段 |
| --- | --- |
| `source` | `source_id`、`range`（字符区间）或 `ocr_block`（图片识别块 id）、`quote`（≤120 字，≤2 句） |
| `link` | `link_id`、`quote`（联系说明） |
| `feynman` | `feynman_id`、`attempt`、`quote` |
| `chapter` | `chapter_id`、`section_idx`、`sid` |
| `visual` | `visual_id`、`step` |
| `research` | `ref: {kind, id, revision}`、`quote` |
| `paper` | `paper_id`、`block_id`、`quote` |
| `calc` | `expr`（如 `16384 / 14 ≈ 1170`），界面固定加「示意数值」 |
| `reason` | 无 | 提问、推理或举例，本身不是外部事实（0020 §9） |
| `edited` | `edit_id`、`orig_cite`（被修改句保留的原出处） |

## 2. 锚点（标注、修改、问答）

```json
{"chapter_id": "…", "section_id": "…", "block_idx": 2, "sid": "s_7f3a", "quote": "16KB ÷ 14 字节 ≈ 1170", "offset": 0}
```

- 图上：`{"chapter_id", "section_id", "block_idx", "x": 50.0, "y": 13.0}`（百分比，一位小数）。
- Studio 新建标注时传 `expected_revision`，取实际阅读的节修订号。文字偏移按句内可见 Unicode 码点计数，从 0 开始，知识点链接只计算显示名。写入前核对章节、块、句和引文，正文改版时返回 409。事务内再次锁定并核对修订号，避免在读取和插入之间错位。
- 交互图解的锚点包含 `chapter_id, section_id, block_idx, kind: "visual", visual_id, step, elements`，可附成对百分比坐标 `x,y`。图解引用要与该块一致。步号从 0 开始，播放器按实际步数限制，服务端按协议上限 12 步限制。图块修订后仅提示核对原文，禁止将旧坐标套到新图上。
- 勾画笔画：`ink: [[[x, y], …], …]`，百分比坐标。
- 重定位：在同一节当前修订的同一 `sid` 里找 `quote`；找不到再在全节找；仍找不到标 `orphaned`。

## 3. 图解（`learn_visuals.spec`）

### 3.1 结构

```json
{"viewBox": [640, 360], "legend": ["hi", "o", "x"],
 "components": [
   {"id": "tree", "type": "pagetree", "levels": [[["10","20"]], [["6"],["16"],["26"]], [["1","3","5"],["6","8","9"],["10","13","15"],["16","18","19"],["20","23","25"],["26","28","30"]]], "chain": true, "at": [20, 20, 600, 220]},
   {"id": "q", "type": "label", "text": "WHERE id BETWEEN {lo} AND {hi}", "at": [20, 300]}],
 "params": [{"id": "lo", "label": "查找 id", "min": 1, "max": 30, "default": 15}, {"id": "range", "label": "范围查询（往后 10）", "kind": "bool", "default": true}],
 "steps": [
   {"caption": "从根页开始，比较 id 落在哪个区间。读第 1 页。", "show": ["tree.l0"], "hi": ["tree.l0.p0"], "path": []},
   {"caption": "到第二层再比较一次。读第 2 页。", "hi": ["tree.l1.p{child(lo)}"], "path": ["tree.l0.p0", "tree.l1.p{child(lo)}"]},
   {"caption": "到叶子页找到这个键。等值查找一共读 3 页。", "hi": ["tree.l2.p{leaf(lo)}"], "path": ["…", "tree.l2.p{leaf(lo)}"]},
   {"caption": "范围查询：顺着叶子之间的链表往右走，不回到根。", "scan": "tree.chain", "o": ["tree.keys[lo..hi]"]}]}
```

### 3.2 组件

| `type` | 用途 | 主要字段 |
| --- | --- | --- |
| `tokens` | 词元行 | `items[]`、`highlight[]` |
| `vector` | 一排方块 | `values[]`、`scale` |
| `matrix` / `heatmap` | 矩阵与权重 | `rows`、`cols`、`values[][]` |
| `pagetree` | 分页树（B+ 树） | `levels`、`chain` |
| `chain` | 链表 / 版本链 | `items[{label, meta}]`、`direction` |
| `lanes` | 泳道时序 | `lanes[]`、`events[{lane, t, label}]` |
| `numberline` | 数轴与区间 | `records[]`、`gaps: true` |
| `bars` | 柱状对比 | `items[{label, value}]`、`max` |
| `flowbox` | 流程块 | `items[]` |
| `box` / `arrow` / `label` | 基础图元 | `at`、`text`、`from`、`to` |

步骤字段：`show`（新出现的元素，按 §4.8.2 画出或淡入）、`hi`（当前焦点，琥珀，同时只有一个分组）、`path`（流动高亮与探针路径，按顺序连接元素中心）、`scan`（沿链表逐个点亮）、`o` / `x`（结果、命中 / 错误、不可见）、`dim`（淡化）。表达式 `{…}` 只允许参数名、四则运算和组件提供的函数（如 `child`、`leaf`），由渲染器求值，不使用 `eval`。

### 3.3 代码模块（例外）

```ts
export default {
  render(t: number, step: number, params: Record<string, number|boolean|string>): string, // SVG 片段
  steps: number,
}
```

只允许元素：`g rect circle ellipse line polyline polygon path text tspan defs marker animate animateMotion`；属性中的颜色只能是 `var(--q|--k|--v|--o|--hi|--x|--mut|--fg|--surface|--line)`；禁止 `href`、`foreignObject`、事件属性、外部 URL。

### 3.4 讲解（`learn_visuals.explanation`）

```json
{"what": "为什么一张上千万行的表，按主键查一行只要几毫秒？",
 "legend": [["hi", "这一步读的页"], ["o", "命中的键"], ["teal", "链表指针"], ["x", "哈希做不到的部分"]],
 "nodes": ["n_bpt", "n_k4", "n_k3"],
 "steps": ["从根页开始……", "到第二层……", "到叶子页……", "范围查询……"],
 "myths": ["「B+ 树快是因为比较次数少」——……", "「哈希索引总是更快」——……"],
 "remember": "矮胖的树 + 有序的叶子链表 = 少 IO + 能范围查。",
 "quiz": {"q": "把查找 id 拖到 28、打开范围查询，一共读几页？为什么？", "a": "……"}}
```

`steps.length` 必须等于 `spec.steps.length`。

## 4. 板书（`learn_lessons.beats`）

```json
[[0, 4, "有序数组能二分：每次排除一半。", [["t", 40, 60, "1 3 5 6 8 9 10 13 15 16 18 19 20"], ["l", 40, 75, 370, 75], ["a", 205, 50, 205, 85]]],
 [4, 4, "二叉树把二分变成树，但一层只分两叉。", [["r", 430, 60, 12], ["l", 430, 72, 400, 100], ["l", 430, 72, 460, 100]]]]
```

图元：`t` 文字 `[x, y, text, emph?]`、`l` 线 `[x1, y1, x2, y2]`、`a` 箭头、`b` 框 `[x, y, w, h, text?]`、`g` 矩阵格 `[x, y, rows, cols, cell]`、`f` 格子填色 `[g_ref, r, c, role]`、`r` 圈出 `[cx, cy, r]`、`k` 带键的页 `[x, y, keys[]]`。坐标基于 640 × 360。

## 5. 生成任务

### 5.1 向导请求（`POST /v1/learning/books`）

```json
{"topic": "Kafka 为什么快", "goal": "interview", "depth": "system",
 "space_id": null,
 "sources": [{"kind": "link", "url": "https://kafka.apache.org/documentation/#design"},
             {"kind": "image", "blob_id": "…"},
             {"kind": "library", "item_id": "…"},
             {"kind": "conversation", "conversation_id": "…", "message_range": ["…", "…"]}],
 "known": [{"node_id": "…", "state": "confirmed"}, {"label": "页缓存", "state": "inferred"}],
 "team": {"collect": {"kind": "bot", "id": "partner"}, "outline": {"kind": "bot", "id": "coach"},
          "write": {"kind": "model_api", "model": "deepseek-v3"}, "visual": {"kind": "device_agent", "device_id": "…", "agent": "codex"},
          "voice": {"kind": "model_api", "model": "tts-default"}, "check": {"kind": "bot", "id": "checker"}},
 "approvals": {"visual": true, "check": true},
 "budget_cents": 300}
```

返回：`{book_id, job_id, estimate: {minutes, cents}}`。

### 5.2 执行者与预设

执行者：`{"kind": "bot", "id": "coach|partner|checker|<bot uuid>"}`、`{"kind": "device_agent", "device_id", "agent": "codex|claude-code|opencode-go|<adapter>"}`、`{"kind": "model_api", "model": "<网关模型 id>"}`、`{"kind": "local", "engine": "browser_tts"}`。

| 预设 | collect | outline | write | visual | voice | check |
| --- | --- | --- | --- | --- | --- | --- |
| `save` | 学习教练 | 学习教练 | 写作模型 | OpenCode Go | 浏览器 | 审校 Bot |
| `balanced` | 研究伙伴 | 学习教练 | 写作模型 | Codex | 语音 API | 审校 Bot |
| `quality` | 研究伙伴 | 学习教练 | Claude Code | Codex | 语音 API | Claude Code |

设备不在线时该预设不可选的项回退到下一个可用执行者，并在向导中提示。

### 5.3 步骤产出（`learn_job_steps.output`）

- `collect`：`{nodes: n, links: n, sources_ok: n, sources_failed: [{id, reason}]}`
- `outline`：`{chapters: [{title, node_ids, sections: [title]}]}`
- `write`：`{chapter_idx, section_ids[], questions: n}`
- `visual`：`{visual_ids[]}`
- `voice`：`{audio_ids[], seconds}`
- `check`：`{checked_sentences: n, issues: n}`

## 6. 图片识别（`learn_sources.ocr`）

```json
{"width": 1600, "height": 1200, "blocks": [{"id": "b3", "text": "非叶子只放 key + 指针", "box": [0.12, 0.30, 0.28, 0.05]}]}
```

`box` 为 `[x, y, w, h]` 的比例坐标。出处引用 `ocr_block`，界面打开原图时框出该块。

## 7. 题目（`learn_questions.body` / `answer`，`learn_attempts.response`）

所有题共有：`q`（题干，≤400）、`hints`（1–3 条，方向 → 关键点 → 展开）、`explain`（≤800）。

| `type` | `body` | `answer` | `response` |
| --- | --- | --- | --- |
| `hot` | `figure`（组件描述，元素可点，元素 id 为可选项）、`selectable[]` | `ids[]` | `{ids[]}` |
| `blank` | `text`（含 `{{0}}`、`{{1}}`） | `[{num, tol}]` 或 `[{accept: [字符串]}]` | `{values[]}` |
| `order` | `items[]`（正确顺序存在 answer，展示时打乱） | `order[]`（items 下标） | `{order[]}` |
| `match` | `left[]`、`right[]` | `pairs: {左下标: 右下标}` | `{pairs}` |
| `grid` | `rows[]`、`cols: [[列名, 选项[]]]` | `cells[][]`（选项下标） | `{cells: {"行:列": 下标}}` |
| `tf` | `statement`、`reasons[]` | `{value: bool, reason?}` | `{value, reason?}` |
| `single` / `multi` | `options[]` | `index` / `indices[]` | `{index}` / `{indices[]}` |
| `crash` | `steps[]`、`outcomes[]`（每个空位的后果） | `gap` | `{gap}` |
| `short` | `points: [{label, rubric}]` | —（按要点判） | `{text}` |
| `case` | `scenario`、`subs: Question[]`（2–4） | 各小题 | `{sub_idx, response}` |

判分返回：

```json
{"part": 0.8, "score": 0.65, "correct": false, "final": false,
 "feedback": "点对 4 个，漏了 1 个", "hints_used": 1,
 "reveal": null}
```

`final=true`（答对或第二次作答或看答案）时 `reveal` 含 `answer` 与 `explain`；简答另含 `points: [{label, hit, quote}]`。`score = max(0, part − 0.15 × hints_used)`，看答案为 0。

## 8. 考核报告（`learn_sessions.report`）

```json
{"score": 0.47, "minutes": 6, "hints": 2,
 "by_chapter": {"0": [2.35, 5]}, "by_node": {"n_bpt": [1.36, 4], "n_k4": [1, 1]}, "by_type": {"hot": [0.85, 1], "order": [0, 1]},
 "weak": ["n_bpt"], "scheduled": [{"node_id": "n_bpt", "due": "2026-12-19"}]}
```

## 9. 公开站清单（`learn_sites.manifest`）

```json
{"book_id": "…", "chapters": [{"id": "…", "revision": 12, "dropped_unsourced": 1}], "notes": [{"id": "…", "version": 3}],
 "map": {"mode": "partial", "nodes": 9, "links": 11}, "quotes": 3, "rewrite_ratio": 0.18, "generated_at": "…"}
```
