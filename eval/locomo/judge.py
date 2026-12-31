"""Score LoCoMo answers with Mem0's judge (binary CORRECT / WRONG, gpt-4o-mini, temperature 0).

Two judge prompts, both copied verbatim from Mem0:
  repo   the current judge in github.com/mem0ai/memory-benchmarks (benchmarks/locomo/prompts.py)
  paper  the original Mem0 paper judge, also used by OpenViking's LoCoMo harness
Category 3 gold answers are cut at the first ';', as in Mem0's protocol.

Reads output/locomo/<tag>/conv*/qa.jsonl; judgments are cached in output/locomo/judge-cache.sqlite.
Accuracy covers the n answers that got a label. Questions the agent could not answer because of an
error ("failed") and answers without a readable label ("unjudged") are counted apart. Run again to retry.
usage: python judge.py <tag> [<tag> ...] [--prompt repo|paper] [--parallel 16]
"""
import argparse
import hashlib
import json
import sqlite3
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import eval_common as common  # noqa: E402

MODEL = "gpt-4o-mini"

REPO_SYSTEM = "You are evaluating conversational AI memory recall. Return JSON only with the format requested."
REPO_PROMPT = """Label the generated answer as CORRECT or WRONG.

## Rules

1. **PARTIAL CREDIT**: If the generated answer includes AT LEAST ONE correct item from the gold answer's list, mark CORRECT. Getting 1 out of 2, 2 out of 4, etc. is always acceptable. Only mark WRONG if NONE of the gold answer items appear.

2. **PARAPHRASES COUNT**: Same concept in different words is CORRECT. "Chocolate raspberry tart" = "chocolate cake with raspberries". "Shelter meal service" = "volunteering at a homeless shelter". Emotions and sentiments in the same positive/negative family count as paraphrases: "proud" = "fulfilled" = "accomplished"; "huge success" = "relieved" = "thrilled" (all express positive achievement). Judge semantic meaning, not exact wording.

3. **EXTRA DETAIL IS FINE**: A longer answer that includes the gold answer's key facts plus additional information is CORRECT. Never penalize for being more detailed or specific. If the generated answer adds extra descriptive details beyond the gold answer while still referencing the same core entity or concept, mark CORRECT.

4. **DATE TOLERANCE**: Dates within 14 days of each other are CORRECT. Durations within 50% are CORRECT (e.g., "5 months" matches "six months"; "19 days" matches "two weeks"). Relative dates ("few days before November") match specific dates in the same window. A specific date (e.g., "February 2020") that is consistent with a vague reference (e.g., "a few years ago" relative to 2023) is CORRECT. Converting "last year" to the actual year (e.g., "2022" when conversations are in 2023) is CORRECT.

5. **SEMANTIC OVERLAP**: Judge whether the generated answer addresses the same topic and captures the core idea of the gold answer. Different wording, phrasing, or level of detail should not result in WRONG if the underlying concept matches. For EMOTIONS and FEELINGS questions, answers expressing sentiments in the same valence (positive/negative) about the same event are CORRECT — do not require the exact same emotion word.

6. **SAME REFERENT**: If the generated answer mentions or references the same named entity, character, person, or concept as the gold answer, mark CORRECT — even if the generated answer provides a different physical description or includes additional details. The key question is: does the generated answer identify the same core entity? If yes, it is CORRECT.

7. **FOCUS ON KNOWLEDGE, NOT WORDING**: The goal is to assess whether the system recalled the right fact. Minor differences in specificity, phrasing, or scope should not result in WRONG. Only mark WRONG when the generated answer demonstrates a genuinely different or incorrect understanding.

## ONLY mark WRONG if:
- The generated answer contains ZERO correct items from the gold answer
- The answer addresses a completely different topic

## Question
Question: {question}
Gold answer: {answer}
Generated answer: {response}

Return JSON with "reasoning" (one sentence) and "label" (CORRECT or WRONG). Do NOT include both labels."""

