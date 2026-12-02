import {Lexer} from 'marked';
import {MathTokenizer} from '../src/utils/mathTokenizer';

type Flat = {type: string; text?: string; lang?: string};

function flat(tokens: unknown[]): Flat[] {
  const out: Flat[] = [];
  for (const t of tokens as Array<Record<string, any>>) {
    out.push({type: t.type, text: t.text, lang: t.lang});
    if (Array.isArray(t.tokens)) {
      out.push(...flat(t.tokens));
    }
    if (Array.isArray(t.items)) {
      for (const item of t.items) {
        out.push(...flat(item.tokens ?? []));
      }
    }
    if (Array.isArray(t.header)) {
      for (const cell of t.header) {
        out.push(...flat(cell.tokens ?? []));
      }
      for (const row of t.rows ?? []) {
        for (const cell of row) {
          out.push(...flat(cell.tokens ?? []));
        }
      }
    }
  }
  return out;
}

const lexMath = (src: string): Flat[] => flat(Lexer.lex(src, {gfm: true, tokenizer: new MathTokenizer()}));

const math = (src: string): Array<[string, string]> =>
  lexMath(src)
    .filter(f => f.type === 'code' && f.lang?.startsWith('math-'))
    .map(f => [f.text ?? '', f.lang!] as [string, string]);

const D = 'math-display';
const I = 'math-inline';

const MIXED = `# 公式

质能方程是 $$E = mc^2$$，而勾股定理写成行内形态 \\(a^2 + b^2 = c^2\\) 也很常见。

$$
\\int_{-\\infty}^{\\infty} e^{-x^2}\\,dx = \\sqrt{\\pi}
$$

中文紧贴公式$x^2+y^2$中文紧贴公式，不应出现断行错乱。

$$
\\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}
\\cdot
\\begin{pmatrix} e \\\\ f \\end{pmatrix}
=
\\begin{pmatrix} ae + bf \\\\ ce + df \\end{pmatrix}
$$

价格不是公式：$100-$200 and $5 保持字面文本，另起一句 $\\pi \\approx 3.14159$ 才是公式。

代码里的定界符原样保留：

\`\`\`python
value = "$x^2$"
latex = r"$$\\frac{a}{b}$$"
\`\`\`

行内代码 \`$not math$\` 同样不动。

另外几个行内式：$\\frac{1}{2}$、$\\sqrt[3]{x}$、$\\alpha \\ne \\beta$。

$$
\\begin{aligned}
\\nabla \\cdot \\mathbf{E} &= \\frac{\\rho}{\\varepsilon_0} \\\\
\\nabla \\times \\mathbf{B} &= \\mu_0 \\mathbf{J}
\\end{aligned}
$$`;

const STREAMING = `逐字到达的流式测试。

$$
\\frac{a^{2} + b^{2}}{\\sqrt{c^{2} + d^{2}}} + \\sum_{k=0}^{\\infty} \\frac{x^{k}}{k!}
$$

公式闭合之后，后面还有中文$x_1 + x_2$与第二段。

$$
\\int_0^1 f(x)\\,dx \\approx \\frac{1}{n}\\sum_{i=1}^{n} f\\!\\left(\\frac{i}{n}\\right)
$$

结束语，不应再发生变化。`;

const TABLE_PIPE = `表格里的公式带竖线：

| 公式 | 值 |
| --- | --- |
| $|x|$ | 1 |
| $\\lvert y \\rvert$ | 2 |`;

