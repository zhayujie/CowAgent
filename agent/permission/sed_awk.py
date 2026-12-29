"""Reading sed and awk programs for the writes and commands they hide.

Both tools are on the read-only allowlist, yet a script can write a file
(sed's ``w``, awk's ``print > f``) or run a program (sed's ``e``, awk's
``system()`` and pipes) with nothing on the command line to show for it.
"""

from __future__ import annotations

import re
from typing import List, Optional, Sequence, Tuple

from agent.permission.shell_syntax import is_operator, long_option

# GNU sed's long options, so an abbreviation (`--expr=`, `--in-pl`) resolves.
_SED_LONG_OPTIONS = (
    "binary", "debug", "expression", "file", "follow-symlinks", "help",
    "in-place", "line-length", "null-data", "posix", "quiet",
    "regexp-extended", "sandbox", "separate", "silent", "unbuffered",
    "version", "zero-terminated",
)

_SED_VALUE_LONG = frozenset({"expression", "file", "line-length"})

# sed commands that take no argument.
_SED_PLAIN_COMMANDS = frozenset("=dDgGhHnNpPxzF")

# gawk's long options (mawk and BSD awk take a subset).
_AWK_LONG_OPTIONS = (
    "assign", "bignum", "characters-as-bytes", "copyright", "csv", "debug",
    "dump-variables", "exec", "field-separator", "file", "gen-pot", "help",
    "include", "lint", "load", "no-optimize", "non-decimal-data", "optimize",
    "persist", "posix", "pretty-print", "profile", "re-interval", "sandbox",
    "source", "traditional", "use-lc-numeric", "version",
)

_AWK_VALUE_LONG = frozenset({"assign", "exec", "field-separator", "file", "include", "load", "source"})

# Options that load code from elsewhere or write a file by themselves.
_AWK_UNSAFE_LONG = frozenset({
    "debug", "dump-variables", "exec", "file", "include", "load", "pretty-print", "profile",
})

_AWK_SHORT_VALUE = {"F": None, "v": None, "e": "source", "f": "file", "E": "exec",
                    "i": "include", "l": "load", "W": "W"}

_AWK_SHORT_ATTACHED = {"p": "profile", "o": "pretty-print", "d": "dump-variables", "D": "debug"}

# Keywords after which `/` starts a regex literal rather than division.
# `case` is handled only inside a `switch (...) { ... }` block so POSIX / mawk /
# BSD awk programs that use `case` as a variable name (`case / 1`) still parse
# `/` as division.
_AWK_REGEX_KEYWORDS = frozenset({
    "in", "return", "print", "printf", "else", "do", "exit",
})

# Control-flow keywords whose closing `)` is followed by a statement/pattern
# (where `/` starts a regex literal), unlike grouping or function call `)`.
_AWK_CONTROL_KEYWORDS = frozenset({"if", "while", "for"})

# gawk's `@name(...)` calls the function named by a variable, `system` included.
_AWK_SYSTEM_RE = re.compile(r"\bsystem\s*\(|@\s*(?!load\b|include\b|namespace\b)[A-Za-z_][\w:]*\s*[(\[]")

_AWK_PIPE_RE = re.compile(r"(?<!\|)\|(?!\|)")

_AWK_DIRECTIVE_RE = re.compile(r"@\s*(?:load|include)\b")

_AWK_PRINT_RE = re.compile(r"\bprintf?\b")


