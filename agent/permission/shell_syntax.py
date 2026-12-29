"""Reading a POSIX command line the way the shell will run it.

The permission checks lex a line with ``shlex``, which is not a shell: it
keeps ``"$(cmd)"`` as one word, chokes on an apostrophe inside a here-document,
and reads ``$'-o'`` as ``$-o``. The helpers here rewrite a line into something
``shlex`` reads faithfully, and pull out the commands it substitutes so they
can be classified on their own. Anything that cannot be read statically comes
back as None, so callers fail closed.
"""

from __future__ import annotations

import re
import shlex
from typing import List, Optional, Sequence, Tuple

# A line break ends a command, like ``;``.
_OPERATOR_CHARS = set("<>&|;()\n")

# Characters that structure a line only when unquoted. Quoted ones are swapped
# for private-use code points while lexing, so they stay part of their word.
_STRUCTURAL = "<>&|;()\n{}"
_MASK = {char: chr(0xE000 + n) for n, char in enumerate(_STRUCTURAL)}
_UNMASK = str.maketrans({masked: char for char, masked in _MASK.items()})

# Put in front of an expansion while lexing: in double quotes, or bare.
_QUOTED_EXPANSION, _BARE_EXPANSION = "\ue100", "\ue101"
_MARKS = str.maketrans("", "", _QUOTED_EXPANSION + _BARE_EXPANSION)
_EXPANSION_RE = re.compile(r"\$[A-Za-z_0-9{(@*#?!$-]|\x00")
_BRACE_EXPANSION_RE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
# Variables the shell itself keeps, which hold paths rather than options.
_PATH_VARIABLE_RE = re.compile(r"\$(?:(?:HOME|PWD)(?![A-Za-z0-9_])|\{(?:HOME|PWD)\})")

# Arithmetic naming a variable, and the parameter forms that evaluate one, so
# what they do depends on a value not written on the line.
_ARITHMETIC_NAME_RE = re.compile(r"(?<![\w#])[A-Za-z_]|[$`]")
# Operands that are always a number.
_NUMBER_SOURCE_RE = re.compile(
    r"\$[?#]|\$\(\s*date\s+\+(?:%[sjYmdHMSN])+\s*\)"
    r"|\$\([^()$`;&<>]*\|\s*wc\s+-[lwc]\s*\)|\$\(\s*wc\s+-[lwc]\s*<\s*[\w./-]+\s*\)"
)
_EVALUATING_PARAMETER_RE = re.compile(
    r"\$\["
    r"|\$\{[^}]*@P\}"
    r"|\$\{![A-Za-z_]\w*\}"
    r"|\$\{[#!]?\w+\[(?![0-9@*]+\])"
    r"|\$\{\w+:(?![-=?+])(?![\s0-9()+-]*(?::[\s0-9()+-]*)?\})"
)

# ``<(cmd)`` / ``>(cmd)``: shlex emits ``<(`` as a plain token.
_PROCESS_SUBST_CHARS = frozenset({"<", ">"})

# Placeholder for a substitution passed as an argument; neither gate reads it.
SUBSTITUTION = "\x00"

_CASE_RE = re.compile(r"(?:^|[;&|(\n])\s*case\s")
_ESAC_RE = re.compile(r"\besac\b")

# Characters that end an unquoted shell word.
_WORD_BREAK = frozenset(" \t\n;&|<>()")

# Escapes bash decodes inside $'...'.
_ANSI_C_ESCAPES = {
    "a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n",
    "r": "\r", "t": "\t", "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?",
}

_ANSI_C_HEX_WIDTH = {"x": 2, "u": 4, "U": 8}


class Word(str):
    """A word that is not plain text: it holds quoted characters that would
    otherwise read as syntax, or parts only known when the line runs.

    ``open``: it could turn into any argument, an option included.
    ``splits``: it could turn into several words.
    """

    open = False
    splits = False


def is_operator(token: str) -> bool:
    if isinstance(token, Word):
        return False
    return bool(token) and all(ch in _OPERATOR_CHARS for ch in token)


def long_option(name: str, options: Sequence[str]) -> Optional[str]:
    """Resolve a long option as getopt_long does: exact, or a unique prefix."""
    if name in options:
        return name
    matches = [option for option in options if option.startswith(name)]
    return matches[0] if name and len(matches) == 1 else None


def abbreviates(arg: str, options: Sequence[str]) -> bool:
    """Whether ``--name[=value]`` could be any of ``options``, abbreviated or not."""
    name = arg[2:].split("=", 1)[0] if arg.startswith("--") else ""
    return bool(name) and any(option.startswith(name) for option in options)


