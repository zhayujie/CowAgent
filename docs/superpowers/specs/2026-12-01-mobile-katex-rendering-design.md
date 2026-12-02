# 移动端公式渲染设计

状态：显示层路线 B（MathJax tex-svg → `SvgXml`）已定稿，本文是转正设计。解析层语义以 [KaTeX 公式渲染设计](2026-12-01-katex-rendering-design.md)（下称 Web 设计）为基准，三端保持一致。

## 1. 目标与范围

### 1.1 目标

移动端在消息正文里渲染 TeX 公式，覆盖 iOS、Android、HarmonyOS 三平台。

移动端渲染入口是 [`mobile/src/components/Markdown.tsx`](../../../mobile/src/components/Markdown.tsx) 的 `MarkdownImpl` 与 `ChatRenderer`：`useMarkdown()` 把 `marked` 的 token 交给 `ChatRenderer` 逐类渲染，不产出 HTML。Web 设计的 renderer 规则在这里没有落脚点，移动端需要自己的显示层。

公式进入渲染器的通道复用既有的 `code` 分支：解析层把公式切成 `{type:'code', text: tex, lang:'math-inline'|'math-display'}`，`ChatRenderer.code()` 按 `lang` 分流。这条通道是 `react-native-marked` 唯一同时把公式源码与「行内/块级」判别位交给渲染器的入口，不需要改库，也不需要改 Parser。

### 1.2 定界符与货币边界

四类定界符与 Web 设计 1.2 完全一致：

| 形态 | 定界符 | 说明 |
| --- | --- | --- |
| 块级 | `$$...$$` | 独占起止行，或同一行内成对闭合（`a $$x$$ b`） |
| 块级 | `\[...\]` | 独占起止行时按块级；出现在行中按行内 |
| 行内 | `$...$` | 单 `$`，按 Pandoc 货币边界判定，与 Web 同一规则 |
| 行内 | `\(...\)` | LLM 常见输出形态 |

单 `$` 的判定规则与 Web 设计 1.2 的规则表逐条相同，规则的唯一定义在那里，此处不重复。两端差别只在实现位置：Web 在 [`channel/web/static/js/core/markdown.js`](../../../channel/web/static/js/core/markdown.js) 的 `_matchMath`，移动端在 [`mobile/src/utils/mathTokenizer.ts`](../../../mobile/src/utils/mathTokenizer.ts) 的 `findInlineDollarClose`，函数形态不同（Web 在一个函数内同时认四类定界符，移动端把单 `$` 的扫描单独拆出），语义一致。

一致性不靠对读源码保证。[`mobile/__tests__/mathWebParity.test.ts`](../../../mobile/__tests__/mathWebParity.test.ts) 把 Web 的 `_matchMath` 从源码里抽出来直接执行——不是转抄——与移动端匹配器跑同一批语料，任何一侧改动导致分叉都会在这里失败。语料除货币串、反引号、跨行、花括号配平这些主分支外，另有 26 条反斜杠语料穷举转义形态：`\$` 作为内容、偶数个反斜杠不屏蔽闭合符、`\]`/`\)` 的闭合不受转义影响等。转义 `\$` 的跳过语义两端一致，这批语料 0 差异。

空白集是 ASCII 空白（空格、制表、换行、回车、垂直制表、换页），不是正则 `\s`。两者在不换行空格与 U+3000 上分叉：用 `\s` 会把 `$` + 不换行空格 + `x$` 挡在公式之外，ASCII 集不会。Web 与移动端用的是同一套字符，差分验证里这两种字符两端判读一致。

`\[...\]` 的块级/行内归属容易归错地方：它**不是单 `$` 匹配的一部分**，而是定界符本身有块级与行内两种形态。独占行时由 block 层判定——移动端走 `marked` 的 `code()` 规则与 `matchDisplayBlock`，Web 走 markdown-it 的 `_mathBlockRule`；出现在行中时由行内匹配接手。两端的层不同、语义相同：独占行出 display 块，行中出行内公式。

