"""Decode text files that are not UTF-8.

Excel and many other programs save text in the code page of the system, which is
GBK on Chinese Windows.
"""

import codecs
import locale
import re
import sys
from typing import Iterator, Tuple

# What chardet calls the East Asian encodings, with the codec that knows all of
# their characters, those that Windows added included.
_CJK_CODECS = {
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "gb18030": "gb18030",
    "big5": "cp950",
    "shift_jis": "cp932",
    "cp932": "cp932",
    "euc-jp": "euc_jp",
    "euc-kr": "cp949",
    "cp949": "cp949",
}

# chardet is slow on large files, and this much tells it enough.
_SAMPLE_BYTES = 64 * 1024


def decode_text(data: bytes) -> Tuple[str, str]:
    """Return the text of a file and the name of its encoding.

    Raises the UnicodeDecodeError of the attempt with UTF-8 if the encoding can't
    be told, or if the data is not text.
    """
    try:
        return data.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError as error:
        for name, required in _candidates(data):
            try:
                if required:
                    data.decode(required)
                return data.decode(name), name
            except (UnicodeDecodeError, LookupError):
                pass
        raise error


def system_code_page() -> str:
    """The ANSI code page of Windows, or an empty string on another system."""
    if sys.platform != "win32":
        return ""
    # getpreferredencoding() is always UTF-8 in Python's UTF-8 mode, and
    # getencoding() exists since 3.11.
    getencoding = getattr(locale, "getencoding", None)
    return getencoding() if getencoding else locale.getpreferredencoding(False)


def _candidates(data: bytes) -> Iterator[Tuple[str, str]]:
    """Codecs to try, each with a stricter one that has to accept the data too, or ""."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        yield "utf-16", ""
        return
    if b"\0" in data:
        return  # Not text: no encoding below uses a NUL byte.

    import chardet
    start = re.search(rb"[\x80-\xff]", data).start()
    guess = chardet.detect(data[start:start + _SAMPLE_BYTES])["encoding"] or ""
    codec = _CJK_CODECS.get(guess.lower())
    if codec:
        yield codec, ""
    code_page = system_code_page()
    if code_page:
        yield code_page, ""
    # A file with a few Chinese words is too little for chardet. In GB2312 both
    # bytes of a character are above 0xA0, which a Western text doesn't fit.
    yield "gb18030", "gb2312"
