# 鸿蒙打包整合说明：KaTeX 公式渲染

状态：交接说明，不是设计提案。读者是另一个仓库中负责鸿蒙打包与签名流水线的工程/agent。公式渲染的设计依据见 [KaTeX 公式渲染设计](2026-12-01-katex-rendering-design.md) 与 [移动端公式渲染设计](2026-12-01-mobile-katex-rendering-design.md)，本文只写整合与构建。

分支：`KaTeX-Support`，基点 `1437a1f0`（`master`）。本文所有路径相对仓库根。

## 1. 改动清单

按端汇总：

| 端 | 文件 | 改动 |
| --- | --- | --- |
| Web 控制台 | `channel/web/static/js/core/markdown.js` | 新增公式 token 层与 KaTeX 懒加载渲染，约 370 行 |
| Web 控制台 | `channel/web/static/css/markdown.css` | `.katex`、`.katex-display`、`.math-error` 布局规则 |
| Web 控制台 | `channel/web/chat.html`、`channel/web/templates/guest/page.html` | 各加一行 `katex.min.css` 的 `<link>` |
| Web 控制台 | `channel/web/static/vendor/katex/` | 新增 vendor：`katex.min.js`、`katex.min.css`、`LICENSE`、60 个字体文件（0.19.1） |
| Web 控制台 | `channel/web/static/vendor/README.md` | 登记 KaTeX 三个条目 |
| 桌面端 | `desktop/src/renderer/src/lib/mathPlugin.ts` | 新增 markdown-it 公式插件 |
| 桌面端 | `desktop/src/renderer/src/components/Markdown.tsx` | 接插件、KaTeX 按需加载与重渲染 |
| 桌面端 | `desktop/src/renderer/src/index.css` | 公式布局与错误样式 |
| 桌面端 | `desktop/package.json` + `package-lock.json` | 新增 `katex@0.19.1` |
| 移动端 | `mobile/src/utils/mathTokenizer.ts` | 新增解析层：四类定界符、货币边界、表格竖线掩码 |
| 移动端 | `mobile/src/utils/texToSvg.ts` | 新增转换层：MathJax TeX→SVG、ex→px、基线、LRU 缓存 |
| 移动端 | `mobile/src/components/MathSvg.tsx` | 新增显示层：行内基线补偿、display 居中与超宽缩放 |
| 移动端 | `mobile/src/components/Markdown.tsx` | `useMarkdown` 传 tokenizer；`ChatRenderer.code()` 增加 `math-inline`/`math-display` 分支 |
| 移动端 | `mobile/src/utils/markdownText.ts` | 复制/朗读按 TeX 源码读公式 |
| 移动端 | `mobile/__tests__/mathTokenizer.test.ts` | 新增，解析层断言 |
| 移动端 | `mobile/__tests__/mathWebParity.test.ts` | 新增，直接执行 Web 侧 `_matchMath` 做差分 |
| 移动端 | `mobile/__tests__/texToSvg.test.ts` | 新增，转换层与错误降级断言 |
| 移动端 | `mobile/__tests__/markdownText.test.ts` | 追加公式与货币用例 |
| 移动端 | `mobile/package.json` + `package-lock.json` | 只增 `mathjax-full@3.2.2`（精确版本） |
| 测试 | `tests/test_markdown_katex.py` | 新增，Web/桌面公式 token 层的 Python 断言 |
| 文档 | `docs/superpowers/specs/` | 两份设计文档与本说明 |

移动端是这个分支对打包唯一有影响的部分，其余各端不参与 HAP。

### 1.1 依赖面

`mathjax-full@3.2.2` 是纯 JS 包，`mobile/node_modules/mathjax-full` 下没有任何 `.node`、`.so`、`.dll`。它带来的传递依赖也全是 JS：`esm`、`mhchemparser`、`mj-context-menu`、`speech-rule-engine`（及其 `@xmldom/xmldom`、`commander`、`wicked-good-xpath`）。

### 1.2 鸿蒙工程零改动

`mobile/harmony` 相对 `1437a1f0` 零改动：`git diff HEAD -- mobile/harmony` 为空，`git status` 对该目录无输出。具体说：

