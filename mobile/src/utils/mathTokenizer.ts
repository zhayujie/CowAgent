import {Tokenizer} from 'marked';
import type {Tokens} from 'marked';

export type MathLang = 'math-inline' | 'math-display';

export interface MathToken extends Tokens.Code {
  lang: MathLang;
}

interface MathMatch {
  raw: string;
  tex: string;
  display: boolean;
}

/** A private-use character: it splits no table cell and never occurs in real markdown. */
const PIPE_MASK = '\uE000';

/** Web's `_isMathSpace`: the ASCII whitespace set, not `\s`, which also takes NBSP and U+3000. */
const MATH_SPACE = /[ \t\n\r\v\f]/;

const isMathSpace = (ch: string | undefined): boolean => ch !== undefined && MATH_SPACE.test(ch);
const isAsciiDigit = (ch: string | undefined): boolean => ch !== undefined && ch >= '0' && ch <= '9';

/** Whether the character at `i` is preceded by an odd number of backslashes. */
function isEscaped(src: string, i: number): boolean {
  let run = 0;
  for (let k = i - 1; k >= 0 && src[k] === '\\'; k--) {
    run++;
  }
  return run % 2 === 1;
}

function indexOfUnescaped(src: string, needle: string, from: number): number {
  for (let i = src.indexOf(needle, from); i >= 0; i = src.indexOf(needle, i + 1)) {
    if (!isEscaped(src, i)) {
      return i;
    }
  }
  return -1;
}

/**
 * Finds a backslash closer (`\]`, `\)`). Unlike the dollar closers, a closer that
 * follows a backslash still counts: `\[a \\] b\]` ends at the first `\]`, with `\\`
 * left in the formula. This is what the Web console's `_matchMath` does — it turns
 * its backslash skip off for a backslash closer — so an even run of backslashes must
 * not shield the closer here either.
 */
function indexOfBackslashCloser(src: string, needle: string, from: number): number {
  return src.indexOf(needle, from);
}

/** True when nothing but blanks stands before `start` and after `end` on their lines. */
function aloneOnLines(src: string, start: number, end: number): boolean {
  const lineStart = src.lastIndexOf('\n', start - 1) + 1;
  if (src.slice(lineStart, start).trim() !== '') {
    return false;
  }
  const newline = src.indexOf('\n', end);
  return src.slice(end, newline === -1 ? src.length : newline).trim() === '';
}

/**
 * Closes `$...$` with the same rule set the Web console uses in `_matchMath`, so a
 * reply renders the same on both clients. The scan runs to the end of the text and
 * returns `-1` on the first closer the rules reject: a rejected `$` ends the
 * attempt instead of being skipped, which is what keeps `$100-$200` literal rather
 * than letting its opener pair with a much later `$`.
 *
 * A candidate closer is accepted when all of these hold:
 * - it is not the opening `$` itself (`$$x$` is not a formula);
 * - the character before it is not ASCII whitespace;
 * - every brace opened inside the span is closed by the time it is reached;
 * - the character after it is not an ASCII digit.
 *
 * The span cannot contain a backtick (`$a`b$` stays literal, the backtick keeps its
 * code meaning), a line break (a formula is one line), or a `}` that closes nothing.
 */
function findInlineDollarClose(src: string, from: number): number {
  let braces = 0;
  for (let i = from; i < src.length; i++) {
    const ch = src[i];
    if (ch === '\\') {
      // An escaped character is content, so it counts for neither braces nor a closer.
      i++;
      continue;
    }
    if (ch === '`') {
      return -1;
    }
    if (ch === '\n' || ch === '\r') {
      return -1;
    }
    if (ch === '{') {
      braces++;
    } else if (ch === '}' && --braces < 0) {
      return -1;
    }
    if (ch === '$') {
      if (i === from || isMathSpace(src[i - 1]) || braces !== 0 || isAsciiDigit(src[i + 1])) {
        return -1;
      }
      return i;
    }
  }
  return -1;
}