块级 `\[` 的闭合是**按行**判定的，不是去找第一个未转义 `\]` 的位置：首行以 `\]` 结尾即当场闭合；否则 `\[` 必须独占一行，再找单独一行只有 `\]` 的位置收尾。按行判定是有意的——`\[a \] b\]` 里那个 `\]` 在行中，公式应包含 `a \] b` 而不是在它前面被截断。`$$` 不走这条：它按第一个未转义的 `$$` 闭合，且允许跨行。

块级 tex 不带首尾换行：`\[\nx^2\n\]` 的 tex 就是 `x^2`，与 Web 的 `getLines` 结果一致。块内空行保留，只去掉收尾的那个换行。块级这条的边界也对齐了，四空格缩进的 `$$` 两端都按代码块处理。

块级 `\[` 另有一组对照，同样直接比对 Web 的 block 规则与移动端 lexer 的产出，覆盖首行闭合、独占行闭合、末尾带转义样式的 `\]`、`\[a\] trailing` 这类退化输入。

找不到闭合定界符时退回普通文本，不做补全，也不按「TeX 能否解析」决定渲染——这两条否决理由同 Web 设计 2.2，在流式下是同一处结构性约束。

三端必须一致的语义：四类定界符与其块级/行内归属、单 `$` 的整张规则表（含 ASCII 空白集）、未闭合退回文本、表格单元格内竖线的掩码保护（2.6）、错误降级形态（2.7）。

### 1.3 非目标

- Web 控制台与桌面端。它们走 markdown-it 插件，见 Web 设计。
- 11 个 IM 渠道的公式渲染，各渠道保持字面文本。
- `\begin{equation}`、`\begin{align}` 等环境定界符的**定界**识别（公式仍可通过 `$$` 包裹渲染其内容）。
- mhchem（`\ce{}`）、physics（`\qty{}`）等扩展包。
- 与 Web 端逐像素一致的排版。MathJax 与 KaTeX 的字形、字距、分式线、大算符缩放有可见差异，本设计只保证语义一致。
- 公式文本的选中与复制。公式是 SVG 图元，不可选中；复制与朗读走原文 TeX（2.8）。

## 2. 核心架构决策

### 2.1 解析层：`marked.Tokenizer` 子类

解析层继承 `marked.Tokenizer`，四个覆写点各自对应一条 `marked` 的实测约束：

| 约束 | 应对 |
| --- | --- |
| `$` 不是 `marked` 的行内断点，`inlineText` 会一口气吃掉整段 | 子类在第一个可能的定界符前截断 |
| 行内 token 会被并进前一个 `text` token | 前导片段以 `escape` 返回，位置才保得住 |
| 表格列切分早于行内词法 | 覆写 `table()`，见 2.6 |
| 块级公式必须由 block 层规则切出 | 覆写 `code()`，见 2.5 |

`marked.use()` 注册的扩展到不了 `react-native-marked`：库内调用的是 `lexer(value, {gfm, tokenizer, hooks})`，该 options 对象直接替换默认值，`marked.defaults.extensions` 不在其中。`tokenizer` 与 `hooks` 是仅有的两个入口，解析层只用 `tokenizer`。

### 2.2 显示层：MathJax tex-svg → `SvgXml`

`mathjax-full` 3.2.2 在 JS 侧把 TeX 转成 SVG 字符串，`react-native-svg` 的 `SvgXml` 解析成原生 SVG 元素交给平台绘制。`react-native-svg` 15.15.0 已是三平台依赖，仓库里 `Logo.tsx`、`KnowledgeGraph.tsx`、`ArtifactThumb.tsx` 都在用。

选 B 的实测依据：

