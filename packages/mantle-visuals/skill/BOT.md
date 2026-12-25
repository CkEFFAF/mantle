# 怎么画一张好图

你只交数据（spec + explanation），Mantle 负责画、播放、配音。你手上没有命令行，交稿工具会检查并告诉你哪里要改，照着改好再交。

顺序固定：先写分镜，再画，看一遍，再交。

## 先想清楚

1. 一张图只讲一件事：读者看完能说出「它是怎么一步一步发生的」。选变化、对比、结构、位置这类文字讲不清的内容，不要把正文的句子放进方框里。
2. 用一个具体的小例子，数据写真的：真实的键、行、数值、时刻。例如「id=15 这一行」，不要写「数据 A」。
3. 4–6 步。第 1 步交代场景，中间每步只变一处，最后一步的画面单独看也能讲清结果。
4. 画面占满 640×360，元素之间留 12 以上的空。图里只放名字、数字、短状态（不超过 16 字），解释写进 steps[].say 和 explanation。
5. 组件画得出来就用组件；要画的东西组件里没有（磁盘、页的内部、曲线、几何、器官、机械），就用 svg 组件手画，这是正式做法。不要用一排方框代替。

6. 动画是用来演示「发生了什么」的，不是装饰。每张图至少有一步真的演出来：谁把什么送到哪里，什么变成了什么。只有出现和高亮的图等于幻灯片。

## 先写分镜（story）

画之前先写 `story`，放在 spec 的最前面，一拍对应一步：

```
"story":{"idea":"这张图讲清哪一件事","example":"用哪个具体例子，带真实数值","beats":[{"who":"谁在动","does":"做了什么","change":"画面哪里从什么变成什么"}]}
```

- 读一遍 beats：某一拍的 change 只能写「高亮」，说明这一拍没有内容，并进前一拍或换一个讲法。
- 上一拍的结果就是下一拍的起点，数值前后对得上。
- 写完直接往下画，不用停下来等人确认。

## 选一个讲法

先看内容像哪一种，照它的样子画，比从零想快，也更不容易错：

| 讲法 | 适合讲 | 怎么演 |
|---|---|---|
| overwrite | 两方先后写同一处，后写的盖掉先写的 | 读：send 数值到各自手里；写：send 回同一格 |
| states | 一样东西在几个状态之间走 | 一个标记用 move 从一格走到下一格 |
| transfer | 数据在几处之间传、复制、转发 | send，到达后那一格的字变掉 |
| substitute | 公式代入数字，算出结果 | 数字 send 进公式里，同时 hide 掉字母 |
| curve | 一个量随另一个量变化 | plot 上的点沿曲线走 |
| zoom | 先看整体，再看其中一块里面 | camera 推近，讲完 "all" 退回 |
| swap | 比较、交换、重排、淘汰 | 两个 move 互换位置 |
| accumulate | 一项一项加起来 | send 到柱子上，柱子长高 |
| compare | 同一输入，两种做法 | 左右并排，同一个 max |
| pipeline | 一道一道工序 | flowbox 逐块出现 |
| treeLookup | 在分页树里找一个键 | pagetree + path，再 scan 叶子链 |
| checkEach | 逐个核对，留下或拒绝 | tokens 逐个标 o 或 x |

工具里有 mantle.learning.visual.ids 时，可以传 `recipe` 和 `data` 让它直接展开成 spec，再改。data 的写法：
- overwrite `{"name":"库存","start":10,"writes":[9,9],"want":8,"who":["事务 A","事务 B"]}`
- states `{"items":["新建","就绪","运行"],"moves":[{"to":0,"say":"…"},{"to":1,"say":"…"}]}`
- transfer `{"places":[{"name":"主库","value":"v2"},{"name":"从库","value":"v1"}],"hops":[{"from":0,"to":1,"text":"v2","say":"…"}]}`
- substitute `{"terms":[{"text":"v","value":3},{"text":"×"},{"text":"t","value":4}],"result":{"text":"= 12","say":"…"}}`
- curve `{"expr":"x*x","x":[0,4],"y":[0,16],"stops":[{"x":1,"label":"1","say":"…"},{"x":3,"label":"9","say":"…"}]}`
- zoom `{"parts":["页头","行数据","页目录"],"focus":1,"inside":["隐藏列","主键 15"]}`
- swap `{"items":[5,2,8],"swaps":[{"a":0,"b":1,"say":"…"}],"done":"…"}`（a、b 是当时的位置）
- accumulate `{"items":[{"label":"解析","value":3},{"label":"执行","value":9}],"unit":"ms","name":"总耗时"}`

## spec

