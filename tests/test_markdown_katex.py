"""TeX formulas render in both the web console and the desktop app.

The console's renderer is browser JS, so these tests run it in Node: the
vendored markdown-it and core/markdown.js, loaded as chat.html loads them, with
a stub KaTeX stood in for the real one. The stub echoes the source and the
options it was handed, so the assertions can tell a display formula from an
inline one without depending on KaTeX's own markup.

What matters here is the token layer: a formula must be cut out before emphasis
sees a ``_`` and before the table rule splits a cell on ``|``, and a formula
whose closing delimiter has not arrived yet must stay plain text rather than
become a KaTeX error.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

RENDER = r"""
const fs = require('node:fs');
const vm = require('node:vm');

function makePage() {
  const page = {document: {addEventListener() {}, head: {appendChild() {}}}};
  page.window = page;
  vm.createContext(page);
  vm.runInContext(
    'function escapeHtml(s) { return String(s).replace(/&/g, "&amp;")' +
    '.replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }',
    page);
  for (const file of ['channel/web/static/vendor/markdown-it/markdown-it.min.js',
                      'channel/web/static/js/core/markdown.js']) {
    vm.runInContext(fs.readFileSync(file, 'utf8'), page, {filename: file});
  }
  vm.runInContext(`
    window.katex = {
      renderToString(tex, options) {
        const src = String(tex).replace(/&/g, '&amp;').replace(/</g, '&lt;')
          .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
        return '<span class="katex" data-display="' + (options.displayMode ? '1' : '0') +
          '" data-trust="' + options.trust + '">' + src + '</span>';
      }
    };
  `, page);
  return page;
}

const page = makePage();
const md = vm.runInContext('md', page);
const rulerNames = {
  inline: vm.runInContext('md.inline.ruler.__rules__.map(r => r.name)', page),
  block: vm.runInContext('md.block.ruler.__rules__.map(r => r.name)', page),
};

// A markdown-it with the console's options and table wrapper but no math
// plugin, for the "an ordinary table is unchanged" comparison.
const stock = vm.runInContext('window.markdownit', page)({html: false, breaks: true, linkify: true});
stock.renderer.rules.table_open = (tokens, idx, options, env, self) =>
  '<div class="table-wrap">' + self.renderToken(tokens, idx, options);
stock.renderer.rules.table_close = (tokens, idx, options, env, self) =>
  self.renderToken(tokens, idx, options) + '</div>';