def _mask_quoted(line: str) -> str:
    out: List[str] = []
    quote = ""
    i, n = 0, len(line)
    while i < n:
        char = line[i]
        if char == "\\" and quote != "'" and i + 1 < n:
            following = line[i + 1]
            if following in _MASK:
                # Inside double quotes the backslash stays.
                out.append(("\\" if quote else "") + _MASK[following])
            else:
                out.append(char + following)
            i += 2
            continue
        if quote != "'" and _EXPANSION_RE.match(line, i):
            out.append(_QUOTED_EXPANSION if quote else _BARE_EXPANSION)
        if quote:
            if char == quote:
                quote = ""
            else:
                char = _MASK.get(char, char)
        elif char in "'\"":
            quote = char
        out.append(char)
        i += 1
    return "".join(out)


def lex_line(line: str) -> Optional[List[str]]:
    """Words and operators of ``line``, or None when it cannot be lexed.

    Comments must already be gone (see :func:`normalize_line`): the lexer's own
    would start at any ``#``, even inside a word.
    """
    lexer = shlex.shlex(_mask_quoted(line), posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    words: List[str] = []
    for token in tokens:
        plain = token.translate(_MARKS).translate(_UNMASK)
        braces = bool(_BRACE_EXPANSION_RE.search(token))
        if plain == token and not braces:
            words.append(token)
            continue
        word = Word(plain)
        word.splits = braces or _BARE_EXPANSION in token
        word.open = braces or _is_open(token)
        words.append(word)
    return words


def _is_open(token: str) -> bool:
    found = re.search(f"[{_QUOTED_EXPANSION}{_BARE_EXPANSION}]", token)
    if not found:
        return False
    rest = token.translate(_MARKS)
    if len(_PATH_VARIABLE_RE.findall(rest)) == len(_EXPANSION_RE.findall(rest)):
        return False
    prefix = token[:found.start()]
    # Text in front that is not a dash keeps a quoted expansion an operand.
    return _BARE_EXPANSION in token or not prefix or prefix.startswith("-")


def cmd_to_posix(line: str) -> str:
    """Rewrite cmd.exe quoting for the lexer: ``'`` is an ordinary character,
    ``^`` makes the next one ordinary outside double quotes, and a ``"`` that
    never closes runs to the end of the line. ``^&`` still counts as ``&``: in a
    pipe a second cmd reads the line again without the ``^``."""
    out: List[str] = []
    quoted = False
    i = 0
    while i < len(line):
        char = line[i]
        if char == '"':
            quoted = not quoted
        elif char == "'" and not quoted:
            char = "\\'"
        elif char == "^" and not quoted:
            following = line[i + 1:i + 2]
            char = {'"': '\\"', "^": "^"}.get(following, "")
            i += bool(char)
        out.append(char)
        i += 1
    return "".join(out) + ('"' if quoted else "")


_PWSH_QUOTES = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
})


def pwsh_to_posix(line: str) -> Optional[str]:
    """Rewrite PowerShell syntax for the lexer: typographic quotes, the backtick
    escape, comments and script blocks."""
    line = line.translate(_PWSH_QUOTES)
    out: List[str] = []
    quote = ""
    i, n = 0, len(line)
    while i < n:
        char = line[i]
        if quote != "'" and char == "`" and i + 1 < n:
            if line[i + 1] != "\n":
                out.append("\\" + line[i + 1])
            i += 2
            continue
        if quote:
            if char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char == "#" and (not out or out[-1][-1:] in (" ", "\t", "\n", ";", "|", "&", "(")):
            # A line comment.
            end = line.find("\n", i)
            i = n if end < 0 else end
            continue
        elif line.startswith("<#", i):
            end = line.find("#>", i + 2)
            if end < 0:
                return None
            out.append(" ")
            i = end + 2
            continue
        elif line.startswith("${", i):
            end = line.find("}", i + 2)
            if end < 0:
                return None
            out.append(line[i:end + 1])
            i = end + 1
            continue
        elif char in "{}":
            char = " ; "
        out.append(char)
        i += 1
    return "".join(out)


def _heredoc_body(text: str, i: int, heredoc: Tuple[str, bool, bool]) -> Tuple[List[str], int]:
    """The lines of the here-document starting at ``text[i]``, and the index
    past its terminator."""
    word, _, strip_tabs = heredoc
    body: List[str] = []
    while i < len(text):
        end = text.find("\n", i)
        end = len(text) if end < 0 else end
        line = text[i:end]
        i = min(end + 1, len(text))
        if (line.lstrip("\t") if strip_tabs else line) == word:
            break
        body.append(line)
    return body, i