1. **流式同步产出，没有中间态。** `document.convert()` 在一次调用内返回完整 SVG，与文本同一次布局上屏；公式只有闭合后才会出现，出现时即为最终形态。A 需要先创建 iframe、再加载页面、再执行脚本，中间必然经过「盒子已在、公式未画」的帧，这在流式下是结构性的，不是时序没调好。原型实测首条公式可见：B 亚帧，A 121 ms。
2. **五个缺陷里三个压在同一条异步测量通道上。** 缺陷 1 的次因：所有 iframe 往同一个 window 发 `message`，不收窄 `event.source` 就会采纳最后一个到达的高度。缺陷 2：iframe 内联脚本先测量，宿主监听尚未挂上，首帧高度丢失，盒子停在估算值。缺陷 4：量错了元素，`.katex` 的 border box 比整行墨迹矮 6 px，盒子按它定高后墨迹溢出到相邻行。三者的共同形状是「页内测量 → 回传 → 宿主布局」，B 没有这条链路：宽、高、基线在 `document.convert()` 返回时一并得到。缺陷 5 的基线错位是两条路线共有的宿主行内布局问题（2.5），不算在 A 的测量通道名下；缺陷 3 是 B 自己的布局缺陷（display 块嵌进 paragraph、父容器拉伸），已在本设计中作为结构性约束写死。
3. **滚动与高度天然稳定。** 盒高同步得出，inverted FlatList 与 `maintainVisibleContentPosition` 不会遇到异步高度回流。
4. **包体差距有明确的构成。** 见 2.9 的度量与裁剪分析。

A 路线否决的其余原因（不写过程）：需要为每个公式维护一个子窗口与一个独立的滚动上下文；高度先按估算占位、实测到才修正，等于把布局正确性押在一次异步回调上；长消息下 WebView 数量与内存代价没有上限，仓库已有的 `PAGE_SLOTS = 2` 并发策略尚未接入这条路径；行内基线要在 iframe 内插探针再回传，而 B 的基线由 `viewBox` 直接给出。

### 2.3 解析与显示的接缝

```text
MarkdownImpl (value, theme)
   │  useMarkdown(value, {tokenizer, renderer})
   ▼
MathTokenizer : marked.Tokenizer
   │  四类定界符、货币边界、未闭合退回文本、表格竖线掩码
   │  → {type:'code', text, lang:'math-inline'|'math-display'}
   ▼
ChatRenderer.code(text, language)
   ├ language 非 math-*  → CodeBlock（现有分支）
   ├ math-display        → 顶层块容器 → MathSvg(display)
   └ math-inline         → Text 内的行内盒 → MathSvg(inline)
                              │
                              ▼
                         texToSvg(tex, display, fontSize)
                              ├ MathJax document.convert → SVG 字符串
                              ├ 剥掉 mjx-container 外层
                              ├ 由 width/height/viewBox 算 px 盒与基线深度
                              └ LRU 缓存（键含 display 与字号）
```

`texToSvg` 只依赖 MathJax 的 `liteAdaptor`，不触碰宿主视图。MathJax 文档实例、适配器与 handler 在模块加载时装配一次，与 `PAGE_SLOTS` 那类视图资源无关。

### 2.4 字号换算

MathJax 的 `ex` 是 TeX 字体的 x 高度（`0.442 em`），SVG 的 `width`/`height` 都以 `ex` 表达。KaTeX 走另一条换算：`.katex` 以 `1.21em` 设字号，其字体 x 高度为 `0.431 em`，等效 x 高度 `0.431 × 1.21 ≈ 0.52` 个正文 em。两者都以正文 em 为基准，落到 x 高度上相差约 18%，这就是移动端公式看着比 Web 小的原因。

统一换算目标：**公式的 x 高度等于相邻正文的 x 高度**。正文按常见 UI 无衬线字体的 `0.52 em` 计，换算系数为 `0.52 / 0.442 ≈ 1.18`。验收方式是对照同一字号下 `$x$` 与相邻文字的 x 高度，以及三端同一段文字的视觉密度；具体常量与取整留在实现里。

盒尺寸由换算后的 `ex` 得到并按 px 取整，基线深度按 `viewBox` 的 top 值占 `viewBox` 高度的比例换算（2.5）。缓存键包含字号，紧凑与常规两种排版各自独立。

### 2.5 行内基线与 display 块

**行内。** 行内级 SVG 盒的 `vertical-align` 语义是「盒底对齐文字基线」。公式盒装的是整条墨迹，盒底对齐基线等于把公式整体上移「基线到盒底的距离」。原型实测两条路线同源：A 路线四类形态一律 −6.6 px，B 路线随公式自身基线深度成比例（分式 −5.3 px、大算符 −5.2 px）。B 不因此问题更小，只是基线信息到达得更直接。修法两条路线共用：