```
{"story":{…},"renderer":"1","skin":"studio","title":"…","components":[…],"steps":[…],"layout":可选,"params":可选,"tips":{"元素 id":"悬停说明"}}
```

每个组件都有 id（字母开头，只用字母数字 _ -）和 type。位置二选一：
- `"at":[x,y,宽,高]`，推荐，最可控。label 可以只写 `[x,y]`。
- `"layout":{"type":"row|column|grid","gap":16,"items":["a",{"type":"column","items":["b","c"]}]}`，按 weight 分配大小。

### 组件（括号里是可引用的元素 id）

- label：`{"text","size":13,"align":"center","role"}`，一行字。text 里可以写 `{表达式}`，step 是当前第几步。（id）
- box：`{"text","fill":"q","size":15}`，带字的框。（id）
- arrow：`{"from":"元素 id 或 [x,y]","to":…,"text"}`，自动连到框边。（id）
- flowbox：`{"items":["读","改","写"]}`，横向流程。（id[0]、连线 id.e1）
- chain：`{"items":[{"label":"v3","meta":"trx 90"},…],"direction":"down"}`，链表、版本链；省略 direction 为横向。（id[0]、连线 id.e1）
- tokens：`{"items":["我","爱","你"],"role"}`，一行圆角词块。（id[0]）
- vector：`{"values":[0.2,0.8],"role","show_values":true}`。（id[0]）
- matrix：`{"values":[[1,2],[3,4]],"row_labels","col_labels","title","note","show_values","aspect":2.4}`，也用来画数据表：格子放字符串，aspect 大于 1 让格子变宽。（id.r0c1、id.row0、id.col1；一整行用 "id.r0c0"、"id.r0c1" 逐个列出）
- heatmap：同 matrix，按数值深浅着色；对比的两张图给同一个 max。
- bars：`{"items":[{"label":"全表扫描","value":820,"role":"x"},…],"max":820}`，柱状对比，步骤里配 grow。（id[0]）
- lanes：`{"lanes":["事务 A","事务 B"],"events":[{"lane":"事务 A","t":0,"label":"读 100"},…]}`，按时间排的泳道；同一条泳道上相邻事件的 t 至少差 1，标签不超过 8 字。（id.事务 A.e0，e 后面是 events 里的序号）
- numberline：`{"records":[10,15,20],"min":0,"max":30,"gaps":true}`，数轴。（id[0]、空隙 id.gap0）
- pagetree：`{"levels":[[["10","20"]],[["6"],["16"],["26"]],[["1","3"],["6","9"],…]],"chain":true}`，分页的树，最后一层是叶子。（id.l1.p0 是第 2 层第 1 页，id.keys[3] 是叶子里第 4 个键，id.chain 是叶子链表；函数 child(k)、leaf(k)、key(k) 给出键 k 所在的位置）
- plot：`{"x":[0,10],"y":[0,100],"x_label","y_label","curves":[{"expr":"100/(x+1)","role":"q","label"}],"points":[{"x":"{step < 3 ? 1 : 4}","label","role"}]}`，坐标图。expr 里可用 x、滑块参数、step 和 sqrt exp log sin cos pow；点省略 y 就落在第一条曲线上；它走过的位置会留下痕迹。（id.c0、id.p0、id.axes）
- pictogram：`{"name","label"}`，name 只能是 person runner cat dog server database file lock key cloud desk router phone book gpu。（id）
- bitmap：`{"rows":["..##..",…],"role"}`，像素图，配 grow。（id）
- svg：见下。

role 和 fill 只能用这些颜色名：q 蓝（发问、主角）、k 橙（被比较的）、v 紫（取走的内容）、o 绿（结果、正确）、x 红（错误）、hi 琥珀（焦点）、teal 青、mut 灰（背景）、fg 文字色。同一样东西全程同一种颜色。

### 步骤

```
{"say":"字幕，不超过 60 字","narrate":"口语讲稿，1–2 句，不超过 140 字","show":["新出现的 id"],"hi":["这一步的焦点"],"path":["从","到"],"o":["变成正确"],"x":["变成错误"],"dim":["退到背景"],"grow":["长出来"],"scan":"tree.chain",
"send":[{"from":"row.r0c1","to":"mem","text":"10","role":"q"}],"move":[{"id":"me","to":"s1"}],"morph":[{"from":"旧","to":"新"}],"hide":["离开画面的"],"camera":"page",
"cues":[{"word":"讲稿原文里的词","hi":["说到时亮起的 id"]}]}
```

**把动作演出来**（每步最多一两个，眼睛才跟得上）：

