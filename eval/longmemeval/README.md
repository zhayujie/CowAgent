# LongMemEval: memory retrieval

[LongMemEval-S](https://github.com/xiaowu0162/LongMemEval) (cleaned version) has
500 questions, each with a haystack of ~50 chat sessions (~115k tokens). The 30
abstention questions are dropped, which leaves 470.

`recall.py` writes each question's sessions into dated daily memory files (shifted
by whole days so the question date is today), builds CowAgent's `MemoryManager`
with its default configuration over them, and searches once with the question.
Sessions are ranked by their best chunk, and a question is a hit@k when any of
the top-k sessions is an evidence session. This is LongMemEval's session-level
`recall_any@k`. No LLM is called. Embeddings are cached in `eval/output/`.

```bash
cd eval/longmemeval
python recall.py                  # R@5 0.987
python recall.py --tag smoke --limit 10
```

## Mem0 baseline

`mem0_recall.py` computes the same metric for Mem0 OSS. Run it in its own environment:

```bash
pip install mem0ai==2.2.1 qdrant-client
python mem0_recall.py             # raw messages, no LLM extraction: R@5 0.979
```

Each session is added with its session id in metadata. Search returns 50 memories,
and sessions are ranked by their best memory.
