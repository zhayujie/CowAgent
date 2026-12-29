"""Decode text files that are not UTF-8, and encode them again after a change.

Excel and many other programs save text in the code page of the system, which is
GBK on Chinese Windows.
"""

import codecs
import locale
import os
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

# With fewer non-ASCII bytes than this, chardet takes some lists of Chinese
# names for Korean, Japanese or Big5.
_ENOUGH_BYTES = 200

# Big5 text has these in GB18030. chardet 5 and 6 take some of it for GB2312.
_PRIVATE_USE = re.compile("[\ue000-\uf8ff]")

# Parsers of these formats expect UTF-8 without a byte order mark. CowAgent reads
# its own Markdown files that way, too.
_UTF8_FORMATS = (".json", ".yaml", ".yml", ".toml", ".md")

# How a web page, a stylesheet and an XML file say that they are UTF-8. XML that
# names no encoding is UTF-8, too.
_SAYS_UTF8 = re.compile(
    r"""<meta\s[^>]*charset\s*=\s*["']?utf-?8
    | \A\s*@charset\s+["']utf-?8
    | \A\s*<\?xml(?![^>]*\sencoding\s*=\s*["'](?!utf-?8))""",
    re.IGNORECASE | re.VERBOSE,
)
# The line "# coding: gbk" of a Python or Ruby script (PEP 263).
_CODING_LINE = re.compile(r"\A(?:.*\n)?[ \t]*#.*?coding[:=][ \t]*([-\w.]+)", re.ASCII)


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


def needs_plain_utf8(path: str, text: str, encoding: str) -> bool:
    """Whether a file with this text is broken unless it's UTF-8 without a byte order mark.

    ``encoding`` is the one that the file has now.
    """
    extension, head = os.path.splitext(path)[1].lower(), text[:1024]
    if extension in _UTF8_FORMATS:
        return True
    if encoding == "utf-8":
        # A byte order mark breaks the first line of a script.
        return extension in (".sh", ".bat", ".cmd") or text.startswith("#!")
    if extension in (".py", ".rb"):
        coding = _CODING_LINE.match(head)
        return not coding or coding.group(1).lower() in ("utf-8", "utf8")
    if extension in (".bat", ".cmd"):
        return re.search(r"\bchcp\s+65001", head, re.IGNORECASE) is not None
    return _SAYS_UTF8.search(head) is not None


def encode_text(text: str, encoding: str, original: bytes) -> bytes:
    """Encode the new text of a file that decode_text decoded from ``original``.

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
    # Keep each occurrence: equal text can have different original bytes.
    lines = {}
    for line in reversed(original.split(b"\n")):
        lines.setdefault(line.decode(encoding), []).append(line)
    return b"\n".join(lines[line].pop() if lines.get(line) else line.encode(encoding)
                      for line in text.split("\n"))


def missing_characters(text: str, encoding: str) -> str:
    """The characters of the text that the encoding doesn't have, for a message."""
    missing = []
    for char in dict.fromkeys(text):
        try:
            char.encode(encoding)
        except UnicodeEncodeError:
            missing.append(f"{char!r} (U+{ord(char):04X})")
    shown = ", ".join(missing[:10])
    return shown if len(missing) <= 10 else f"{shown} and {len(missing) - 10} more"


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