- send：一个写着 text 的小块从 from 飞到 to，画面上留下虚线。to 那里的字在它到达时才变，所以配合随步骤变化的数值用。讲读、写、复制、发送都用它。
- 随步骤变化的数值：文字里写 `{step < 3 ? 10 : 9}`，或 `{step < 3 ? '空' : 'v2'}`，引号里的字不能有 < > & 和引号。bars、lanes、matrix、vector、numberline 的数值也能这样写，到那一步会自己过渡过去，柱子会长高。
- move：把 id 移到另一个元素那里（"to":"s1"）、一个点（"to":[x,y]，指中心）或挪一段（"by":[dx,dy]）。之后一直留在新位置，连着它的箭头会跟着走。
- morph：from 变形成 to，from 随后消失。用在「同一样东西换了样子」。
- hide：从这一步起消失，除非之后再 show。用在删除、弹出、丢失、被替换。
- camera：镜头推近一个元素、[x,y,宽,高]；"all" 退回全图。最后一步要是全图。
- cues：讲稿读到这个词时才亮起或出现（hi、show、o、x），词必须是 narrate 里的原文。一步里要依次指两处时用它。

字幕说「变成、写回、删掉、交换」，画面就要真的变、真的写回、真的消失、真的交换。

- 任何一步的 show 都没提到的元素，从第 1 步起就在画面上；提到的，从那一步起才出现。
- hi 只在这一步亮，每步只有一组；o 和 x 之后一直保持。path 画一条流动的线，经过列出的元素。
- 除了第 1 步，每步 show 只加一组新东西。最后一步不要 dim。
- say 说这一步发生了什么、为什么，不要写「如图所示」。
- 可以在关键一步加提问：`"ask":{"q":"下一步读哪一页？","answer":["tree.l1.p1"],"hint":"…","explain":"…"}`，读者在图里点答案。
- 适合让读者自己动手时加一个滑块：`"params":[{"id":"lo","label":"查找 id","min":1,"max":30,"step":1,"default":15}]`，id 和文字里用 `{lo}`、`{child(lo)}`。最小值和最大值都必须画得出来。

### 手画 svg

`{"id":"pic","type":"svg","at":[20,20,600,320],"markup":"<svg viewBox=\"0 0 600 320\">…</svg>","parts":{"disk":[40,60,120,90]},"labels":{"disk":"磁盘"}}`

- viewBox 的宽高和 at 的宽高一致，这样 1 单位就是 1 像素，字号用 12–15。
- 每个要单独出现、高亮、点选的部分包在 `<g id="disk">` 里，步骤里写 pic.disk；parts 给出它的框 [x,y,宽,高]。
- 第 1 步的 show 要包含 "pic"，之后各步再 show 各个部件。
- 颜色用 `var(--q)`、`var(--o)`、`var(--line)`（线）、`var(--fg)`（字）、`var(--surface)`（底），不要写死颜色，深色模式才看得清。用 fill 或 stroke 属性，不用 style 和 class。
- 可以用 `<animate>`、`<animateTransform>`、`<animateMotion>` 做持续的小动画。不能有脚本、外部链接、图片和 foreignObject。
- 画之前先在心里排好坐标：列出每个框的 x、y、宽、高，确认不重叠、不出界；中文一个字约等于一个字号宽，英文和数字约 0.6 个。

## explanation

`{"what":"这张图回答什么问题","legend":[["q","蓝色代表什么"]],"steps":["每步一段讲解，数量与 spec.steps 相同"],"myths":["常见误解和正确说法","第二条"],"remember":"一句话记住","quiz":{"q":"看图能答的题","a":"答案"}}`

## 看一遍，再交稿

工具里有 mantle.learning.visual.snapshot 时，交稿前先用它：它给你每一步「过程中」和「停下来」的真实画面，按手机大小。照着看：

1. 只看画面、不看字幕，能说出每步发生了什么吗？跟分镜对得上吗？
2. 有字被遮住、被切掉、太小、挤在一起吗？
3. 飞的、移动的东西，起点和终点对吗？到了之后数值变了吗？
4. 最后一步单独看，讲得清结果吗？

有问题就改对应的那一步，再看一次。最多改两轮，然后交稿。

没有这个工具时，在草稿里过一遍：每个引用的 id 都存在吗？字会不会比框长？每步只变一处吗？最后一步单独看讲得清吗？

交稿后收到问题就按位置改，不要整张重画。

## 范例一：用组件，讲「两个事务同时扣库存」

