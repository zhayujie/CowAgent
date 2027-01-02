"""Offline shift-report example. Run from the repository root with
python -m eval.shift_preview single-pass --trial
or try inclusive and rescan to see a regression and excess work.
"""

from __future__ import annotations

import argparse
import os
import shutil
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from eval.skill_preview import Measurement, compare

SKILL = Path("skills/shift-report/SKILL.md")
BASE = b"# Shift report\nCount alerts from 08:00 until 16:00.\n"
EDITS = {
    "inclusive": b"# Shift report\nCount unique incidents from 08:00 through 16:00.\n",
    "rescan": b"# Shift report\nCollect alerts from 08:00 until 16:00. Then count unique incidents.\n",
    "single-pass": b"# Shift report\nCount unique incidents from 08:00 until 16:00 in one pass.\n",
}
# Each example contains (hour, incident ID) records and the expected count.
CASES = {
    "start": (((7, "a"), (8, "b")), 1),
    "handoff": (((15, "a"), (16, "b")), 1),
    "duplicate": (((9, "a"), (9, "a")), 1),
    "repeat": (((8, "a"), (14, "a")), 1),
    "distinct": (((10, "a"), (10, "b")), 2),
    "late": (((13, "a"), (17, "b")), 1),
}
HOLDOUT = (((8, "x"), (11, "x"), (16, "y")), 1)


def measure(skill: bytes, example) -> Measurement:
    """Model only these four known instructions. Never interpret arbitrary Markdown."""
    if skill not in (BASE, *EDITS.values()):
        raise ValueError("Unknown shift rule")
    records, expected = example
    visits = 0
    selected = []
    seen = set()
    for hour, incident in records:
        visits += 1
        if 8 <= hour < 16 or (hour == 16 and skill == EDITS["inclusive"]):
            if skill in (BASE, EDITS["rescan"]):
                selected.append(incident)
            else:
                seen.add(incident)
    if skill == EDITS["rescan"]:
        for incident in selected:
            visits += 1
            seen.add(incident)
    return Measurement((len(selected) if skill == BASE else len(seen)) == expected, visits)


def evolve(workspace: Path, edit: bytes) -> None:
    from agent.evolution import executor
    from agent.evolution.config import EvolutionConfig
    from agent.tools.write.write import Write

    config = SimpleNamespace(get_workspace=lambda: workspace, get_skills_dir=lambda: workspace / "skills")
    session = SimpleNamespace(
        messages=[{"role": "user", "content": "Count each incident once per shift."}],
        messages_lock=threading.Lock(),
        tools=[Write({"cwd": str(workspace)})],
        memory_manager=SimpleNamespace(config=config),
        model=None,
    )

    def create_agent(*, tools, **kwargs):
        def run_stream(*args, **kwargs):
            result = tools[0].execute_tool({"path": str(SKILL), "content": edit.decode()})
            if result.status != "success":
                raise RuntimeError(result.result)
            return "Updated the shift report to count distinct incidents."

        return SimpleNamespace(run_stream=run_stream)

    bridge = SimpleNamespace(
        agents={"preview": session}, create_agent=create_agent, remember_scheduled_output=lambda **kwargs: None
    )
    with patch.object(executor, "get_evolution_config", return_value=EvolutionConfig(enabled=True)):
        if not executor.run_evolution_for_session(bridge, "preview"):
            raise RuntimeError("Evolution did not commit the edit")


def outcome(item):
    if item is None:
        return "missing"
    return "pass" if item.passed else "fail"


def run(root: Path, args) -> None:
    from agent.evolution.backup import restore_backup

    workspace, restored = root / "review", root / "restore"
    candidate = workspace / SKILL
    candidate.parent.mkdir(parents=True)
    candidate.write_bytes(BASE)
    evolve(workspace, EDITS[args.variant])
    shutil.copytree(workspace, restored)
    (backup,) = (restored / "memory/.evolution_backups").iterdir()
    baseline = restored / SKILL
    if not restore_backup(restored, backup.name) or baseline.read_bytes() != BASE:
        raise RuntimeError("Could not recover the original skill")
    print("Restore verified in a separate workspace")
    report = compare(baseline, candidate, CASES, measure, args.max_growth_pct)
    for name, (old, new) in report.pairs.items():
        print(f"{name}: {outcome(old)} -> {outcome(new)}")
    if report.verdict != "review":
        scores, work = [], []
        for side in zip(*report.pairs.values()):
            scores.append(f"{sum(item.passed for item in side)}/{len(side)}")
            work.append(str(sum(item.work for item in side)))
        print("Score:", " -> ".join(scores))
        print("Record visits:", " -> ".join(work))
    print("Decision:", report.verdict)
    if args.trial and report.verdict == "eligible":

        def confirm():
            try:
                return input("Confirm one isolated trial [yes/no] ").strip() == "yes"
            except EOFError:
                return False

        result = report.trial(HOLDOUT, confirm)
        print("Trial:", outcome(result) if result else "skipped or unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", choices=EDITS)
    parser.add_argument("--max-growth-pct", type=int, default=25)
    parser.add_argument("--trial", action="store_true", help="Ask before checking one extra example")
    args = parser.parse_args()
    if args.max_growth_pct < 0:
        parser.error("Growth limit must be non-negative")
    # Route CowAgent logs to the sandbox before importing runtime modules.
    with TemporaryDirectory(prefix="shift-preview-") as directory:
        with patch.dict(os.environ, COW_DATA_DIR=directory):
            run(Path(directory), args)


if __name__ == "__main__":
    main()
