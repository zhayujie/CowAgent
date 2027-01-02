"""Compare one pair of SKILL.md files with a trusted, offline evaluator.

Pass compare() two paths, a mapping of names to immutable examples and a
function that measures skill bytes against one example. Treat the bytes as
data. Never import or run the skill. See eval.shift_preview for a full run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Callable, Mapping, NamedTuple, Optional, TypeVar

Example = TypeVar("Example")


@dataclass(frozen=True)
class Measurement:
    passed: bool
    work: int


def _measure(evaluate, skill, example) -> Optional[Measurement]:
    try:
        result = evaluate(skill, example)
    except Exception:
        # Keep the failed side visible instead of scoring a smaller sample.
        return None
    if (
        isinstance(result, Measurement)
        and type(result.passed) is bool
        and type(result.work) is int
        and result.work >= 0
    ):
        return result
    return None


class _Snapshot(NamedTuple):
    device: int
    inode: int
    changed: int
    modified: int
    content: bytes


def _snapshot(path: Path) -> _Snapshot:
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        return _Snapshot(stat.st_dev, stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stream.read())


class Preview:
    def __init__(self, before: Path, after: Path, examples, evaluate, max_growth_pct: int):
        self._paths = before, after
        self._original = _snapshot(before), _snapshot(after)
        self._evaluate = evaluate
        self._trial = Lock()
        self._used = False
        self.pairs = {
            name: tuple(_measure(evaluate, revision.content, example) for revision in self._original)
            for name, example in examples.items()
        }
        self.verdict = self._decide(max_growth_pct)

    def _decide(self, growth: int) -> str:
        old_work = new_work = 0
        gained = lost = False
        for old, new in self.pairs.values():
            if old is None or new is None:
                return "review"
            old_work += old.work
            new_work += new.work
            lost |= old.passed and not new.passed
            gained |= new.passed and not old.passed
        if not self.pairs:
            return "review"
        if lost:
            return "regression"
        if new_work * 100 > old_work * (100 + growth):
            return "over budget"
        return "eligible" if gained else "no improvement"

    def trial(self, example, confirm: Callable[[], bool]) -> Optional[Measurement]:
        """Measure one extra example on the approved bytes, even if the path later changes."""
        if self._used or self.verdict != "eligible" or confirm() is not True:
            return None
        # Consume approval even if validation or evaluation fails.
        with self._trial:
            if self._used:
                return None
            self._used = True
        try:
            if tuple(map(_snapshot, self._paths)) != self._original:
                return None
        except OSError:
            return None
        return _measure(self._evaluate, self._original[1].content, example)


def compare(
    before: Path,
    after: Path,
    examples: Mapping[str, Example],
    evaluate: Callable[[bytes, Example], Optional[Measurement]],
    max_growth_pct: int = 25,
) -> Preview:
    """Require at least one gain, no lost cases and bounded total work."""
    if type(max_growth_pct) is not int or max_growth_pct < 0:
        raise ValueError("Expected a non-negative integer growth limit")
    return Preview(before, after, examples, evaluate, max_growth_pct)
