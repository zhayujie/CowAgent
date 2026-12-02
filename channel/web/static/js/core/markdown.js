/* markdown-it setup plus image, video and code-block rendering.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Markdown Renderer
// =====================================================================
const FALLBACK_HLJS = {
    getLanguage() { return false; },
    highlight(str) { return { value: escapeHtml(str) }; },
    highlightAuto(str) { return { value: escapeHtml(str) }; },
    highlightElement() {},
};

function getHljs() {
    return window.hljs || FALLBACK_HLJS;
}

// CJK ideographs, kana, Hangul and full/halfwidth forms (BMP only).
const CJK_CHAR_RE = /[\u1100-\u11FF\u2E80-\u303F\u3040-\u33FF\u3400-\u4DBF\u4E00-\u9FFF\uA960-\uA97F\uAC00-\uD7FF\uF900-\uFAFF\uFE10-\uFE19\uFE30-\uFE6F\uFF00-\uFF60\uFFE0-\uFFE6]/;

// CommonMark's flanking rules treat every Unicode punctuation alike, so
// `是**"引号"**——` never opens emphasis: the quote after `**` is punctuation
// while 是 before it is neither punctuation nor space, and the run degrades to
// literal asterisks. Apply the CJK-friendly amendment
// (github.com/tats-u/markdown-cjk-friendly): a `*` run with a CJK neighbour and
// no adjacent whitespace both opens and closes. `_` keeps the stock rules,
// whose intraword behavior depends on the original classification.
function patchCjkEmphasis(md) {
    const State = md.inline && md.inline.State;
    if (!State || !State.prototype.scanDelims || State.prototype._cjkEmphasisPatched) return;
    const utils = md.utils;
    const scanDelims = State.prototype.scanDelims;
    State.prototype.scanDelims = function(start, canSplitWord) {
        const res = scanDelims.call(this, start, canSplitWord);
        if (!canSplitWord) return res;
        const lastCode = start > 0 ? this.src.charCodeAt(start - 1) : 0x20;
        const nextPos = start + res.length;
        const nextCode = nextPos < this.posMax ? this.src.charCodeAt(nextPos) : 0x20;
        if (utils.isWhiteSpace(lastCode) || utils.isWhiteSpace(nextCode)) return res;
        if (!CJK_CHAR_RE.test(String.fromCharCode(lastCode)) &&
            !CJK_CHAR_RE.test(String.fromCharCode(nextCode))) return res;
        res.can_open = true;
        res.can_close = true;
        return res;
    };
    State.prototype._cjkEmphasisPatched = true;
}

// =====================================================================
// Math rendering (KaTeX)
// =====================================================================
// Formulas are cut out at the token layer, never by post-processing the HTML:
// a `_` in `\mathcal{B}_0` would already be pairing as emphasis, and a `|` in a
// table cell already split the row into columns. The plugin here is pure rules
// plus a `getKatex` callback, so the Node tests can inject a stub and the
// desktop port can share the same logic.
//
// A delimiter only becomes a token once its closing half is present. Half of
// a formula arriving in a stream is therefore plain text, not a KaTeX error.
const KATEX_SCRIPT_URL = '/assets/vendor/katex/katex.min.js';

// Sentinel for a `|` inside a formula on a table row. The table rule splits
// cells on unescaped pipes before any inline rule runs, so `$|x|$` would be cut
// into three cells. Masking only the candidate table rows, and only until that
// rule returns, keeps the sentinel out of fenced and indented code, which are
// parsed outside it and have no restore point.
const MATH_PIPE_MASK = String.fromCharCode(0xe000);

let _katexLoadPromise = null;

function ensureKatexLoaded() {
    // Injected on the first formula, so a console with no formulas never
    // parses the 273 KB build. The same-origin copy carries no SRI: its bytes
    // are pinned by the repository, and an integrity hash would only break
    // local edits.
    if (window.katex) return Promise.resolve(window.katex);
    if (_katexLoadPromise) return _katexLoadPromise;
    _katexLoadPromise = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = KATEX_SCRIPT_URL;
        script.async = true;
        script.onload = () => resolve(window.katex);
        script.onerror = () => {
            // Clear the memo so a later render can retry.
            _katexLoadPromise = null;
            reject(new Error('Failed to load KaTeX'));
        };
        document.head.appendChild(script);
    }).then((katex) => {
        _replacePendingMath(katex);
        return katex;
    }, () => {
        // The formula stays a placeholder rather than throwing: the render it
        // would fail is already on screen, and renderMarkdown() runs inside
        // requestAnimationFrame where an unhandled rejection helps nobody.
        return null;
    });
    return _katexLoadPromise;
}

// Formulas rendered before the script arrived carry their source, so they can
// be rendered in place. This covers every renderMarkdown() caller at once,
// including the streaming path, which rewrites the whole bubble each frame.
function _replacePendingMath(katex) {
    document.querySelectorAll('.math-pending').forEach((el) => {
        if (!el.parentNode) return;
        el.outerHTML = _mathHtml(el.dataset.mathSrc || '', el.dataset.mathDisplay === '1',
            el.dataset.mathMarkup || '$', katex);
    });
}

function _mathEscape(str) {
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function _mathUnmask(tex) {
    return tex.indexOf(MATH_PIPE_MASK) === -1 ? tex : tex.split(MATH_PIPE_MASK).join('|');
}

function _mathDelimiters(markup) {
    if (markup === '\\(') return ['\\(', '\\)'];
    if (markup === '\\[') return ['\\[', '\\]'];
    if (markup === '$$') return ['$$', '$$'];
    return ['$', '$'];
}

function _mathHtml(tex, display, markup, katex) {
    tex = _mathUnmask(tex);
    if (!katex) {
        const wrap = _mathDelimiters(markup);
        return '<span class="math-pending' + (display ? ' katex-display' : '') + '"' +
            ' data-math-src="' + _mathEscape(tex) + '"' +
            ' data-math-markup="' + _mathEscape(markup) + '"' +
            ' data-math-display="' + (display ? '1' : '0') + '">' +
            _mathEscape(wrap[0] + tex + wrap[1]) + '</span>';
    }
    try {
        return katex.renderToString(tex, { displayMode: display, throwOnError: false, trust: false });
    } catch (e) {
        // throwOnError only silences ParseError; a RangeError from deep nesting
        // can still escape, and its message may quote the raw LaTeX. Render the
        // source we hold, escaped, never the error text.
        return '<span class="math-error' + (display ? ' katex-display' : '') + '">' +
            _mathEscape(tex) + '</span>';
    }
}

function _isMathSpace(code) {
    return code === 0x20 || code === 0x09 || code === 0x0A || code === 0x0D ||
        code === 0x0B || code === 0x0C;
}

function _isMathDigit(code) {
    return code >= 0x30 && code <= 0x39;
}

// Matches a formula spanning the half-open range [pos, max) and returns its
// source, or null when either delimiter is missing. Shared by the inline rule
// and the table masker so both agree on what a formula is.
function _matchMath(src, pos, max) {
    const code = src.charCodeAt(pos);
    let markup, closer;
    if (code === 0x24) {                     // $
        if (src.charCodeAt(pos + 1) === 0x24) { markup = '$$'; closer = '$$'; }
        else { markup = '$'; closer = '$'; }
    } else if (code === 0x5C) {              // backslash
        const next = src.charCodeAt(pos + 1);
        if (next === 0x28) { markup = '\\('; closer = '\\)'; }
        else if (next === 0x5B) { markup = '\\['; closer = '\\]'; }
        else return null;
    } else {
        return null;
    }
    const bodyStart = pos + markup.length;
    if (bodyStart >= max) return null;
    // Pandoc's currency rule: `$ 100` is a stray symbol, not an opener.
    if (markup === '$' && _isMathSpace(src.charCodeAt(bodyStart))) return null;
    const closerIsBackslash = closer.charCodeAt(0) === 0x5C;
    let braces = 0;
    for (let i = bodyStart; i < max;) {
        if (!closerIsBackslash && src.charCodeAt(i) === 0x5C) { i += 2; continue; }
        if (markup === '$') {
            const code = src.charCodeAt(i);
            if (code === 0x60) return null;               // ` stays code
            if (code === 0x0A || code === 0x0D) return null;   // one line only
            if (code === 0x7B) braces++;
            if (code === 0x7D && --braces < 0) return null;
        }
        if (src.startsWith(closer, i)) {
            if (markup === '$') {
                // The closer must follow text, not a space, not sit inside an
                // open brace, and not start a number: `$100-$200` and `$5` stay
                // literal. A `$` that fails ends the attempt instead of being
                // skipped, so `$50 and $100` can never stretch into one span --
                // the price pair stays text and the scan resumes at the next `$`.
                if (i === bodyStart) return null;
                if (_isMathSpace(src.charCodeAt(i - 1))) return null;
                if (braces !== 0) return null;
                if (i + 1 < max && _isMathDigit(src.charCodeAt(i + 1))) return null;
            }
            return { tex: src.slice(bodyStart, i), end: i + closer.length, markup };
        }
        i++;
    }
    return null;
}

function _mathInlineRule(state, silent) {
    const start = state.pos;
    if (start > 0 && state.src.charCodeAt(start - 1) === 0x5C) return false;
    const match = _matchMath(state.src, start, state.posMax);
    if (!match) return false;
    if (!silent) {
        const token = state.push('math_inline', 'math', 0);
        token.content = match.tex;
        token.markup = match.markup;
        token.meta = { display: match.markup === '$$' };
    }
    state.pos = match.end;
    return true;
}

function _mathLineContent(state, line) {
    return state.src.slice(state.bMarks[line] + state.tShift[line], state.eMarks[line]);
}

// `$$` and `\[` claim a line on their own. This must run before `table`, or
// `$$\n|a|b|\n$$` is eaten by the table rule. A missing closer returns false
// even in silent mode: claiming a block without advancing state.line leaves the
// container terminator unreachable and hangs the whole render.
function _mathBlockRule(state, startLine, endLine, silent) {
    if (state.sCount[startLine] - state.blkIndent >= 4) return false;
    const first = _mathLineContent(state, startLine).trim();
    let markup;
    if (first.slice(0, 2) === '$$') markup = '$$';
    else if (first.slice(0, 2) === '\\[') markup = '\\[';
    else return false;
    const closer = markup === '$$' ? '$$' : '\\]';
    const rest = first.slice(2);

    let tex, nextLine;
    if (rest.length >= 2 && rest.slice(-2) === closer) {
        tex = rest.slice(0, -2);
        nextLine = startLine;
        if (!tex.trim()) return false;
    } else if (rest.trim()) {
        return false;
    } else {
        nextLine = -1;
        for (let line = startLine + 1; line < endLine; line++) {
            if (_mathLineContent(state, line).trim() === closer) { nextLine = line; break; }
        }
        if (nextLine < 0) return false;
        tex = state.getLines(startLine + 1, nextLine, state.blkIndent, false);
    }
    if (silent) return true;

    const token = state.push('math_block', 'math', 0);
    token.content = tex;
    token.markup = markup;
    token.meta = { display: true };
    token.map = [startLine, nextLine + 1];
    state.line = nextLine + 1;
    return true;
}

// Rewrites the `|` of every closed formula on one line to MATH_PIPE_MASK.
// `out` is a character array covering the same line, so offsets are kept.
function _maskMathPipesOnLine(src, from, to, out) {
    for (let pos = from; pos < to;) {
        const match = _matchMath(src, pos, to);
        if (!match) {
            pos++;
            continue;
        }
        const bodyEnd = match.end - (match.markup === '$' ? 1 : 2);
        for (let i = pos + match.markup.length; i < bodyEnd; i++) {
            if (src.charCodeAt(i) !== 0x7C) continue;      // |
            let escapes = 0;
            for (let j = i - 1; j >= from && src.charCodeAt(j) === 0x5C; j--) escapes++;
            if (escapes % 2 === 0) out[i] = MATH_PIPE_MASK;
        }
        pos = match.end;
    }
}

function _maskMathPipes(segment) {
    const out = segment.split('');
    let lineStart = 0;
    for (let i = 0; i <= segment.length; i++) {
        if (i < segment.length && segment.charCodeAt(i) !== 0x0A) continue;
        _maskMathPipesOnLine(segment, lineStart, i, out);
        lineStart = i + 1;
    }
    return out.join('');
}

// Wraps the table rule so the mask lives exactly as long as that one call: the
// source is rewritten on entry, restored on exit, and the tokens it produced
// get their pipes back before the inline pass ever reads them.
function _maskMathPipesInTables(md) {
    const ruler = md.block.ruler;
    const tableRule = (ruler.__rules__ || []).find((rule) => rule.name === 'table');
    if (!tableRule) return;
    const original = tableRule.fn;
    ruler.at('table', function(state, startLine, endLine, silent) {
        // The silent probe produces no tokens, so masking it buys nothing.
        if (silent) return original(state, startLine, endLine, silent);
        const limit = Math.min(endLine, state.lineMax);
        let lastLine = startLine;
        for (let line = startLine + 1; line < limit; line++) {
            if (state.isEmpty(line)) break;
            lastLine = line;
        }
        const from = state.bMarks[startLine];
        const to = state.eMarks[lastLine];
        const segment = state.src.slice(from, to);
        if (segment.indexOf('|') === -1 ||
            (segment.indexOf('$') === -1 && segment.indexOf('\\') === -1)) {
            return original(state, startLine, endLine, silent);
        }
        const masked = _maskMathPipes(segment);
        if (masked === segment) return original(state, startLine, endLine, silent);
        const source = state.src;
        const before = state.tokens.length;
        state.src = source.slice(0, from) + masked + source.slice(to);
        try {
            return original(state, startLine, endLine, silent);
        } finally {
            state.src = source;
            for (let i = before; i < state.tokens.length; i++) {
                const token = state.tokens[i];
                if (typeof token.content === 'string' && token.content.indexOf(MATH_PIPE_MASK) !== -1) {
                    token.content = _mathUnmask(token.content);
                }
            }
        }
    }, { alt: tableRule.alt || [] });
}

function mathPlugin(md, options) {
    const getKatex = (options && options.getKatex) || (() => null);
    // Before `escape`, which would otherwise consume the backslash of `\(`.
    md.inline.ruler.before('escape', 'math_inline', _mathInlineRule);
    // Before `table`, which would otherwise take a `$$` block containing `|`.
    md.block.ruler.before('table', 'math_block', _mathBlockRule,
        { alt: ['paragraph', 'reference'] });
    md.renderer.rules.math_inline = (tokens, idx) =>
        _mathHtml(tokens[idx].content, !!(tokens[idx].meta && tokens[idx].meta.display),
            tokens[idx].markup, getKatex());
    md.renderer.rules.math_block = (tokens, idx) =>
        _mathHtml(tokens[idx].content, true, tokens[idx].markup, getKatex());
    _maskMathPipesInTables(md);
}

function createMd() {
    const hljsLib = getHljs();
    const mdFactory = window.markdownit;
    if (typeof mdFactory !== 'function') {
        return {
            render(text) {
                return `<p>${escapeHtml(text || '')}</p>`;
            }
        };
    }
    // typographer stays off: it rewrites the text itself, turning `(c)` into ©,
    // `cd ..` into `cd …` and straight quotes into curly ones.
    const md = mdFactory({
        html: false, breaks: true, linkify: true, typographer: false,
        highlight: function(str, lang) {
            if (lang && hljsLib.getLanguage(lang)) {
                try { return hljsLib.highlight(str, { language: lang }).value; } catch (_) {}
            }
            return hljsLib.highlightAuto(str).value;
        }
    });
    patchCjkEmphasis(md);
    md.use(mathPlugin, { getKatex: () => window.katex || null });
    // Fix greedy linkify: markdown-it's linkify swallows markdown emphasis (*)
    // and CJK full-width punctuation glued to a URL (common in LLM output like
    // "**https://x**，中文"), turning the whole tail into one broken link. Cut
    // the URL at the first such char and spill the remainder back as text.
    var GREEDY_LINK_CUT = /[*\u3000-\u303F\uFF00-\uFFEF]/;
    md.core.ruler.after('linkify', 'fix_greedy_linkify', function(state) {
        for (var b = 0; b < state.tokens.length; b++) {
            var blk = state.tokens[b];
            if (blk.type !== 'inline' || !blk.children) continue;
            var ch = blk.children;
            for (var i = 0; i < ch.length; i++) {
                var open = ch[i];
                if (open.type !== 'link_open' || open.markup !== 'linkify') continue;
                var textTok = ch[i + 1], close = ch[i + 2];
                if (!textTok || textTok.type !== 'text' || !close || close.type !== 'link_close') continue;
                var idx = textTok.content.search(GREEDY_LINK_CUT);
                if (idx < 0) continue;
                var keep = textTok.content.slice(0, idx);
                var spill = textTok.content.slice(idx);
                textTok.content = keep;
                open.attrSet('href', keep);
                var spillTok = new state.Token('text', '', 0);
                spillTok.content = spill;
                ch.splice(i + 3, 0, spillTok);
            }
        }
    });
    const defaultLinkOpen = md.renderer.rules.link_open || function(tokens, idx, options, env, self) {
        return self.renderToken(tokens, idx, options);
    };
    md.renderer.rules.link_open = function(tokens, idx, options, env, self) {
        const token = tokens[idx];
        // A workspace-relative href would resolve against the console URL and
        // 404 in a new tab. Tag it instead so the click handler in
        // workspace.js opens it in the preview panel.
        const href = token.attrGet('href') || '';
        const wsPath = typeof wsWorkspaceHref === 'function' ? wsWorkspaceHref(href) : null;
        const taskRef = /^#task-(\d+)$/.exec(href);
        if (taskRef) {
            // A background task, opened in place by the handler in task-detail.js.
            token.attrPush(['data-task-id', taskRef[1]]);
            token.attrJoin('class', 'task-link');
        } else if (wsPath) {
            token.attrPush(['data-ws-path', wsPath]);
            token.attrJoin('class', 'ws-link');
        } else {
            token.attrPush(['target', '_blank']);
            token.attrPush(['rel', 'noopener noreferrer']);
        }
        return defaultLinkOpen(tokens, idx, options, env, self);
    };
    // A table can't shrink below its columns' minimum content width, so a wide
    // comparison table would run past the bubble. Wrap it in a scroller: it
    // still fills the bubble when it fits and scrolls sideways when it doesn't.
    const defaultTableOpen = md.renderer.rules.table_open || function(tokens, idx, options, env, self) {
        return self.renderToken(tokens, idx, options);
    };
    const defaultTableClose = md.renderer.rules.table_close || function(tokens, idx, options, env, self) {
        return self.renderToken(tokens, idx, options);
    };
    md.renderer.rules.table_open = function(tokens, idx, options, env, self) {
        return '<div class="table-wrap">' + defaultTableOpen(tokens, idx, options, env, self);
    };
    md.renderer.rules.table_close = function(tokens, idx, options, env, self) {
        return defaultTableClose(tokens, idx, options, env, self) + '</div>';
    };
    // A ```mermaid fence stays a code block with a [Code|Preview] switch;
    // mermaid itself is only downloaded when the user clicks Preview.
    const defaultFence = md.renderer.rules.fence;
    md.renderer.rules.fence = function(tokens, idx, options, env, self) {
        const token = tokens[idx];
        const lang = (token.info || '').trim().split(/\s+/)[0].toLowerCase();
        if (lang !== 'mermaid') {
            return defaultFence
                ? defaultFence(tokens, idx, options, env, self)
                : self.renderToken(tokens, idx, options);
        }
        // The source stays in a real <pre><code> so the usual code-block
        // header (with its copy button) still wraps it, and so the diagram
        // can be re-rendered from source on a theme switch.
        return '<div class="mermaid-block" data-mermaid="idle" data-mermaid-mode="code">' +
            '<pre><code class="language-mermaid">' + escapeHtml(token.content) + '</code></pre>' +
            '</div>';
    };
    return md;
}

const md = createMd();

const VIDEO_EXT_RE = /\.(?:mp4|webm|mov|avi|mkv)$/i;  // tested against URL without query string
const IMAGE_EXT_RE = /\.(?:jpg|jpeg|png|gif|webp|bmp|svg)$/i;  // tested against URL without query string

// Windows absolute path (D:\x.png / D:/x.png).
const WIN_ABS_PATH_RE = /^[A-Za-z]:[\\/]/;

function _toWebUrl(url) {
    if ((/^\/[A-Za-z]/.test(url) || WIN_ABS_PATH_RE.test(url)) && !url.startsWith('/api/')) {
        return '/api/file?path=' + encodeURIComponent(url);
    }
    if (/^file:\/\/\//i.test(url)) {
        // file:///home/x → /home/x, but file:///D:/x stays drive-relative.
        const p = url.replace(/^file:\/\/\//i, '');
        return '/api/file?path=' + encodeURIComponent(WIN_ABS_PATH_RE.test(p) ? p : '/' + p);
    }
    return url;
}

function _buildVideoHtml(url) {
    const webUrl = _toWebUrl(url);
    const fileName = url.split('/').pop().split('?')[0];
    return `<div style="margin:10px 0;">` +
        `<video controls preload="metadata" ` +
        `style="max-width:100%;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,0.15);display:block;">` +
        `<source src="${webUrl}"></video>` +
        `<a href="${webUrl}" target="_blank" ` +
        `style="display:inline-flex;align-items:center;gap:4px;margin-top:4px;font-size:12px;color:#8b8fa8;text-decoration:none;">` +
        `<i class="fas fa-download"></i> ${escapeHtml(fileName)}</a></div>`;
}

function _openImageLightbox(src) {
    let overlay = document.getElementById('cow-lightbox');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'cow-lightbox';
        overlay.style.cssText = 'position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,0.85);display:flex;align-items:center;justify-content:center;cursor:zoom-out;opacity:0;transition:opacity .2s';
        overlay.onclick = () => { overlay.style.opacity = '0'; setTimeout(() => overlay.style.display = 'none', 200); };
        const img = document.createElement('img');
        img.id = 'cow-lightbox-img';
        img.style.cssText = 'max-width:92vw;max-height:92vh;border-radius:8px;box-shadow:0 4px 24px rgba(0,0,0,0.5);object-fit:contain;';
        img.onclick = (e) => e.stopPropagation();
        overlay.appendChild(img);
        document.body.appendChild(overlay);
    }
    overlay.querySelector('#cow-lightbox-img').src = src;
    overlay.style.display = 'flex';
    requestAnimationFrame(() => overlay.style.opacity = '1');
}

// Swap a broken image for a one-line note naming the file, instead of the
// browser's broken-image icon plus alt text.
function _onImageLoadError(img) {
    if (!img || !img.parentNode) return;
    let name = '';
    try {
        const u = new URL(img.src, window.location.href);
        name = (u.searchParams.get('path') || u.pathname).split(/[\\/]/).pop();
    } catch (_) {}
    const note = document.createElement('div');
    note.style.cssText = 'display:inline-flex;align-items:center;gap:6px;margin:6px 0;padding:6px 10px;' +
        'border-radius:8px;font-size:12px;color:#94a3b8;background:rgba(148,163,184,0.12);';
    note.innerHTML = `<i class="fas fa-image"></i><span></span>`;
    note.querySelector('span').textContent = name
        ? `${t('image_unavailable')}: ${name}`
        : t('image_unavailable');
    img.parentNode.replaceChild(note, img);
}

function _buildImageHtml(url) {
    const webUrl = _toWebUrl(url);
    const safeUrl = webUrl.replace(/"/g, '&quot;');
    return `<div style="margin:10px 0;">` +
        `<img src="${safeUrl}" alt="image" loading="lazy" ` +
        `onerror="_onImageLoadError(this)" ` +
        `onclick="_openImageLightbox(this.src)" ` +
        `style="max-width:520px;width:100%;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,0.15);display:block;cursor:zoom-in;">` +
        `</div>`;
}

function injectVideoPlayers(html) {
    // Step 1: replace markdown-it anchor tags whose href points to a video file.
    const step1 = html.replace(
        /<a\s+href="(https?:\/\/[^"]+)"[^>]*>[^<]*<\/a>/gi,
        (match, url) => VIDEO_EXT_RE.test(url.split('?')[0]) ? _buildVideoHtml(url) : match
    );
    // Step 2: replace any remaining bare video URLs in text nodes (not inside HTML tags).
    // Split on HTML tags to avoid touching src/href attributes already in markup.
    return step1.split(/(<[^>]+>)/).map((chunk, idx) => {
        // Even indices are text nodes; odd indices are HTML tags — leave them untouched.
        if (idx % 2 !== 0) return chunk;
        return chunk.replace(/https?:\/\/\S+/gi, (url) => {
            const bare = url.replace(/[),.\s]+$/, '');  // strip trailing punctuation
            return VIDEO_EXT_RE.test(bare.split('?')[0]) ? _buildVideoHtml(bare) : url;
        });
    }).join('');
}

// Convert image URLs into inline <img> previews. Mirrors injectVideoPlayers but for images.
// Handles three cases produced by markdown-it:
//   1. <a href="...image.jpg">...</a>  (bare URL or autolink that linkify turned into an anchor)
//   2. <img src="...">                  (markdown image syntax) — leave as-is, but normalize style
//   3. raw URL still present in a text node                    — only as a safety net
function injectImagePreviews(html) {
    // Step 1: anchor whose href points to an image file -> replace with <img> preview.
    const step1 = html.replace(
        /<a\s+href="(https?:\/\/[^"]+)"[^>]*>[^<]*<\/a>/gi,
        (match, url) => IMAGE_EXT_RE.test(url.split('?')[0]) ? _buildImageHtml(url) : match
    );
    // Step 2: bare image URLs left in text nodes (rare — markdown-it's linkify usually catches them).
    return step1.split(/(<[^>]+>)/).map((chunk, idx) => {
        if (idx % 2 !== 0) return chunk;
        return chunk.replace(/https?:\/\/\S+/gi, (url) => {
            const bare = url.replace(/[),.\s]+$/, '');
            return IMAGE_EXT_RE.test(bare.split('?')[0]) ? _buildImageHtml(bare) : url;
        });
    }).join('');
}

function _rewriteLocalImgSrc(html) {
    return html.replace(/<img\s([^>]*?)src="([^"]+)"([^>]*?)>/gi, (match, pre, src, post) => {
        const webSrc = _toWebUrl(src);
        const safeSrc = webSrc.replace(/"/g, '&quot;');
        const hasClick = /onclick/i.test(pre + post);
        const clickAttr = hasClick ? '' : ` onclick="_openImageLightbox(this.src)" style="cursor:zoom-in;"`;
        return `<img ${pre}src="${safeSrc}"${post}${clickAttr}>`;
    });
}

// The media injectors below turn bare URLs in text nodes into <img>/<video>.
// KaTeX's output is trusted HTML, and both it and the pending placeholder carry
// the formula source as text, so `\text{see https://x/a.png}` would otherwise
// have an image spliced into the middle of the formula. Run those passes only
// on the stretches between math spans.
function _mapOutsideMath(html, transform) {
    const marker = /<span class="(?:katex|math-pending|math-error)/g;
    let out = '';
    let cursor = 0;
    for (;;) {
        marker.lastIndex = cursor;
        const found = marker.exec(html);
        if (!found) break;
        const start = found.index;
        let depth = 0;
        let pos = start;
        let end = -1;
        while (pos < html.length) {
            const open = html.indexOf('<span', pos);
            const close = html.indexOf('</span>', pos);
            if (close < 0) break;
            if (open >= 0 && open < close) {
                depth++;
                pos = open + 5;
            } else {
                depth--;
                pos = close + 7;
                if (depth === 0) { end = pos; break; }
            }
        }
        if (end < 0) break;      // unbalanced: leave the rest alone
        out += transform(html.slice(cursor, start)) + html.slice(start, end);
        cursor = end;
    }
    return out + transform(html.slice(cursor));
}

function renderMarkdown(text) {
    try {
        const html = _mapOutsideMath(md.render(text), (segment) => {
            let out = _rewriteLocalImgSrc(segment);
            // Order matters: video first (more specific), then image.
            out = injectImagePreviews(injectVideoPlayers(out));
            // Fallback for files the agent only mentions by path (workspace.js).
            if (typeof injectFileChips === 'function') out = injectFileChips(out);
            return out;
        });
        // A formula rendered before KaTeX arrived is a placeholder holding its
        // source; start the one-shot load so the next render, or the in-place
        // swap once it resolves, shows the formula.
        if (html.indexOf('math-pending') !== -1 && !window.katex) ensureKatexLoaded();
        // Note: Code block headers are added via DOM manipulation after insertion
        // See addCodeBlockHeadersToElement()
        return html;
    }
    catch (e) { return text.replace(/\n/g, '<br>'); }
}

function _addCodeBlockHeaders(container) {
    // Add header with language label and copy button to each <pre> block using DOM manipulation
    const preBlocks = container.querySelectorAll('pre');
    preBlocks.forEach(pre => {
        if (pre.parentElement && pre.parentElement.classList.contains('code-block-wrapper')) return;
        
        const codeEl = pre.querySelector('code');
        if (!codeEl) return;
        
        const langClass = Array.from(codeEl.classList).find(c => c.startsWith('language-'));
        const language = langClass ? langClass.replace('language-', '') : '';
        // Hide label for unknown/empty languages (e.g. language-undefined)
        const showLang = language && language !== 'undefined' && language !== 'code';
        const langLabel = showLang ? language.charAt(0).toUpperCase() + language.slice(1) : '';
        
        const wrapper = document.createElement('div');
        wrapper.className = 'code-block-wrapper';
        
        const header = document.createElement('div');
        header.className = 'code-block-header';
        header.innerHTML = `
            <span class="code-block-lang">${langLabel}</span>
            <button class="code-copy-btn" title="Copy code">
                <i class="fas fa-copy"></i>
            </button>
        `;
        
        pre.parentNode.insertBefore(wrapper, pre);
        wrapper.appendChild(header);
        wrapper.appendChild(pre);
    });
}

// =====================================================================
// Mermaid Diagrams
// =====================================================================
// mermaid is fetched at runtime instead of being vendored in-tree (review
// decision on #3221): a version-pinned jsdelivr URL, verified by a
// subresource integrity hash so a tampered or silently-changed CDN build
// never runs in the console. The matching hash is registered in
// static/vendor/README.md. Consoles without internet access never load it
// and simply keep plain code blocks.
const MERMAID_CDN_URL = 'https://cdn.jsdelivr.net/npm/mermaid@11.17.2/dist/mermaid.min.js';
const MERMAID_SRI_HASH = 'sha384-EOXBFmc3gx5mb+vn0vPvvGqACToJD24hhacX5Yx+8NUUQrHIle/Qi5Bg9o3zKwW2';

let _mermaidLoadPromise = null;

function ensureMermaidLoaded() {
    // Injected only on the first Preview click, so page loads never fetch the
    // ~3.5MB build. The integrity hash pins mermaid@11.17.2; SRI needs CORS.
    if (window.mermaid) return Promise.resolve(window.mermaid);
    if (_mermaidLoadPromise) return _mermaidLoadPromise;
    _mermaidLoadPromise = new Promise((resolve, reject) => {
        const script = document.createElement('script');
        script.src = MERMAID_CDN_URL;
        script.integrity = MERMAID_SRI_HASH;
        script.crossOrigin = 'anonymous';
        script.async = true;
        script.onload = () => resolve(window.mermaid);
        script.onerror = () => {
            // Clear the memo so the next Preview click can retry.
            _mermaidLoadPromise = null;
            reject(new Error('Failed to load mermaid'));
        };
        document.head.appendChild(script);
    });
    return _mermaidLoadPromise;
}

function _mermaidThemeName() {
    // theme.js toggles the `dark` class on <html>; mermaid's built-in themes
    // are named 'default' (light) and 'dark'.
    return document.documentElement.classList.contains('dark') ? 'dark' : 'default';
}

let _mermaidSeq = 0;

function _renderMermaidBlock(mermaid, block) {
    const pre = block.querySelector('pre');
    const codeEl = pre && pre.querySelector('code');
    const source = codeEl ? codeEl.textContent : '';
    const theme = _mermaidThemeName();
    const id = 'mermaid-svg-' + (++_mermaidSeq);  // render() needs a fresh id per call
    mermaid.initialize({
        startOnLoad: false,
        // Message content is untrusted agent output: 'strict' disables HTML
        // labels and click callbacks so a diagram cannot run script or call out.
        securityLevel: 'strict',
        theme: theme,
        // Parse failures must reject quietly; without this mermaid paints its
        // own error graphic into the page.
        suppressErrorRendering: true,
    });
    mermaid.render(id, source).then(({ svg }) => {
        // The node may have been replaced while a newer chunk streamed in,
        // or re-marked pending by a theme switch; a stale SVG must not land.
        if (!block.isConnected || block.dataset.mermaid !== 'rendering') return;
        if (_mermaidThemeName() !== theme) {
            block.dataset.mermaid = 'pending';
            _loadAndRenderMermaid([block]);
            return;
        }
        const figure = document.createElement('div');
        figure.className = 'mermaid-figure';
        figure.innerHTML = svg;
        // The source <pre> stays: code view and theme re-renders read it.
        pre.parentNode.insertBefore(figure, pre);
        block.dataset.mermaid = 'done';
        _syncMermaidToolbar(block);
        const savedZoom = parseFloat(block.dataset.mermaidZoomLevel || '1');
        if (savedZoom !== 1) _setMermaidZoom(block, savedZoom);
    }).catch(() => {
        if (block.dataset.mermaid === 'rendering') _markMermaidInvalid(block);
    });
}

function _markMermaidInvalid(block) {
    // Invalid syntax or a failed CDN load: fall back to the code view.
    if (!block.isConnected) return;
    block.dataset.mermaid = 'invalid';
    block.dataset.mermaidMode = 'code';
    _syncMermaidToolbar(block);
}

function _loadAndRenderMermaid(blocks) {
    ensureMermaidLoaded().then((mermaid) => {
        blocks.forEach(block => {
            // Skip nodes a re-render swapped out while the script was loading.
            if (!block.isConnected || block.dataset.mermaid !== 'pending') return;
            block.dataset.mermaid = 'rendering';
            _renderMermaidBlock(mermaid, block);
        });
    }).catch(() => blocks.forEach(_markMermaidInvalid));
}

function _previewMermaidBlock(block) {
    block.dataset.mermaidMode = 'chart';
    const state = block.dataset.mermaid;
    if (state === 'idle' || state === 'invalid') block.dataset.mermaid = 'pending';
    _syncMermaidToolbar(block);
    if (block.dataset.mermaid === 'pending') _loadAndRenderMermaid([block]);
}

// ---------------------------------------------------------------------
// Mermaid Diagram View: [Code|Preview] switch, zoom, fullscreen
//
// Code is the default view. Zoom and fullscreen only show once a diagram
// has rendered in preview.
// ---------------------------------------------------------------------
const MERMAID_ZOOM_MIN = 0.4;
const MERMAID_ZOOM_MAX = 3;

function _installMermaidToolbar(block) {
    const header = block.querySelector('.code-block-header');
    if (!header || header.querySelector('.mermaid-toolbar')) return;
    const toolbar = document.createElement('div');
    toolbar.className = 'mermaid-toolbar';
    toolbar.innerHTML =
        '<button class="mermaid-mode-btn" data-mermaid-view="code">' + t('mermaid_code') + '</button>' +
        '<button class="mermaid-mode-btn" data-mermaid-view="chart">' +
            '<i class="fas fa-spinner fa-spin mermaid-spinner"></i>' + t('mermaid_preview') + '</button>' +
        '<span class="mermaid-chart-tools">' +
            '<button class="mermaid-tool-btn" data-mermaid-zoom="in" title="Zoom in">' +
                '<i class="fas fa-magnifying-glass-plus"></i></button>' +
            '<button class="mermaid-tool-btn" data-mermaid-zoom="out" title="Zoom out">' +
                '<i class="fas fa-magnifying-glass-minus"></i></button>' +
            '<button class="mermaid-tool-btn" data-mermaid-zoom="reset" title="Reset zoom">' +
                '<i class="fas fa-arrows-rotate"></i></button>' +
            '<button class="mermaid-tool-btn mermaid-fullscreen-btn" title="Fullscreen">' +
                '<i class="fas fa-expand"></i></button>' +
        '</span>';
    header.insertBefore(toolbar, header.querySelector('.code-copy-btn'));
    toolbar.addEventListener('click', (e) => {
        const modeBtn = e.target.closest('[data-mermaid-view]');
        if (modeBtn) {
            if (modeBtn.dataset.mermaidView === 'chart') {
                _previewMermaidBlock(block);
            } else {
                block.dataset.mermaidMode = 'code';
                _syncMermaidToolbar(block);
            }
            return;
        }
        const zoomBtn = e.target.closest('[data-mermaid-zoom]');
        if (zoomBtn) {
            const current = parseFloat(block.dataset.mermaidZoomLevel || '1');
            const action = zoomBtn.dataset.mermaidZoom;
            _setMermaidZoom(block, action === 'in' ? current * 1.25
                : action === 'out' ? current / 1.25 : 1);
            return;
        }
        if (e.target.closest('.mermaid-fullscreen-btn')) _toggleMermaidFullscreen(block);
    });
    _syncMermaidToolbar(block);
}

function _syncMermaidToolbar(block) {
    const mode = block.dataset.mermaidMode || 'code';
    const state = block.dataset.mermaid;
    block.querySelectorAll('.mermaid-mode-btn').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.mermaidView === mode);
    });
    const preview = block.querySelector('.mermaid-mode-btn[data-mermaid-view="chart"]');
    if (!preview) return;
    preview.classList.toggle('loading', state === 'pending' || state === 'rendering');
    preview.classList.toggle('failed', state === 'invalid');
    preview.title = state === 'invalid' ? t('mermaid_preview_failed') : '';
}

// Zoom resizes the SVG by width (percent), not transform: the figure keeps
// its overflow-x scroller, so an oversized diagram scrolls instead of
// overflowing the bubble. The level lives on data-mermaid-zoom-level (not
// data-mermaid-zoom, which names the buttons — a matching attribute on the
// block would swallow the fullscreen button's closest() lookup).
function _setMermaidZoom(block, zoom) {
    zoom = Math.min(MERMAID_ZOOM_MAX, Math.max(MERMAID_ZOOM_MIN, zoom));
    block.dataset.mermaidZoomLevel = String(zoom);
    const svg = block.querySelector('.mermaid-figure svg');
    if (!svg) return;
    svg.style.width = (zoom * 100) + '%';
    svg.style.maxWidth = zoom > 1 ? 'none' : '';
}

function _toggleMermaidFullscreen(block) {
    const wrapper = block.querySelector('.code-block-wrapper');
    if (!wrapper) return;
    if (block.classList.contains('mermaid-fullscreen')) {
        block.classList.remove('mermaid-fullscreen');
        return;
    }
    if (document.fullscreenElement) {
        if (document.exitFullscreen) document.exitFullscreen();
        return;
    }
    if (wrapper.requestFullscreen) {
        wrapper.requestFullscreen().catch(() => _toggleMermaidFallbackFullscreen(block));
    } else {
        _toggleMermaidFallbackFullscreen(block);
    }
}

// Browsers without the Fullscreen API (or where it is refused): a fixed,
// full-viewport class on the block is the poor man's fullscreen. Esc or the
// same button leaves it, mirroring native behavior.
let _mermaidEscBound = false;

function _toggleMermaidFallbackFullscreen(block) {
    block.classList.toggle('mermaid-fullscreen');
    if (!block.classList.contains('mermaid-fullscreen') || _mermaidEscBound) return;
    _mermaidEscBound = true;
    document.addEventListener('keydown', (e) => {
        if (e.key !== 'Escape') return;
        document.querySelectorAll('.mermaid-block.mermaid-fullscreen')
            .forEach(el => el.classList.remove('mermaid-fullscreen'));
    });
}

// The button icon must track reality even when the user leaves fullscreen
// with Esc (the browser exits without telling the toolbar).
function _syncMermaidFullscreenIcons() {
    const active = !!document.fullscreenElement;
    document.querySelectorAll('.mermaid-fullscreen-btn i').forEach(icon => {
        icon.className = active ? 'fas fa-compress' : 'fas fa-expand';
    });
}
document.addEventListener('fullscreenchange', _syncMermaidFullscreenIcons);

// Called after every markdown render. Only adds the [Code|Preview] switch;
// it never loads mermaid. Blocks become 'pending' through a Preview click
// (or a theme switch re-rendering a finished diagram), move through
// 'rendering' to 'done', or to 'invalid' when the source or the load fails.
function renderMermaidBlocks(container) {
    const root = container || document;
    root.querySelectorAll('.mermaid-block').forEach(_installMermaidToolbar);
    const pending = root.querySelectorAll('.mermaid-block[data-mermaid="pending"]');
    if (pending.length) _loadAndRenderMermaid(Array.from(pending));
}

