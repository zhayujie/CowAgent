"""Decode subprocess output.

On Chinese Windows many built-in commands (`date`, `dir`, ...) emit CP936/GBK
bytes even after `chcp 65001`, so a plain UTF-8 decode turns them into mojibake
like `ϵͳ�޷�`. Try UTF-8 first, and fall back to the console/locale encoding
when the bytes are not valid UTF-8.
"""

import sys


def _fallback_encoding() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import locale
        # In Python's UTF-8 mode (PYTHONUTF8=1 / -X utf8, and the default from
        # Python 3.15) getpreferredencoding() always returns "utf-8", which
        # would skip the fallback. getencoding() (3.11+) still returns the
        # Windows code page.
        getencoding = getattr(locale, "getencoding", None)
        if getencoding is not None:
            return getencoding() or "gbk"
        return locale.getpreferredencoding(False) or "gbk"
    except Exception:
        return "gbk"


def decode_output(data: bytes, cut: bool = False) -> str:
    """``cut`` says the output may stop inside a character, because the command
    was killed; that last partial character is dropped."""
    if not data:
        return ""
    # A strict decode either succeeds or raises; it never substitutes U+FFFD.
    # Testing the *result* for one therefore only ever fired when the command's
    # output already contained that character, and then re-decoded perfectly
    # good UTF-8 as the console code page -- one replacement character anywhere
    # in the output turned the whole of it, Chinese included, into mojibake.
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        # Reported only when all the bytes before it are valid UTF-8.
        if cut and e.reason == "unexpected end of data":
            return data[:e.start].decode("utf-8")

    enc = _fallback_encoding()
    if enc and enc.lower() not in ("utf-8", "utf8"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            pass

    return data.decode("utf-8", errors="replace")