function matchDelimited(src: string): MathMatch | null {
  if (src.startsWith('$$')) {
    const close = indexOfUnescaped(src, '$$', 2);
    return close < 0 ? null : {raw: src.slice(0, close + 2), tex: src.slice(2, close), display: true};
  }
  if (src.startsWith('\\[')) {
    const close = indexOfBackslashCloser(src, '\\]', 2);
    if (close < 0) {
      return null;
    }
    const raw = src.slice(0, close + 2);
    return {raw, tex: src.slice(2, close), display: aloneOnLines(src, 0, raw.length)};
  }
  if (src.startsWith('\\(')) {
    const close = indexOfBackslashCloser(src, '\\)', 2);
    return close < 0 ? null : {raw: src.slice(0, close + 2), tex: src.slice(2, close), display: false};
  }
  if (src.startsWith('$')) {
    if (isMathSpace(src[1])) {
      return null;
    }
    const close = findInlineDollarClose(src, 1);
    return close < 0 ? null : {raw: src.slice(0, close + 1), tex: src.slice(1, close), display: false};
  }
  return null;
}

export function matchMathAt(src: string): MathMatch | null {
  return matchDelimited(src);
}

/** Earliest index after 0 where a math delimiter could open, so a text run can stop in front of it. */
function nextMathStart(src: string): number {
  for (let i = 1; i < src.length; i++) {
    const ch = src[i];
    if (ch !== '$' && ch !== '\\') {
      continue;
    }
    if (isEscaped(src, i)) {
      continue;
    }
    if (ch === '$' || src[i + 1] === '(' || src[i + 1] === '[') {
      return i;
    }
  }
  return -1;
}

export function toMathToken(match: MathMatch): MathToken {
  return {
    type: 'code',
    raw: match.raw.split(PIPE_MASK).join('|'),
    text: match.tex.split(PIPE_MASK).join('|'),
    lang: match.display ? 'math-display' : 'math-inline',
    codeBlockStyle: 'indented',
  };
}

/** Replaces each `|` inside a math span with {@link PIPE_MASK}. */
function maskMathPipes(src: string): string {
  let out = '';
  let cursor = 0;
  let i = 0;
  while (i < src.length) {
    if (src[i] === '`') {
      // A code span hides its delimiters from math, so skip it whole.
      const close = src.indexOf('`', i + 1);
      i = close < 0 ? src.length : close + 1;
      continue;
    }
    if ((src[i] === '$' || src[i] === '\\') && !isEscaped(src, i)) {
      const match = matchMathAt(src.slice(i));
      if (match) {
        if (match.raw.includes('|')) {
          out += src.slice(cursor, i) + match.raw.replace(/\|/g, PIPE_MASK);
          cursor = i + match.raw.length;
        }
        i += match.raw.length;
        continue;
      }
    }
    i++;
  }
  return cursor === 0 ? src : out + src.slice(cursor);
}

/** Puts the real pipes back in every string field of a table token and its cells. */
function unmaskTable(token: Tokens.Table): Tokens.Table {
  const restore = (value: string): string => value.split(PIPE_MASK).join('|');
  const walk = (node: unknown): void => {
    if (!node || typeof node !== 'object') {
      return;
    }
    if (Array.isArray(node)) {
      node.forEach(walk);
      return;
    }
    const record = node as Record<string, unknown>;
    for (const key of ['raw', 'text']) {
      if (typeof record[key] === 'string') {
        record[key] = restore(record[key] as string);
      }
    }
    for (const key of ['tokens', 'header', 'rows']) {
      const child = record[key];
      if (Array.isArray(child)) {
        child.forEach(walk);
      }
    }
  };
  walk(token);
  return token;
}