describe('delimiters', () => {
  it('takes a display formula that owns its lines', () => {
    expect(math('$$\nE=mc^2\n$$')).toEqual([['\nE=mc^2\n', D]]);
  });

  it('takes an inline pair of double dollars as display', () => {
    expect(math('a $$x$$ b')).toEqual([['x', D]]);
  });

  it('takes a bracket formula alone on its lines as display', () => {
    // The Tex is the lines between the delimiters, joined without the surrounding
    // newlines, which is the value the Web console's block rule produces.
    expect(math('\\[\nx^2\n\\]')).toEqual([['x^2', D]]);
  });

  it('takes a bracket formula mid-line as inline', () => {
    expect(math('see \\[a\\] here')).toEqual([['a', I]]);
  });

  it('takes a dollar formula as inline', () => {
    expect(math('before $x^2$ after')).toEqual([['x^2', I]]);
  });

  it('takes a paren formula as inline', () => {
    expect(math('before \\(x^2\\) after')).toEqual([['x^2', I]]);
  });

  it('keeps two inline formulas apart', () => {
    expect(math('a $x$ b $y$ c')).toEqual([
      ['x', I],
      ['y', I],
    ]);
  });

  it('takes a formula after emphasis', () => {
    expect(math('**bold** $x$')).toEqual([['x', I]]);
  });

  it('takes a formula at the start of a paragraph', () => {
    expect(math('$x$ first')).toEqual([['x', I]]);
  });

  it('takes a formula glued to CJK', () => {
    expect(math('中文$x^2$中文')).toEqual([['x^2', I]]);
  });

  it('keeps bars inside a matrix', () => {
    expect(math('$$\n\\begin{pmatrix}a\\\\b\\end{pmatrix}\n$$')).toEqual([
      ['\n\\begin{pmatrix}a\\\\b\\end{pmatrix}\n', D],
    ]);
  });
});

describe('currency boundaries', () => {
  it('leaves a price range as text', () => {
    expect(math('price $100-$200 today')).toEqual([]);
  });

  it('leaves a dollar amount pair as text', () => {
    expect(math('$5-$10')).toEqual([]);
  });

  it('leaves a lone dollar as text', () => {
    expect(math('costs $5 today')).toEqual([]);
  });

  it('leaves a space after the opener as text', () => {
    expect(math('a $ 100 b$ c')).toEqual([]);
  });
});

// The Web console's `_matchMath` is the reference; a reply must read the same on
// both clients, so each rule there has a case here.
describe('inline scan rules shared with the Web console', () => {
  it('leaves a backtick inside the span as text', () => {
    expect(math('$a`b$')).toEqual([]);
  });

  it('leaves a formula that spans a line break as text', () => {
    expect(math('a \ny$ b')).toEqual([]);
  });

  it('leaves a carriage return inside the span as text', () => {
    expect(math('a $x\ry$ b')).toEqual([]);
  });

  it('leaves an unclosed brace before the closer as text', () => {
    expect(math('$\\frac{1}{$')).toEqual([]);
  });

  it('leaves a closer while a brace is still open as text', () => {
    expect(math('$a {b$ c')).toEqual([]);
  });

  it('leaves a brace that closes nothing as text', () => {
    expect(math('$a}b$ c')).toEqual([]);
  });

  it('keeps a balanced pair of braces inside the span', () => {
    expect(math('$\\frac{1}{2}$')).toEqual([['\\frac{1}{2}', I]]);
  });

  it('leaves an escaped brace out of the count', () => {
    expect(math('$a \\{ b$')).toEqual([['a \\{ b', I]]);
  });

  it('keeps an escaped dollar inside the formula', () => {
    expect(math('$a \\$ b$')).toEqual([['a \\$ b', I]]);
  });

  it('lets an even run of backslashes stand before a bracket closer', () => {
    // The Web matcher turns its backslash skip off for `\]`, so `\\` does not shield
    // the closer and the span ends there, leaving the backslashes in the formula.
    // Text precedes the opener, or the block rule claims the line instead.
    expect(math('x \\[a \\\\] b\\]')).toEqual([['a \\', I]]);
  });

  it('lets an even run of backslashes stand before a paren closer', () => {
    expect(math('x \\(a \\\\) b\\)')).toEqual([['a \\', I]]);
  });

  it('leaves an escaped backslash from hiding the closer', () => {
    expect(math('$a \\\\$')).toEqual([['a \\\\', I]]);
  });

  it('treats the escaped backslash before the opener as text', () => {
    // `\[` is a delimiter only when the backslash itself is not escaped.
    expect(math('x \\\\[a\\\\] y')).toEqual([]);
  });

  it('does not let a rejected closer reach a later dollar', () => {
    // The scan stops at the first closer the currency rule rejects: `$5-$10` and
    // `price $100-$200` stay literal instead of pairing the opener with a later `$`.
    expect(math('price $100-$200 today')).toEqual([]);
    expect(math('$5-$10')).toEqual([]);
  });

  it('still takes a formula whose opener is a lone dollar before text', () => {
    // The opener rule only rejects a space right after `$`; the scan then runs on
    // and takes the first closer that passes, so `$x$` after prose is still math.
    expect(math('$x$ after prose')).toEqual([['x', I]]);
  });

  it('reads a doubled opener with one trailing dollar as the inner formula', () => {
    // `$$x$` has no second `$$`, so it is not display. marked's inline pass starts at
    // the first `$` and sees `$x$` inside it, which is what the Web console reports
    // for the same line; the differential check against `_matchMath` holds this.
    expect(math('$$x$')).toEqual([['x', I]]);
  });

  it('leaves a space before the closer as text', () => {
    expect(math('$x $y')).toEqual([]);
  });

  it('leaves a digit after the closer as text', () => {
    expect(math('$x$5')).toEqual([]);
  });
});

