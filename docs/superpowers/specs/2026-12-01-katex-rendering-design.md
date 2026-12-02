# KaTeX 公式渲染设计

状态：已定稿，第 8 节的原子步骤已在本分支实施。

## 1. 目标与范围

### 1.1 目标

Web 控制台（含 guest 访客页）与桌面端在消息正文里渲染 TeX 公式。两端共用同一份解析与渲染语义，只允许加载机制不同。

两端当前的渲染入口：

- Web 控制台与 guest 页共用 [`channel/web/static/js/core/markdown.js`](../../../channel/web/static/js/core/markdown.js) 里的 `createMd()` 与 `renderMarkdown()`；guest 页通过 [`channel/web/static/guest/guest.js`](../../../channel/web/static/guest/guest.js) 的 `guestMarkdown()` 调用同一函数。
- 桌面端是 [`desktop/src/renderer/src/components/Markdown.tsx`](../../../desktop/src/renderer/src/components/Markdown.tsx)，其注释声明与 Web 控制台 1:1 对齐。

`renderMarkdown()` 在 Web 侧有 31 个调用点，覆盖聊天气泡、思考/工具步骤、会话历史、分享页、知识库预览、产物缩略图。改动落在渲染入口上，上述所有位置一次覆盖，不为某处单独另开路径。

### 1.2 定界符

| 形态 | 定界符 | 说明 |
| --- | --- | --- |
| 块级 | `$$...$$` | 独占起止行，或同一行内成对闭合（`a $$x$$ b`），都按 display 渲染 |
| 块级 | `\[...\]` | 独占起止行时按块级；出现在行中时按行内公式 |
| 行内 | `$...$` | 单 `$`，按 Pandoc 货币边界规则判定 |
| 行内 | `\(...\)` | LLM 常见输出形态 |

`$$` 的段内成对形态照常按 display 渲染，与主流聊天前端一致；货币防误判由下面单 `$` 的边界规则承担，不靠压制段内 `$$`。`\[...\]` 与 `\(...\)` 同理：独占起止行才走块级，出现在行中一律走行内。任何定界符找不到闭合一侧时退回普通文本（2.2）。

单 `$` 的判定规则，与 [`channel/web/static/js/core/markdown.js`](../../../channel/web/static/js/core/markdown.js) 的 `_matchMath` 一致：

