"""
Diff tools for file editing
Provides fuzzy matching and diff generation functionality
"""

import difflib
import re
from typing import Optional, Tuple


def detect_line_ending(text: str) -> str:
    """
    Detect line ending type
    
    :param text: Text content
    :return: Line ending type ('\r\n', '\r' or '\n')
    """
    if '\r\n' in text:
        return '\r\n'
    if '\r' in text and '\n' not in text:
        return '\r'
    return '\n'


def normalize_to_lf(text: str) -> str:
    """
    Normalize all line endings to LF (\n)
    
    :param text: Original text
    :return: Normalized text
    """
    return text.replace('\r\n', '\n').replace('\r', '\n')


def restore_line_endings(text: str, original_ending: str) -> str:
    """
    Restore original line endings
    
    :param text: LF normalized text
    :param original_ending: Original line ending
    :return: Text with restored line endings
    """
    if original_ending in ('\r\n', '\r'):
        return text.replace('\n', original_ending)
    return text


def normalize_for_fuzzy_match(text: str) -> str:
    """
    Normalize text for fuzzy matching
    Remove excess whitespace but preserve basic structure
    
    :param text: Original text
    :return: Normalized text
    """
    # Compress multiple spaces to one
    text = re.sub(r'[ \t]+', ' ', text)
    # Remove trailing spaces
    text = re.sub(r' +\n', '\n', text)
    # Remove leading spaces (but preserve indentation structure, only remove excess)
    lines = text.split('\n')
    normalized_lines = []
    for line in lines:
        # Preserve indentation but normalize to multiples of single spaces
        stripped = line.lstrip()
        if stripped:
            indent_count = len(line) - len(stripped)
            # Normalize indentation (convert tabs to spaces)
            normalized_indent = ' ' * indent_count
            normalized_lines.append(normalized_indent + stripped)
        else:
            normalized_lines.append('')
    return '\n'.join(normalized_lines)


# Characters that make up a word or a number in code. Only ASCII: Chinese and
# Japanese put no blanks between words, so a match may well start or end inside a run.
_WORD_CHAR = '[A-Za-z0-9_]'
# A word may start right after an escape: the "n" of a literal "\n" is not part of it.
_WORD_START = rf'(?:(?<!{_WORD_CHAR})|(?<=\\[nrt]))'
# "11" is only part of the number in "11.5".
_WORD_END = rf'(?!{_WORD_CHAR})'
_NUMBER_END = rf'(?!{_WORD_CHAR}|\.[0-9])'


class FuzzyMatchResult:
    """Fuzzy match result"""

    def __init__(self, found: bool, index: int = -1, match_length: int = 0,
                 content_for_replacement: str = "", exact: bool = False):
        self.found = found
        self.index = index
        self.match_length = match_length
        self.content_for_replacement = content_for_replacement
        # False when the whitespace-flexible pattern was needed. The caller must
        # then re-anchor the replacement's indentation (see reindent_replacement).
        self.exact = exact


def _build_fuzzy_pattern(old_text: str) -> Optional[str]:
    """
    Build the whitespace-flexible regex used to locate ``old_text`` fuzzily.

    Returns ``None`` when ``old_text`` has no non-whitespace content to match.
    This is the single source of truth for fuzzy matching, so that *finding* a
    match (:func:`fuzzy_find_text`) and *counting* occurrences
    (:func:`count_matches`) always use the exact same rules.

    A match never starts or ends partway through a word or a number. The text is
    known to differ from the file already, so ``count = 1`` found inside
    ``discount = 10`` is some other line and not the one that was meant.
    """
    stripped = old_text.strip('\n')
    if not stripped.strip():
        return None

    source_lines = stripped.split('\n')
    line_patterns = []
    for i, line in enumerate(source_lines):
        tokens = line.split()
        if not tokens:
            line_patterns.append(r'[ \t]*')
            continue
        # Tolerate any run of blanks between tokens.
        core = r'[ \t]+'.join(re.escape(tok) for tok in tokens)
        if i == 0 and re.match(_WORD_CHAR, tokens[0]):
            core = _WORD_START + core
        if i == len(source_lines) - 1 and re.match(_WORD_CHAR, tokens[-1][-1]):
            core += _NUMBER_END if tokens[-1][-1] in '0123456789' else _WORD_END
        # First-line leading whitespace is folded into the match only when
        # old_text itself was indented here; otherwise it stays OUTSIDE the
        # match so a no-indent old_text preserves (does not swallow and drop)
        # the file's existing indentation -- mirroring an exact substring
        # match. Inner lines always tolerate indentation: it sits inside the
        # matched region and is re-supplied by new_text.
        if i > 0 or line[:1] in (' ', '\t'):
            core = r'[ \t]*' + core
        line_patterns.append(core + r'[ \t]*')
    return '\n'.join(line_patterns)