- 没有新增原生依赖，没有新增或替换 har。`mobile/harmony/oh-package.json5` 与 `1437a1f0` 逐字节相同。
- `@react-native-ohos/react-native-svg@15.13.0` 的 `svg.har` 本来就在 `mobile/harmony/oh-package.json5` 的 dependencies 里；`mobile/harmony/entry/src/main/cpp/CMakeLists.txt` 本来就 `add_subdirectory(... react-native-svg ...)` 并 `target_link_libraries(rnoh_app PUBLIC rnoh_svg)`。SVG 走原生适配，不需要新链接任何东西。
- 构建时 autolink 会重写 `mobile/harmony/oh-package.json5`，脚本跑完与仓库里那份一致，不产生 diff。

## 2. 整合步骤

流水线只需处理 JS 侧，鸿蒙工程配置不动。

### 2.1 从分支取代码

```powershell
cd <repo>\mobile
npm install
npm run bundle:harmony:release
```

`bundle:harmony:release` 把 Hermes bundle 写到 `mobile/harmony/entry/src/main/resources/rawfile/hermes_bundle.hbc`（该文件被 git 忽略，不随分支分发）。发布构建只读这个文件，JS 改了就必须重打，否则装机后是旧界面或白屏。

`npm install` 必须先于鸿蒙构建跑完：`mobile/harmony/hvigor/hvigor-config.json5` 依赖 `mobile/node_modules/@react-native-oh/react-native-harmony-cli/harmony/rnoh-hvigor-plugin-0.82.30.tgz`，缺它 hvigor 起不来。

hvigor 的 `CreateJSBundle` 任务在它认为 bundle 未过期时会打印 `[bundler] skipped`，不会替你重打。显式执行上一条命令是可靠做法。

### 2.2 从 git 合并

分支基于 `1437a1f0`。合并注意点集中在锁文件：

- `mobile/package-lock.json`：不要手解冲突，删除冲突标记后以 `package.json` 为准重装。保留 `mathjax-full` 的精确版本 `3.2.2`，不要放宽成 `^3.2.2`。锁文件里的 `resolved` 指向 `registry.npmmirror.com`，你们用别的源时重新生成即可，`integrity` 值不变。
- `desktop/package-lock.json`：新增 `katex@0.19.1`，`resolved` 与文件其余条目一致指向 `registry.npmjs.org`，同样可重装生成。桌面端不参与 HAP，可以忽略其冲突后再单独处理。
- `channel/web/static/vendor/katex/` 是 60 个字体文件、`LICENSE` 与两个产物文件，二进制合并不会冲突，但注意保持整目录入库；`markdown.css` 引用 `fonts/` 相对路径。
- `mobile/src/components/Markdown.tsx` 的冲突通常来自 `ChatRenderer` 构造函数签名（新增 `math` 参数）与 `useMarkdown` 的 `tokenizer` 选项，按分支版本为准即可，该文件其余改动不涉及鸿蒙配置。

## 3. 构建要点（Windows 短路径流程）

以下命令在本机验证过，环境为 DevEco Studio 26.0.1.450（SDK `C:\HarmonyOS\DevEco Studio\sdk\default`，API 26）、hvigorw 6.26.22、ohpm 26.0.1.220、15.4 GB 内存。

### 3.1 短路径强制

hvigor 对资源目录实施 259 字符上限，超限报 `00306001 Specification length ... 259`。ohpm 的内容寻址目录（`oh_modules/.ohpm/<pkg>@<43 位哈希>`）在 60 字符以上的工程根下必然超限，`subst` 与 junction 都无效，hvigor 会解析成真实路径。把整个 `mobile` 树复制到短根再构建，例如 `D:\hw2\mobile`。

### 3.2 不复制 oh_modules

ohpm 把每个包以 junction 链到 `.ohpm/...`。用 `robocopy /E` 之类的方式复制会把 junction 解引用成实目录，HAR 声明的传递依赖随之丢失——例如 `document-picker` 需要 `mime`，缺失时构建一直走到 ArkTS 才报 `Cannot find module 'mime'`。复制时排除 `oh_modules`，在短根里重建：

```powershell
cd D:\hw2\mobile\harmony
ohpm install --all
```

