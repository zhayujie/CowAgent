import {mathjax} from 'mathjax-full/js/mathjax.js';
import {TeX} from 'mathjax-full/js/input/tex.js';
import {SVG} from 'mathjax-full/js/output/svg.js';
import {liteAdaptor} from 'mathjax-full/js/adaptors/liteAdaptor.js';
import {RegisterHTMLHandler} from 'mathjax-full/js/handlers/html.js';

import 'mathjax-full/js/input/tex/base/BaseConfiguration.js';
import 'mathjax-full/js/input/tex/ams/AmsConfiguration.js';
import 'mathjax-full/js/input/tex/mathtools/MathtoolsConfiguration.js';
import 'mathjax-full/js/input/tex/newcommand/NewcommandConfiguration.js';
import 'mathjax-full/js/input/tex/cases/CasesConfiguration.js';
import 'mathjax-full/js/input/tex/bbox/BboxConfiguration.js';
import 'mathjax-full/js/input/tex/boldsymbol/BoldsymbolConfiguration.js';
import 'mathjax-full/js/input/tex/cancel/CancelConfiguration.js';
import 'mathjax-full/js/input/tex/centernot/CenternotConfiguration.js';
import 'mathjax-full/js/input/tex/enclose/EncloseConfiguration.js';
import 'mathjax-full/js/input/tex/extpfeil/ExtpfeilConfiguration.js';
import 'mathjax-full/js/input/tex/gensymb/GensymbConfiguration.js';
import 'mathjax-full/js/input/tex/verb/VerbConfiguration.js';
import 'mathjax-full/js/input/tex/tagformat/TagFormatConfiguration.js';
import 'mathjax-full/js/input/tex/configmacros/ConfigMacrosConfiguration.js';
import 'mathjax-full/js/input/tex/noundefined/NoUndefinedConfiguration.js';

/**
 * TeX packages loaded at boot. Each one is a module import above; this list only
 * selects the ones already loaded, and the two must stay in step. `ams` brings the
 * matrix and align environments, `mathtools` the rest of what models emit in proofs.
 *
 * braket, color, unicode, textcomp and textmacros are left out on purpose. Each
 * drags in a character map or a second parser hundreds of times its own size, and
 * they cover `\bra`/`\ket`, a `\color` the display layer does not apply,
 * `\unicode{}`, and the `\textasciicircum` family of single-character text
 * commands. Plain text in a formula, including CJK, still sets through `\text`.
 */
const PACKAGES = [
  'base',
  'ams',
  'mathtools',
  'newcommand',
  'cases',
  'bbox',
  'boldsymbol',
  'cancel',
  'centernot',
  'enclose',
  'extpfeil',
  'gensymb',
  'verb',
  'tagformat',
  'configmacros',
  'noundefined',
];

/** MathJax measures in ex, set by the TeX fonts' x-height: 0.442 of the em. */
const EX_PER_EM = 0.442;
/** x-height of a reading font as a share of its em; UI text sits near 0.52. */
const UI_X_HEIGHT = 0.52;
/**
 * MathJax's own ex is the TeX fonts' x-height, so a formula set at a text's em
 * paints smaller than the words beside it. Scaling by the ratio of x-heights puts
 * a lone `x` at the same weight as the paragraph around it.
 */
const SIZE_RATIO = UI_X_HEIGHT / EX_PER_EM;

const adaptor = liteAdaptor();
RegisterHTMLHandler(adaptor);
const document = mathjax.document('', {
  InputJax: new TeX({packages: PACKAGES}),
  OutputJax: new SVG({fontCache: 'local'}),
});

export interface SvgResult {
  xml: string;
  width: number;
  height: number;
  /** Distance from the formula's top to its baseline, already in px at `fontSize`. */
  baseline: number;
  error?: string;
}

const cache = new Map<string, SvgResult>();
const CACHE_MAX = 400;

interface Box {
  width: string;
  height: string;
  viewBox: string;
}

function readAttrs(svgTag: string): Box | null {
  const attr = (name: string) => new RegExp(`${name}="([^"]*)"`).exec(svgTag)?.[1];
  const width = attr('width');
  const height = attr('height');
  const viewBox = attr('viewBox');
  return width && height && viewBox ? {width, height, viewBox} : null;
}

const pxOf = (ex: string, fontSize: number): number =>
  Math.max(1, Math.ceil(Number.parseFloat(ex) * fontSize * EX_PER_EM * SIZE_RATIO));

/**
 * MathJax tags its output with `data-*` markers that carry no drawing information.
 * The SVG parser camel-cases their names, and a host that forwards them as props to
 * a DOM element warns about each one on every render. Dropping them leaves the
 * drawing untouched and shortens the markup.
 */
const stripDataAttrs = (xml: string): string => xml.replace(/ data-[a-z-]+="[^"]*"/g, '');

/** What MathJax paints when it meets a command it does not know. */
const UNSUPPORTED = /<g[^>]*fill="red"/;

/** Builds the SVG a formula needs, with the `mjx-container` wrapper stripped off. */
export function texToSvg(tex: string, display: boolean, fontSize: number): SvgResult {
  const key = `${display ? 'D' : 'I'}|${fontSize}|${tex}`;
  const hit = cache.get(key);
  if (hit) {
    return hit;
  }
  let result: SvgResult;
  try {
    const node = document.convert(tex, {display});
    const html = adaptor.outerHTML(node);
    const open = html.indexOf('<svg');
    const close = html.lastIndexOf('</svg>');
    if (open < 0 || close < 0) {
      throw new Error('no svg in MathJax output');
    }
    const box = readAttrs(html.slice(open, html.indexOf('>', open) + 1));
    if (!box) {
      throw new Error('svg has no size');
    }
    // MathJax reports a TeX error by drawing it as text on a solid background, and
    // that background is a `rect` with no fill, which SVG paints black. An unsupported
    // command comes out as red source. Neither belongs in a chat reply, so both fall
    // back to the source text drawn by the renderer.
    const mjxError = /data-mjx-error="([^"]*)"/.exec(html)?.[1];
    if (mjxError !== undefined) {
      throw new Error(mjxError);
    }
    if (UNSUPPORTED.test(html)) {
      throw new Error('unsupported command');
    }
    const view = box.viewBox.trim().split(/\s+/);
    const depth = Math.abs(Number.parseFloat(view[1]));
    const viewH = Number.parseFloat(view[3]);
    const height = pxOf(box.height, fontSize);
    result = {
      xml: stripDataAttrs(html.slice(open, close + 6)),
      width: pxOf(box.width, fontSize),
      height,
      // The svg is drawn at `height`, so the baseline keeps its share of the viewBox
      // rather than going through the ex conversion a second time.
      baseline: Math.max(0.5, +((depth / viewH) * height).toFixed(2)),
    };
  } catch (err) {
    result = {xml: '', width: 0, height: 0, baseline: 0, error: err instanceof Error ? err.message : String(err)};
  }
  if (cache.size >= CACHE_MAX) {
    cache.delete(cache.keys().next().value!);
  }
  cache.set(key, result);
  return result;
}
