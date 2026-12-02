/**
 * TeX formula support for the desktop renderer, line for line with the web
 * console's math plugin in `channel/web/static/js/core/markdown.js`.
 *
 * Formulas are cut out at the token layer, never by post-processing the HTML:
 * a `_` in `\mathcal{B}_0` would already be pairing as emphasis, and a `|` in a
 * table cell already split the row into columns. The plugin takes a `getKatex`
 * callback rather than the library itself, so it carries no loading policy.
 */
import type MarkdownIt from 'markdown-it'
import type StateBlock from 'markdown-it/lib/rules_block/state_block.mjs'
import type StateInline from 'markdown-it/lib/rules_inline/state_inline.mjs'

export interface KatexLike {
  renderToString(
    tex: string,
    options: { displayMode: boolean; throwOnError: boolean; trust: boolean }
  ): string
}

const MATH_PIPE_MASK = String.fromCharCode(0xe000)

interface MathMatch {
  tex: string
  end: number
  markup: string
}

function mathEscape(str: string): string {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

function mathUnmask(tex: string): string {
  return tex.includes(MATH_PIPE_MASK) ? tex.split(MATH_PIPE_MASK).join('|') : tex
}

function mathDelimiters(markup: string): [string, string] {
  if (markup === '\\(') return ['\\(', '\\)']
  if (markup === '\\[') return ['\\[', '\\]']
  if (markup === '$$') return ['$$', '$$']
  return ['$', '$']
}

function mathHtml(
  tex: string,
  display: boolean,
  markup: string,
  katex: KatexLike | null
): string {
  tex = mathUnmask(tex)
  if (!katex) {
    const [open, close] = mathDelimiters(markup)
    return (
      '<span class="math-pending' + (display ? ' katex-display' : '') + '"' +
      ' data-math-src="' + mathEscape(tex) + '"' +
      ' data-math-display="' + (display ? '1' : '0') + '">' +
      mathEscape(open + tex + close) +
      '</span>'
    )
  }
  try {
    return katex.renderToString(tex, { displayMode: display, throwOnError: false, trust: false })
  } catch {
    // throwOnError only silences ParseError; a RangeError from deep nesting can
    // still escape, and its message may quote the raw LaTeX. Render the source
    // we hold, escaped, never the error text.
    return (
      '<span class="math-error' + (display ? ' katex-display' : '') + '">' +
      mathEscape(tex) +
      '</span>'
    )
  }
}

function isMathSpace(code: number): boolean {
  return (
    code === 0x20 || code === 0x09 || code === 0x0a || code === 0x0d || code === 0x0b || code === 0x0c
  )
}

function isMathDigit(code: number): boolean {
  return code >= 0x30 && code <= 0x39
}

// Matches a formula spanning the half-open range [pos, max) and returns its
// source, or null when either delimiter is missing. Shared by the inline rule
// and the table masker so both agree on what a formula is.
function matchMath(src: string, pos: number, max: number): MathMatch | null {
  const code = src.charCodeAt(pos)
  let markup: string
  let closer: string
  if (code === 0x24) {
    if (src.charCodeAt(pos + 1) === 0x24) {
      markup = '$$'
      closer = '$$'
    } else {
      markup = '$'
      closer = '$'
    }
  } else if (code === 0x5c) {
    const next = src.charCodeAt(pos + 1)
    if (next === 0x28) {
      markup = '\\('
      closer = '\\)'
    } else if (next === 0x5b) {
      markup = '\\['
      closer = '\\]'
    } else return null
  } else {
    return null
  }
  const bodyStart = pos + markup.length
  if (bodyStart >= max) return null
  // Pandoc's currency rule: `$ 100` is a stray symbol, not an opener.
  if (markup === '$' && isMathSpace(src.charCodeAt(bodyStart))) return null
  const closerIsBackslash = closer.charCodeAt(0) === 0x5c
  let braces = 0
  for (let i = bodyStart; i < max; ) {
    if (!closerIsBackslash && src.charCodeAt(i) === 0x5c) {
      i += 2
      continue
    }
    if (markup === '$') {
      const code = src.charCodeAt(i)
      if (code === 0x60) return null // ` stays code
      if (code === 0x0a || code === 0x0d) return null // one line only
      if (code === 0x7b) braces++
      if (code === 0x7d && --braces < 0) return null
    }
    if (src.startsWith(closer, i)) {
      if (markup === '$') {
        // The closer must follow text, not a space, not sit inside an open
        // brace, and not start a number: `$100-$200` and `$5` stay literal. A
        // `$` that fails ends the attempt instead of being skipped, so
        // `$50 and $100` can never stretch into one span -- the price pair stays
        // text and the scan resumes at the next `$`.
        if (i === bodyStart) return null
        if (isMathSpace(src.charCodeAt(i - 1))) return null
        if (braces !== 0) return null
        if (i + 1 < max && isMathDigit(src.charCodeAt(i + 1))) return null
      }
      return { tex: src.slice(bodyStart, i), end: i + closer.length, markup }
    }
    i++
  }
  return null
}

function mathInlineRule(state: StateInline, silent: boolean): boolean {
  const start = state.pos
  if (start > 0 && state.src.charCodeAt(start - 1) === 0x5c) return false
  const match = matchMath(state.src, start, state.posMax)
  if (!match) return false
  if (!silent) {
    const token = state.push('math_inline', 'math', 0)
    token.content = match.tex
    token.markup = match.markup
    token.meta = { display: match.markup === '$$' }
  }
  state.pos = match.end
  return true
}

function mathLineContent(state: StateBlock, line: number): string {
  return state.src.slice(state.bMarks[line] + state.tShift[line], state.eMarks[line])
}

// `$$` and `\[` claim a line on their own. This must run before `table`, or
// `$$\n|a|b|\n$$` is eaten by the table rule. A missing closer returns false
// even in silent mode: claiming a block without advancing state.line leaves the
// container terminator unreachable and hangs the whole render.
function mathBlockRule(
  state: StateBlock,
  startLine: number,
  endLine: number,
  silent: boolean
): boolean {
  if (state.sCount[startLine] - state.blkIndent >= 4) return false
  const first = mathLineContent(state, startLine).trim()
  let markup: string
  if (first.slice(0, 2) === '$$') markup = '$$'
  else if (first.slice(0, 2) === '\\[') markup = '\\['
  else return false
  const closer = markup === '$$' ? '$$' : '\\]'
  const rest = first.slice(2)

  let tex: string
  let nextLine: number
  if (rest.length >= 2 && rest.slice(-2) === closer) {
    tex = rest.slice(0, -2)
    nextLine = startLine
    if (!tex.trim()) return false
  } else if (rest.trim()) {
    return false
  } else {
    nextLine = -1
    for (let line = startLine + 1; line < endLine; line++) {
      if (mathLineContent(state, line).trim() === closer) {
        nextLine = line
        break
      }
    }
    if (nextLine < 0) return false
    tex = state.getLines(startLine + 1, nextLine, state.blkIndent, false)
  }
  if (silent) return true

  const token = state.push('math_block', 'math', 0)
  token.content = tex
  token.markup = markup
  token.meta = { display: true }
  token.map = [startLine, nextLine + 1]
  state.line = nextLine + 1
  return true
}

// Rewrites the `|` of every closed formula on one line to MATH_PIPE_MASK.
function maskMathPipesOnLine(src: string, from: number, to: number, out: string[]): void {
  for (let pos = from; pos < to; ) {
    const match = matchMath(src, pos, to)
    if (!match) {
      pos++
      continue
    }
    const bodyEnd = match.end - (match.markup === '$' ? 1 : 2)
    for (let i = pos + match.markup.length; i < bodyEnd; i++) {
      if (src.charCodeAt(i) !== 0x7c) continue
      let escapes = 0
      for (let j = i - 1; j >= from && src.charCodeAt(j) === 0x5c; j--) escapes++
      if (escapes % 2 === 0) out[i] = MATH_PIPE_MASK
    }
    pos = match.end
  }
}

function maskMathPipes(segment: string): string {
  const out = segment.split('')
  let lineStart = 0
  for (let i = 0; i <= segment.length; i++) {
    if (i < segment.length && segment.charCodeAt(i) !== 0x0a) continue
    maskMathPipesOnLine(segment, lineStart, i, out)
    lineStart = i + 1
  }
  return out.join('')
}

interface TableRule {
  name: string
  fn: (state: StateBlock, startLine: number, endLine: number, silent: boolean) => boolean
  alt?: string[]
}

// Wraps the table rule so the mask lives exactly as long as that one call: the
// source is rewritten on entry, restored on exit, and the tokens it produced
// get their pipes back before the inline pass ever reads them.
function maskMathPipesInTables(md: MarkdownIt): void {
  const ruler = md.block.ruler as unknown as { __rules__?: TableRule[] }
  const tableRule = (ruler.__rules__ || []).find((rule) => rule.name === 'table')
  if (!tableRule) return
  const original = tableRule.fn
  md.block.ruler.at(
    'table',
    (state, startLine, endLine, silent) => {
      // The silent probe produces no tokens, so masking it buys nothing.
      if (silent) return original(state, startLine, endLine, silent)
      const limit = Math.min(endLine, state.lineMax)
      let lastLine = startLine
      for (let line = startLine + 1; line < limit; line++) {
        if (state.isEmpty(line)) break
        lastLine = line
      }
      const from = state.bMarks[startLine]
      const to = state.eMarks[lastLine]
      const segment = state.src.slice(from, to)
      if (
        !segment.includes('|') ||
        (!segment.includes('$') && !segment.includes('\\'))
      ) {
        return original(state, startLine, endLine, silent)
      }
      const masked = maskMathPipes(segment)
      if (masked === segment) return original(state, startLine, endLine, silent)
      const source = state.src
      const before = state.tokens.length
      state.src = source.slice(0, from) + masked + source.slice(to)
      try {
        return original(state, startLine, endLine, silent)
      } finally {
        state.src = source
        for (let i = before; i < state.tokens.length; i++) {
          const token = state.tokens[i]
          if (typeof token.content === 'string' && token.content.includes(MATH_PIPE_MASK)) {
            token.content = mathUnmask(token.content)
          }
        }
      }
    },
    { alt: tableRule.alt || [] }
  )
}

export interface MathPluginOptions {
  getKatex: () => KatexLike | null
}

export default function mathPlugin(md: MarkdownIt, options: MathPluginOptions): void {
  const getKatex = options.getKatex
  // Before `escape`, which would otherwise consume the backslash of `\(`.
  md.inline.ruler.before('escape', 'math_inline', mathInlineRule)
  // Before `table`, which would otherwise take a `$$` block containing `|`.
  md.block.ruler.before('table', 'math_block', mathBlockRule, {
    alt: ['paragraph', 'reference'],
  })
  md.renderer.rules.math_inline = (tokens, idx) =>
    mathHtml(
      tokens[idx].content,
      !!(tokens[idx].meta && tokens[idx].meta.display),
      tokens[idx].markup,
      getKatex()
    )
  md.renderer.rules.math_block = (tokens, idx) =>
    mathHtml(tokens[idx].content, true, tokens[idx].markup, getKatex())
  maskMathPipesInTables(md)
}