首次安装约 4 分钟并需要网络。任何缺少 `oh_modules` 的 checkout 在首次构建前都要跑这一步，否则 CMake 对每个链接的 HAR 报 `add_subdirectory ... which is not an existing directory`。

依赖装完后确认 `mobile/harmony/oh_modules/.ohpm/` 下同时存在 `@react-native-ohos+react-native-svg@*` 与 `@rnoh+react-native-openharmony@*`。

### 3.3 原生构建逐 ABI 串行

hvigor 的 `BuildNativeWithNinja` 默认让 arm64-v8a 与 x86_64 并行跑，15.4 GB 机器上 clang 会以 `LLVM ERROR: out of memory` 退出（`ninja: build stopped`）。两个 ABI 的 ninja 必须串行，x86_64 还要降到 `-j 1`：

```powershell
cd D:\hw2\mobile\harmony\entry\.cxx\default\default\release\arm64-v8a
ninja.exe -j 2
cd ..\x86_64
ninja.exe -j 1
```

目录名随构建模式变：`buildMode=release` 用 `release`，默认构建用 `debug`。本机实测的 67.75 MB 产物在 `D:\hw2\mobile\harmony\entry\.cxx\default\default\debug`（且只建了 arm64-v8a），OOM 发生在 `D:\hw` 的 `release` 目录。

两遍都完成后，再跑第 3.4 的 hvigor 命令；hvigor 会接管已产出的对象，`BuildNativeWithNinja` 从并行时的 3 分 20 秒降到 35–41 秒。`ninja.exe` 在 SDK 的 `native/build-tools/cmake/bin/` 下，也可用 `C:\HarmonyOS\DevEco Studio\sdk\default\openharmony\native\build-tools\cmake\bin\ninja.exe`。

只需要真机时，把 `mobile/harmony/entry/build-profile.json5` 的 `abiFilters` 收成 `["arm64-v8a"]` 可省掉整个 x86_64 构建。仓库默认保留两个 ABI（x86_64 供 DevEco 模拟器）。该文件被 git 忽略，改动只影响本机。

### 3.4 hvigor 构建

```powershell
cd D:\hw2\mobile\harmony
node "C:\HarmonyOS\DevEco Studio\tools\node\node.exe" `
  "C:\HarmonyOS\DevEco Studio\tools\hvigor\bin\hvigorw.js" `
  -p module=entry@default -p product=default -p buildMode=release -p requiredDeviceType=phone `
  assembleHap --no-daemon --optimization-strategy memory --max-old-space-size 8192
```

`hvigorw` 与 `ohpm` 都在 PATH 上，也可直接调 `hvigorw.bat` 加同样的参数。成功标志是 `BUILD SUCCESSFUL`，产物在 `entry\build\default\outputs\default\entry-default-unsigned.hap`。

`-p buildMode=release` 决定产物模式，省略时是 debug。本机 67.75 MB 的那次构建省略了该参数（`build.log` 记录 `buildMode: 'Debug'`）；带 `-p buildMode=release` 的成功构建在 `D:\hw` 上验证过，但那是本分支接入公式之前。分支自身的 release 构建未在本机跑过。

构建前确认 Python 3 可用：`mobile/harmony/entry/hvigorfile.ts` 的 `cowKernelPlugin` 会执行 `mobile/kernel/harmony_assets.py` 把内核源码暂存到 `rawfile/cow-kernel`。PATH 上没有 `python` 时该任务直接失败（`Command failed: python ...`），用环境变量 `COW_PYTHON` 指到解释器。

### 3.5 本机实测产物

| 产物 | 路径 | 大小 | 构建模式 | 含 MathJax |
| --- | --- | --- | --- | --- |
| HAP（未接公式） | `D:\hw` | 55,173,379 B（约 52.6 MB） | release，arm64-v8a + x86_64 | 否 |
| HAP（本分支） | `D:\hw2` | 71,038,335 B（约 67.75 MB） | debug，仅 arm64-v8a | 是 |

本分支的 HAP 里 `resources/rawfile/hermes_bundle.hbc` 为 9,441,779 B，未接公式的 release bundle 为 7,289,587 B。两者构建模式不同，增量以实际产物为准；设计文档在 Android release 口径下测得的增量为 1.64 MB。

两个 HAP 都含 `libs/arm64-v8a/librnoh_svg.so`（5,953,440 B / 2,702,672 B）；`libs/x86_64/librnoh_svg.so` 只出现在保留两个 ABI 的 `D:\hw` 产物里。签名步骤是空跑：`SignHap` 在 `No signingConfig found` 之后 1 ms 结束，产物文件名即 `entry-default-unsigned.hap`。

## 4. 已知约束

### 4.1 鸿蒙 SVG 适配缺 polygon/polyline

`@react-native-ohos/react-native-svg@15.13.0` 的原生适配器没有注册 `polygon` 与 `polyline`（在 `mobile/harmony/oh_modules/@react-native-ohos/react-native-svg/src/main/cpp` 的源码里检索不到这两个元素名）。JS 侧的映射是完整的，缺口只在鸿蒙原生层，浏览器预览通不过这条检查。

当前包集下 MathJax 的输出标签全在设计文档记录的 `svg, defs, g, path, rect, line, text, use` 之内，缺口不触发。这构成一条升级义务：扩大 TeX 输入包、升级 MathJax、或改动输出选项后，必须重新扫描输出标签。

核对方式：在 `mobile/` 下把下面的脚本存成 `scan-tags.js`，执行 `node scan-tags.js`。包集与 `mobile/src/utils/texToSvg.ts` 的 `PACKAGES` 必须一致，扩包时同步改这里。

```js
const b = require('path').resolve('node_modules/mathjax-full/js');
const {mathjax} = require(b + '/mathjax.js');
const {TeX} = require(b + '/input/tex.js');
const {SVG} = require(b + '/output/svg.js');
const {liteAdaptor} = require(b + '/adaptors/liteAdaptor.js');
const {RegisterHTMLHandler} = require(b + '/handlers/html.js');