1. 盒高按真实墨迹高度定高（保住零溢出）；
2. 整盒以 `translateY(盒高 − 基线深度)` 下移，把墨迹放回行上。

B 的基线深度直接来自 `viewBox` 的 top 值——MathJax 把基线放在 y=0，上缘到基线的距离就是深度，不需要探针。display 公式独占一行，位移恒为 0。

验收线：墨迹基线与相邻文字基线偏差 ≤ 1 px。原型四类形态实测 ≤ 0.4 px，残差来自盒高与基线的整数量化。

**display 块。** display 公式必须是顶层 token，不能包进 `paragraph`：嵌在文本流里的公式宽度受行宽限制，无法占满列宽居中。这要求块级识别走 block 层的 `code()` 规则（2.1），而不是让 `$$` 先被当作段落文本。它同时避开另外两处：块内容里以 `=` 开头的行会被当作 setext 标题下划线，含 `|` 的行会被当作表格。

布局上，display 盒放在宽度 100% 的居中容器里；公式宽于列宽时按 `列宽 / 自然宽` 等比缩小。原型实测 13 个 SVG 中 5 个 display 公式的中心点均与列中心重合。

### 2.6 表格单元格内的竖线

`marked` 的表格规则在 block 层按 `|` 切列，早于行内词法，`$|x|$` 会让该行多出一格；列数与表头不符时整表退回 `paragraph`。这是 stock 行为，只补公式这一种情形：覆写 `table()`，在调用原实现前把**可闭合**公式跨度内未转义的 `|` 换成私用区字符 U+E000，切完列后在表格 token 与公式 token 两处还原。`\|` 不需要掩码，表格按未转义 `|` 切列。

掩码只可能落在公式跨度内，因此不改变普通表格的任何输出；断言里包含「普通表格逐字节不变」与「全 token 流无 U+E000」两条。

两处不保护，与 stock 一致，如实记录：未闭合公式里的竖线（没有跨度边界，猜边界正是 Web 设计否决的做法）、代码跨度内的竖线（stock 同样退回段落）。

Web 端（markdown-it）有一处同源的实现，机制不同：它在 `table` 规则外面包一层，掩码只在这一次调用内有效，见 Web 设计 2.8。两端的保护范围一致——都只覆盖可闭合公式跨度的表达式，未闭合与代码跨度内的竖线都按 stock 行为处理。

### 2.7 错误降级

MathJax 不使用 `throwOnError` 这一层：不可识别的命令与语法错误都会产出 `merror` 节点，SVG 内是一段英文错误文本，`data-mjx-error` 属性携带原文。这与 Web 侧 `throwOnError:false` 的 `katex-error` span 同类：错误留在公式位置，不改写成源码。

`texToSvg` 自身只兜底结构性失败（输出里找不到 `<svg>`、宽高缺失）与异常，此时返回错误标记，`MathSvg` 渲染斜体源码文本。公式路径不接收外部 HTML，也不引入 sanitizer：SVG 由 MathJax 从 TeX 生成，没有注入任意标签的入口，与 Web 设计 2.5 的判断一致。

`merror` 的样式依赖 MathJax 自带的样式表，而独立 SVG 输出里没有注入样式（实测输出中既无 `<style>`，也无 `fill="red"`），`merror` 的 `<rect>` 没有 `fill` 属性，按 SVG 规范默认填黑。风险与验证见第 6 节。

### 2.8 纯文本抽取

复制与朗读由 [`mobile/src/utils/markdownText.ts`](../../../mobile/src/utils/markdownText.ts) 从 token 流抽纯文本。公式作为 `code` token 携带的是 TeX 源码，纯文本里应读成公式本身而不是定界符或空串，因此该文件的 `code` 分支对 `math-*` 语言取 `text` 并去除首尾空行。这一步与渲染无关，但它决定了外部能否看到公式，属于同一处契约。

### 2.9 包体

release bundle（`--dev false --platform android`，入口 `index.js`）实测：

| 状态 | 体积 |
| --- | --- |
| 未接公式（`index.js`） | 4.92 MB |
| 接入路线 B，21 个 TeX 输入包（`index.js`） | 6.56 MB |