PAPER_SYSTEM = "You are an expert grader that determines if answers to questions match a gold standard answer"
PAPER_PROMPT = """Your task is to label an answer to a question as 'CORRECT' or 'WRONG'. You will be given the following data:
    (1) a question (posed by one user to another user),
    (2) a 'gold' (ground truth) answer,
    (3) a generated answer
which you will score as CORRECT/WRONG.

The point of the question is to ask about something one user should know about the other user based on their prior conversations.
The gold answer will usually be a concise and short answer that includes the referenced topic, for example:
Question: Do you remember what I got the last time I went to Hawaii?
Gold answer: A shell necklace
The generated answer might be much longer, but you should be generous with your grading - as long as it touches on the same topic as the gold answer, it should be counted as CORRECT.

For time related questions, the gold answer will be a specific date, month, year, etc. The generated answer might be much longer or use relative time references (like "last Tuesday" or "next month"), but you should be generous with your grading - as long as it refers to the same date or time period as the gold answer, it should be counted as CORRECT. Even if the format differs (e.g., "May 7th" vs "7 May"), consider it CORRECT if it's the same date.

Now it's time for the real question:
Question: {question}
Gold answer: {answer}
Generated answer: {response}

First, provide a short (one sentence) explanation of your reasoning, then finish with CORRECT or WRONG.
Do NOT include both CORRECT and WRONG in your response, or it will break the evaluation script.

Just return the label CORRECT or WRONG in a json format with the key as "label"."""

PROMPTS = {"repo": (REPO_SYSTEM, REPO_PROMPT), "paper": (PAPER_SYSTEM, PAPER_PROMPT)}


class Judge:
    def __init__(self, variant):
        self.system, self.prompt = PROMPTS[variant]
        self.variant = variant
        self.client = common.openai_client()
        self.db = sqlite3.connect(common.output_dir("locomo") / "judge-cache.sqlite", check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS j (h TEXT PRIMARY KEY, label TEXT)")
        self.lock = threading.Lock()

    def __call__(self, question, gold, predicted):
        """CORRECT or WRONG, or None if the judge gave no readable label."""
        h = hashlib.sha256(f"{self.variant}\n{MODEL}\n{question}\n{gold}\n{predicted}".encode()).hexdigest()
        with self.lock:
            row = self.db.execute("SELECT label FROM j WHERE h=?", (h,)).fetchone()
        if row:
            return row[0]
        for attempt in range(6):
            try:
                r = self.client.chat.completions.create(
                    model=MODEL, temperature=0, response_format={"type": "json_object"},
                    messages=[{"role": "system", "content": self.system},
                              {"role": "user", "content": self.prompt.format(
                                  question=question, answer=gold, response=predicted)}])
                label = str(json.loads(r.choices[0].message.content).get("label", "")).strip().upper()
                if label not in ("CORRECT", "WRONG"):
                    raise ValueError(f"no label in the judge's reply: {label!r}")
                break
            except Exception as e:
                if attempt == 5:
                    print(f"not judged: {type(e).__name__}: {e}", file=sys.stderr)
                    return None
                time.sleep(2 ** attempt)
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO j VALUES (?, ?)", (h, label))
            self.db.commit()
        return label


def load_answers(base):
    """The newest row of each question; one that failed has another row for each retry."""
    rows = {}
    for f in sorted(base.glob("conv*/qa.jsonl")):
        for line in open(f):
            r = json.loads(line)
            rows[f, r["idx"]] = r
    return list(rows.values())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tags", nargs="+")
    ap.add_argument("--prompt", choices=["repo", "paper"], default="repo")
    ap.add_argument("--parallel", type=int, default=16)
    a = ap.parse_args()
    judge = Judge(a.prompt)
    for tag in a.tags:
        base = common.OUTPUT_DIR / "locomo" / tag
        rows = load_answers(base)
        if not rows:
            print(f"{tag}: no answers under {base}")
            continue

        def one(r):
            gold = str(r["ground_truth"])
            if r["category"] == 3 and ";" in gold:
                gold = gold.split(";")[0].strip()
            return judge(r["question"], gold, str(r["predicted"]))

        answers = [r for r in rows if r.get("ok")]
        with ThreadPoolExecutor(a.parallel) as ex:
            labels = list(ex.map(one, answers))
        by_cat = defaultdict(list)
        for r, label in zip(answers, labels):
            if label is None:
                continue
            by_cat[common.LOCOMO_CATEGORIES[r["category"]]].append(label == "CORRECT")
        correct = [x for v in by_cat.values() for x in v]
        summary = {"tag": tag, "prompt": a.prompt, "judge": MODEL, "n": len(correct),
                   "failed": len(rows) - len(answers), "unjudged": len(answers) - len(correct),
                   "accuracy": round(sum(correct) / len(correct), 4) if correct else None,
                   "by_category": {k: round(sum(v) / len(v), 4) for k, v in sorted(by_cat.items())}}
        (base / f"score-{a.prompt}.json").write_text(json.dumps(summary, indent=1))
        print(json.dumps(summary))


if __name__ == "__main__":
    main()