def _read_backticks(text: str, i: int) -> Tuple[Optional[str], int]:
    """The command in the backquotes opening at ``text[i]`` and the index just
    past them, or ``(None, len(text))`` when they never close."""
    body: List[str] = []
    i += 1
    while i < len(text):
        char = text[i]
        if char == "`":
            return "".join(body), i + 1
        if char == "\\" and i + 1 < len(text):
            # One level of escaping belongs to the backquotes themselves.
            if text[i + 1] not in "\\`$":
                body.append(char)
            body.append(text[i + 1])
            i += 2
            continue
        body.append(char)
        i += 1
    return None, len(text)


def _closing_double_quote(text: str, i: int) -> int:
    """Index just past the ``"`` that closes a string whose body starts at ``i``, or -1."""
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if text.startswith("$(", i):
            i = _matching_paren(text, i + 2)
            if i < 0:
                return -1
            continue
        if char == '"':
            return i + 1
        i += 1
    return -1


def _matching_paren(text: str, i: int) -> int:
    """Index just past the ``)`` closing a group whose body starts at ``i``, or -1.

    Quotes, comments and here-document bodies inside the group are skipped, so
    ``$(echo ")")`` closes where the shell closes it.
    """
    depth = 1
    word_start = True
    pending: List[Tuple[str, bool, bool]] = []
    while i < len(text):
        char = text[i]
        starts, word_start = word_start, char in " \t\n;&|("
        if char == "\\":
            i += 2
            continue
        if char == "#" and starts:
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
            continue
        if char == "\n" and pending:
            i += 1
            for heredoc in pending:
                _, i = _heredoc_body(text, i, heredoc)
            pending = []
            continue
        if text.startswith("<<", i) and not text.startswith("<<<", i) and text[i - 1:i] != "<":
            j = i + 2
            strip_tabs = text.startswith("-", j)
            j += int(strip_tabs)
            while j < len(text) and text[j] in " \t":
                j += 1
            word, quoted, end = _read_word(text, j)
            # A number there is a shift, as in `$((1<<2))`.
            if word and not word.isdigit():
                pending.append((word, quoted, strip_tabs))
                i = end
                continue
        if char == "`":
            _, i = _read_backticks(text, i)
            continue
        if text.startswith("$'", i):
            _, i = _decode_ansi_c(text, i + 2)
            continue
        if char == "'":
            end = text.find("'", i + 1)
            if end < 0:
                return -1
            i = end + 1
            continue
        if char == '"':
            i = _closing_double_quote(text, i + 1)
            if i < 0:
                return -1
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if not depth:
                return i + 1
        i += 1
    return -1


def _arithmetic_end(text: str, i: int) -> Optional[int]:
    """For the ``((`` or ``$((`` at ``text[i]``: the index past its ``))``, -1
    when it is really a group inside a group, or None when unbalanced.

    It is arithmetic only if the first unmatched ``)`` is followed by another.
    """
    close = _matching_paren(text, text.index("(", i) + 2)
    if close < 0:
        return None
    return close + 1 if text.startswith(")", close) else -1


def _names_a_value(expression: str) -> bool:
    return bool(_ARITHMETIC_NAME_RE.search(_NUMBER_SOURCE_RE.sub("0", expression)))


def _decode_ansi_c(text: str, i: int) -> Tuple[Optional[str], int]:
    """Decode the body of ``$'...'`` starting at ``text[i]``.

    Returns the string bash passes and the index just past the closing quote,
    or ``(None, len(text))`` when the quote never closes.
    """
    out: List[str] = []
    while i < len(text):
        char = text[i]
        if char == "'":
            # bash stops the word at a NUL byte.
            return "".join(out).split("\x00", 1)[0], i + 1
        if char != "\\" or i + 1 >= len(text):
            out.append(char)
            i += 1
            continue
        escape = text[i + 1]
        if escape in _ANSI_C_ESCAPES:
            out.append(_ANSI_C_ESCAPES[escape])
            i += 2
        elif escape in "01234567":
            digits = re.match(r"[0-7]{1,3}", text[i + 1:]).group()
            out.append(chr(int(digits, 8) & 0xFF))
            i += 1 + len(digits)
        elif escape in _ANSI_C_HEX_WIDTH:
            match = re.match(r"[0-9A-Fa-f]{1,%d}" % _ANSI_C_HEX_WIDTH[escape], text[i + 2:])
            if match:
                out.append(chr(min(int(match.group(), 16), 0x10FFFF)))
                i += 2 + len(match.group())
            else:
                out.append(text[i:i + 2])
                i += 2
        elif escape == "c" and i + 2 < len(text):
            out.append(chr(ord(text[i + 2]) & 0x1F))
            i += 3
        else:
            out.append(text[i:i + 2])
            i += 2
    return None, len(text)