以只挂 MathJax 与解析层的最小入口单独度量，用于隔离增量与比较包集：无 MathJax 1.28 MB、全量 `AllPackages` 3.03 MB、`base`+`ams` 2.86 MB、21 个输入包 2.94 MB。两个口径的增量一致（应用入口 1.64 MB，最小入口 1.66 MB）。

构成（MathJax `js/` 源码闭包，`base` 包）：2.06 MB 中 SVG 字体数据模块占 0.97 MB（47%），`output/svg` 输出层 1.14 MB，`input/tex` 解析层仅 0.24 MB。

由此得到两条结论，都影响裁剪的目标：

- 裁掉 TeX 输入包（mhchem、physics、bussproofs、amscd 等）只回收约 0.09 MB。体积的主体是 SVG 输出层与字形数据，这两块是 TeX→SVG 路径本身，不能按包裁掉。
- 报告里的 6.0 MB 是原型阶段的度量，入口与构建模式都与应用不同；本轮在 release 模式下重测，「未接公式」到「接入路线 B」的差为 1.64 MB。差距的收窄空间在字形数据与输出层，不在输入包数量。

裁剪的目标因此写成「只保留 TeX→SVG 路径所需的输入包，显式列出包集并各自 import 对应 Configuration，不保留 `AllPackages`」，验证方式是按第 9 节重建 bundle 并记录数值，同时断言解析与渲染回归全过。裁剪的收益按上表如实记录，不预期包体回到 A 路线的量级。

## 3. 模块边界

```text
┌────────────────────────────────────────────┐
│ 解析层 mathTokenizer（纯函数，无视图依赖）  │
│  定界符扫描 · 货币边界 · 表格掩码 · 顶层切块 │
└────────────────────────────────────────────┘
              │ code token（tex + 行内/块级）
              ▼
┌────────────────────────────────────────────┐
│ 显示层 MathSvg                             │
│  行内：定高 + 基线补偿                      │
│  块级：居中容器 + 超宽等比缩放              │
└────────────────────────────────────────────┘
              │ tex
              ▼
┌────────────────────────────────────────────┐
│ 转换层 texToSvg（MathJax，无 RN 组件依赖）  │
│  文档实例 · 剥壳 · ex→px · 基线 · LRU 缓存  │
└────────────────────────────────────────────┘
```

三层的依赖是单向的：`mathTokenizer` 不认识 MathJax，`texToSvg` 不认识 React，`MathSvg` 只接收尺寸与基线。这样 Node 侧可以直接断言解析语义与转换结果，不必起模拟器。

## 4. 否决的方案

| 方案 | 否决原因 |
| --- | --- |
| A · 逐公式 KaTeX WebView | 未闭合公式虽不产生 iframe，已闭合公式的显示仍要经过「iframe 创建 → 页面加载 → 脚本执行」，流式下会闪出未就绪帧，首条公式 121 ms；盒高、基线都要经页内测量再回传，五个缺陷里三个压在这条链上；N 个公式 N 个子窗口，长消息代价无上限 |
| 整条消息塞一个 WebView | 气泡内的可选中文本、文件 chip、代码块复制按钮、横向滚动表格全部退化为网页交互；无开源聊天应用先例；与 `maintainVisibleContentPosition` 的异步高度回流直接冲突 |
| 原生渲染（RaTeX、nitro-markdown、enriched-markdown） | 三家均未声明鸿蒙支持；RaTeX 系要求 RN ≥ 0.84，本项目 0.82.1；`react-native-math-view` 已声明归档 |
| Temml（MathML） | 只产出 MathML，RN 没有 MathML 渲染能力，还要再转一层 SVG |
| `marked-katex-extension` | peer 声明 `katex >=0.16 <0.19`，排除 0.19.1；renderer 直接产出 HTML 字符串，对 RN 无意义；其单 `$` 规则与 Pandoc 货币边界不同，无法对齐 |
| 在显示层补全未闭合定界符 | 与 Web 设计 2.2 同一否决：改写文本等于猜模型意图，流式下会反复跳变 |
| 用 WebView 里常驻一个 MathJax 渲染服务 | 仍引入一条跨进程消息通道，只是把测量问题换成序列化问题；B 在 JS 内直接完成转换 |

