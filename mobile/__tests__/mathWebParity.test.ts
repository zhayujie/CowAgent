// The app has no @types/node; declare the little this test uses.
declare const __dirname: string;
const fs: {readFileSync(file: string, encoding: 'utf8'): string} = require('fs');
const path: {resolve(...parts: string[]): string} = require('path');
const vm: {runInNewContext(code: string): unknown} = require('vm');
import {Lexer} from 'marked';
import {matchMathAt, MathTokenizer} from '../src/utils/mathTokenizer';

/**
 * The Web console's `_matchMath` is the reference rule set for a formula's span. This
 * runs the shipped function itself — not a transcription — beside the mobile matcher
 * over a shared corpus, so a change to either side that parts them fails here.
 */
const WEB_SOURCE = path.resolve(__dirname, '../../channel/web/static/js/core/markdown.js');

/** Lifts one top-level function out of the Web source by brace matching. */
function lift(source: string, name: string): string {
  const start = source.indexOf(`function ${name}`);
  if (start < 0) {
    throw new Error(`${name} is missing from the Web source`);
  }
  let depth = 0;
  for (let k = source.indexOf('{', start); k < source.length; k++) {
    if (source[k] === '{') {
      depth++;
    } else if (source[k] === '}' && --depth === 0) {
      return source.slice(start, k + 1);
    }
  }
  throw new Error(`${name} is unbalanced in the Web source`);
}

type Span = {tex: string; end: number};

const source = fs.readFileSync(WEB_SOURCE, 'utf8');
const helpers = ['_isMathSpace', '_isMathDigit', '_matchMath'].map(name => lift(source, name)).join('\n');
const webMatchAt = vm.runInNewContext(`${helpers}\n_matchMath;`) as (
  src: string,
  pos: number,
  max: number,
) => {tex: string; end: number; markup: string} | null;

// marked's escape rule consumes `\$` before any math rule sees it, and markdown-it's
// inline rule refuses an opener after a backslash. Both clients therefore drop a `$`
// that follows a backslash, so the guard is applied here rather than inside either
// matcher, which is where each engine puts it too.
const guarded =
  (match: (src: string, pos: number, max: number) => Span | null) =>
  (src: string, pos: number, max: number): Span | null =>
    pos > 0 && src.charCodeAt(pos - 1) === 0x5c ? null : match(src, pos, max);

const webSpan = guarded((src, pos, max) => {
  const m = webMatchAt(src, pos, max);
  return m ? {tex: m.tex, end: m.end} : null;
});

const mobileSpan = guarded((src, pos, max) => {
  const m = matchMathAt(src.slice(pos, max));
  return m ? {tex: m.tex, end: pos + m.raw.length} : null;
});

/** What an inline parser does: try each position, take a hit, resume after it. */
function scan(src: string, matchAt: (src: string, pos: number, max: number) => Span | null): Span[] {
  const spans: Span[] = [];
  for (let pos = 0; pos < src.length; ) {
    const span = matchAt(src, pos, src.length);
    if (span) {
      spans.push(span);
      pos = span.end;
    } else {
      pos++;
    }
  }
  return spans;
}

/**
 * Backslash handling inside a span. `_matchMath` skips the character after a
 * backslash for the dollar closers but not for `\]` / `\)`, so an even run of
 * backslashes in front of a backslash closer still ends the span; `\$` is content.
 */