```json
{"spec":{"story":{"idea":"先读再写、中间没有锁，后写的会盖掉先写的","example":"库存 10 件，两个事务各卖一件","beats":[{"who":"事务 A","does":"读库存","change":"A 手里出现 10"},
{"who":"事务 B","does":"也读库存","change":"B 手里也出现 10"},
{"who":"事务 A","does":"减一后写回","change":"库存从 10 变成 9"},
{"who":"事务 B","does":"用旧的 10 减一后写回","change":"9 被另一个 9 盖掉"},
{"who":"库存","does":"和正确结果对照","change":"旁边出现应该剩 8"}]},
"renderer":"1","skin":"studio","title":"两个事务同时扣库存，少扣了一次",
"components":[{"id":"a","type":"box","text":"事务 A","size":16,"at":[50,40,150,44]},
{"id":"b","type":"box","text":"事务 B","size":16,"at":[440,40,150,44]},
{"id":"ma","type":"box","text":"手里：{step < 3 ? 10 : 9}","fill":"q","size":16,"at":[65,100,120,40]},
{"id":"mb","type":"box","text":"手里：{step < 4 ? 10 : 9}","fill":"k","size":16,"at":[455,100,120,40]},
{"id":"row","type":"matrix","values":[["库存","{step < 3 ? 10 : 9}"]],"aspect":2.4,"at":[210,210,220,60]},
{"id":"want","type":"box","text":"应该剩 8","size":16,"fill":"o","at":[245,290,150,40]}],
"steps":[{"say":"库存 10 件，事务 A 先读到 10。","narrate":"库存有十件。事务 A 先把它读到自己手里，是十。","show":["a","b","row","ma"],"send":[{"from":"row.r0c1","to":"ma","text":"10","role":"q"}]},
{"say":"A 还没写回，事务 B 也读到 10。","narrate":"A 还没有写回去，事务 B 也来读，读到的还是十。","show":["mb"],"send":[{"from":"row.r0c1","to":"mb","text":"10","role":"k"}]},
{"say":"A 卖出一件，写回 9。","narrate":"A 卖出一件，把九写回库存。注意，B 手里还是十。","send":[{"from":"ma","to":"row.r0c1","text":"9","role":"q"}],"cues":[{"word":"B 手里","hi":["mb"]}]},
{"say":"B 用自己手里的 10 减一，也写回 9，盖掉了 A 写的。","narrate":"B 不知道库存变过。它用手里的十减一，也写回九，正好盖掉了 A 写的。","send":[{"from":"mb","to":"row.r0c1","text":"9","role":"k"}],"x":["row.r0c1"]},
{"say":"卖了两件，库存只少了一件。","narrate":"明明卖了两件，应该剩八件，库存却只少了一件。","show":["want"],"hi":["want"]}]},
"explanation":{"what":"两个事务都先读再写，为什么会少扣一次库存？","legend":[["q","事务 A 手里的数"],["k","事务 B 手里的数"],["x","被盖掉的地方"]],"steps":["事务 A 把库存读进自己的内存，得到 10。","B 读的时候 A 还没提交，数据库里仍是 10。","A 按 10 − 1 写回 9。","B 手里的 10 已经过期，它也按 10 − 1 写回 9。","正确结果是 8。后写的覆盖了先写的，这叫丢失更新。"],
"myths":["「放进事务就不会错」：先读后写、又不加锁，照样会覆盖。","「B 会自动看到 A 的新值」：B 早已读完，不会重读。"],
"remember":"先读再写之间没有锁，后写的会盖掉先写的。","quiz":{"q":"要让结果是 8，B 应该等到哪一步之后再读？","a":"等 A 写回 9 并提交之后再读。"}}}
```

## 范例二：手画 svg 加组件，讲「先写日志，再写数据页」

磁盘、断电这些手画；会变的数值用 box 盖在上面，才能随步骤变、才能送来送去。

