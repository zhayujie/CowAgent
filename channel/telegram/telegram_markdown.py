"""Markdown -> Telegram HTML.

Telegram's HTML parse mode understands only a small tag set (b/i/u/s/a/code/
pre/blockquote). Headings, lists, rules and tables have no tag equivalent, so
they are flattened into shapes that still read well inside a chat bubble.
"""

import html
import re

from common.markdown_fence import replace_fenced_blocks

# Bot API limits. Telegram counts these after entity parsing, so measuring the
# markdown source against them errs on the safe side (tags add no length).
TEXT_LIMIT = 4096
CAPTION_LIMIT = 1024

_FENCE_RE = re.compile(r"```([^\n]*)\n(.*?)```", re.S)
_TABLE_RE = re.compile(r"^[ \t]*\|.*\|[ \t]*(?:\r?\n[ \t]*\|.*\|[ \t]*)*", re.M)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_DIVIDER_CELL_RE = re.compile(r"^:?-+:?$")
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")

_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*)$")
# Closing hashes require a space or tab at both ends of the title, unlike
# the more permissive heading recognition above. Keep literal suffixes like C#.
_CLOSED_HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?=[ \t])(.*?)[ \t]#+[ \t]*\r?$")
_RULE_RE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
_BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s*&gt;\s?(.*)$")  # matched after escaping

# `***` is a bold and an italic marker side by side, so bold may hold whole `*italic*`
# spans (`***a***`, `**a *b***`) and otherwise opens on the last two stars (`***a** b*`).
_BOLD_RE = re.compile(
    r"\*\*((?:[^*\n]|\*(?!\s)[^*\n]+(?<!\s)\*(?!\*(?!\*)))+?|(?!\*).+?)\*\*"
)
_BOLD_ALT_RE = re.compile(r"(?<!\w)__(.+?)__(?!\w)")
_STRIKE_RE = re.compile(r"~~(.+?)~~")
# The inner \S guards keep arithmetic like "2 * 3 * 4" from reading as emphasis.
_ITALIC_RE = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
_ITALIC_ALT_RE = re.compile(r"(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(((?:[^()\s]|\([^()\s]*\))+)\)")
# ASCII only and without "*", so text or a marker written right after a URL is not taken in;
# trailing "_" and "~" close emphasis around it.
_BARE_URL_RE = re.compile(r"https?://[!-)+-;=?-~]*[!-)+-;=?-^`-}]")

_TAG_RE = re.compile(r"<(/?)(\w+)")
_PLACEHOLDER_RE = re.compile("\x00(\\d+)\x00")


def to_telegram_html(text: str, *, whole_lines: bool = True) -> str:
    """Render markdown as the HTML subset Telegram accepts."""
    if not text:
        return ""

    # Code and tables are rendered first and parked behind placeholders so the
    # inline passes below cannot reinterpret their contents as formatting.
    parked: list[str] = []

    def park(rendered: str) -> str:
        parked.append(rendered)
        return f"\x00{len(parked) - 1}\x00"

    def fence(lang: str, code: str) -> str:
        lang = lang.strip()
        attr = f' class="language-{html.escape(lang, quote=True)}"' if lang else ""
        return park(f"<pre><code{attr}>{html.escape(code, quote=False)}</code></pre>")

    text = replace_fenced_blocks(text, lambda info, code, _block: fence(info, code))
    # Whatever the line scan leaves, e.g. a fence closed on the code's own line.
    text = _FENCE_RE.sub(lambda m: fence(m.group(1) or "", m.group(2)), text)
    text = _TABLE_RE.sub(lambda m: park(_render_table(m.group(0))), text)
    text = _INLINE_CODE_RE.sub(
        lambda m: park(f"<code>{html.escape(m.group(1), quote=False)}</code>"), text
    )

    text = html.escape(text, quote=False)
    text = "\n".join(_render_line(line, whole_lines) for line in text.split("\n"))
    text = _render_inline(text)

    text = _PLACEHOLDER_RE.sub(lambda m: parked[int(m.group(1))], text)
    return text.strip()


def _render_table(block: str) -> str:
    """Lay a markdown table out as fixed-width text inside <pre>."""
    rows = []
    for i, line in enumerate(block.strip().split("\n")):
        # The table pattern makes sure of a pipe at both ends; "\|" is a pipe inside a cell.
        cells = [c.strip().replace("\\|", "|") for c in _CELL_SPLIT_RE.split(line.strip()[1:-1])]
        # Only the second row can be the separator: dashes further down are values.
        if i == 1 and all(_DIVIDER_CELL_RE.match(c) for c in cells if c):
            continue  # the |---|---| separator has no visual role here
        rows.append(cells)
    if not rows:
        return ""

    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    sizes = [max(len(r[i]) for r in rows) for i in range(width)]
    lines = ["  ".join(c.ljust(sizes[i]) for i, c in enumerate(r)).rstrip() for r in rows]
    return f"<pre>{html.escape(chr(10).join(lines), quote=False)}</pre>"


def _render_line(line: str, whole_lines: bool = True) -> str:
    m = (whole_lines and _CLOSED_HEADING_RE.match(line)) or _HEADING_RE.match(line)
    if m:
        return f"<b>{m.group(1).strip()}</b>" if m.group(1).strip() else ""
    if _RULE_RE.match(line):
        return "—" * 12
    m = _QUOTE_RE.match(line)
    if m:
        return f"<blockquote>{m.group(1)}</blockquote>"
    m = _BULLET_RE.match(line)
    if m:
        return f"{m.group(1)}• {m.group(2)}"
    return line


def _wrap(tag: str):
    """Build a ``sub`` callback that puts a match's first group inside ``tag``.

    Markers that overlap another style's (``**a ~~b** c~~``) stay as written:
    Telegram rejects the whole message when tags cross.
    """
    def wrap(m: re.Match) -> str:
        inner = m.group(1)
        opened = []
        for closing, name in _TAG_RE.findall(inner):
            if not closing:
                opened.append(name)
            elif not opened or opened.pop() != name:
                return m.group(0)
        return m.group(0) if opened else f"<{tag}>{inner}</{tag}>"

    return wrap


def _render_inline(text: str) -> str:
    links = {}
    source = text

    def park(rendered: str) -> str:
        token = f"\x01link{len(links)}\x01"
        while token in source:
            token += "\x01"
        links[token] = rendered
        return token

    def emphasis(value: str) -> str:
        value = _BARE_URL_RE.sub(lambda m: park(m.group(0)), value)
        value = _BOLD_RE.sub(_wrap("b"), value)
        value = _BOLD_ALT_RE.sub(_wrap("b"), value)
        value = _STRIKE_RE.sub(_wrap("s"), value)
        value = _ITALIC_RE.sub(_wrap("i"), value)
        return _ITALIC_ALT_RE.sub(_wrap("i"), value)

    def link(m: re.Match) -> str:
        url = m.group(2).replace('"', "&quot;")
        return park(f'<a href="{url}">{emphasis(m.group(1))}</a>')

    # URLs are not Markdown source. Park the anchor while surrounding prose
    # is formatted, then restore it with the separately formatted label.
    text = emphasis(_LINK_RE.sub(link, text))
    # Newest first: a link's label may hold the token of a bare URL parked before it.
    for token, rendered in reversed(list(links.items())):
        text = text.replace(token, rendered)
    return text
