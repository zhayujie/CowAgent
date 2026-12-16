"""Line-based three-way merge, written on difflib so no GPL merge library is
pulled in. Lines both sides kept unchanged anchor the merge; between anchors,
a side that left the base alone yields to the side that changed it, and two
different changes to the same lines are a conflict for the caller to settle.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Sequence, Tuple


def _matches(base: Sequence[str], other: Sequence[str]) -> Dict[int, int]:
    """Base line index -> index of the same line in ``other``, monotonic."""
    out: Dict[int, int] = {}
    for block in SequenceMatcher(None, base, other, autojunk=False).get_matching_blocks():
        for n in range(block.size):
            out[block.a + n] = block.b + n
    return out


def merge3(base: Sequence[str], ours: Sequence[str], theirs: Sequence[str],
           union: bool = False, prefer: str = "ours") -> Tuple[List[str], bool]:
    """Merge two edits of ``base``; returns the lines and whether a conflict
    was left. A conflicting stretch takes the ``prefer`` side's lines, and
    everything else either side changed is kept. With ``union`` a conflict
    keeps both sides, ours first and then the lines of theirs that ours does
    not already have, and counts as settled: right for notes that only ever
    grow. Blank lines are layout, so they are never dropped as repeats."""
    in_ours, in_theirs = _matches(base, ours), _matches(base, theirs)
    out: List[str] = []
    conflicted = False
    i = j = k = 0

    def settle(b: Sequence[str], o: Sequence[str], t: Sequence[str]) -> None:
        nonlocal conflicted
        if list(o) == list(t) or list(t) == list(b):
            out.extend(o)
        elif list(o) == list(b):
            out.extend(t)
        elif union:
            seen = set(o)
            out.extend(o)
            out.extend(line for line in t if not line.strip() or line not in seen)
        else:
            conflicted = True
            out.extend(t if prefer == "theirs" else o)

    for p in range(len(base)):
        if p < i or p not in in_ours or p not in in_theirs:
            continue
        a, b = in_ours[p], in_theirs[p]
        if a < j or b < k:
            continue
        settle(base[i:p], ours[j:a], theirs[k:b])
        out.append(base[p])
        i, j, k = p + 1, a + 1, b + 1
    settle(base[i:], ours[j:], theirs[k:])
    return out, conflicted


def merge_text(base: Optional[bytes], ours: bytes, theirs: bytes,
               union: bool = False, prefer: str = "ours") -> Tuple[Optional[bytes], bool]:
    """``merge3`` on UTF-8 text. ``(None, True)`` when any side is not text."""
    try:
        texts = [(base or b"").decode("utf-8"), ours.decode("utf-8"), theirs.decode("utf-8")]
    except UnicodeDecodeError:
        return None, True
    if any("\0" in t for t in texts):
        return None, True
    lines = [t.splitlines(keepends=True) for t in texts]
    # A last line without a newline would otherwise glue onto whatever the
    # other side appended after it.
    for side in lines:
        if side and not side[-1].endswith("\n"):
            side[-1] += "\n"
    merged, conflicted = merge3(lines[0], lines[1], lines[2], union=union, prefer=prefer)
    return "".join(merged).encode("utf-8"), conflicted


_HEADING = re.compile(r"^#{1,6}\s")
_FENCE_OPEN = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
_WORDY = re.compile(r"\w")


def _advance_fence(fence: Optional[Tuple[str, int]], line: str) -> Optional[Tuple[str, int]]:
    line = line.rstrip("\r\n")
    if fence is None:
        m = _FENCE_OPEN.match(line)
        if not m or (m.group(1)[0] == "`" and "`" in m.group(2)):
            return None
        return m.group(1)[0], len(m.group(1))
    char, length = fence
    closing = line.strip()
    if closing and len(closing) >= length and closing == char * len(closing):
        return None
    return fence


def _sections(lines: Sequence[str]) -> List[Tuple[Optional[str], List[str]]]:
    out: List[Tuple[Optional[str], List[str]]] = [(None, [])]
    fence = None
    for line in lines:
        fence = _advance_fence(fence, line)
        if fence is None and _HEADING.match(line):
            out.append((line.strip(), [line]))
        else:
            out[-1][1].append(line)
    return out


def union_sections(ours: bytes, theirs: bytes) -> Optional[bytes]:
    """Two texts written apart, neither an edit of the other, put together
    without dropping a line of either: ours as it stands, then under each of
    its headings the lines theirs has there and ours has nowhere, then the
    sections only theirs has. Lines inside code fences, and lines with no
    words (rules, table borders), are never taken for repeats. None when
    either side is not text."""
    try:
        a, b = ours.decode("utf-8"), theirs.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if "\0" in a or "\0" in b:
        return None
    mine, other = _sections(a.splitlines()), _sections(b.splitlines())
    seen = {line.strip() for _, lines in mine for line in lines if _WORDY.search(line)}
    where = {}
    for i, (head, _) in enumerate(mine):
        where.setdefault(head, i)
    added: List[List[str]] = []
    for head, lines in other:
        fresh, fence = [], None
        for line in lines[1:] if head is not None else lines:
            next_fence = _advance_fence(fence, line)
            if next_fence != fence or fence is not None:
                fresh.append(line)
            elif not _WORDY.search(line) or line.strip() not in seen:
                fresh.append(line)
                if _WORDY.search(line):
                    seen.add(line.strip())
            fence = next_fence
        if not any(_WORDY.search(line) for line in fresh):
            continue
        if head in where:
            target = mine[where[head]][1]
            end = len(target)
            while end and not target[end - 1].strip():
                end -= 1
            body = fresh[:]
            while body and not body[0].strip():
                body.pop(0)
            while body and not body[-1].strip():
                body.pop()
            target[end:end] = body
        else:
            added.append([lines[0]] + fresh)
    out: List[str] = [line for _, lines in mine for line in lines]
    for section in added:
        while out and not out[-1].strip():
            out.pop()
        if out:
            out.append("")
        out.extend(section)
    return ("\n".join(out).rstrip("\n") + "\n").encode("utf-8")


_SECTION_TIME = re.compile(r"\((\d{1,2}):(\d{2})\)\s*$")


def sort_sections(data: bytes) -> bytes:
    """Order the ``## `` sections of a day's notes by the time in their
    heading, so two devices' entries for one day read in sequence. A section
    without a time stays right after the one it followed."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    head: List[str] = []
    sections: List[List[str]] = []
    fence = None
    for line in text.splitlines(keepends=True):
        fence = _advance_fence(fence, line)
        if fence is None and line.startswith("## "):
            sections.append([line])
        elif sections:
            sections[-1].append(line)
        else:
            head.append(line)
    if len(sections) < 2:
        return data
    keyed = []
    key = (-1, -1)
    for index, section in enumerate(sections):
        m = _SECTION_TIME.search(section[0])
        if m:
            key = (int(m.group(1)), int(m.group(2)))
        keyed.append((key, index, section))
    keyed.sort(key=lambda item: (item[0], item[1]))
    body = "\n".join("".join(section).rstrip("\n") + "\n" for _, _, section in keyed)
    return ("".join(head) + body).encode("utf-8")