const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify({
  rulerNames,
  html: payload.sources.map((source) => md.render(source)),
  rendered: payload.sources.map((source) => vm.runInContext('renderMarkdown', page)(source)),
  stock: payload.stock.map((source) => stock.render(source)),
}));
"""


def _run(*sources, stock=()):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is unavailable")
    result = subprocess.run(
        [node, "-e", RENDER],
        cwd=ROOT,
        input=json.dumps({"sources": list(sources), "stock": list(stock)}),
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _render(source):
    return _run(source)["html"][0]


DISPLAY = '<span class="katex" data-display="1" data-trust="false">'
INLINE = '<span class="katex" data-display="0" data-trust="false">'


def test_block_formula_on_its_own_line_is_display():
    assert _render("$$E=mc^2$$") == DISPLAY + "E=mc^2</span>"


def test_paired_dollars_inside_a_paragraph_are_display():
    assert INLINE not in _render("a $$x$$ b")
    assert DISPLAY + "x</span>" in _render("a $$x$$ b")


def test_inline_dollar_formula():
    assert _render("$x^2$") == "<p>" + INLINE + "x^2</span></p>\n"


def test_inline_backslash_paren():
    assert _render("\\(x^2\\)") == "<p>" + INLINE + "x^2</span></p>\n"


def test_backslash_bracket_alone_is_display():
    assert _render("\\[x^2\\]") == DISPLAY + "x^2</span>"


def test_backslash_bracket_mid_sentence_is_inline():
    assert _render("see \\[a\\] here") == "<p>see " + INLINE + "a</span> here</p>\n"


def test_currency_is_not_a_formula():
    rendered = _render("price $100-$200 and $5")
    assert "katex" not in rendered
    assert "$100-$200 and $5" in rendered


def test_a_price_does_not_swallow_the_formula_after_it():
    # A failed close ends the attempt rather than scanning on, so the pair in
    # `$100-$200 ... $5` cannot extend to the next real formula.
    rendered = _render("价格 $100-$200 和 $5，公式 $x^2$。")
    assert "<p>价格 $100-$200 和 $5，公式 " in rendered
    assert INLINE + "x^2</span>" in rendered


def test_consecutive_inline_formulas_both_render():
    rendered = _render("$a$ and $b$")
    assert rendered.count('class="katex"') == 2


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("a $x\n+y$ b", id="spans-two-lines"),
        pytest.param("$a`b$ c", id="contains-a-backtick"),
        pytest.param("$a{b$ c", id="unclosed-brace"),
    ],
)
def test_a_span_that_cannot_be_pandoc_math_stays_text(source):
    rendered = _render(source)
    assert "katex" not in rendered


def test_unclosed_inline_delimiter_stays_text():
    rendered = _render("unclosed $x^2")
    assert "katex" not in rendered
    assert "$x^2" in rendered


def test_unclosed_block_delimiter_stays_text():
    rendered = _render("$$\nE=mc^2")
    assert "katex" not in rendered
    assert "$$" in rendered
    assert "E=mc^2" in rendered


def test_code_span_keeps_its_dollars():
    assert _render("`$x$`") == "<p><code>$x$</code></p>\n"


def test_fenced_code_keeps_its_dollars():
    rendered = _render("```\n$$x$$\n```")
    assert "<code>$$x$$" in rendered
    assert "katex" not in rendered


def test_block_formula_containing_pipes_is_not_a_table():
    rendered = _render("$$\n|a|b|\n$$")
    assert "<table>" not in rendered
    assert DISPLAY + "|a|b|</span>" in rendered


def test_paired_dollars_with_pipes_do_not_split_cells():
    rendered = _render("| a $$|x|$$ b | 2 |\n| --- | --- |\n| 1 | 2 |\n")
    assert "<table>" in rendered
    assert "|x|" in rendered


def test_formula_with_bare_pipes_stays_in_one_cell():
    rendered = _render("| $|x|$ | 1 |\n| --- | --- |\n| a | b |\n")
    assert rendered.startswith('<div class="table-wrap"><table>')
    head = rendered.split("</thead>")[0]
    assert head.count("<th>") == 2, head
    assert INLINE + "|x|</span></th>" in head
    assert "<th>1</th>" in head


def test_display_formula_in_a_cell_stays_in_one_cell():
    rendered = _render("| a $$|y|$$ b | 2 |\n| --- | --- |\n| a | b |\n")
    head = rendered.split("</thead>")[0]
    assert head.count("<th>") == 2, head
    assert DISPLAY + "|y|</span>" in head
    assert "<th>2</th>" in head


def test_escaped_pipe_in_a_formula_draws_the_same_as_a_masked_one():
    escaped, bare = _run(
        "| $a\\|b$ | 1 |\n| --- | --- |\n| a | b |\n",
        "| $a|b$ | 1 |\n| --- | --- |\n| a | b |\n",
    )["html"]
    assert escaped == bare
    assert INLINE + "a|b</span>" in escaped


def test_an_ordinary_table_is_byte_for_byte_the_same():
    source = "| a | b |\n| --- | --- |\n| 1 | 2 |\n"
    result = _run(source, stock=[source])
    assert result["html"][0] == result["stock"][0]


def test_a_url_inside_a_formula_does_not_become_an_image():
    # renderMarkdown() turns bare URLs in text nodes into <img>/<video>. KaTeX
    # puts the formula source in its MathML, so \text{...https://...} would get
    # an image spliced into the middle of the formula without the span guard.
    rendered = _run("$\\text{see https://x.test/a.png}$")["rendered"][0]
    assert "<img" not in rendered
    assert '<span class="katex"' in rendered


def test_an_image_next_to_a_formula_still_renders():
    rendered = _run("公式 $\\frac{a}{b}$ 和图片 https://x.test/b.png")["rendered"][0]
    assert rendered.count("<img") == 1
    assert '<span class="katex"' in rendered


def test_emphasis_inside_a_display_formula_is_left_to_katex():
    rendered = _render("$$\na*b*c_d\n$$")
    assert "<em>" not in rendered
    assert DISPLAY + "a*b*c_d</span>" in rendered


def test_a_formula_between_cjk_characters():
    rendered = _render("中文$x$中文")
    assert rendered == "<p>中文" + INLINE + "x</span>中文</p>\n"


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("$$\n|a|b|\n$$", id="block-with-pipes"),
        pytest.param("| $|x|$ | 1 |\n| --- | --- |\n| a | b |\n", id="cell"),
        pytest.param("```\n$|x|$\n```", id="fenced"),
        pytest.param("    $|x|$", id="indented"),
        pytest.param("`$|x|$`", id="code-span"),
        pytest.param("$|x|$", id="paragraph"),
        pytest.param("| a | b |\n| --- | --- |\n| 1 | 2 |\n", id="plain-table"),
    ],
)
def test_no_table_masking_sentinel_reaches_the_output(source):
    # The mask is a private-use character substituted for `|` while the table
    # rule runs; a restore point that misses would show it to the reader.
    assert "\ue000" not in _render(source)


def test_the_inline_rule_runs_before_escape():
    # The `escape` rule would consume the backslash of `\(` first, leaving the
    # math rule no delimiter to match.
    names = _run("x")["rulerNames"]["inline"]
    assert names.index("math_inline") < names.index("escape")


def test_the_block_rule_runs_before_table():
    names = _run("x")["rulerNames"]["block"]
    assert names.index("math_block") < names.index("table")


def test_katex_is_called_with_trust_off():
    # `trust: false` is what keeps \href, \url and the \html* commands inert.
    assert 'data-trust="false"' in _render("$x$")


def test_desktop_plugin_mirrors_the_web_rule_order():
    source = (ROOT / "desktop/src/renderer/src/lib/mathPlugin.ts").read_text(encoding="utf-8")
    assert "md.inline.ruler.before('escape', 'math_inline'" in source
    assert "md.block.ruler.before('table', 'math_block'" in source
    assert "throwOnError: false" in source
    assert "trust: false" in source


def test_desktop_declares_katex_at_an_exact_version():
    # A caret range would let a reinstall pull a build whose CSS class names
    # differ; the vendored copy is pinned for the same reason.
    package = json.loads((ROOT / "desktop/package.json").read_text(encoding="utf-8"))
    assert package["dependencies"]["katex"] == "0.19.1"


def test_vendor_readme_lists_katex():
    readme = (ROOT / "channel/web/static/vendor/README.md").read_text(encoding="utf-8")
    assert "katex/katex.min.js" in readme
    assert "katex/katex.min.css" in readme
    assert "0.19.1" in readme


def test_vendored_katex_is_complete():
    vendor = ROOT / "channel/web/static/vendor/katex"
    assert (vendor / "katex.min.js").stat().st_size > 200_000
    assert (vendor / "katex.min.css").stat().st_size > 20_000
    # Every font the stylesheet references has to be on disk, in all three
    # formats the @font-face src lists.
    css = (vendor / "katex.min.css").read_text(encoding="utf-8")
    referenced = set(__import__("re").findall(r"url\(fonts/([^)]+)\)", css))
    missing = sorted(name for name in referenced if not (vendor / "fonts" / name).exists())
    assert not missing, missing
    assert len(referenced) == 60, len(referenced)
