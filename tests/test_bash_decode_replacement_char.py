"""A U+FFFD in the output is content, not a decoding failure.

`decode_output` used to decode strictly and then test the *result* for `\ufffd`:

```python
text = data.decode("utf-8")      # never substitutes U+FFFD: it raises
if "\ufffd" not in text:
    return text
strict = text                    # decoded fine, but we fall through anyway
```

A strict decode cannot produce a replacement character, so that branch only ever
fired when the command's own output contained one -- a filename printed with
`errors="replace"`, a log line copied from a broken source. Those bytes were then
re-decoded as the console code page, so one such character turned the whole
output, including the parts that were plain Chinese, into `锟斤拷`-style mojibake.
"""
import locale

from agent.tools.bash import decode


def _chinese_windows(monkeypatch):
    monkeypatch.setattr(decode.sys, "platform", "win32")
    monkeypatch.setattr(locale, "getpreferredencoding", lambda do_setlocale=True: "utf-8")
    monkeypatch.setattr(locale, "getencoding", lambda: "cp936", raising=False)


def test_a_replacement_character_in_utf8_output_is_preserved(monkeypatch):
    _chinese_windows(monkeypatch)
    text = "无法读取 a\ufffdb.txt"

    assert decode.decode_output(text.encode("utf-8")) == text


def test_more_than_one_bad_character_does_not_change_the_verdict(monkeypatch):
    """The rest of the line is valid UTF-8 and must not be re-decoded."""
    _chinese_windows(monkeypatch)
    text = "无法读取 a\ufffdb\ufffdc.txt"

    decoded = decode.decode_output(text.encode("utf-8"))

    assert decoded == text
    assert "锟" not in decoded


def test_gbk_output_still_falls_back_to_the_console_code_page(monkeypatch):
    """The reason the fallback exists: `dir` prints CP936 bytes."""
    _chinese_windows(monkeypatch)
    text = "系统找不到指定的路径。"

    assert decode.decode_output(text.encode("gbk")) == text


def test_invalid_bytes_are_replaced_when_there_is_no_code_page(monkeypatch):
    monkeypatch.setattr(decode.sys, "platform", "linux")

    assert decode.decode_output(b"ok\xff") == "ok\ufffd"


def test_plain_utf8_is_unchanged(monkeypatch):
    monkeypatch.setattr(decode.sys, "platform", "win32")

    assert decode.decode_output("系统找不到指定的路径。".encode("utf-8")) == "系统找不到指定的路径。"
    assert decode.decode_output(b"") == ""