def _read_word(text: str, i: int) -> Tuple[Optional[str], bool, int]:
    """Read the shell word at ``text[i]``: (unquoted text, whether quoted, end).

    The text is None when the word cannot be read statically.
    """
    out: List[str] = []
    quoted = False
    while i < len(text) and text[i] not in _WORD_BREAK:
        char = text[i]
        if char in "$`":
            return None, quoted, i
        if char == "\\" and i + 1 < len(text):
            out.append(text[i + 1])
            quoted = True
            i += 2
            continue
        if char in "'\"":
            end = text.find(char, i + 1)
            if end < 0:
                return None, quoted, len(text)
            out.append(text[i + 1:end])
            quoted = True
            i = end + 1
            continue
        out.append(char)
        i += 1
    return "".join(out), quoted, i


def _inner_substitutions(body: str) -> Optional[List[str]]:
    """The ``$(...)`` commands run by text that is otherwise data: an unquoted
    here-document body, or an arithmetic expression."""
    found: List[str] = []
    i = 0
    while i < len(body):
        if body[i] == "\\":
            i += 2
            continue
        if body[i] == "`":
            inner, i = _read_backticks(body, i)
            if inner is None:
                return None
            found.append(inner)
            continue
        if body.startswith("$(", i):
            arithmetic = _arithmetic_end(body, i) if body.startswith("$((", i) else -1
            if arithmetic is None:
                return None
            if arithmetic < 0:
                end = _matching_paren(body, i + 2)
                if end < 0:
                    return None
                found.append(body[i + 2:end - 1])
                i = end
                continue
        i += 1
    return found


def _starts_word(out: Sequence[str]) -> bool:
    """Whether the next character begins a word, given what was read so far.

    ``)`` is left out: after ``$(...)`` the word goes on.
    """
    if not out:
        return True
    last = out[-1]
    if len(last) == 2 and last[0] == "\\":
        return False
    return last[-1:] in (" ", "\t", "\n", ";", "&", "|", "(", "<", ">")