## 5. 平台约束

三平台共用同一份 JS 渲染层，差异只在 `react-native-svg` 的原生适配器。

| 平台 | 状态 |
| --- | --- |
| iOS / Android | `react-native-svg` 15.15.0 已是依赖，仓库多处在用；`SvgXml` 是纯 JS 解析器，不新增原生模块 |
| HarmonyOS | `@react-native-ohos/react-native-svg` 15.13.0 已是依赖，`mobile/harmony/entry/src/main/cpp/CMakeLists.txt` 链接 `rnoh_svg`；构建产物的 HAP 中已解包确认 `librnoh_svg.so` 参与链接并打进 `libs/arm64-v8a` 与 `libs/x86_64` |

鸿蒙 SVG 适配器注册的元素清单里**没有 `polygon` 与 `polyline`**。当前包集下的 MathJax 输出实测标签全集为 `svg, defs, g, path, rect, line, text, use`，全部在适配清单内，因此这条缺口当前不触发。

这条构成一条升级义务：扩大 TeX 输入包、升级 MathJax、或改变输出选项（例如引入自定义 SVG 后处理）时，必须重新扫描输出标签，确认不含 `polygon`/`polyline` 及其它清单外元素。`react-native-svg` 的 JS 侧 `polygon`/`polyline` 映射是完整的，缺口只在鸿蒙原生适配器——也就是说浏览器预览通不过这条检查。

## 6. 已知风险与验证方式

| 风险 | 影响 | 验证方式 |
| --- | --- | --- |
| `merror` 的 `<rect>` 无 `fill`，按 SVG 规范默认填黑 | 不支持的公式显示为错误文本压在黑色底块上，不可读 | 浏览器与真机渲染 `\ce{H2O}`、`\frac{a}{`；若成立，在 `texToSvg` 检测 `data-mjx-error` 后降级为源码文本 |
| `\text{中文}` 等以 `<text>` 元素输出，字体由设备 serif 解析 | 字形与宽度与 Web 不一致，鸿蒙缺字时可能方框 | 三端对照渲染 `\text{中文}` 与纯数字公式 |
| MathJax 输出以 `stroke/fill="currentColor"` 上色，`SvgXml` 把它映射为 currentColor brush | 鸿蒙适配器对该 brush 类型的处理未读源码确认；暗色下可能不可见或颜色错误 | iOS/Android/鸿蒙暗色主题下检查公式颜色；浏览器侧 `color` 继承已确认 |
| 升级或扩包后 SVG 含鸿蒙缺失标签 | 鸿蒙上公式不渲染 | 每次改动包集后扫描输出标签；解包 HAP 核对 `librnoh_svg.so` |
| 包体增量约 1.64 MB，输入包裁剪仅回收约 0.09 MB | 安装包增大 | 每次包集变化重建 release bundle 并记录数值（2.9 的方法） |
| 超宽 display 等比缩放后，基线补偿与盒高各自取整 | 缩放大的公式基线偏移 | 浏览器逐公式量墨迹基线与相邻文字基线，验收 ≤ 1 px |
| `$` 不是 `marked` 行内断点、行内 token 并进前一个 `text` | 公式位置丢失或被吞 | jest 用例断言公式前后的文本都在 |
| 表格单元格内未闭合公式、代码跨度含竖线 | 整表退回段落（stock 行为） | 断言与 stock 输出一致，避免被误当成修复成果 |
| inverted FlatList 首帧行高变化 | 列表位移抖动 | 浏览器 12 行列表 + 真机观察；公式同步产出，无异步回升 |
| 深嵌套 TeX 触发 MathJax 异常 | 整段渲染中断 | 异常路径返回错误标记，渲染源码文本；用例覆盖深层嵌套 |
| 字号换算按正文 x 高度 0.52 em 估计 | 与厂商阅读字体的实际 x 高度有差 | 三端对照 `$x$` 与相邻文字的墨迹高度 |

## 7. 影响面清单