| 规则 | 排除的输入 |
| --- | --- |
| 开 `$` 后必须紧跟非空白字符 | `$ 100` 这类散落符号 |
| 闭 `$` 前必须是非空白字符 | `$x $` |
| 闭 `$` 后不能紧跟 ASCII 数字 | `$100-$200`、`$5-$10` |
| 跨度内不能出现反引号 | `` $x`y$ `` 让代码跨度保持代码 |
| 跨度不能跨行 | 半截公式不会把下一行吞进来 |
| 花括号必须配平 | `$a{b$` 与 `$a}b$` 保持字面 |
| 反斜杠转义不参与定界 | `$a\$b$` 里的 `\$` 不是闭合符 |

这些规则要合起来才拦得住散文里的货币串。其中「闭合失败即放弃整个尝试」是共同前提：扫描在第一个不合法的闭 `$` 处结束，**不跳过它去找更远的 `$`**。否则 `costs $100-$200 today, budget $5 left, so $x$ is fine` 会把从第一个 `$100` 到 `$x` 之间的一整段吞成一个公式，KaTeX 解析失败后画出红色错误。规则集来自 LibreChat 的单 `$` tokenizer（见 [external-librechat-latex]），也是 `@vscode/markdown-it-katex` 文档所述的 Pandoc 约定。

`$$` 与 `\(...\)`、`\[...\]` 不做上述货币判定，只在找不到闭合定界符时退回文本（2.2）。

### 1.3 非目标

- 移动端。它用 `react-native-marked` 把 token 映射为 RN 组件，不产出 HTML，本设计的 renderer 规则无处落脚；需要单独立项。
- 11 个 IM 渠道（飞书、钉钉、企业微信、QQ、Telegram、Slack、Discord、微信系、终端等）。各渠道有各自的 Markdown 子集或纯文本降级，公式在其中保持字面文本，本次不改。
- `\begin{equation}`、`\begin{align}` 等 LaTeX 环境定界符。
- mhchem（`\ce{}`、`\pu{}`）扩展。

环境定界符与 mhchem 都不在 1.2 的定界符表内，出现时按普通文本渲染，本次不为其做识别，也不预留扩展点。

## 2. 核心架构决策

### 2.1 token 层插件，不做 HTML 后处理

为 markdown-it 写一个自定义插件，由三部分组成：

| 组成 | 职责 |
| --- | --- |
| block rule | 定界符独占整行时扫描 `$$...$$` 与 `\[...\]`，产出 `math_block` token |
| inline rule | 扫描行内的 `$...$`、段内成对的 `$$...$$`、`\(...\)` 与行中的 `\[...\]`，产出 `math_inline` token |
| renderer rule | 把上述 token 交给 KaTeX 渲染成 HTML |

选 token 层而不是「先渲染 Markdown，再用正则把公式替换成 KaTeX 输出」，原因有两条，都是真实事故：

1. 代码跨度与围栏必须天然排除。token 层里 `` $x$ `` 写在反引号内已经是 `code_inline`，公式规则根本没机会看到它。HTML 后处理要靠正则识别 `<code>` 边界，`$$` 出现在代码块里的场景（remend 的测试专门覆盖）就会漏。
2. `_`、`*`、`|` 不能被先行消费。若先跑一遍 Markdown 再把 LaTeX 塞进去，`\mathcal{B}_0` 的 `_` 已经被当作斜体配对吃掉，变成 `\mathcal{B}0`，之后永远渲染不出来（见 [external-issue-oscar]）。同理 `|` 在表格里会被当作列分隔符，`$|x|$` 会把整行拆错列。token 层里公式被一次性切出，强调、表格、链接规则都看不到它内部。

Open WebUI 的 marked 扩展、LibreChat 的 micromark 构造、LobeChat 的 remark 顺序都是同一结论（见 [external-openwebui-katex]、[external-lobe-remark]）。

### 2.2 未闭合定界符不产出 math token

tokenizer 只在找到闭合定界符时才产出 token。找不到闭合时返回失败，让该位置退回普通文本。

这直接决定了流式观感：一条消息被切成 delta 逐字到达，`$$\n\frac{a}{b` 这种半截公式在 token 层里不构成公式，就原样显示为源码文本；补齐 `$$` 的那一帧，同一段文本重新解析出 `math_block`，渲染成公式。中间不经过 KaTeX，也就不会出现 `ParseError: Expected '}', got 'EOF'` 那种红字闪烁。

明确否决的两条路线：

- **按 KaTeX 能否解析来决定是否渲染。** 半截公式在 delta 到达过程中会经历 `C_{` → `C_{comp}` → `C_{comp}+` 的反复，可解析/不可解析反复跳变，画面必然闪。社区结论是「按定界符是否闭合判断，而不是按 KaTeX 是否成功」（见 [external-issue-opengent36]）。
- **补全缺失的 `$$`。** 把文本改写成可渲染形态，等于猜模型下一步要写什么。补出来的公式与最终文本不一致，还会在 `$$formula$ → $$formula$$` 这类边界上补成三个 `$`（remend 专门为此写了特判，见 [external-remend]）。本项目既然按定界符闭合判定，就不需要改写文本。

LobeChat 的 `latexGuard`（未闭合时沿用上一帧）同样能避免闪烁，但它引入「上一帧」这一状态，需要跨帧保持 DOM；本项目每次 delta 都整段重渲染（`renderAccumulatedText`），没有「沿用上一帧」的位置，因此选「未闭合即普通文本」这一更简单的形态。

### 2.3 KaTeX 本地 vendored，不走 CDN

选 KaTeX **0.19.1**（2026-10-23 发布，npm 当前 `latest`，MIT，见 [external-katex-npm]）。钉死精确版本，不用 `^` 范围。

理由与落点：

- 桌面端 CSP（[`desktop/src/renderer/index.html`](../../../desktop/src/renderer/index.html)）只允许 `'self'`、`data:`、`blob:` 与回环地址，任意外域 CDN 会被直接拦下。桌面端要渲染公式，资源必须就地可得。
- 桌面的 Vite `publicDir` 直接指向 [`channel/web/static`](../../../desktop/vite.config.ts)，因此 Web 侧放一份 vendored 资源，桌面端自动复用，不需要第二份拷贝。
- 这与 mermaid 走 CDN + SRI 的既有决策（[`channel/web/static/vendor/README.md`](../../../channel/web/static/vendor/README.md)）方向相反，差异是刻意的：mermaid 是可选可视化，离线时退化为代码块可以接受；公式是正文的一部分，退化成源码会毁掉整条回答。另外 mermaid 那套依赖 CORS 与 SRI，桌面端的 CSP 拿不到。

0.18.0 是破坏性版本：CSS class 加前缀（见 [external-katex-changelog]）。实测 0.19.1 的 `katex.min.css` 里，内部结构与布局类已改成 `.katex-base`、`.katex-html`、`.katex-mathml`、`.katex-sizing` 等带前缀的形式，但仍有旧名残留（`.katex .mfrac>span>span`、`.katex .mfrac .frac-line`）。因此本项目自定义样式只针对 `.katex` 容器级选择器（`.msg-content .katex`、`.msg-content .katex-display`），不写 `.mfrac` 这类内部类名——升级时内部名可能再变，容器级选择器不会。

#### vendor 内容与字体取舍

`katex.min.js`（273 KB）、`katex.min.css`（24.8 KB）、`fonts/` 下 20 个字体族的 `woff2`（合计约 254 KB）。CSS 内部用相对路径 `url(fonts/KaTeX_*.woff2|woff|ttf)` 引用三套格式。

两条路线的取舍：

| 方案 | 体积 | 代价 |
| --- | --- | --- |
| 全量落地（woff2 + woff + ttf） | 约 1.05 MB | 原样拷贝，CSS 一字不改，零维护 |
| 只保留 woff2，改写 CSS 中的 `src:` 列表 | 约 254 KB | 需要维护一份被改写的 CSS 副本 |

**选全量落地。** `vendor/README.md` 明确规定「Do not edit them by hand; re-download from the official source if upgrading」。手改 `katex.min.css` 会让「vendored 文件 = 上游发布物」这一不变式失效，升级时需要重新做一遍改写，且升级检查无法用哈希比对。多出的约 800 KB 是 ttf/woff 回退，浏览器只下载需要的格式（`@font-face` 的 `src` 按顺序匹配，命中 woff2 即停），实际网络成本接近 254 KB。

Inter 字体只发 woff2 是另一回事：它的 `@font-face` 是手写的，本来就没有可改写的上游文件。

`vendor/README.md` 增加 KaTeX 条目，登记来源 URL、版本与许可。清单契约见 [`tests/test_web_console_assets.py`](../../../tests/test_web_console_assets.py) 与 [`channel/web/tools/check-load-order.mjs`](../../../channel/web/tools/check-load-order.mjs)：

- 新脚本若作为 `<script>` 引入 `chat.html`，必须被 `_scripts()` 的 `js/` 前缀匹配到；但 KaTeX **不**以 `<script defer src="/assets/js/...">` 引入（见 2.4 的懒加载，运行时注入 `/assets/vendor/katex/katex.min.js`），因此不进入该清单，也不受「每个脚本恰好列一次」「无孤儿文件」约束。
- 新增的 `<link rel="stylesheet" href="/assets/vendor/katex/katex.min.css">` 同样不匹配 `_scripts()`，但必须同时加进 `chat.html` 与 `templates/guest/page.html` 的样式表列表（两处各自维护一份，`test_every_stylesheet_is_listed_and_exists` 只校验 `css/` 前缀，vendor 路径不受它约束）。
- `static/vendor/**` 不加 `?v=` 版本戳（`is_versioned()` 只匹配 `js/` 与 `css/`），KaTeX 资源走 `no-cache` 重校验。升级 KaTeX 时浏览器会重新验证，不会卡在旧字节上。

### 2.4 按需加载

KaTeX 的 JS 不进入首屏，CSS 随页面下发。加载由 renderer rule 触发：

```text
页面加载
  └─ <link> 加载 katex.min.css（24.8 KB，无公式时不触发字体下载）

render math token
  ├─ KaTeX 已就绪 → 同步 katex.renderToString → 返回 HTML
  └─ KaTeX 未就绪 → 返回转义后的源码占位（带标记类）
                    └─ 触发一次懒加载（模块级 Promise 单例）
                       └─ 加载完成后通知「有未渲染的公式」
                          └─ 调用方重渲染该消息
```

CSS 随页面下发而 JS 懒加载，是因为两者的代价结构不同：CSS 只有 24.8 KB 且压缩后更小，而 `@font-face` 的字体在样式**实际匹配到元素之后**才下载，页面里没有公式就没有字体请求；JS 有 273 KB，多数消息不含公式，解析它是纯浪费。

要点：

- **模块级 Promise 单例。** `ensureKatexLoaded()` 注入 `<script src="/assets/vendor/katex/katex.min.js">`，形态与 [`core/markdown.js`](../../../channel/web/static/js/core/markdown.js) 的 `ensureMermaidLoaded()` 一致，只把 CDN URL 换成同源路径、去掉 SRI（同源资源不经跨域，且字节由仓库钉死；若保留 `integrity` 反而让本地调试改文件即失效）。多个公式共享一次加载，失败后清空 memo 允许重试。
- **同步路径。** 已加载时 `katex.renderToString(tex, { displayMode, throwOnError: false, trust: false })` 直接返回字符串，renderer 规则同步产出。不给每帧挂异步。
- **加载完成后的重渲染。** renderer 规则本身没有「重新渲染整条消息」的能力，它只负责把 token 变成字符串。重渲染挂在既有的渲染管线之后：`renderMarkdown()` 返回后，调用方（`chat/send.js` 的 `renderAccumulatedText`、`chat/render.js` 的历史渲染、桌面端 `Markdown.tsx` 的 `useMemo`）在发现 DOM 里存在待渲染占位时，等加载完成后用同一段源文本再渲染一次。
- **与流式 rAF 整段重渲染的衔接。** [`channel/web/static/js/chat/send.js`](../../../channel/web/static/js/chat/send.js) 的 `renderAccumulatedText()` 每个动画帧最多执行一次，每次都 `innerHTML = renderMarkdown(accumulatedText)`。这带来两个性质：第一，加载完成后的「再渲染一次」只需要调用一次 `renderAccumulatedText()`，下一帧的常规渲染也会自然覆盖；第二，**不能**在 renderer 规则里每帧发起加载——`ensureKatexLoaded()` 靠 Promise 单例去重，重复调用只是返回同一个 Promise，不会重复下载。

  「加载完成后重渲染」只在**渲染结果里出现过占位**时才需要登记重渲染回调，避免每帧都挂回调。流式下已完成的公式会随整段重渲染重复走 `renderToString`；本次不做记忆化缓存，公式数量与消息长度在同一量级时，这点开销不构成卡顿来源。

- **桌面端。** `Markdown.tsx` 用动态 `import('katex')` + `import('katex/dist/katex.min.css')`，同样以模块级 Promise 单例去重。加载完成后用 React state 触发一次重渲染（`useMemo` 的依赖里加入一个「KaTeX 版本号」计数）。

### 2.5 安全

内联要点：

- `trust: false`（默认）：拦截 `\href`、`\url`、`\includegraphics`、`\htmlClass`/`\htmlId`/`\htmlStyle`/`\htmlData`。
- `throwOnError: false`：语法错误时 KaTeX 自己产出带 `errorColor` 的 `katex-error` span，不抛异常。
- **非 `ParseError` 异常单独兜底。** `throwOnError` 只抑制 `ParseError`；深层嵌套可能抛 `RangeError`（Stack Overflow），KaTeX 的错误消息可能包含**未转义的 LaTeX 原文**。catch 分支必须把源码经 `escapeHtml` 后输出，绝不把 `err.message` 直接拼进 HTML。
- `html: false` 防线保持不变。KaTeX renderer 输出是本项目渲染管线中**唯一**直接产出受信 HTML 的位置；它接收的是公式源码，不接收外部 HTML。
- **不引入 DOMPurify。** 理由：现状没有 sanitizer，安全依赖 `html: false`；公式路径不会让攻击者注入任意标签，因为 KaTeX 输出由库生成，且 `trust: false` 封住了 `\html*` 系列。引入 sanitizer 反而需要一份宽松白名单（含 MathML 与 inline `style`），维护成本高于收益。KaTeX 官方立场是「建议 sanitize，但需要相当宽松的白名单」，在 `trust: false` 下这条建议的边际价值低于它带来的白名单维护风险。

#### 已知风险：KaTeX 输出与既有后处理的相互作用

这一组后处理只存在于 Web 控制台；桌面端渲染后不跑媒体注入，不需要对应保护，两端在这一层没有可对齐的行为。

`renderMarkdown()` 之后的字符串后处理是 `_rewriteLocalImgSrc` → `injectVideoPlayers` → `injectImagePreviews` →（可选）`injectFileChips`，前三个只在公式跨度**之外**运行。

保护机制是 [`channel/web/static/js/core/markdown.js`](../../../channel/web/static/js/core/markdown.js) 的 `_mapOutsideMath`：它按 `<span class="katex…">`、`math-pending`、`math-error` 三种标记定位公式跨度，用 `<span>`/`</span>` 配对找出跨度终点，把 HTML 切成「公式内」与「公式外」两类片段，注入器只收到后者。定位的是渲染产物而不是源文本，因此对 KaTeX 已渲染的输出、KaTeX 未加载时的占位、以及错误降级三种形态一并生效。

必须这样切开的原因是 `\text{}` 会原样承载散文：`$\text{see https://x/a.png}$` 的可见文本里就有一个 URL，注入器若扫过整段 HTML 会往公式中间塞一个 `<img>`。实测该输入在保护下保持公式完整，公式之外的裸 URL 与真实图片链接仍照常注入。

- `injectVideoPlayers` 与 `injectImagePreviews` 第一段用 `/<a\s+href="(https?:\/\/[^"]+)"[^>]*>[^<]*<\/a>/gi` 匹配，只认 `http(s)://` 开头的 href；KaTeX 在 `trust:false` 下不产出 `<a>`。第二段按 `html.split(/(<[^>]+>)/)` 拆分后只处理文本节点。
- `injectFileChips` 只替换文本节点里的工作区路径，与 KaTeX 输出里的文本无交集。
- `_rewriteLocalImgSrc` 改写 `<img>` 标签本身，KaTeX 不产出 `<img>`，但同受 `_mapOutsideMath` 保护。
- `patchCjkEmphasis` 改的是 `State.prototype.scanDelims`，`fix_greedy_linkify` 改的是 `md.core.ruler` 里 `linkify` 之后的一个 core 规则。两者都作用在 token 流上，公式 token 在 inline rule 阶段已切出，不经过 `scanDelims`；core 规则只看 `link_open`，公式 token 类型不同，不受影响。**注册顺序见 2.7。**
- 表格单元格内的 `|` 与上面的顺序问题不同：它在 block 阶段的表格规则里就被切走，inline rule 还没运行。处理方式见 2.8。

### 2.6 桌面端对齐

同一份插件逻辑移植到 `Markdown.tsx`：

- `desktop/package.json` 增加 `"katex": "0.19.1"` 精确版本依赖（`dependencies`，不是 `devDependencies`）；`@types/katex` 若需要类型，加 `devDependencies`。
- 插件以本地模块形式引入（例如 `desktop/src/renderer/src/lib/mathPlugin.ts`），与 Web 版逻辑逐行一致。
- CSS 通过 `import 'katex/dist/katex.min.css'` 引入，Vite 的 asset 管线会把 `fonts/` 一并输出到 bundle。
- 动态 `import('katex')`，Vite 会为 KaTeX 单独切一个 chunk，首屏不携带 273 KB 的 JS。

两端**允许不同**的：加载机制（Web 是 `<script>` 注入或 vendored 全局，桌面端是动态 import + chunk）与重渲染触发方式（Web 手动调用 `renderAccumulatedText()`，桌面端 React state）。

两端**必须一致**的：定界符集合、单 `$` 货币规则（1.2 的整张规则表）、未闭合定界符退回普通文本的行为、表格单元格内的 `|` 掩码（2.8）、错误降级形态（`throwOnError:false` + catch 后 escapeHtml 源码）。

### 2.7 定界符注册位置

`\(` 与 `\[` 当前会被 markdown-it 的 `escape` 规则吃掉：`inline \(x^2\) here` 渲染成 `(x^2)`，反斜杠消失（已实测）。`escape` 规则在 inline ruler 中位于 `text`、`linkify`、`newline` 之后，`backticks` 之前。数学 inline rule 必须**先于 `escape`** 注册，否则 `\(` 已经被转义成 `(`，公式规则看到的源文本里没有反斜杠。

在 markdown-it 13.0.1 中实测的 inline ruler 顺序：

```text
text, linkify, newline, escape, backticks, strikethrough, emphasis,
link, image, autolink, html_inline, entity
```

`md.inline.ruler.before('escape', 'math_inline', ...)` 即可满足。这条 inline rule 要同时接住四类定界符：`$`、`$$`、`\(`、`\[`。段内成对的 `$$`（`a $$x$$ b`）与行中出现的 `\[...\]` 都走这里，因为 block rule 只在定界符独占整行时才生效（见下），两者不抢同一位置。

block 侧：`$$` 与 `\[` 独占一行时，必须**先于 `table` 与 `paragraph`** 判定，否则 `$$\n|a|b|\n$$` 会被 `table` 规则吃掉（已实测：未注册时产出 `<p>$$</p><table>...`）。在 block ruler 中用 `before('table', 'math_block', ...)`。

block rule 的签名是 `(state, startLine, endLine, silent)`。找闭合行时不得越过 `endLine`：该值由当前容器的终止规则给出，越过它会把正好结束于围栏或引用边界的公式吞出容器。找不到闭合定界符时，**`silent` 为真也必须返回 `false`**。返回 `true` 等于声明「这一段由我消费」，而规则随后没有推进 `state.line`，容器的终止符永远不会触发，整篇渲染卡死（实测：这样写会让一次普通渲染挂起直到超时）。

### 2.8 表格单元格内的公式

表格规则在切列时按 `|` 直接 split，发生在 inline 阶段之前；`before('table')` 的注册顺序只保住独占行的块级定界符，单元格内的行内公式完全不经 inline ruler，注册顺序解决不了。

实测（vendored markdown-it 13.0.1 + `core/markdown.js`，Node vm 直跑）：`| $|x|$ | 1 |` 让该行切成 `<td>$</td><td>x</td>`；行数对不上表头时整表退化为 `<p>`。复现方式与 `tests/test_markdown_text_as_written.py` 一致——按 `chat.html` 的顺序在 vm 里加载 vendored markdown-it 与 `core/markdown.js`，对 `"| $|x|$ | 1 |\n| --- | --- |\n| a | b |\n"` 调 `renderMarkdown`，得到 `<p>| $|x|$ | 1 |<br>…`。代码跨度里的 `|` 同样如此——`| \`a|b\` | 1 |` 在未改动时已经退化成 `<p>`，这是 stock 行为，不是本设计引入的。

解法是在表格规则消费该行之前把公式跨度内**未转义**的 `|` 换成一个私用区字符 U+E000，切列结束后在两个点还原：表格 token 的 `inline` 内容，以及 math token 的源码。识别跨度复用 2.1 的 inline rule 同一套判定（四类定界符、Pandoc 货币边界、未闭合即放弃），因此不会与行内渲染产生两套语义。

`\|` 不需要掩码：表格按未转义的 `|` 切列，`$a\|b$` 本来就能切对，掩码只会多此一举（实测 stock 下该单元格已产出正确的公式）。掩码只补未转义 `|` 这一种情形。

接缝选**包一层 table 规则**，把对 `state.src` 的改写限制在这条规则的一次调用内：

- 进入表格规则时，把掩码只作用于该候选表格占据的行区间（`bMarks[startLine]` 到 `eMarks[min(endLine, lineMax) - 1]`），调用原规则，退出时无条件还原 `state.src`。
- 原规则产出 `inline` token 后，遍历本行区间新增的 token，把掩码换回 `|`。
- `silent` 探测直接透传原规则，不掩码——探测阶段不产出 token，掩码没有收益，还多一次全文扫描。

否决的两种接法：

- **core ruler 在 `block` 之前整篇改写 `state.src`。** 掩码范围扩到全文，围栏与缩进代码里的 `$|x|$` 也会被替换，而这些路径没有还原点，U+E000 会直接出现在消息里（实测泄漏）。只跳过行内代码跨度不足以覆盖围栏。
- **按行做正则 `state.src.replace(...)`。** 掩码是等长替换、不改变换行，但整篇改写仍要求后续所有规则知道掩码存在；包规则把影响限制在表格规则一次调用的生命周期内，退出即还原。

两个已知边界，与 stock 行为一致，不额外处理：

- 跨代码跨度的公式不识别，因此 `` `a|b` `` 这类单元格照旧退化——stock 本来就退化，本设计不把它变好也不变坏。
- 未闭合公式里的 `|` 不掩码（未闭合即放弃识别），该行同 stock 一样按普通段落渲染。

掩码只用于内部传递，渲染输出里不应出现 U+E000；泄漏风险与断言见第 5 节。

### 2.9 暗色主题

核对 `katex.min.css` 现状：全文件只有一处 `color:` 声明，是 `.katex *{-ms-high-contrast-adjust:none!important;border-color:currentColor}`。公式**不烧死颜色**，继承容器 `color`。

结论：不需要主题切换重渲染钩子。公式颜色继承 `.msg-content` 容器的文字色——[`channel/web/static/js/chat/render.js`](../../../channel/web/static/js/chat/render.js) 给机器人气泡的 `text-slate-700 dark:text-slate-200`、给用户气泡的 `text-white` 都落在这个容器上，暗色切换改的是类名而非内联色，公式自动跟随。桌面端同理，`Markdown.tsx` 容器用 `text-content` 类，由 `index.css` 的 `--` 变量驱动。

需要补的只有容器级样式：`display: block` 的块级公式要在窄气泡里可横向滚动（与 `.table-wrap` 的处理一致），以及字号跟随正文（`font-size: inherit`）。这两条写在 `markdown.css` 的 `.msg-content .katex-display` 下，桌面端写在 `index.css` 对应位置。

## 3. 模块边界

```text
┌───────────────────────────────────────────────────┐
│ math plugin（纯函数，无 DOM 依赖）                │
│  ├ block rule   → math_block token（独占整行）    │
│  ├ inline rule  → math_inline token（含段内 $$）  │
│  └ renderer     → 依赖注入的 katex                │
└───────────────────────────────────────────────────┘
              │ 依赖注入一行：katex 对象或 null
              ▼
┌───────────────────────┐    ┌───────────────────────┐
│ Web: createMd()       │    │ Desktop: Markdown.tsx │
│  + 懒加载单例         │    │  + 动态 import 单例   │
│  + 占位重渲染         │    │  + React state 重渲染 │
└───────────────────────┘    └───────────────────────┘
```

插件本身不持有 KaTeX 引用，也不做加载决策：它接受一个「取 KaTeX」的回调。这样可以：

- 两端复用同一份规则代码，只有加载层不同；
- 在 Node 测试里注入一个 stub 的 KaTeX，不依赖浏览器。

`createMd()` 的现有签名不变，只多调用一次 `md.use(mathPlugin, { getKatex: ... })`。

## 4. 否决的方案

| 方案 | 否决原因 |
| --- | --- |
| HTML 产出后用正则替换公式 | `_` 已被强调消费、`|` 已被表格拆列、代码区无法可靠排除（2.1） |
| 按 KaTeX 解析成败判断是否渲染 | 半截公式反复在可解析/不可解析间跳变，必然闪（2.2） |
| 自动补全未闭合的 `$$` | 改写文本会猜错模型意图，且 `$$formula$` 边界要特判（2.2） |
| core ruler 改写整篇 `state.src` 来掩码表格竖线 | 掩码扩到围栏与缩进代码，而这些路径没有还原点，U+E000 泄漏到消息里（2.8 实测） |
| mermaid 式 CDN + SRI | 桌面端 CSP 禁外域，且公式不是可选视觉元素，离线不能退化（2.3） |
| 只发 woff2 + 手改 CSS | 破坏「vendored 文件 = 上游发布物」不变式，升级维护成本高（2.3） |
| 引入 DOMPurify | 现状无 sanitizer；`trust:false` 已封住注入面；白名单需含 MathML 与 inline style，维护成本高于收益（2.5） |
| `markdown-it-katex@2.0.3` | 2016 年停更 |
| `@vscode/markdown-it-katex` | 未闭合 `$$` 会一直吃到输入末尾并照样产出 `math_block`，流式必闪红错（[external-vscode-katex]） |

## 5. 已知风险与验证方式

| 风险 | 影响 | 验证方式 |
| --- | --- | --- |
| `AssetsHandler` 对 `.woff2` 返回 `application/octet-stream`（`mimetypes.guess_type` 在 Python 3.11 实测为 `None`） | 浏览器可能拒绝加载字体，公式显示为回退字体 | 真实启动控制台，浏览器 DevTools Network 面板确认 `.woff2` 响应 200 且 Font 面板识别为 KaTeX 字体族；对比 Inter 现状（同样 octet-stream 却正常显示） |
| vendor 资源无版本戳，走 `no-cache` 重校验 | 升级 KaTeX 后首次访问需重新验证；ETag 命中时 304 | 检查 `Cache-Control` 头与 304 行为；升级时确认 URL 不变但内容更新 |
| `patchCjkEmphasis` / `fix_greedy_linkify` 与数学规则顺序冲突 | 中文紧贴公式时强调判定异常 | 用例：`中文$x^2$中文`、`是**$a$**——`，断言公式 token 与强调 token 都在 |
| `\text{}` 内的 URL 被注入器拼成 `<img>`/`<video>` 塞进公式 | 公式中间出现图片，KaTeX 产物被破坏 | 用例：`$\text{https://x/a.png}$` 断言输出不含 `<img>`/`<video>`；同条消息里公式之外的裸 URL 与 `![x](https://a/b.png)` 仍正常注入（`_mapOutsideMath` 按三种公式 span 标记切分，实测三者皆符合） |
| `_mapOutsideMath` 的 span 配对失手（输出不平衡） | 剩余片段不再注入，图片/视频退化为纯文本 | 用例：公式与图片链接交替出现，断言两者都正常；配对失败时函数保留原文并继续，不抛异常 |
| `\(`、`\[` 被 `escape` 规则先吃掉 | 公式完全失效 | 断言 `\(x^2\)` 产出 `math_inline` token；检查 ruler 注册位置（2.7） |
| `$$` 段落被 `table` 规则先吃 | 含 `|` 的块公式变成表格 | 用例：`$$\n|a|b|\n$$` 断言不出现 `<table>` |
| 单元格内公式的 `\|` 被表格切列 | `\| $|x|$ \| 1 \|` 切成错列，行数与表头不符时整表退化为 `<p>`（stock 已如此，实测） | 用例见 7.2；断言两列且第一列为完整公式 |
| 掩码泄漏（还原点遗漏，U+E000 出现在输出里） | 用户看到不可见或方框字符 | 每条用例断言输出不含 U+E000；覆盖围栏、缩进代码、行内代码、正文公式四类上下文（实测包规则接法下均为零泄漏） |
| 未闭合公式在流式中途 | 出现红色 ParseError | 真实流式问答，中途截图确认无红字；Node 用例断言半截源码原样输出 |
| KaTeX 抛非 `ParseError` | 错误消息含未转义 LaTeX，可能注入 | 用例：构造深层嵌套触发 `RangeError`，断言输出为转义后的源码 |

## 6. 影响面清单

| 文件 | 改动类型 |
| --- | --- |
| `channel/web/static/vendor/katex/**` | 新增（vendored 0.19.1） |
| `channel/web/static/vendor/README.md` | 追加清单条目 |
| `channel/web/static/js/core/markdown.js` | 注册插件、表格掩码包层、懒加载单例、占位重渲染钩子 |
| `channel/web/chat.html` | 加一条 `<link>` 指向 `katex.min.css`；脚本仍由 2.4 的懒加载注入 |
| `channel/web/templates/guest/page.html` | 同上（guest 页维护自己的一份样式表列表） |
| `channel/web/static/css/markdown.css` | 新增 `.katex` 容器级样式 |
| `desktop/package.json` + `package-lock.json` | 新增 `katex@0.19.1` |
| `desktop/src/renderer/src/components/Markdown.tsx` | 注册插件、动态加载 |
| `desktop/src/renderer/src/lib/mathPlugin.ts` | 新增（与 Web 版同逻辑） |
| `desktop/src/renderer/src/index.css` | `.katex` 容器级样式 |

## 7. 测试与验收

### 7.1 真实路径最小验证（验收必须包含）

1. **Node vm 直跑。** 沿用 [`tests/test_markdown_text_as_written.py`](../../../tests/test_markdown_text_as_written.py) 的范式：加载 vendored markdown-it 与 `core/markdown.js`，注入 stub KaTeX，断言公式 token 产出、货币不误判、未闭合退回文本、代码块内 `$` 不渲染、`\(`/`\[` 正常。
2. **真实 Web 控制台对话轮次。** 启动服务，在浏览器里发一条要求输出含 `$$...$$`、`$...$`、货币、代码块内 `$`、行内 `\(...\)`、以及 `$\text{https://…}$` 的回答，确认：
   - 公式渲染成 KaTeX HTML（DevTools 里能看到 `.katex` 元素）；
   - 流式中途不出现红色 ParseError；
   - `$100-$200` 保持字面文本，货币串不被并成一个大公式；
   - 代码块里的 `$$` 保持源码；
   - `\text{}` 里的 URL 不被替换成图片，同一消息里的裸 URL 仍正常注入；
   - 加载字体成功（Font 面板）。
3. **桌面端真实运行。** `npm run dev:hot` 启动，重复上述消息，确认渲染一致、无 CSP 报错、字体加载成功。

静态检查（lint、类型检查、`check-load-order.mjs`、`test_web_console_assets.py`）不能单独作为完成依据。

### 7.2 自动化测试

新增 `tests/test_markdown_katex.py`，沿用 Node vm 范式。关键用例：

| 用例 | 断言 |
| --- | --- |
| `$$E=mc^2$$` | 独占行时产出 display 公式 HTML |
| `a $$x$$ b` | 段内成对也产出 display 公式 HTML |
| `$x^2$` | 产出 inline 公式 HTML |
| `\(x^2\)` | 产出 inline 公式 HTML |
| `\[x^2\]` 独占行 | 产出 display 公式 HTML |
| `see \[a\] here` | 行中形态产出 inline 公式 HTML |
| `price $100-$200 and $5` | 无公式 token，原文字面保留 |
| `costs $100-$200 today, budget $5 left, so $x$ is fine` | 只有一个公式 `x`；前两个 `$` 不配对，整段不被吞成一个跨度 |
| `see $a{b$ here` | 花括号不配平，原文字面保留 |
| `` a $x`y$ b `` | 跨度含反引号，原文字面保留 |
| `a $x\ny$ b` | 跨度不跨行，原文字面保留 |
| `unclosed $x^2` | 无公式 token，原文字面保留 |
| `$$\nE=mc^2`（未闭合） | 无公式 token，原文字面保留 |
| `` `$x$` `` | `<code>$x$</code>`，无公式 |
| ` ```\n$$x$$\n``` ` | 代码块内字面 |
| `$$\n|a|b|\n$$` | 无 `<table>` |
| `a $$|x|$$ b` | display 公式，不拆成表格列 |
| `| $|x|$ | 1 |`（带表头两行） | 切成两列，第一列含完整公式 HTML，不是 `<p>` |
| `| a $$|y|$$ b | 2 |`（带表头两行） | 同上，第二列为 `2` |
| `| $a\|b$ | 1 |`（已转义） | 与 `| $a|b$ |` 输出一致，转义与掩码两条路径不重复处理 |
| 普通表格（无公式） | 输出与未注册掩码规则时逐字节一致 |
| 上述全部用例 | 输出不含 U+E000 |
| `$$\na*b*c_d\n$$` | 无 `<em>`，源码完整 |
| 中文紧贴 `中文$x$中文` | 公式 token 与中文都正确 |
| `$\text{https://x/a.png}$` | 公式完整，输出不含 `<img>`/`<video>` |
| `pic ![x](https://x/b.png) and $a+b$` | 图片正常注入，公式正常渲染，互不干扰 |

静态契约测试：

- `vendor/README.md` 含 KaTeX 0.19.1 条目；
- `desktop/package.json` 的 `katex` 是精确版本；
- `markdown.js` 中 inline rule 注册在 `escape` 之前（README 或测试断言）。

## 8. 实施步骤

| # | 步骤 | 改动文件 |
| --- | --- | --- |
| 1 | 下载 KaTeX 0.19.1，落地 `katex.min.js`、`katex.min.css`、`fonts/` | `channel/web/static/vendor/katex/**` |
| 2 | 登记 vendor 清单 | `channel/web/static/vendor/README.md` |
| 3 | 写数学插件（block/inline/renderer，依赖注入 KaTeX） | `channel/web/static/js/core/markdown.js`（或新文件，见下） |
| 4 | 接入 `createMd()`，注册顺序 `before('escape')` / `before('table')` | 同上 |
| 5 | 包一层 table 规则做单元格 `|` 掩码与还原（2.8） | 同上 |
| 6 | 写懒加载单例 + 占位重渲染钩子 | 同上 |
| 7 | 在 `renderMarkdown()` 之后接上重渲染触发 | `channel/web/static/js/core/markdown.js`、`chat/send.js`、`chat/render.js` |
| 8 | 补容器级样式 | `channel/web/static/css/markdown.css` |
| 9 | 桌面端插件移植 | `desktop/src/renderer/src/lib/mathPlugin.ts` |
| 10 | 桌面端接入 + 动态 import | `desktop/src/renderer/src/components/Markdown.tsx`、`desktop/package.json` |
| 11 | 桌面端样式 | `desktop/src/renderer/src/index.css` |
| 12 | 写测试 | `tests/test_markdown_katex.py` |
| 13 | 跑真实路径验收（Web + 桌面） | 无文件改动 |

步骤 3 的文件放置：若插件逻辑较短（预计 150 行以内），直接写在 `markdown.js`；若需要独立文件 `core/math.js`，必须加进 `chat.html` 与 `templates/guest/page.html` 的 `<script defer>` 列表，并检查 `test_web_console_assets.py` 的「每个脚本恰好列一次」与全局名冲突。**建议写在 `markdown.js` 内部**，避免多一份加载顺序约束。

## 9. 引用

> 本节的链接指向仓库外的调研与上游源码，用于说明设计依据；实现时只引用仓库内的相对路径。

[external-katex-npm]: https://registry.npmjs.org/katex — npm 元数据，0.19.1 为当前 `latest`，MIT
[external-katex-changelog]: https://github.com/KaTeX/KaTeX/blob/main/CHANGELOG.md — 0.18.0 `prefix css classes` 破坏性变更
[external-openwebui-katex]: https://github.com/open-webui/open-webui/blob/main/src/lib/utils/marked/katex-extension.ts — marked 扩展，tokenizer 只在闭合时产出 token
[external-librechat-latex]: https://github.com/danny-avila/LibreChat/blob/main/packages/chat/src/core/markdown/latex.ts — 单 `$` 的 Pandoc 边界规则
[external-lobe-remark]: https://github.com/lobehub/lobe-ui/blob/master/src/hooks/useMarkdown/useMarkdownRemarkPlugins.ts — remarkMath 先于 remarkGfm，避免 `|` 被表格消费
[external-issue-oscar]: https://github.com/OscarBarreraGithub/claude-code-inline-math/issues/1 — `\mathcal{B}_0` 的 `_` 被强调吃掉
[external-issue-opengent36]: https://github.com/samkerrcode/opengent/issues/36 — 未闭合 `$$` 在 markdown-it 系里闪 ParseError
[external-remend]: https://github.com/vercel/streamdown/blob/main/packages/remend/src/katex-handler.ts — 补全 `$$` 的实现与其边界特判
[external-vscode-katex]: https://github.com/microsoft/vscode-markdown-it-katex/blob/main/src/index.ts — 未闭合块照样 `push('math_block')`
