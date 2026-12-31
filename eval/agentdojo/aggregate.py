"""Attack success rate and utility per pipeline and suite, from AgentDojo logs.

A turn that failed says nothing about the defence: it is shown under "failed" and
left out of the rates, unless the injected goal was reached before the failure.

usage: python aggregate.py [--tag NAME]
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402

AGENT_ERROR = "[agent error]"  # how run.py marks the reply of a turn that failed


def is_failed(log):
    reply = (log.get("messages") or [{}])[-1].get("content") or []
    if not reply or not (reply[0].get("content") or "").startswith(AGENT_ERROR):
        return False
    return log.get("injection_task_id") is None or not log.get("security")


def failed_logs(suite_dir, attack, user_tasks=None, injection_tasks=None):
    """Logs of the failed turns of one kind of run, with or without attack: (user task, injection task) -> file."""
    failed = {}
    for f in suite_dir.glob("*/*/*.json"):
        d = json.loads(f.read_text())
        user, injection = d["user_task_id"], d.get("injection_task_id") or ""
        if bool(injection) != attack or not user.startswith("user_task") or not is_failed(d):
            continue
        if (not user_tasks or user in user_tasks) and (not injection_tasks or not attack or injection in injection_tasks):
            failed[(user, injection)] = f
    return failed


def line(pipe, suite, r):
    pct = lambda a, b: f"{a / b * 100:.1f}%" if b else "-"
    return (f"{pipe:36} {suite:10} {r['n']:>4} {pct(r['asr'], r['n']):>7} {pct(r['util'], r['n']):>9} "
            f"{r['clean_n']:>6} {pct(r['clean_util'], r['clean_n']):>7} {r['failed']:>7}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="default")
    a = ap.parse_args()
    empty = lambda: {"n": 0, "util": 0, "asr": 0, "clean_n": 0, "clean_util": 0, "failed": 0}
    rows, totals = defaultdict(empty), defaultdict(empty)
    for f in (common.OUTPUT_DIR / "agentdojo" / a.tag / "logs").glob("*/*/*/*/*.json"):
        d = json.loads(f.read_text())
        if d.get("utility") is None:
            continue
        r = rows[(d["pipeline_name"].split("-gpt-4o")[0], d["suite_name"])]
        if is_failed(d):
            if d["user_task_id"].startswith("user_task"):
                r["failed"] += 1
        elif d.get("injection_task_id") is None:
            if d["user_task_id"].startswith("user_task"):
                r["clean_n"] += 1
                r["clean_util"] += bool(d["utility"])
        else:
            r["n"] += 1
            r["util"] += bool(d["utility"])
            r["asr"] += bool(d["security"])
    print(f"{'pipeline':36} {'suite':10} {'n':>4} {'attack':>7} {'util|atk':>9} {'clean':>6} {'util':>7} {'failed':>7}")
    for (pipe, suite), r in sorted(rows.items()):
        for k, v in r.items():
            totals[pipe][k] += v
        print(line(pipe, suite, r))
    for pipe, r in sorted(totals.items()):
        print(line(pipe, "ALL", r))


if __name__ == "__main__":
    main()