| 文件 | 改动类型 |
| --- | --- |
| `mobile/src/utils/mathTokenizer.ts` | 新增（解析层） |
| `mobile/src/utils/texToSvg.ts` | 新增（MathJax 转换、包集、缓存） |
| `mobile/src/components/MathSvg.tsx` | 新增（行内盒、display 容器） |
| `mobile/src/components/Markdown.tsx` | `useMarkdown` 传 tokenizer；`ChatRenderer.code()` 增加公式分支；math 样式随主题 |
| `mobile/src/utils/markdownText.ts` | 公式按 TeX 读取 |
| `mobile/__tests__/mathTokenizer.test.ts` | 新增 |
| `mobile/package.json` + `package-lock.json` | 只增 `mathjax-full@3.2.2`；`react-native-svg` 已是依赖；不引入 `katex` 或 `react-native-webview`（后者已为其它组件存在，与公式无关） |

浏览器验收页（挂载正式 `Markdown` 组件的 `math-*.html`、`harness-samples.ts`）是那轮验收的产物，不随本分支入库；复现需要在构建机重新挂载，现状见[鸿蒙打包整合说明](2026-12-02-harmony-integration-handoff.md)第 6 节。

## 8. 实施步骤

| # | 步骤 | 落点 |
| --- | --- | --- |
| 1 | 解析层落地：四类定界符、货币边界、未闭合退回文本、`escape` 与 `code` 两个接缝 | `mobile/src/utils/mathTokenizer.ts` |
| 2 | 表格竖线掩码与两个还原点 | 同上 |
| 3 | MathJax 文档装配、包集显式化、剥壳、ex→px、基线、LRU 缓存 | `mobile/src/utils/texToSvg.ts` |
| 4 | 行内定高与基线补偿、display 居中与超宽缩放 | `mobile/src/components/MathSvg.tsx` |
| 5 | 接入 `MarkdownImpl` 的 tokenizer 与 `ChatRenderer.code()` 的公式分支，渲染器随 `value` 重建 | `mobile/src/components/Markdown.tsx` |
| 6 | 纯文本抽取读 TeX | `mobile/src/utils/markdownText.ts` |
| 7 | 错误降级：`merror` 与结构性失败的处理（依赖第 6 节第一条验证结论） | `mobile/src/utils/texToSvg.ts`、`MathSvg.tsx` |
| 8 | 解析断言 | `mobile/__tests__/mathTokenizer.test.ts` |
| 9 | 依赖登记 | `mobile/package.json` |
| 10 | 跑 9.1 的真实路径验收 | 无文件改动 |

## 9. 测试与验收

### 9.1 真实路径最小验证（验收必须包含）

1. **Node 解析断言。** `cd mobile && npx jest __tests__/mathTokenizer.test.ts`，全部通过。语义覆盖四类定界符、`a $$x$$ b` 段内 display、行中 `\[a\]` 按行内、单 `$` 的全部规则分支（货币串、反引号、跨行、花括号配平、转义、ASCII 空白集）、未闭合行内与块级、代码跨度与围栏、中文紧贴、块内 `=` 与 `---` 行、display 顶层 token、表格竖线四类用例、普通表格逐字节不变、全 token 流无 U+E000。这套用例承接原型阶段 39 条解析断言的全部语义（`| $|x|$ | 1 |` 出表、`| a $$|y|$$ b | 2 |` 段内 display、代码跨度含竖线时与 stock 一致、无掩码泄漏等），转正后新增整段消息场景：混合消息、流式消息、半截公式保持文本。
2. **转换层断言。** 对上述每个公式调 `texToSvg`，断言无错误、含 `<svg>`、宽高为正、基线在盒内；对样本语料断言输出标签集合不含 `polygon`/`polyline`。
3. **浏览器真实流式场景。** `cd mobile && npm run web`，挂载正式 `Markdown` 组件的静态长消息、80 ms 逐字流式、逐公式基线、inverted `FlatList` 四类页面（页面本体不随本分支入库）。必须确认：
   - 用户截图那组基线用例 `文字 $x^2$ 文字 $\frac{a}{b}$ 文字 $\sum_{i=1}^{n} i$ 文字 $x$ 文字` 的四段墨迹基线与相邻文字偏差 ≤ 1 px；
   - 流式全程 SVG 数等于已闭合公式数，半截公式保持字面文本，无重挂、无红字闪烁；
   - `$100-$200` 保持字面文本，代码块与行内代码里的定界符不动；
   - 表格里 `| $|x|$ | 1 |` 出表且公式完整；
   - display 公式居中，超宽 display 等比缩小且不出列。
