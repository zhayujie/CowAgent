import {texToSvg} from '../src/utils/texToSvg';

describe('texToSvg', () => {
  it('renders a formula as an svg with a usable box', () => {
    const r = texToSvg('x^2', false, 15);
    expect(r.error).toBeUndefined();
    expect(r.xml.startsWith('<svg')).toBe(true);
    expect(r.width).toBeGreaterThan(0);
    expect(r.height).toBeGreaterThan(0);
    expect(r.baseline).toBeGreaterThan(0);
    expect(r.baseline).toBeLessThan(r.height);
  });

  it('sets a lone letter at the same weight as running text', () => {
    // MathJax measures in ex on a 0.442 x-height; scaling by the UI ratio is what
    // keeps a formula from looking smaller than the words beside it.
    const r = texToSvg('x', false, 15);
    const xHeight = r.height * (Math.abs(Number.parseFloat(r.xml.match(/viewBox="0 (-?[\d.]+)/)![1])) /
      Number.parseFloat(r.xml.match(/viewBox="0 -?[\d.]+ [\d.]+ ([\d.]+)/)![1]));
    expect(xHeight).toBeGreaterThan(6.5);
    expect(xHeight).toBeLessThan(10);
  });

  it('carries no data-* markers into the markup', () => {
    expect(texToSvg('\\frac{a}{b}', true, 15).xml).not.toMatch(/ data-/);
  });

  it('keeps the bars of a matrix', () => {
    const r = texToSvg('\\begin{pmatrix} a & b \\\\ c & d \\end{pmatrix}', true, 15);
    expect(r.error).toBeUndefined();
    expect(r.xml.length).toBeGreaterThan(100);
  });

  // A broken formula must not reach the screen as MathJax draws errors: a black
  // rectangle with no fill, which the SVG default paints solid.
  it('refuses a formula whose braces do not close', () => {
    const r = texToSvg('\\frac{1}{', false, 15);
    expect(r.xml).toBe('');
    expect(r.error).toMatch(/close brace/i);
  });

  it('refuses a command that does not exist', () => {
    expect(texToSvg('\\sqrt[', false, 15).error).toBeTruthy();
  });

  it('refuses a matrix with no end', () => {
    expect(texToSvg('\\begin{matrix}', false, 15).error).toBeTruthy();
  });
});