describe('unclosed delimiters', () => {
  // Streaming shows the source until the closer arrives, so an unclosed span must
  // stay text rather than reach the renderer.
  it('leaves an unclosed inline formula as text', () => {
    expect(math('unclosed $x^2')).toEqual([]);
  });

  it('leaves an unclosed display formula as text', () => {
    expect(math('$$\nE=mc^2')).toEqual([]);
  });
});

describe('code stays code', () => {
  it('leaves a code span alone', () => {
    expect(math('`$x$`')).toEqual([]);
  });

  it('leaves a fenced block alone', () => {
    expect(math('```\n$$x$$\n```')).toEqual([]);
  });
});

describe('display blocks', () => {
  it('keeps an equals line inside the block', () => {
    const src = '$$\n\\begin{pmatrix} a \\\\ b \\end{pmatrix}\n=\n\\begin{pmatrix} c \\\\ d \\end{pmatrix}\n$$';
    expect(math(src)).toEqual([['\n\\begin{pmatrix} a \\\\ b \\end{pmatrix}\n=\n\\begin{pmatrix} c \\\\ d \\end{pmatrix}\n', D]]);
  });

  it('keeps a rule line inside the block', () => {
    expect(math('$$\na\n---\nb\n$$')).toEqual([['\na\n---\nb\n', D]]);
  });

  it('arrives as a top-level token, not a paragraph child', () => {
    const tokens = Lexer.lex('$$\nE=mc^2\n$$\n\nafter text', {gfm: true, tokenizer: new MathTokenizer()}) as any[];
    const top = tokens.filter(t => t.type === 'code' && String(t.lang ?? '').startsWith('math-'));
    expect(top).toHaveLength(1);
  });
});

describe('text around a formula', () => {
  it('survives on both sides', () => {
    const bits = lexMath('before $x$ after').filter(f => f.type === 'text' || f.type === 'escape');
    expect(bits.map(f => f.text).join('')).toContain('before');
    expect(bits.map(f => f.text).join('')).toContain('after');
  });
});