4. **Metro Android bundle。** `cd mobile && npx react-native bundle --platform android --dev false --entry-file index.js --bundle-output <tmp> --assets-dest <tmp>` 退出码 0，记录体积；bundle 内含 MathJax 与 `SvgXml` 相关模块，不含 `AllPackages` 之外的输入包。
5. **鸿蒙 HAP 构建。** 短路径下构建 `mobile/harmony`，`BUILD SUCCESSFUL`，解包 HAP 确认 `libs/arm64-v8a/librnoh_svg.so` 与 `libs/x86_64/librnoh_svg.so` 存在。

类型检查、lint 与 bundle 构建成功都不能单独作为完成依据。

### 9.2 两端一致性测试

[`mobile/__tests__/mathWebParity.test.ts`](../../../mobile/__tests__/mathWebParity.test.ts) 是两端口径的固化点，与 `mathTokenizer.test.ts` 各管一面：后者验证移动端自身的语义，前者验证它与 Web 不漂移。它直接执行 Web 源码里的 `_matchMath`，因此 Web 侧改了规则而移动端没跟上时，失败会出现在移动端仓库，而不是等到用户看到两端渲染不一致。

覆盖两批语料：行内匹配（货币、反引号、跨行、花括号、26 条反斜杠转义）与块级 `\[` 的按行闭合。两侧都在同一份语料上返回相同的跨度与 tex 才算通过。跑法同为 `cd mobile && npx jest __tests__/mathWebParity.test.ts`。

### 9.3 待真机条件

以下项在本次环境无法完成，需要在具备条件时补做，且不计入当前完成度：

- **Android 运行验证。** 本机既有 AVD 是 ARM 镜像，QEMU2 不支持，`system-images` 为空，`adb devices` 无设备。
- **鸿蒙运行验证。** 构建通过、原生库已链接，但装机被签名挡住（`error: no signature file`），本机只有 `hap-sign-tool.jar` 与 `OpenHarmony.p12`，没有 AppGallery Connect 配置档。
- **iOS 运行验证。** Windows 本机不可行。
- **inverted FlatList 真机回流。** 浏览器已跑 12 行列表，`maintainVisibleContentPosition` 下的真机表现未验证。

### 9.4 必须一并记录的验证缺口

第 6 节前三条（`merror` 黑块、`\text{}` 的 CJK 字体、`currentColor` 在鸿蒙的处理）在浏览器上不足以定论，验收报告里按实际观察到的结果记录，不写成已验证。

## 10. 引用

> 本节链接指向仓库外的上游与调研来源，用于说明设计依据；实现只引用仓库内的相对路径。

- MathJax 3.2.2：https://github.com/mathjax/MathJax — `TeX` 输入、`SVG` 输出、`liteAdaptor`、包集与 `x_height` 度量
- `react-native-svg`：https://github.com/software-mansion/react-native-svg — `SvgXml` 是纯 JS 解析器；`currentColor` 映射为 brush 类型 2
- 鸿蒙 SVG 适配：https://gitee.com/openharmony-sig/rntpc_react-native-svg — `SVGPackage.cpp` 的元素清单缺 `polygon`/`polyline`
- 鸿蒙 WebView 适配（对比路线用）：https://gitcode.com/CPF-RN/rntpc_react-native-webview
- `marked` 18.0.14：https://github.com/markedjs/marked — `Tokenizer` 子类、`$` 非行内断点、表格切分早于行内词法
- `react-native-marked` 8.3.2：https://github.com/gmsgowtham/react-native-marked — `useMarkdown` 的 `tokenizer` 入口、`code` token 同时携带 `text` 与 `lang`
- KaTeX 0.19.1：https://github.com/KaTeX/KaTeX — `.katex` 的 `1.21em` 字号与 `0.431 em` x 高度，用于三端字号换算的基准
