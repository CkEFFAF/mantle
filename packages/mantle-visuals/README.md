# @mantle/visuals — Mantle 自己的 chalkboarding

学习面的图解 / 动图 / 板书工具包（[docs/specs/0012](../../docs/specs/0012-learning-content-harness.md)）。零依赖，浏览器与 Node ≥ 18 通用。

- 风格：`paper` / `chalk`（Mantle 黑板）/ `whiteboard` / `notebook` / `ink` / `blueprint`，以及 `theme` 自定义；素材：组件、Agent 手写 SVG（内部 id 成为部件）、生成图片（prompt 占位 + 热点）。
- `src/visuals.js`：纯函数渲染器 `render(spec, {t | step, params, skin, chalk, reduced, selected, withhold})`；18 种组件（含 `svg` 自由素材与 `image`）、自动布局、声明式步骤动画、纸面 / 黑板皮肤、`sanitizeSvg`、交互辅助 `hitTest` / `selectBox` / `askContext`。
- `src/check.js`：结构、安全、版面、教学、讲解一致性检查与分镜检查，每个问题带 `path` 与 `hint`；`FIELDS` 是组件字段目录。
- `src/recipes.js`：12 个配方：`compare`、`pipeline`、`treeLookup`、`checkEach`、`overwrite`、`states`、`transfer`、`substitute`、`curve`、`zoom`、`swap`、`accumulate`。
- `src/sheet.js`：联系表 `sheetSvg`、带「过程中」画面的 `filmSvgs`、交互播放器 `playerHtml`（选中提问、批注、图中提问、滑块 / 开关 / 选项）。
- `src/trace.js`：参考图 → 像素网格（描图）。
- `bin/mantle-visuals.js`：命令行 `ids / check / storyboard / render / sheet / film / player / recipe / trace / frames / catalog`。
- `skill/SKILL.md`：给图解师 Bot 与本地 Agent（Claude Code、Codex）的制作流程。
- `examples/`：树查找（含图中提问）、拒绝采样（黑板 + 猫和狗）、注意力缩放（同刻度对比 + 讲解）、手写 SVG 自由素材。

```sh
node bin/mantle-visuals.js check examples/bptree-lookup.json
node bin/mantle-visuals.js sheet examples/bptree-lookup.json --png
node bin/mantle-visuals.js player examples/bptree-lookup.json
npm test            # node --test test/*.test.js
```

`e2e/player-click.mjs` 是需要 Playwright + Chrome 的手动浏览器检查（点选 → 问这个 → 发送）。
