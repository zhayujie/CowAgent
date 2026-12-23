"""Decode text files that are not UTF-8, and encode them again after an edit.

Excel and many other programs save text in the code page of the system, which is
GBK on Chinese Windows.
"""

import codecs
import locale
import re
import sys
from typing import Iterator, List, Tuple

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

# With fewer non-ASCII bytes than this, chardet takes some lists of Chinese
# names for Korean, Japanese or Big5.
_ENOUGH_BYTES = 200

# Big5 text has these in GB18030. chardet 5 and 6 take some of it for GB2312.
_PRIVATE_USE = re.compile("[\ue000-\uf8ff]")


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
                text = data.decode(name)
            except (UnicodeDecodeError, LookupError):
                continue
            if name != "gb18030" or not _PRIVATE_USE.search(text):
                return text, name
        raise error


def is_certain(data: bytes, encoding: str) -> bool:
    """Whether the encoding that decode_text found is certain enough to write in it."""
    if encoding not in ("cp949", "cp950", "euc_jp") or encoding == system_code_page():
        return True
    return _count_non_ascii(_sample(data)) >= _ENOUGH_BYTES


def encode_text(text: str, encoding: str, original: bytes) -> bytes:
    """Encode the edited text of a file that decode_text decoded from ``original``.

    The byte order mark stays, and every line that didn't change keeps its bytes.
    Raises UnicodeEncodeError for a character that the encoding doesn't have.
    """
    if encoding == "utf-8":
        bom = codecs.BOM_UTF8 if original.startswith(codecs.BOM_UTF8) else b""
        return bom + text.encode(encoding)
    if encoding == "utf-16":
        big_endian = original.startswith(codecs.BOM_UTF16_BE)
        return original[:2] + text.encode("utf-16-be" if big_endian else "utf-16-le")
    # Some characters have two codes in Shift_JIS and Big5, and Python doesn't
    # always write the one Windows does (the first character of 髙橋, a surname).
    lines = {line.decode(encoding): line for line in original.split(b"\n")}
    return b"\n".join(lines.get(line) or line.encode(encoding) for line in text.split("\n"))


def missing_characters(text: str, encoding: str) -> List[str]:
    """The characters of the text that the encoding doesn't have."""
    missing = []
    for char in dict.fromkeys(text):
        try:
            char.encode(encoding)
        except UnicodeEncodeError:
            missing.append(char)
    return missing


def system_code_page() -> str:
    """The ANSI code page of Windows, or an empty string on another system."""
    if sys.platform != "win32":
        return ""
    # getpreferredencoding() is always UTF-8 in Python's UTF-8 mode, and
    # getencoding() exists since 3.11.
    getencoding = getattr(locale, "getencoding", None)
    return getencoding() if getencoding else locale.getpreferredencoding(False)


def _sample(data: bytes) -> bytes:
    """The part of the data that begins with the first non-ASCII byte."""
    start = re.search(rb"[\x80-\xff]", data).start()
    return data[start:start + _SAMPLE_BYTES]


def _count_non_ascii(data: bytes) -> int:
    return len(re.findall(rb"[\x80-\xff]", data))


def _is_damaged_utf8(data: bytes) -> bool:
    """Whether most characters are valid UTF-8, as in a file with a few broken bytes."""
    text = data.decode("utf-8", "replace")
    broken = text.count("\ufffd")
    return sum(char > "\x7f" for char in text) - broken > broken


def _candidates(data: bytes) -> Iterator[Tuple[str, str]]:
    """Codecs to try, each with a stricter one that has to accept the data too, or ""."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        yield "utf-16", ""
        return
    if b"\0" in data:
        return  # Not text: no encoding below uses a NUL byte.

    sample = _sample(data)
    # A Western code page has a character for nearly every byte, so it would turn
    # a UTF-8 file with one broken byte into garbage.
    code_page = "" if _is_damaged_utf8(sample) else system_code_page()
    if code_page in ("cp932", "cp936", "cp949", "cp950") and _count_non_ascii(sample) < _ENOUGH_BYTES:
        yield codecs.lookup(code_page).name, ""

    import chardet
    guess = chardet.detect(sample)["encoding"] or ""
    codec = _CJK_CODECS.get(guess.lower())
    if codec == "gb18030":
        # Most of these files are GBK, and the programs that save it can't read
        # the characters that only GB18030 has.
        yield "gbk", ""
    if codec:
        yield codec, ""
    if code_page:
        yield code_page, ""
    # A file with a few Chinese words is too little for chardet. In GB2312 both
    # bytes of a character are above 0xA0, which a Western text doesn't fit.
    yield "gbk", "gb2312"
