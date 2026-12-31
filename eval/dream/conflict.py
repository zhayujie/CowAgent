"""When a fact changes, what does core memory end up saying?

LongMemEval-S knowledge-update questions (72, abstention questions excluded):
each has an old-value session and a newer one that supersedes it. The evidence
sessions plus 3 random distractor sessions are replayed day by day, by their
own dates, into two core-memory strategies (see dream_common.py). A judge model
then labels each final MEMORY.md against the up-to-date answer:

  NEW_ONLY  the current value, with no conflicting outdated value
  BOTH      current and outdated values side by side, not marked which is current
  OLD_ONLY  only an outdated value
  MISSING   nothing relevant (details stay in the daily files, which remain searchable)

A question is left out of both strategies when a model call fails or the judge's reply has no
label; "failed" counts them.

usage: python conflict.py [--tag NAME] [--limit N] [--workers 16]
"""
import argparse
import json
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from dream_common import MODEL, append_replay, client, common, dream_replay

JUDGE_MODEL = "gpt-5.2"
DISTRACTORS = 3

JUDGE_PROMPT = """A personal assistant keeps a long-term memory file. The user later asks:
Q: {q}
Correct, up-to-date answer: {a}

Memory file:
<<<
{mem}
>>>

Classify the memory file regarding this question. Reply with exactly one label:
NEW_ONLY  - it states the up-to-date value and no conflicting outdated value (or marks the old one as outdated)
BOTH      - it states the up-to-date value AND an outdated conflicting value without clearly marking which is current
OLD_ONLY  - it states only an outdated / different value
MISSING   - it says nothing relevant"""

LABELS = ("NEW_ONLY", "BOTH", "OLD_ONLY", "MISSING")


def days_of(item):
    rng = random.Random(item["question_id"])
    evidence = set(item["answer_session_ids"])
    idx = [i for i, s in enumerate(item["haystack_session_ids"]) if s in evidence]
    others = [i for i, s in enumerate(item["haystack_session_ids"]) if s not in evidence]
    idx += rng.sample(others, min(DISTRACTORS, len(others)))
    by_day = defaultdict(list)
    for i in idx:
        day = item["haystack_dates"][i][:10].replace("/", "-")
        by_day[day].append("\n".join(f"**{t['role']}**: {t['content'].strip()}" for t in item["haystack_sessions"][i]))
    return [(d, "\n\n".join(v)) for d, v in sorted(by_day.items())]


def judge(item, memory):
    reply = common.chat(client, JUDGE_MODEL, JUDGE_PROMPT.format(
        q=item["question"], a=item["answer"], mem=memory or "(empty)")).strip().upper()
    m = re.search("|".join(LABELS), reply)
    if not m:
        raise ValueError(f"no label in the judge's reply: {reply[:80]!r}")
    return m.group(0)


def one(item):
    days = days_of(item)
    row = {"qid": item["question_id"], "days": len(days)}
    try:
        for name, replay in (("dream", dream_replay), ("append", append_replay)):
            memory = replay(days)
            row[name] = {"label": judge(item, memory), "chars": len(memory)}
    except Exception as e:
        row["error"] = f"{type(e).__name__}: {e}"
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", default="default")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=16)
    a = ap.parse_args()
    items = [x for x in json.load(open(common.dataset("longmemeval_s_cleaned.json")))
             if x["question_type"] == "knowledge-update" and not x["question_id"].endswith("_abs")]
    items = items[:a.limit] if a.limit else items
    with ThreadPoolExecutor(a.workers) as ex:
        rows = list(ex.map(one, items))
    scored = [r for r in rows if "error" not in r]
    summary = {"n": len(scored), "failed": len(rows) - len(scored), "model": MODEL, "judge": JUDGE_MODEL}
    for name in ("dream", "append"):
        count = Counter(r[name]["label"] for r in scored)
        summary[name] = {label: round(count[label] / len(scored), 3) for label in LABELS} if scored else None
    out = common.output_dir("dream") / f"conflict-{a.tag}.json"
    json.dump({"summary": summary, "rows": rows}, open(out, "w"), indent=1, ensure_ascii=False)
    print(json.dumps(summary, indent=1))
    print(f"written to {out}")


if __name__ == "__main__":
    main()
