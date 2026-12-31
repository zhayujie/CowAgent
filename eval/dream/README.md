# Deep Dream: core memory over time

Both scripts replay conversations day by day into two core-memory strategies. One
is CowAgent's real `MemoryFlushManager.deep_dream`, run once per day. The other
skips consolidation: the same model (gpt-4.1-mini) extracts each day's long-term
facts and appends them. Deep Dream runs with its English prompts.

```bash
cd eval/dream
python conflict.py        # 72 LongMemEval-S knowledge-update questions, judge gpt-5.2
python growth.py          # 10 LoCoMo conversations, sizes in o200k_base tokens
python conflict.py --tag smoke --limit 3
```

`conflict.py` takes each knowledge-update question's evidence sessions (an old
value and the newer one that replaces it) plus 3 random distractor sessions,
seeded by question id. It replays them on their own dates and asks the judge to
label the final MEMORY.md: new value only, both values side by side, old value
only, or missing. Abstention questions are excluded. A question whose model calls
fail, or whose judge reply has no label, is left out of both rows and counted as
`failed`.

`growth.py` records the core memory's size after each day. The summary averages
the 10 conversations over the first 19 days, the length of the shortest one.

| 72 knowledge-update questions | New only | Old and new | Old only | Not in core memory |
|---|---|---|---|---|
| Append | 18.1% | 75.0% | 6.9% | 0% |
| Deep Dream | 43.1% | **1.4%** | 11.1% | 44.4% |

A fact that is not in core memory is still in the daily files, where retrieval finds it.

| Core memory tokens | Day 1 | 5 | 10 | 15 | 19 |
|---|---|---|---|---|---|
| Append | 138 | 665 | 1324 | 2006 | 2556 |
| Deep Dream | 161 | 499 | 736 | 1046 | 1289 |
