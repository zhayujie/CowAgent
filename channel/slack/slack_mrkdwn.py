"""Markdown -> Slack mrkdwn.

Slack has its own markup: one star for bold, one tilde for strikethrough and
``<url|text>`` for links. It has no headings and no ~~~ code blocks.
"""

import re

from common.markdown_fence import replace_fenced_blocks

# Slack's own <...> syntax: user, channel and special mentions, dates and links.
_SLACK_TOKEN_RE = re.compile(
    r"<(?:@[UW][A-Z0-9]+|#C[A-Z0-9]+|!(?:here|channel|everyone|subteam\^|date\^)"
    r"|https?://|mailto:)[^<>\n]*>"
)
# A quote marker, already escaped, at the start of a line.
_ESCAPED_QUOTE_RE = re.compile(r"^[ \t]*(?:&gt;)+", re.M)

_INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")
# A block that is never closed, e.g. in a reply that was cut off: code to the end.
_OPEN_FENCE_RE = re.compile(r"^[ \t]*(?:`{3,}|~{3,}).*", re.M | re.S)
# Only targets Slack can open; a link to a local file stays as written.
_LINK_RE = re.compile(
    r"!?\[([^\]\n]+)\]\(<?((?:https?://|mailto:)(?:[^()\s<>]|\([^()\s<>]*\))+)>?(?:[ \t]+\"[^\"\n]*\")?\)"
)
# ASCII only and without "*", so text or a marker right after a URL is not taken in;
# trailing "_" and "~" close emphasis around it.
_BARE_URL_RE = re.compile(r"https?://[!-)+-;=?-~]*[!-)+-;=?-^`-}]")

_HEADING_RE = re.compile(r"^ {0,3}#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$", re.M)
# Not a "* * *" rule.
_BULLET_RE = re.compile(r"^([ \t]*)[*+][ \t]+(?=\S)(?![* \t]+$)", re.M)
# The \S guards keep arithmetic like "2 ** 3 ** 4" from reading as emphasis.
_BOLD_ITALIC_RE = re.compile(r"(?<!\*)\*\*\*(?=[^\s*])([^*\n]+)(?<=\S)\*\*\*(?!\*)")
_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*(?!\*)")
_ITALIC_RE = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
_STRIKE_RE = re.compile(r"~~(?=\S)(.+?)(?<=\S)~~")

# Stand-ins for the markers of bold text until the italic pass is done.
_OPEN, _CLOSE = "\x01", "\x02"
# Slack only reads a marker as one next to a space or punctuation, so "这是*重点*"
# needs an invisible space before it.
_GLUED_OPEN_RE = re.compile(f"(?<=\\w){_OPEN}")
_GLUED_CLOSE_RE = re.compile(f"{_CLOSE}(?=\\w)")
_ZERO_WIDTH_SPACE = "\u200b"

_CONTROL_RE = re.compile("[\x00-\x02]")
_PLACEHOLDER_RE = re.compile("\x00(\\d+)\x00")


def to_slack_mrkdwn(text: str) -> str:
    """Render markdown as Slack mrkdwn, with &, < and > in the text escaped.

    Mentions and links in Slack's own <...> syntax and quote markers at the
    start of a line keep working.
    """
    if not text:
        return ""

    text = _CONTROL_RE.sub("", text.replace("\r\n", "\n"))

    # Code and links are parked behind placeholders so the passes below cannot
    # read their contents as formatting.
    parked = []

    def park(rendered: str) -> str:
        parked.append(rendered)
        return f"\x00{len(parked) - 1}\x00"

    def fence(_info: str, code: str, block: str) -> str:
        if block.lstrip().startswith("~") and "```" not in code:
            block = f"```\n{code}```"
        return park(_escape(block))

    def link(m: re.Match) -> str:
        label = _BOLD_RE.sub(r"\1", m.group(1))
        return park(f"<{_escape(m.group(2)).replace('|', '%7C')}|{_escape(label)}>")

    text = replace_fenced_blocks(text, fence)
    text = _INLINE_CODE_RE.sub(lambda m: park(_escape(m.group(0))), text)
    text = _OPEN_FENCE_RE.sub(lambda m: park(_escape(m.group(0))), text)
    text = _SLACK_TOKEN_RE.sub(lambda m: park(m.group(0)), text)
    text = _LINK_RE.sub(link, text)
    text = _BARE_URL_RE.sub(lambda m: park(_escape(m.group(0))), text)

    text = _ESCAPED_QUOTE_RE.sub(lambda m: m.group().replace("&gt;", ">"), _escape(text))
    text = _BULLET_RE.sub(r"\1• ", text)
    text = _HEADING_RE.sub(_heading, text)
    text = _BOLD_ITALIC_RE.sub(f"{_OPEN}_\\1_{_CLOSE}", text)
    text = _BOLD_RE.sub(f"{_OPEN}\\1{_CLOSE}", text)
    text = _ITALIC_RE.sub(r"_\1_", text)
    text = _STRIKE_RE.sub(r"~\1~", text)
    text = _GLUED_OPEN_RE.sub(_ZERO_WIDTH_SPACE + _OPEN, text)
    text = _GLUED_CLOSE_RE.sub(_CLOSE + _ZERO_WIDTH_SPACE, text)
    text = text.replace(_OPEN, "*").replace(_CLOSE, "*")

    # A link's label may hold inline code or a URL parked before it.
    while _PLACEHOLDER_RE.search(text):
        text = _PLACEHOLDER_RE.sub(lambda m: parked[int(m.group(1))], text)
    return text


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _heading(m: re.Match) -> str:
    title = _BOLD_RE.sub(r"\1", m.group(1))
    return f"{_OPEN}{title}{_CLOSE}" if title else ""