def sed_invocation(args: Sequence[str]) -> Tuple[List[str], Optional[str], Optional[str], List[str]]:
    """Split sed's argv into (scripts, in-place option, script-file option, files)."""
    scripts: List[str] = []
    in_place: Optional[str] = None
    script_file: Optional[str] = None
    operands: List[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if is_operator(arg):
            i += 1
            continue
        if arg == "--":
            operands.extend(args[i:])
            break
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            option = long_option(name, _SED_LONG_OPTIONS)
            if option in _SED_VALUE_LONG and not eq:
                value = args[i] if i < len(args) else ""
                i += 1
            if option == "expression":
                scripts.append(value)
            elif option == "file":
                script_file = script_file or arg
            elif option == "in-place":
                in_place = in_place or arg
            continue
        if arg.startswith("-") and len(arg) > 1:
            for j, letter in enumerate(arg[1:], 1):
                if letter in "ef":
                    value = arg[j + 1:]
                    if not value:
                        value = args[i] if i < len(args) else ""
                        i += 1
                    if letter == "e":
                        scripts.append(value)
                    else:
                        script_file = script_file or arg
                    break
                if letter == "l":
                    # GNU takes a number; BSD's -l takes nothing.
                    if not arg[j + 1:] and i < len(args) and args[i].isdigit():
                        i += 1
                    break
                if letter in "iI":
                    in_place = in_place or arg
                    break
            continue
        operands.append(arg)
    if not scripts and not script_file and operands:
        scripts.append(operands.pop(0))
    return scripts, in_place, script_file, operands


def _sed_skip_bracket(script: str, i: int) -> int:
    """Index just past the bracket expression starting at ``script[i]``."""
    j = i + 1
    if script.startswith("^", j):
        j += 1
    if script.startswith("]", j):
        j += 1
    while j < len(script) and script[j] != "]":
        if script[j] == "\n":
            raise ValueError("newline in bracket expression")
        if script[j] == "[" and script[j + 1:j + 2] in (":", ".", "="):
            end = script.find(script[j + 1] + "]", j + 2)
            if end < 0:
                raise ValueError("unterminated class")
            j = end + 2
            continue
        j += 1
    if j >= len(script):
        raise ValueError("unterminated bracket expression")
    return j + 1


def _sed_skip_field(script: str, i: int, delimiter: str, regex: bool) -> int:
    """Index just past the ``delimiter`` closing the field starting at ``script[i]``."""
    while i < len(script):
        char = script[i]
        if char == "\\":
            i += 2
            continue
        if char == "\n" and regex:
            raise ValueError("newline in regex")
        if char == "[" and regex:
            i = _sed_skip_bracket(script, i)
            continue
        if char == delimiter:
            return i + 1
        i += 1
    raise ValueError("unterminated field")


def _sed_skip_address(script: str, i: int) -> int:
    n = len(script)
    if i >= n:
        return i
    char = script[i]
    regex = False
    if char.isdigit() or (char in "+~" and i + 1 < n and script[i + 1].isdigit()):
        i += 1
        while i < n and script[i].isdigit():
            i += 1
        if i < n and script[i] == "~":
            i += 1
            while i < n and script[i].isdigit():
                i += 1
    elif char == "$":
        i += 1
    elif char == "/":
        i, regex = _sed_skip_field(script, i + 1, "/", True), True
    elif char == "\\" and i + 1 < n:
        i, regex = _sed_skip_field(script, i + 2, script[i + 1], True), True
    while regex and i < n and script[i] in "IM":
        i += 1
    return i


def sed_effects(script: str) -> Optional[List[Tuple[str, str]]]:
    """``("w", file)`` and ``("e", command)`` for each write or exec in ``script``.

    Covers the ``w``/``W`` and ``e`` commands after any address, and the
    ``w``/``e`` flags of ``s``. Returns None when the script cannot be read,
    so callers fail closed.
    """
    try:
        return _sed_effects_or_raise(script)
    except ValueError:
        return None


def _sed_effects_or_raise(script: str) -> List[Tuple[str, str]]:
    effects: List[Tuple[str, str]] = []
    n = len(script)

    def end_of_line(j: int) -> int:
        end = script.find("\n", j)
        return n if end < 0 else end

    def skip_blanks(j: int) -> int:
        while j < n and script[j] in " \t":
            j += 1
        return j

    i = 0
    while i < n:
        while i < n and script[i] in " \t\n;":
            i += 1
        if i >= n:
            break
        if script[i] == "#":
            i = end_of_line(i)
            continue
        if script[i] == "}":
            i += 1
            continue
        i = skip_blanks(_sed_skip_address(script, i))
        if i < n and script[i] == ",":
            i = skip_blanks(_sed_skip_address(script, skip_blanks(i + 1)))
        while i < n and script[i] in " \t!":
            i += 1
        if i >= n:
            raise ValueError("missing command")
        command = script[i]
        i += 1
        if command == "{":
            continue
        if command in "wWe":
            i = skip_blanks(i)
            end = end_of_line(i)
            effects.append(("e" if command == "e" else "w", script[i:end]))
            i = end
            continue
        if command in "rR":
            i = end_of_line(i)
            continue
        if command in "aic":
            # Text runs to the end of the line, continued by a trailing backslash.
            while True:
                end = end_of_line(i)
                line = script[i:end]
                i = end
                if i < n and (len(line) - len(line.rstrip("\\"))) % 2:
                    i += 1
                    continue
                break
            continue
        if command in ":btTv":
            # GNU sed ends a label (or version) at a blank too, and reads what
            # follows as the next command.
            i = skip_blanks(i)
            while i < n and script[i] not in " \t;\n":
                i += 1
            continue
        if command in "qQlL":
            i = skip_blanks(i)
            while i < n and script[i].isdigit():
                i += 1
        elif command in "sy":
            if i >= n or script[i] in "\\\n":
                raise ValueError("bad delimiter")
            delimiter = script[i]
            i = _sed_skip_field(script, i + 1, delimiter, command == "s")
            i = _sed_skip_field(script, i, delimiter, False)
            while command == "s" and i < n:
                flag = script[i]
                if flag == "e":
                    effects.append(("e", ""))
                elif flag == "w":
                    i = skip_blanks(i + 1)
                    end = end_of_line(i)
                    effects.append(("w", script[i:end]))
                    i = end
                    break
                elif not (flag in "gpiImM" or flag.isdigit()):
                    break
                i += 1
        elif command not in _SED_PLAIN_COMMANDS:
            raise ValueError(f"unknown command {command!r}")
        i = skip_blanks(i)
        if i < n and script[i] not in ";\n}#":
            raise ValueError("trailing characters")
    return effects


def awk_invocation(args: Sequence[str]) -> Tuple[List[str], List[Tuple[str, str]], List[str]]:
    """Split awk's argv into (program texts, (unsafe option, value), operands)."""
    programs: List[str] = []
    options: List[Tuple[str, str]] = []
    operands: List[str] = []
    from_file = False
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if is_operator(arg):
            i += 1
            continue
        if arg == "--":
            operands.extend(args[i:])
            break
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            option = long_option(name, _AWK_LONG_OPTIONS)
            if option in _AWK_VALUE_LONG and not eq:
                value = args[i] if i < len(args) else ""
                i += 1
            if option == "source":
                programs.append(value)
            elif option in _AWK_UNSAFE_LONG:
                options.append((option, value))
                from_file = from_file or option in ("file", "exec")
            continue
        if arg.startswith("-") and len(arg) > 1:
            for j, letter in enumerate(arg[1:], 1):
                if letter in _AWK_SHORT_VALUE:
                    option = _AWK_SHORT_VALUE[letter]
                    value = arg[j + 1:]
                    if not value:
                        value = args[i] if i < len(args) else ""
                        i += 1
                    if option == "source":
                        programs.append(value)
                    elif option:
                        options.append((option, value))
                        from_file = from_file or option in ("file", "exec")
                    break
                if letter in _AWK_SHORT_ATTACHED:
                    options.append((_AWK_SHORT_ATTACHED[letter], arg[j + 1:]))
                    break
            continue
        operands.append(arg)
    if not programs and not from_file and operands:
        programs.append(operands.pop(0))
    return programs, options, operands


def _mask_awk_program(program: str) -> str:
    """Blank out strings, regex literals, comments and line continuations while
    preserving exact character offsets in ``program``."""
    n = len(program)
    out: List[str] = []
    i = 0
    expect_regex = True
    last_ident = ""
    # "control" for if/while/for headers, "switch" for switch headers, "" otherwise.
    paren_kind: List[str] = []
    brace_is_switch: List[bool] = []
    after_switch_cond = False

    while i < n:
        ch = program[i]
        if ch in " \t\r":
            out.append(ch)
            i += 1
            continue
        if ch == "\n":
            out.append(ch)
            expect_regex = True
            last_ident = ""
            i += 1
            continue
        if ch == "\\":
            if program.startswith("\\\r\n", i):
                out.append("   ")
                i += 3
                continue
            if program.startswith("\\\n", i):
                out.append("  ")
                i += 2
                continue
            out.append(ch)
            after_switch_cond = False
            i += 1
            continue
        if ch == "#":
            end = program.find("\n", i)
            if end < 0:
                end = n
            out.append(" " * (end - i))
            i = end
            continue
        if ch == '"':
            j = i + 1
            while j < n and program[j] != '"':
                if program[j] == "\\":
                    j += 3 if program.startswith("\\\r\n", j) else 2
                    continue
                if program[j] == "\n":
                    break
                j += 1
            if j < n and program[j] == '"':
                out.append('"' + "_" * (j - i - 1) + '"')
                i = j + 1
            else:
                out.append(program[i:j])
                i = j
            expect_regex = False
            last_ident = ""
            after_switch_cond = False
            continue
        if ch == "/" and expect_regex:
            j = i + 1
            in_bracket = False
            while j < n:
                c = program[j]
                if c == "\n":
                    break
                if in_bracket:
                    if c == "\\":
                        j += 3 if program.startswith("\\\r\n", j) else 2
                        continue
                    if c == "[" and program[j + 1:j + 2] in (":", ".", "="):
                        delim = program[j + 1]
                        end = program.find(delim + "]", j + 2)
                        if end > j + 2 and "\n" not in program[j:end]:
                            inner = program[j + 2:end]
                            valid = (
                                (inner.isascii() and inner.isalpha())
                                if delim == ":"
                                else ("]" not in inner or inner == "]")
                            )
                            if valid:
                                j = end + 2
                                continue
                    if c == "]":
                        in_bracket = False
                    j += 1
                    continue
                if c == "\\":
                    j += 3 if program.startswith("\\\r\n", j) else 2
                    continue
                if c == "[":
                    in_bracket = True
                    j += 1
                    if j < n and program[j] == "^":
                        j += 1
                    if j < n and program[j] == "]":
                        j += 1
                    continue
                if c == "/":
                    break
                j += 1
            if j < n and program[j] == "/":
                out.append("/" + "_" * (j - i - 1) + "/")
                i = j + 1
                expect_regex = False
                last_ident = ""
                after_switch_cond = False
                continue
            out.append(ch)
            i += 1
            expect_regex = True
            last_ident = ""
            after_switch_cond = False
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (program[j].isalnum() or program[j] == "_"):
                j += 1
            word = program[i:j]
            out.append(word)
            expect_regex = (
                word in _AWK_REGEX_KEYWORDS
                or (word == "case" and bool(brace_is_switch) and brace_is_switch[-1])
            )
            last_ident = word
            after_switch_cond = False
            i = j
            continue
        if ch.isdigit() or (ch == "." and i + 1 < n and program[i + 1].isdigit()):
            j = i + 1
            while j < n and (program[j].isalnum() or program[j] == "."):
                j += 1
            out.append(program[i:j])
            expect_regex = False
            last_ident = ""
            after_switch_cond = False
            i = j
            continue
        if ch in "+-" and program.startswith(ch * 2, i):
            out.append(ch * 2)
            # Prefix `++`/`--` precedes an operand; postfix follows one and
            # leaves `/` as division.
            if not expect_regex:
                expect_regex = False
            last_ident = ""
            after_switch_cond = False
            i += 2
            continue
        if ch == "(":
            out.append(ch)
            if last_ident in _AWK_CONTROL_KEYWORDS:
                paren_kind.append("control")
            elif last_ident == "switch":
                paren_kind.append("switch")
            else:
                paren_kind.append("")
            expect_regex = True
            last_ident = ""
            after_switch_cond = False
            i += 1
            continue
        if ch == ")":
            out.append(ch)
            kind = paren_kind.pop() if paren_kind else ""
            expect_regex = kind == "control"
            after_switch_cond = kind == "switch"
            last_ident = ""
            i += 1
            continue
        if ch == "{":
            out.append(ch)
            brace_is_switch.append(after_switch_cond)
            expect_regex = True
            last_ident = ""
            after_switch_cond = False
            i += 1
            continue
        if ch == "}":
            out.append(ch)
            if brace_is_switch:
                brace_is_switch.pop()
            expect_regex = True
            last_ident = ""
            after_switch_cond = False
            i += 1
            continue
        if ch == "]":
            out.append(ch)
            expect_regex = False
            last_ident = ""
            after_switch_cond = False
            i += 1
            continue
        out.append(ch)
        expect_regex = True
        last_ident = ""
        after_switch_cond = False
        i += 1

    return "".join(out)


_AWK_ESCAPE_RE = re.compile(r"\\(?:\r?\n|x([0-9a-fA-F]{1,2})|([0-7]{1,3})|(.))")

_AWK_SIMPLE_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
}


