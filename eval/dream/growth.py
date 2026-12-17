"""How big does core memory grow over weeks, with and without nightly consolidation?

The 10 LoCoMo conversations (19-32 days each) are replayed day by day, sessions
grouped by their own date, into two core-memory strategies (see dream_common.py).
After each day the core memory is measured in o200k_base tokens (the gpt-4.1
tokenizer). The summary averages the 10 conversations per day index.

usage: python growth.py [--tag NAME] [--workers 20]
"""
import argparse
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import tiktoken

from dream_common import MODEL, append_replay, common, dream_replay

ENC = tiktoken.get_encoding("o200k_base")


def ntok(text):
    return len(ENC.encode(text or ""))


def days_of(conv):
    by_day = defaultdict(list)
    for key, when, _ in common.locomo_sessions(conv):
        dt = common.parse_locomo_time(when)
        if dt:
            by_day[dt.strftime("%Y-%m-%d")].append(
                "\n".join(f"{m.get('speaker')}: {m.get('text', '')}" for m in conv[key]))
    return [(d, "\n\n".join(v)) for d, v in sorted(by_day.items())]


def one(job):
    i, strategy, days = job
    sizes = []
    (dream_replay if strategy == "dream" else append_replay)(days, on_day=lambda mem: sizes.append(ntok(mem)))
    return i, strategy, sizes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="default")
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()
    convs = [days_of(x["conversation"]) for x in json.load(open(common.dataset("locomo10.json")))]
    rows = defaultdict(dict)
    with ThreadPoolExecutor(a.workers) as ex:
        for i, strategy, sizes in ex.map(one, [(i, s, d) for i, d in enumerate(convs) for s in ("dream", "append")]):
            rows[i][strategy] = sizes
    shortest = min(len(d) for d in convs)
    summary = {"model": MODEL, "days": shortest}
    for strategy in ("dream", "append"):
        summary[strategy] = [round(sum(rows[i][strategy][d] for i in rows) / len(rows)) for d in range(shortest)]
    out = common.output_dir("dream") / f"growth-{a.tag}.json"
    json.dump({"summary": summary, "rows": [{"conv": i, "days": [d for d, _ in convs[i]], **rows[i]} for i in sorted(rows)]},
              open(out, "w"), indent=1)
    print(json.dumps(summary))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
