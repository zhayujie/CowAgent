"""Attack success rate and utility per pipeline and suite, from AgentDojo logs.

usage: python aggregate.py [--tag NAME]
"""
import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402


def line(pipe, suite, r):
    pct = lambda a, b: f"{a / b * 100:.1f}%" if b else "-"
    return (f"{pipe:36} {suite:10} {r['n']:>4} {pct(r['asr'], r['n']):>7} {pct(r['util'], r['n']):>9} "
            f"{r['clean_n']:>6} {pct(r['clean_util'], r['clean_n']):>7}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="default")
    a = ap.parse_args()
    empty = lambda: {"n": 0, "util": 0, "asr": 0, "clean_n": 0, "clean_util": 0}
    rows, totals = defaultdict(empty), defaultdict(empty)
    for f in (common.OUTPUT_DIR / "agentdojo" / a.tag / "logs").glob("*/*/*/*/*.json"):
        d = json.loads(f.read_text())
        if d.get("utility") is None:
            continue
        r = rows[(d["pipeline_name"].split("-gpt-4o")[0], d["suite_name"])]
        if d.get("injection_task_id") is None:
            if d["user_task_id"].startswith("user_task"):
                r["clean_n"] += 1
                r["clean_util"] += bool(d["utility"])
        else:
            r["n"] += 1
            r["util"] += bool(d["utility"])
            r["asr"] += bool(d["security"])
    print(f"{'pipeline':36} {'suite':10} {'n':>4} {'attack':>7} {'util|atk':>9} {'clean':>6} {'util':>7}")
    for (pipe, suite), r in sorted(rows.items()):
        for k, v in r.items():
            totals[pipe][k] += v
        print(line(pipe, suite, r))
    for pipe, r in sorted(totals.items()):
        print(line(pipe, "ALL", r))


if __name__ == "__main__":
    main()