def _unescape_awk_string(raw: str) -> str:
    def _replace(match: "re.Match[str]") -> str:
        hex_digits, oct_digits, simple = match.groups()
        if hex_digits is not None:
            return chr(int(hex_digits, 16))
        if oct_digits is not None:
            return chr(int(oct_digits, 8) & 0xFF)
        if simple is not None:
            return _AWK_SIMPLE_ESCAPES.get(simple, simple)
        return ""

    return _AWK_ESCAPE_RE.sub(_replace, raw)


def _skip_awk_ws(masked: str, pos: int) -> int:
    n = len(masked)
    while pos < n and masked[pos] in " \t":
        pos += 1
    return pos


def _awk_redirect_target(program: str, masked: str, pos: int) -> Optional[str]:
    """Decode a redirect target when it is composed solely of string literals
    (optionally wrapped in balanced parentheses)."""
    n = len(masked)
    k = _skip_awk_ws(masked, pos)
    parts: List[str] = []
    paren_has_content: List[bool] = []
    while k < n:
        ch = masked[k]
        if ch == "(":
            paren_has_content.append(False)
            k = _skip_awk_ws(masked, k + 1)
        elif ch == ")":
            if not paren_has_content:
                break
            if not paren_has_content.pop():
                return None
            if paren_has_content:
                paren_has_content[-1] = True
            k = _skip_awk_ws(masked, k + 1)
        elif ch == '"':
            end = masked.find('"', k + 1)
            if end < 0:
                return None
            parts.append(_unescape_awk_string(program[k + 1:end]))
            if paren_has_content:
                paren_has_content[-1] = True
            k = _skip_awk_ws(masked, end + 1)
        else:
            break
    if not parts or paren_has_content:
        return None
    if k < n and masked[k] not in ";})\r\n":
        return None
    return "".join(parts).split("\x00", 1)[0]


