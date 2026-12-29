import pytest

from channel.telegram.telegram_markdown import to_telegram_html


def test_crlf_table_renders_as_one_block_without_divider():
    markdown = "| A | B |\r\n|---|---|\r\n| a | b |"
    assert to_telegram_html(markdown) == "<pre>A  B\na  b</pre>"


def test_table_keeps_following_heading_on_its_own_line():
    markdown = "| A | B |\n|---|---|\n| a | b |\n# Next"
    assert to_telegram_html(markdown) == "<pre>A  B\na  b</pre>\n<b>Next</b>"


def test_table_preserves_blank_line_before_prose():
    assert to_telegram_html("| A |\n|---|\n\nText") == "<pre>A</pre>\n\nText"


@pytest.mark.parametrize("divider", ["|-|-|", "|:-:|:-:|", "| :- | -: |", "|---|---|"])
def test_divider_row_is_not_shown(divider):
    markdown = f"| A | B |\n{divider}\n| a | b |"
    assert to_telegram_html(markdown) == "<pre>A  B\na  b</pre>"


def test_row_of_dashes_in_the_body_is_kept():
    markdown = "| Mon | Tue |\n|---|---|\n| 1 | 2 |\n| -- | -- |\n| - | - |"
    assert to_telegram_html(markdown) == "<pre>Mon  Tue\n1    2\n--   --\n-    -</pre>"


def test_escaped_pipe_stays_in_its_cell():
    markdown = "| Command | Use |\n|---|---|\n| `ps \\| grep x` | find |\n| ls | list |"
    assert to_telegram_html(markdown) == (
        "<pre>Command        Use\n`ps | grep x`  find\nls             list</pre>"
    )