def normalize_line(
    command: str, posix: bool = True, comments: bool = True,
    evaluated: Optional[List[str]] = None,
) -> Optional[Tuple[str, List[str]]]:
    """Rewrite ``command`` into what the lexer below can read faithfully.

    - here-document bodies are data, so they are dropped (an apostrophe in
      prose used to fail the whole line); an unquoted body still runs its
      ``$(...)``, and those commands are returned for classification;
    - ``$'...'`` becomes the single-quoted string bash would pass, so
      ``sort $'-o' f`` is read as ``sort -o f``;
    - comments and backslash-newline continuations are removed, as the shell
      does, so neither can shift what the scanners consider quoted.

    The first two are POSIX syntax: PowerShell has none of it, and there
    ``((x))`` is plain grouping, so ``posix`` turns them off. ``comments`` is
    off for cmd, which has no ``#`` comment.

    Forms that evaluate a variable's value are appended to ``evaluated``, when
    that list is given.

    Returns None when the line cannot be read statically.
    """
    evaluated = [] if evaluated is None else evaluated
    out: List[str] = []
    expansions: List[str] = []
    pending: List[Tuple[str, bool, bool]] = []
    quote = ""
    i, n = 0, len(command)
    while i < n:
        char = command[i]
        if quote == "'":
            out.append(char)
            if char == "'":
                quote = ""
            i += 1
            continue
        if char == "\\" and command.startswith("\n", i + 1):
            i += 2
            continue
        if char == "\\" and i + 1 < n:
            out.append(command[i:i + 2])
            i += 2
            continue
        if posix and char == "$":
            form = _EVALUATING_PARAMETER_RE.match(command, i)
            if form:
                evaluated.append(form.group())
            if quote and command.startswith("$((", i):
                end = _arithmetic_end(command, i) or 0
                if end > 0 and _names_a_value(command[i + 3:end - 2]):
                    evaluated.append(command[i:end])
        if posix and char == "`":
            body, i = _read_backticks(command, i)
            if body is None:
                return None
            expansions.append(body)
            out.append(SUBSTITUTION)
            continue
        if quote == '"':
            if posix and command.startswith("$(", i) and not command.startswith("$((", i):
                # Kept whole: it is read as a command line of its own.
                end = _matching_paren(command, i + 2)
                if end > 0:
                    out.append(command[i:end])
                    i = end
                    continue
            out.append(char)
            if char == '"':
                quote = ""
            i += 1
            continue
        if comments and char == "#" and _starts_word(out):
            end = command.find("\n", i)
            i = n if end < 0 else end
            continue
        if posix and command.startswith("$'", i):
            value, i = _decode_ansi_c(command, i + 2)
            if value is None:
                return None
            out.append("'" + value.replace("'", "'\"'\"'") + "'")
            continue
        if posix and command.startswith('$"', i):
            # Locale translation: the string itself, double-quoted.
            i += 1
            continue
        if posix and (command.startswith("$((", i) or command.startswith("((", i)):
            # Arithmetic. It yields a number (or, as a command, a status), so
            # it is replaced by one; only the commands it substitutes run.
            end = _arithmetic_end(command, i)
            if end is None:
                return None
            if end > 0:
                start = command.index("(", i) + 2
                found = _inner_substitutions(command[start:end - 2])
                if found is None:
                    return None
                expansions.extend(found)
                if _names_a_value(command[start:end - 2]):
                    evaluated.append(command[i:end])
                out.append("0" if char == "$" else "true")
                i = end
                continue
        if posix and command.startswith("<<", i) and not command.startswith("<<<", i):
            j = i + 2
            strip_tabs = command.startswith("-", j)
            j += int(strip_tabs)
            while j < n and command[j] in " \t":
                j += 1
            word, quoted, end = _read_word(command, j)
            if not word:
                return None
            pending.append((word, quoted, strip_tabs))
            out.append(command[i:end])
            i = end
            continue
        if char == "\n" and pending:
            out.append(char)
            i += 1
            for heredoc in pending:
                body, i = _heredoc_body(command, i, heredoc)
                if not heredoc[1]:
                    found = _inner_substitutions("\n".join(body))
                    if found is None:
                        return None
                    expansions.extend(found)
                    text = "\n".join(body)
                    evaluated.extend(m.group() for m in _EVALUATING_PARAMETER_RE.finditer(text))
                    evaluated.extend(
                        m.group() for m in re.finditer(r"\$\(\([^)]*", text)
                        if _names_a_value(m.group()[3:])
                    )
            pending = []
            continue
        if char in "'\"":
            quote = char
        out.append(char)
        i += 1
    return "".join(out), expansions


def split_substitutions(command: str, posix: bool = True) -> Optional[Tuple[str, List[str]]]:
    """Pull the bodies of ``<(...)``, ``>(...)`` and ``$(...)`` out of ``command``.

    Returns the outer line with each substitution collapsed to a placeholder,
    plus the bodies to classify on their own, or None when one is unbalanced.
    The lexer would split a bare one at its parentheses, and the words after it
    would read as another command. Single quotes keep everything literal.
    Outside POSIX shells ``$((`` is a subexpression holding a group, not
    arithmetic.
    """
    bodies: List[str] = []
    out: List[str] = []
    quote = ""
    depth_in_quote = 0
    substituted_in_quote = False
    i, n = 0, len(command)
    while i < n:
        char = command[i]
        if quote == "'":
            out.append(char)
            if char == "'":
                quote = ""
            i += 1
            continue
        if char == "\\" and i + 1 < n:
            out.append(command[i:i + 2])
            i += 2
            continue
        opener = 0
        if command.startswith("$(", i) and not (
            posix and command.startswith("$((", i) and (_arithmetic_end(command, i) or 0) > 0
        ):
            opener = 2
        elif not quote and char in _PROCESS_SUBST_CHARS and command.startswith("(", i + 1):
            opener = 2
        if opener:
            end = _matching_paren(command, i + opener)
            if end < 0:
                return None
            body = command[i + opener:end - 1]
            # The `)` of a `case` pattern would cut the body short.
            if _CASE_RE.search(body) and not _ESAC_RE.search(body):
                return None
            bodies.append(body)
            out.append(SUBSTITUTION)
            substituted_in_quote = bool(quote)
            i = end
            continue
        if quote == '"':
            if char == '"':
                quote = ""
            elif char == "(":
                depth_in_quote += 1
            elif char == ")":
                if depth_in_quote:
                    depth_in_quote -= 1
                elif substituted_in_quote:
                    # A `)` the substitution before it did not open, as in
                    # "$(case a in a) touch x;; esac)": the body was cut short.
                    return None
        elif char in "'\"":
            quote = char
            depth_in_quote = 0
            substituted_in_quote = False
        out.append(char)
        i += 1
    return "".join(out), bodies
