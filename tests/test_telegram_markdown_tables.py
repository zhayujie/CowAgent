from channel.telegram.telegram_markdown import to_telegram_html


def test_table_keeps_following_heading_on_its_own_line():
    markdown = "| A | B |\n|---|---|\n| a | b |\n# Next"
    assert to_telegram_html(markdown) == "<pre>A  B\na  b</pre>\n<b>Next</b>"


def test_table_preserves_blank_line_before_prose():
    assert to_telegram_html("| A |\n|---|\n\nText") == "<pre>A</pre>\n\nText"