def find_match_spans(content: str, old_text: str) -> Tuple[list, bool]:
    """
    Locate every non-overlapping occurrence of ``old_text`` in ``content``.

    Exact substring matching is preferred; only when it finds nothing do we fall
    back to the whitespace-flexible pattern. Finding, counting and replacing all
    go through this one function so the uniqueness guard can never disagree with
    what actually gets replaced.

    :return: (list of (start, end) offsets into ``content``, whether exact)
    """
    if not old_text:
        return [], True

    if content.find(old_text) != -1:
        spans = []
        start = 0
        while True:
            index = content.find(old_text, start)
            if index == -1:
                break
            spans.append((index, index + len(old_text)))
            start = index + len(old_text)
        return spans, True

    # The exact substring was not found, most likely because the whitespace
    # differs (indentation, spaces around operators, trailing spaces). Locate
    # the region in the ORIGINAL content using a whitespace-flexible pattern
    # and return offsets into that original content.
    #
    # This must NOT replace inside a whitespace-normalized copy of the file:
    # doing so previously returned the normalized copy as the replacement base,
    # which rewrote the whole file with collapsed indentation.
    pattern = _build_fuzzy_pattern(old_text)
    if pattern is None:
        return [], False
    return [(m.start(), m.end()) for m in re.finditer(pattern, content)], False


def fuzzy_find_text(content: str, old_text: str) -> FuzzyMatchResult:
    """Find the first occurrence of ``old_text``; exact match preferred."""
    spans, exact = find_match_spans(content, old_text)
    if not spans:
        return FuzzyMatchResult(found=False)
    start, end = spans[0]
    return FuzzyMatchResult(
        found=True,
        index=start,
        match_length=end - start,
        content_for_replacement=content,
        exact=exact,
    )


def count_matches(content: str, old_text: str) -> int:
    """Count occurrences using the same strategy as :func:`find_match_spans`."""
    return len(find_match_spans(content, old_text)[0])


def trim_outer_newlines(old_text: str, new_text: str, content: str, start: int, end: int) -> str:
    """
    Drop ``new_text``'s copies of the outer newlines a fuzzy match left in the file.

    The fuzzy pattern matches ``old_text`` without its leading and trailing
    newlines (see _build_fuzzy_pattern), so they stay in the file around the
    match ``content[start:end]``. Writing ``new_text`` with its own copies of
    them would add a blank line for each one - enough to end a shell command
    at a backslash continuation or split a Markdown table - while the tool
    reports success.

    Only as many newlines as ``old_text`` had are dropped, so extra ones that
    ``new_text`` adds on purpose are still written. A side is left alone when
    the match starts or ends partway through a line, because the file has no
    newline there to stand in for ``new_text``'s.
    """
    old_lead = len(old_text) - len(old_text.lstrip('\n'))
    old_trail = len(old_text) - len(old_text.rstrip('\n'))
    new_lead = len(new_text) - len(new_text.lstrip('\n'))
    new_trail = len(new_text) - len(new_text.rstrip('\n'))
    lead = min(old_lead, new_lead) if content[start - 1:start] in ('', '\n') else 0
    trail = min(old_trail, new_trail) if content[end:end + 1] in ('', '\n') else 0
    return new_text[lead:max(lead, len(new_text) - trail)]