/**
 * A display block that opens at the very start of `src`.
 *
 * `$$` closes at the first unescaped `$$` and may span lines. `\[` follows the Web
 * console's block rule, which is line-based rather than escape-aware: the formula is
 * either the rest of the opening line up to a trailing `\]`, or the lines up to a
 * line holding nothing but `\]`. Ending it at the first `\]` inside a line instead
 * would cut the formula short (`\[a \] b\]` holds `a \] b`).
 */
function matchDisplayBlock(src: string): MathMatch | null {
  if (src.startsWith('\\[')) {
    const rest = src.slice(2);
    const lineEnd = rest.indexOf('\n');
    const firstLine = lineEnd < 0 ? rest : rest.slice(0, lineEnd);
    if (firstLine.endsWith('\\]')) {
      const tex = firstLine.slice(0, -2);
      if (!tex.trim()) {
        return null;
      }
      const end = 2 + firstLine.length;
      return {raw: src.slice(0, end), tex, display: true};
    }
    // `\[` opens the block only when nothing but the delimiter is on its line.
    if (firstLine.trim()) {
      return null;
    }
    for (let at = lineEnd + 1; at <= src.length; ) {
      const next = src.indexOf('\n', at);
      const end = next < 0 ? src.length : next;
      if (src.slice(at, end).trim() === '\\]') {
        const tex = src.slice(2 + lineEnd + 1, at).replace(/\n$/, '');
        return tex.trim() ? {raw: src.slice(0, end), tex, display: true} : null;
      }
      if (next < 0) {
        break;
      }
      at = next + 1;
    }
    return null;
  }
  if (!src.startsWith('$$')) {
    return null;
  }
  const close = indexOfUnescaped(src, '$$', 2);
  if (close < 0) {
    return null;
  }
  const end = close + 2;
  const blank = src.indexOf('\n\n', end);
  if (blank >= 0 && src.slice(end, blank).trim() !== '') {
    return null;
  }
  return {
    raw: src.slice(0, end),
    tex: src.slice(2, close),
    display: true,
  };
}

/**
 * Splits TeX into `code` tokens carrying a `math-*` lang, so the renderer's code
 * branch receives both the source and the inline/display flag. A delimiter with no
 * closer yields no token, so an unclosed formula stays the text it was typed as.
 */
export class MathTokenizer extends Tokenizer {
  // `$` cannot start a token in marked's inline loop, so the delimiter is taken
  // through `escape`, which pushes its result without merging it into a text run.
  override escape(src: string): Tokens.Escape | undefined {
    const match = matchMathAt(src);
    if (match) {
      return toMathToken(match) as unknown as Tokens.Escape;
    }
    return super.escape(src);
  }

  override inlineText(src: string): Tokens.Text | undefined {
    const cut = nextMathStart(src);
    if (cut > 0) {
      const prefix = src.slice(0, cut);
      const head = super.inlineText(prefix);
      if (head && head.raw.length === prefix.length) {
        return head;
      }
    }
    return super.inlineText(src);
  }

  // A display block that opens a block is taken before `paragraph` runs, so it becomes
  // a block-level token of its own instead of a paragraph the parser would wrap in a
  // text run: a nested formula cannot take the full column width, and so cannot center.
  // This rule also keeps marked from cutting the block at a setext underline or a `|`
  // line, which it would do once the block had been lexed as ordinary paragraph text.
  override code(src: string): Tokens.Code | undefined {
    const block = matchDisplayBlock(src);
    if (block) {
      return toMathToken(block);
    }
    return super.code(src);
  }

  // marked splits table columns before inline lexing ever sees the cell, so a `|`
  // inside `$|x|$` counts as a column separator. The row then has more cells than the
  // header, and marked drops the whole table back to a paragraph. Hiding those pipes
  // from the split keeps the row's shape. The mask only ever lands inside a math span,
  // so `toMathToken` is the restore point for the formula and `unmaskTable` for cells.
  override table(src: string): Tokens.Table | undefined {
    const token = super.table(maskMathPipes(src));
    return token && unmaskTable(token);
  }
}