def awk_effects(program: str) -> List[Tuple[str, Optional[str]]]:
    """What an awk program does besides printing: ``("system()", None)``,
    ``("|", None)``, ``("@load", None)``, or ``(">", file)`` for an output
    redirect, where the file is None unless it is a string literal."""
    # Blank out strings, regex literals, comments and line continuations,
    # keeping offsets, so their text is not read as operators.
    masked = _mask_awk_program(program)
    effects: List[Tuple[str, Optional[str]]] = []
    if _AWK_SYSTEM_RE.search(masked):
        effects.append(("system()", None))
    if _AWK_PIPE_RE.search(masked):
        effects.append(("|", None))
    if _AWK_DIRECTIVE_RE.search(masked):
        effects.append(("@load", None))
    for match in _AWK_PRINT_RE.finditer(masked):
        # In an unparenthesized print list, a top-level `>` (or `>>`, but not
        # the `>=` comparison operator) is a redirect.
        depth = 0
        j = match.end()
        while j < len(masked):
            char = masked[j]
            if char in "([":
                depth += 1
            elif char in ")]":
                if not depth:
                    break
                depth -= 1
            elif char == "\n" and not depth:
                prev = j - 1
                while prev >= match.end() and masked[prev] in " \t\r\n":
                    prev -= 1
                if prev >= match.end() and masked[prev] in ",?:":
                    j += 1
                    continue
                if prev >= match.end() + 1 and masked[prev - 1:prev + 1] in ("&&", "||"):
                    j += 1
                    continue
                break
            elif char in ";{}" and not depth:
                break
            elif char == ">" and not depth:
                if masked.startswith("=", j + 1):
                    j += 2
                    continue
                k = j + 1 + int(masked.startswith(">", j + 1))
                target = _awk_redirect_target(program, masked, k)
                effects.append((">", target))
                break
            j += 1
    return effects