describe('table cells', () => {
  type Shape = {type: string; header: string[]; rows: string[][]};

  const shapeOf = (src: string, tokenizer?: MathTokenizer): Shape => {
    const t = (Lexer.lex(src, {gfm: true, tokenizer}) as any[])[0];
    return {
      type: t.type,
      header: t.header ? t.header.map((c: any) => c.text) : [],
      rows: t.rows ? t.rows.map((r: any[]) => r.map((c: any) => c.text)) : [],
    };
  };

  // marked splits columns before inline lexing, so a pipe inside a formula used to
  // leave the row with too many cells and drop the whole table to a paragraph.
  it('keeps a pipe inside an inline formula', () => {
    expect(shapeOf('| $|x|$ | 1 |\n| --- | --- |\n| $|y|$ | 2 |', new MathTokenizer())).toEqual({
      type: 'table',
      header: ['$|x|$', '1'],
      rows: [['$|y|$', '2']],
    } satisfies Shape);
  });

  it('keeps a pipe inside an intra-cell display formula', () => {
    expect(shapeOf('| a $$|y|$$ b | 2 |\n| --- | --- |\n| 3 | 4 |', new MathTokenizer())).toEqual({
      type: 'table',
      header: ['a $$|y|$$ b', '2'],
      rows: [['3', '4']],
    } satisfies Shape);
  });

  it('keeps two pipe formulas in one cell', () => {
    expect(shapeOf('| $|a|$ and $|b|$ | 1 |\n| --- | --- |\n| 2 | 3 |', new MathTokenizer())).toEqual({
      type: 'table',
      header: ['$|a|$ and $|b|$', '1'],
      rows: [['2', '3']],
    } satisfies Shape);
  });

  it('keeps a pipe inside a fraction in a cell', () => {
    expect(shapeOf('| $\\frac{|a|}{b}$ | 1 |\n| --- | --- |\n| 2 | 3 |', new MathTokenizer())).toEqual({
      type: 'table',
      header: ['$\\frac{|a|}{b}$', '1'],
      rows: [['2', '3']],
    } satisfies Shape);
  });

  it('leaves a plain table byte for byte as it was', () => {
    const src = '| a | b |\n| --- | --- |\n| 1 | 2 |';
    expect(shapeOf(src, new MathTokenizer())).toEqual(shapeOf(src));
  });

  it('keeps a currency cell as text', () => {
    expect(shapeOf('| $5 | 1 |\n| --- | --- |\n| 2 | 3 |', new MathTokenizer())).toEqual({
      type: 'table',
      header: ['$5', '1'],
      rows: [['2', '3']],
    } satisfies Shape);
  });

  it('delivers the bars back to the formula', () => {
    expect(math('| $|x|$ | 1 |\n| --- | --- |\n| 2 | 3 |')).toEqual([['|x|', I]]);
  });

  it('degrades like stock marked when the formula has no closer', () => {
    expect(shapeOf('| $|x | 1 |\n| --- | --- |\n| 2 | 3 |', new MathTokenizer()).type).toBe('paragraph');
  });

  it('degrades like stock marked when a code span holds the pipe', () => {
    const src = '| `a|b` | 1 |\n| --- | --- |\n| 2 | 3 |';
    expect(shapeOf(src, new MathTokenizer()).type).toBe(shapeOf(src).type);
  });

  it('leaks no mask into the token stream', () => {
    const all = JSON.stringify(flat(Lexer.lex(TABLE_PIPE, {gfm: true, tokenizer: new MathTokenizer()})));
    expect(all).not.toContain('\uE000');
  });
});

describe('a whole message', () => {
  it('finds every formula in a mixed reply', () => {
    const tex = math(MIXED).map(([t]) => t);
    expect(tex.some(t => t.includes('pmatrix'))).toBe(true);
    expect(tex.some(t => t.includes('aligned'))).toBe(true);
    expect(tex.some(t => t.includes('3.14159'))).toBe(true);
    expect(tex.some(t => t.includes('100-$200'))).toBe(false);
    expect(tex.some(t => t.includes('not math'))).toBe(false);
    expect(tex.some(t => t.includes('\\frac{a}{b}'))).toBe(false);
  });

  it('finds the formulas in a streamed reply', () => {
    expect(math(STREAMING)).toHaveLength(3);
  });

  it('holds a half-arrived formula as text', () => {
    expect(math(STREAMING.slice(0, STREAMING.indexOf('k!')))).toEqual([]);
  });
});