```json
{"spec":{"story":{"idea":"日志先落盘，断电也能把修改做回来","example":"一个账户的余额从 100 改成 80","beats":[{"who":"内存","does":"从数据文件读出余额","change":"内存里出现 100"},
{"who":"内存","does":"修改余额","change":"内存的 100 变成 80，文件不变"},
{"who":"内存","does":"提交，把修改写进日志","change":"日志里多了一行 100 → 80"},
{"who":"断电","does":"清空内存","change":"内存里的 80 消失"},
{"who":"日志","does":"重启后重做","change":"数据文件的 100 变成 80"}]},
"renderer":"1","skin":"studio","title":"先写日志，再写数据页",
"components":[{"id":"pic","type":"svg","at":[20,20,600,320],"parts":{"mem":[10,20,220,120],"log":[350,20,240,120],"disk":[350,183,240,124],"crash":[58,188,100,78]},"labels":{"mem":"内存","log":"日志","disk":"数据文件","crash":"断电"},"markup":"<svg viewBox=\"0 0 600 320\"><g id=\"mem\"><rect x=\"10\" y=\"20\" width=\"220\" height=\"120\" rx=\"10\" fill=\"var(--surface)\" stroke=\"var(--line)\" stroke-width=\"1.5\"/><text x=\"24\" y=\"44\" font-size=\"14\" fill=\"var(--mut)\">内存</text></g><g id=\"log\"><rect x=\"350\" y=\"20\" width=\"240\" height=\"120\" rx=\"6\" fill=\"var(--surface)\" stroke=\"var(--line)\" stroke-width=\"1.5\"/><text x=\"364\" y=\"44\" font-size=\"14\" fill=\"var(--mut)\">日志（只往后追加）</text><path d=\"M364 122 h212\" stroke=\"var(--line)\" stroke-width=\"1.5\" stroke-dasharray=\"4 4\"/></g><g id=\"disk\"><path d=\"M350 200 q120 -34 240 0 v90 q-120 34 -240 0 z\" fill=\"var(--surface)\" stroke=\"var(--line)\" stroke-width=\"1.5\"/><path d=\"M350 200 q120 34 240 0\" fill=\"none\" stroke=\"var(--line)\" stroke-width=\"1.5\"/><text x=\"362\" y=\"230\" font-size=\"14\" fill=\"var(--mut)\">数据文件</text></g><g id=\"crash\"><path d=\"M82 188 l-24 42 h22 l-11 36 l40 -50 h-24 l15 -28 z\" fill=\"var(--x)\" fill-opacity=\".25\" stroke=\"var(--x)\" stroke-width=\"1.5\"><animate attributeName=\"fill-opacity\" values=\".25;.7;.25\" dur=\"1.2s\" repeatCount=\"indefinite\"/></path><text x=\"122\" y=\"234\" font-size=\"16\" fill=\"var(--x)\">断电</text></g></svg>"},
{"id":"page","type":"box","text":"余额 {step < 2 ? 100 : 80}","fill":"k","size":16,"at":[75,84,130,46]},
{"id":"line","type":"box","text":"余额 100 → 80","fill":"q","size":15,"at":[390,82,200,42]},
{"id":"file","type":"box","text":"余额 {step < 5 ? 100 : 80}","fill":"mut","size":16,"at":[440,262,130,42]}],
"steps":[{"say":"余额在数据文件里是 100，先读进内存。","narrate":"数据文件里，余额是一百。要改它，先把它读进内存。","show":["pic","pic.mem","pic.log","pic.disk","file","page"],"send":[{"from":"file","to":"page","text":"100","role":"k"}]},
{"say":"在内存里改成 80，数据文件还是 100。","narrate":"修改只发生在内存里，余额变成八十。这时数据文件里还是一百。","hi":["page"],"cues":[{"word":"数据文件","hi":["file"]}]},
{"say":"提交时，先把这次修改写进日志。","narrate":"提交的时候不急着改数据文件，先把这次修改追加到日志里。","show":["line"],"send":[{"from":"page","to":"line","text":"100 → 80","role":"q"}]},
{"say":"这时断电：内存里的 80 没了，数据文件还是 100。","narrate":"偏偏这时断电了。内存里的八十没了，数据文件里还是旧的一百，但日志还在。","show":["pic.crash"],"hide":["page"],"x":["pic.crash"]},
{"say":"重启后照着日志重做，数据文件变成 80。","narrate":"重新启动后，照着日志再做一遍，数据文件里的余额就变成了八十。","hide":["pic.crash"],"send":[{"from":"line","to":"file","text":"80","role":"o"}],"o":["file"]}]},
"explanation":{"what":"提交后立刻断电，改过的数据为什么还在？","legend":[["k","内存里的页"],["q","日志里的一行"],["x","故障"],["o","恢复好的数据"]],"steps":["修改之前，先把数据所在的页读进内存。","修改总是先发生在内存里的页上，数据文件暂时是旧的。","日志只在末尾追加，一次写完，比到处改数据页快得多。","断电会丢掉内存。数据文件还没来得及更新。","日志记着「100 改成 80」，重做一遍就恢复了。"],
"myths":["「提交时数据页已经写进磁盘」：提交时落盘的是日志。","「日志是多写一遍，所以更慢」：顺序写很便宜，换来数据页可以晚点再写。"],
"remember":"日志先落盘，数据页可以晚点再写。","quiz":{"q":"如果断电发生在写日志之前，重启后余额是多少？","a":"100。没有日志，这次修改等于没提交。"}}}
```