const a = liteAdaptor();
RegisterHTMLHandler(a);
const d = mathjax.document('', {
  InputJax: new TeX({packages: ['base', 'ams', 'mathtools', 'newcommand', 'cases', 'bbox', 'boldsymbol',
    'cancel', 'centernot', 'enclose', 'extpfeil', 'gensymb', 'verb', 'tagformat', 'configmacros', 'noundefined']}),
  OutputJax: new SVG({fontCache: 'local'}),
});

const SAMPLE = ['x^2', '\\frac{a}{b}', '\\sum_{i=1}^{n} i', '\\int_0^1 x\\,dx',
  '\\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}', '\\text{中文}', '\\left(\\frac{1}{2}\\right)'];
const tags = new Set();
for (const tex of SAMPLE) {
  for (const display of [false, true]) {
    for (const m of a.outerHTML(d.convert(tex, {display})).matchAll(/<([a-zA-Z][a-zA-Z0-9]*)[\s>]/g)) {
      tags.add(m[1]);
    }
  }
}
console.log([...tags].sort().join(','));
```

在本机对上述样例跑出的标签集合是 `defs, g, path, rect, svg, text, use`；设计文档记录的完整集合里另有 `line`，它同样在适配清单内。判据只看有没有 `polygon`/`polyline` 及其它清单外元素；出现即阻断发布，需要先给适配器补注册或换输出形态。`mobile/__tests__/texToSvg.test.ts` 目前只断言结构与错误降级，不覆盖标签集，这条只能手查。

### 4.2 签名

华为真机安装要求 AppGallery Connect 下发的 profile 与对应证书。本机只有 `hap-sign-tool.jar` 与 `OpenHarmony.p12`，没有 AGC 配置档，安装报 `code:9568320 no signature file`。签名由你们的流水线覆盖：按 `mobile/README.md` 的做法，从 `mobile/harmony/build-profile.template.json5` 生成 `mobile/harmony/build-profile.json5`（被 git 忽略），填入 `signingConfigs`。流水线侧只需保证 `buildMode=release` 时 `SignHap` 拿到有效配置档。

### 4.3 其他未定论项

设计文档第 6 节列了三项在浏览器上不足以定论的观察：`merror` 的黑底、`\text{中文}` 的字形、`currentColor` 在鸿蒙适配器的处理。它们未在本机验证，装机后按第 5 节清单观察并回报。

## 5. 真机测试点清单

装机后逐项确认，输入照抄：

1. **块级 `$$` 与 `\[`**：`$$\frac{a^2+b^2}{\sqrt{c^2+d^2}}$$` 与独占行的 `\[\int_0^1 f\,dx\]` 居中显示，宽度超过列宽时等比缩小且不出列。
2. **行内基线**：`文字 $x^2$ 文字 $\frac{a}{b}$ 文字 $\sum_{i=1}^{n} i$ 文字 $x$ 文字。` 四段墨迹与相邻文字基线偏差 ≤ 1 px。
3. **货币不误判**：`price $100-$200 today` 与 `$5-$10` 保持字面文本。
4. **代码保持代码**：行内代码 `` `$x$` `` 与围栏代码块里的 `$`、`$$` 都不渲染。
5. **表格**：`| $|x|$ | 1 |` 表头两列完整，公式内的竖线不进列切分。
6. **80 ms 流式**：逐字发送一段含 `$$...$$` 的回复，公式闭合前保持源码文本，闭合后一次成型，不闪、不重挂、不出现红字。
7. **倒置列表滚动高度回流**：12 行以上含 display 公式的会话，向上翻历史时列表不跳、不抖。浏览器已验，真机未验，这条是重点。
8. **坏公式**：`$$\frac{1}{$$` 与 `\ce{H2O}` 显示斜体源码文本，不是黑块。
9. **暗色主题**：公式颜色跟随消息文字，不出现透明或反色。
10. **复制与朗读**：「复制消息」得到的是 TeX 源码（`E=mc^2`），不含 `$$` 定界符。

## 6. 验证状态

| 项 | 状态 | 依据 |
| --- | --- | --- |
| 解析/转换/文本抽取断言 | 通过 | `cd mobile && npx jest __tests__/mathTokenizer.test.ts __tests__/mathWebParity.test.ts __tests__/texToSvg.test.ts __tests__/markdownText.test.ts`，4 套 121 例全过 |
| 与 Web 语义一致 | 通过 | `mathWebParity.test.ts` 直接执行 `channel/web/static/js/core/markdown.js` 的 `_matchMath`，与移动端匹配器同一语料 0 差异 |
| 浏览器真实渲染 | 通过 | 静态长消息、80 ms 流式、逐公式基线、inverted 列表四类页面均挂载正式 `Markdown` 组件（页面本体未随本分支入库） |
| 鸿蒙构建 | 通过（debug） | `D:\hw2` 短路径 debug 构建 `BUILD SUCCESSFUL`，HAP 67.75 MB，`librnoh_svg.so` 链接进 `libs/arm64-v8a`；release 构建只在本分支接入前于 `D:\hw` 验证过（52.6 MB，含 x86_64） |
| 鸿蒙真机运行 | 未验 | 本机无可用签名配置档，安装被 `code:9568320` 挡住 |
| Android 运行 | 未验 | 本机 AVD 是 ARM 镜像，QEMU2 不支持，`adb devices` 无设备 |
| iOS 运行 | 不适用 | Windows 构建机不可行 |

浏览器验收页 `mobile/web/math-*.html` 与 `harness-samples.ts` 不在本分支里（`mobile/web` 当前只有 `index.html`、`index.tsx`、`vite.config.ts`）；上面的浏览器结论来自那轮验收的产物，复现需要在你们的构建机重新挂载这些页面。

`tests/test_markdown_katex.py` 覆盖 Web 与桌面两端的公式 token 层，跑法是在仓库根执行 `python -m pytest tests/test_markdown_katex.py`（需要 pytest）；本机 40 例全过。它不涉及移动端与 HAP。

## 7. 问题回报渠道

发现渲染差异时，回报内容包含三样：输入的原始 markdown（原文，不要转述）、设备与主题、截图或录屏。公式相关的差异先跑 `cd mobile && npx jest __tests__/mathWebParity.test.ts` 与 `npx jest __tests__/mathTokenizer.test.ts`，确认不是两端解析漂移。

`mobile/__tests__/mathWebParity.test.ts` 是两端口径的固化点：它从 Web 源码里抽出 `_matchMath` 直接执行，与移动端匹配器跑同一批语料（含 26 条反斜杠语料与块级 `\[` 的按行闭合）。真机上出现解析层差异时，把该输入补进这份语料，失败会出现在移动端测试里而不是用户截图里。