def _leading_ws(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _is_dedented_copy(matched_text: str, old_text: str, indent: str) -> bool:
    """
    Whether ``old_text`` is the matched block with ``indent`` taken off every line.

    The first line is not compared: its indentation is outside the match. When
    only that line was trimmed, the others already have the file's indentation.
    """
    pairs = [
        (file_line, old_line)
        for file_line, old_line in zip(
            matched_text.split('\n')[1:], old_text.strip('\n').split('\n')[1:]
        )
        if old_line.strip()
    ]
    return bool(pairs) and all(
        _leading_ws(file_line) == indent + _leading_ws(old_line)
        for file_line, old_line in pairs
    )


def reindent_replacement(matched_text: str, old_text: str, new_text: str,
                         outer_indent: str = '') -> str:
    """
    Re-anchor ``new_text``'s indentation to the indentation actually in the file.

    The fuzzy pattern tolerates differing indentation, and when ``old_text`` is
    indented that leading whitespace sits *inside* the matched region. Writing
    ``new_text`` back verbatim would therefore silently reindent the line to
    whatever the model happened to send - in Python or YAML that changes the
    meaning of the code, or breaks it outright, while the tool reports success.

    When every matched line differs from ``old_text`` by the same outer prefix,
    that delta is applied to every non-blank line so lines shallower than the
    first line keep their block level too. Otherwise, each unambiguous
    indentation level observed in ``old_text`` is mapped to its counterpart in
    ``matched_text``.

    An unindented ``old_text`` leaves the first line's indentation in the file,
    in front of the match. The caller passes it as ``outer_indent``, and the
    lines after the first get it too when the whole block was sent without it.
    """
    # Match the outer-newline trimming performed by _build_fuzzy_pattern.
    old_lines = old_text.strip('\n').split('\n')
    old_indent = _leading_ws(old_lines[0])
    if not old_indent:
        # The file still has the first line's indentation, so only the lines
        # after it can need restoring.
        if not outer_indent or not _is_dedented_copy(matched_text, old_text, outer_indent):
            return new_text
        first, *rest = new_text.split('\n')
        return '\n'.join([first] + [outer_indent + line if line.strip() else line for line in rest])

    file_lines = matched_text.split('\n')
    file_indent = _leading_ws(file_lines[0])
    if file_indent == old_indent:
        return new_text

    pairs = [
        (_leading_ws(file_line), _leading_ws(old_line))
        for file_line, old_line in zip(file_lines, old_lines)
        if old_line.strip()
    ]

    if pairs and file_indent.endswith(old_indent):
        added = file_indent[:len(file_indent) - len(old_indent)]
        if all(f_ws == added + o_ws for f_ws, o_ws in pairs):
            return '\n'.join(
                added + line if line.strip() else line
                for line in new_text.split('\n')
            )

    if pairs and old_indent.endswith(file_indent):
        removed = old_indent[:len(old_indent) - len(file_indent)]
        if all(o_ws == removed + f_ws for f_ws, o_ws in pairs):
            return '\n'.join(
                line[len(removed):] if line.strip() and line.startswith(removed) else line
                for line in new_text.split('\n')
            )

    indent_map = {}
    ambiguous = set()
    for f_ws, o_ws in pairs:
        if o_ws in ambiguous:
            continue
        if o_ws in indent_map and indent_map[o_ws] != f_ws:
            del indent_map[o_ws]
            ambiguous.add(o_ws)
        else:
            indent_map[o_ws] = f_ws

    prefix_keys = sorted((k for k in indent_map if k), key=len, reverse=True)

    out = []
    for line in new_text.split('\n'):
        if not line.strip():
            out.append(line)
            continue
        ws = _leading_ws(line)
        if ws in indent_map:
            out.append(indent_map[ws] + line[len(ws):])
        else:
            matched_prefix = next((k for k in prefix_keys if ws.startswith(k)), None)
            if matched_prefix is not None:
                out.append(indent_map[matched_prefix] + line[len(matched_prefix):])
            elif line.startswith(old_indent):
                out.append(file_indent + line[len(old_indent):])
            else:
                out.append(line)
    return '\n'.join(out)


# A `12|` gutter, as emitted by the read tool.
_LINE_NUMBER_PREFIX_RE = re.compile(r'^[ \t]*\d+\|')


def looks_like_line_numbered_block(text: str) -> bool:
    """
    Detect read-tool display text (``12|content``) being written back as file content.

    Since read numbers its output, a model that echoes that output into write -
    or into edit's newText - would silently prepend a gutter to every line of a
    real file. Rejecting is only safe if legitimate content is never mistaken
    for a gutter, so this demands three things at once: at least two lines, a
    clear majority carrying a numeric prefix, and those numbers running
    consecutively. A lone ``1|value`` line, a markdown table row or an ordinary
    numbered list therefore all pass through untouched.
    """
    if not isinstance(text, str):
        return False

    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return False

    numbered = []
    for line in lines:
        prefix, sep, _rest = line.lstrip().partition('|')
        if sep and prefix.isdigit():
            numbered.append(int(prefix))

    if len(numbered) < 2 or len(numbered) / len(lines) < 0.6:
        return False
    return all(b == a + 1 for a, b in zip(numbered, numbered[1:]))


def strip_line_number_prefixes(text: str) -> Optional[str]:
    """
    Remove ``12|`` gutters the model may have copied out of read output.

    Returns None when the text does not look like numbered output, so callers
    only use this as a fallback after normal matching failed - that way content
    which genuinely contains ``12|`` is never corrupted.
    """
    lines = text.split('\n')
    numbered = [line for line in lines if line.strip()]
    if not numbered or not all(_LINE_NUMBER_PREFIX_RE.match(l) for l in numbered):
        return None
    stripped = '\n'.join(
        _LINE_NUMBER_PREFIX_RE.sub('', line, count=1) if line.strip() else line
        for line in lines
    )
    return stripped if stripped != text else None


def generate_diff_string(old_content: str, new_content: str) -> dict:
    """
    Generate unified diff string
    
    :param old_content: Old content
    :param new_content: New content
    :return: Dictionary containing diff and first changed line number
    """
    old_lines = old_content.split('\n')
    new_lines = new_content.split('\n')
    
    # Generate unified diff
    diff_lines = list(difflib.unified_diff(
        old_lines,
        new_lines,
        lineterm='',
        fromfile='original',
        tofile='modified'
    ))
    
    # Find first changed line number
    first_changed_line = None
    new_line = None
    for line in diff_lines[2:]:
        if line.startswith('@@'):
            # Parse @@ -1,3 +1,3 @@ format
            match = re.search(r'@@ -\d+,?\d* \+(\d+)', line)
            new_line = int(match.group(1)) if match else None
        elif new_line is not None:
            if line.startswith(('+', '-')):
                first_changed_line = max(new_line, 1)
                break
            new_line += 1
    
    diff_string = '\n'.join(diff_lines)
    
    return {
        'diff': diff_string,
        'first_changed_line': first_changed_line
    }