const CORPUS: Array<[string, string]> = [
  ['escaped dollar then closer', '$a \\$ b$'],
  ['escaped dollar is the last thing', '$a \\$'],
  ['escaped dollar, char after closer', '$a \\$$ c'],
  ['escaped dollar, digit after closer', '$a \\$$5 c'],
  ['two escaped dollars', '$a \\$ \\$ b$'],
  ['escaped dollar then escaped brace close', '$\\{a \\$ b\\}$'],
  ['escaped dollar inside braces', '${a \\$ b}$'],
  ['escaped dollar at span start', '$\\$a$'],
  ['escaped dollar at span end', '$a\\$$'],
  ['escaped backslash then dollar', '$a \\\\$ b'],
  ['escaped backslash then space then closer', '$a \\\\ $ b'],
  ['double backslash then dollar then closer', '$a \\\\$ c$'],
  ['triple backslash then dollar', '$a \\\\\\$ b$'],
  ['triple backslash then dollar then closer', '$a\\\\\\$$ c'],
  ['even backslashes before dollar closer', '$a \\\\\\\\$ b$'],
  ['backslash before closer', '$a \\\\$b$'],
  ['escaped dollar before opener', '\\$x$ y'],
  ['escaped double dollar', '$$a \\$$ b$$'],
  ['double dollar with escaped dollar', '$$ a \\$ b $$'],
  ['double dollar escape then closer', '$$a \\\\$$'],
  ['tripled backslash before double-dollar closer', '$$a \\\\\\\\\\$$'],
  ['escaped dollar in display with digit', '$$a \\$1$$'],
  ['bracket with escaped dollar', 'x \\[a \\$ b\\]'],
  ['bracket with escaped close', 'x \\[a \\] b\\]'],
  ['doubled backslash before bracket closer', 'x \\[a \\\\] b\\]'],
  ['odd backslash before bracket closer', 'x \\[a \\\\\\] b\\]'],
  ['quadruple backslash before bracket closer', 'x \\[a \\\\\\\\\\]'],
  ['paren with escaped dollar', 'x \\(a \\$ b\\)'],
  ['paren with escaped close', 'x \\(a \\) b\\)'],
  ['doubled backslash before paren closer', 'x \\(a \\\\) b\\)'],
  ['paren closers with doubled backslash', 'x \\(a \\\\)'],
  ['bracket span containing dollar escape', 'x \\[a \\$ b\\] and \\(c \\$ d\\)'],
  ['escaped dollar then plain inline', '$a \\$ b$ and $c$'],
  // Ordinary lines, so the corpus also pins the cases that must keep working.
  ['plain formula', 'before $x^2$ after'],
  ['fraction', '$\\frac{1}{2}$'],
  ['currency range', 'price $100-$200 today'],
  ['currency pair', '$5-$10'],
  ['backtick in span', '$a`b$'],
  ['unbalanced brace', '$\\frac{1}{$'],
  ['line break in span', 'a $x\ny$ b'],
];

describe('the mobile matcher and the Web matcher agree', () => {
  it.each(CORPUS)('%s', (_name, line) => {
    expect(scan(line, mobileSpan)).toEqual(scan(line, webSpan));
  });

  it('reads a formula where one is present', () => {
    // Guards against a corpus that passes because both sides find nothing.
    expect(scan('a $x$ b', mobileSpan)).toEqual([{tex: 'x', end: 5}]);
  });

  it('ends a bracket span at a closer behind an even run of backslashes', () => {
    // The rule that part them, kept explicit: `\\` does not shield the `\]`.
    expect(scan('x \\[a \\\\] b\\]', mobileSpan)).toEqual([{tex: 'a \\', end: 9}]);
  });
});

/**
 * The block-level `\[` rule. Web decides it in `_mathBlockRule`, line by line, so a
 * line that ends with `\]` closes the block even when the `\]` looks escaped; the
 * mobile block rule follows that shape.
 */
function webBlockTex(block: string): string | null {
  const lines = block.split('\n');
  const first = lines[0].trim();
  if (first.slice(0, 2) !== '\\[') {
    return null;
  }
  const rest = first.slice(2);
  if (rest.length >= 2 && rest.slice(-2) === '\\]') {
    const tex = rest.slice(0, -2);
    return tex.trim() ? tex : null;
  }
  if (rest.trim()) {
    return null;
  }
  for (let line = 1; line < lines.length; line++) {
    if (lines[line].trim() === '\\]') {
      return lines.slice(1, line).join('\n');
    }
  }
  return null;
}

function mobileBlockTex(block: string): string | null {
  const tokens = Lexer.lex(block, {gfm: true, tokenizer: new MathTokenizer()});
  const top = tokens.find((t: any) => t.type === 'code' && String(t.lang ?? '').startsWith('math-'));
  return top ? (top as any).text : null;
}

const BLOCK_CORPUS: Array<[string, string]> = [
  ['plain one line', '\\[x^2\\]'],
  ['padded one line', '\\[ x^2 \\]'],
  ['doubled backslash before closer', '\\[a \\\\] b\\]'],
  ['odd backslash before closer', '\\[a \\\\\\] b\\]'],
  ['quadruple backslash before closer', '\\[a \\\\\\\\] b\\]'],
  ['trailing text after the closer', '\\[a\\] trailing'],
  ['empty span', '\\[\\]'],
  ['spaces only', '\\[   \\]'],
  ['closer on its own line', '\\[\nx^2\n\\]'],
  ['closer on its own line, text first', '\\[\n\\frac{a}{b}\n\\]'],
];

describe('the block-level bracket rule matches the Web block rule', () => {
  it.each(BLOCK_CORPUS)('%s', (_name, block) => {
    expect(mobileBlockTex(block)).toBe(webBlockTex(block));
  });
});
