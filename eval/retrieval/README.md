# Compare memory retrieval on your own notes

Before changing a score cutoff or switching embeddings, check which answers would lose supporting notes. This command runs the checkout's Markdown chunker, SQLite index and `MemoryManager.search` twice using separate temporary workspaces. It does not load the running Agent, download a dataset, call a model or write to your index.

From the repository root with CowAgent's regular dependencies installed, run

```bash
python eval/retrieval/compare.py eval/retrieval/example.json
python eval/retrieval/compare.py eval/retrieval/example.json --fail-on-loss
```

In the [example](example.json), both searches find evidence for both questions, yet mean recall falls from 1 to 0.75. The handoff needs two notes. Its second hit scores about 0.984 and misses the candidate cutoff of 0.99. The second command prints the same report and exits 1.

## Bring your own cases

Copy the example into the ignored `eval/.data/` directory. Use only content you intend to evaluate. Keep sensitive text out of IDs because IDs appear in the JSON report on stdout.

- `documents` maps unique labels to nonempty Markdown strings. Each becomes a separate, undated shared note. Labels are never opened as paths.
- Each entry in `cases` has a unique `id`, a `query` and a nonempty list of distinct `expected` document labels. Include distractors in the corpus.
- `k` is the same positive chunk limit for both searches. Repeated chunks from one note consume slots just as in the product. They earn credit for that note only once.
- `baseline` and `candidate` take `min_score` (0 to 1), `chunk_max_tokens` and `chunk_overlap_tokens`. Omitted settings use MemoryConfig defaults. Markdown uses its own heading and length rules, so changing the token budget may only affect long sections. Inspect the reported chunk counts.
- A side runs keyword search unless given a frozen embedding cache. With a cache it also accepts `vector_weight` and `keyword_weight`. There is no reranker, diary decay or hit feedback in this comparison.

## Replay embeddings offline

Use a closed, checkpointed SQLite copy of an existing [CachedEmbedder](../eval_common.py) cache. For example, compare two fusion ratios by passing the same snapshot twice and setting different weights in the JSON.

```bash
python eval/retrieval/compare.py eval/.data/cases.json \
  --baseline-cache eval/.data/embeddings.sqlite \
  --candidate-cache eval/.data/embeddings.sqlite --fail-on-loss > report.json
```

A snapshot must cover every exact query and every Markdown chunk **after** that side's chunking. A cache populated for a different corpus will generally fail. Use one model per snapshot. The cache format stores text hashes and float32 vectors, so the tool can check coverage and dimensions but cannot verify which provider produced them. No cache misses are filled. To compare two existing embedding sets, pass separate snapshots. This measures local retrieval with frozen vectors, excluding embedding generation and model latency.

## Read the report

- Hit rate counts cases with any expected note. Recall averages the fraction of expected notes found per case. MRR averages the reciprocal rank of the first expected hit, or zero for a miss.
- `top` lists document IDs in returned chunk order. `gained` and `lost` compare expected IDs. For each loss the candidate's best fused chunk is either below the cutoff or outside the top K. Channel ranks are one-based and null when unobserved. If a note never reached that fused window, the report says `absent_from_fused_window` without guessing why. Increasing K can change candidate generation.
- P50 and P90 are nearest-rank elapsed times across the supplied cases. Timing includes the search call and local cache lookups, excluding index creation and reporting. Execution order alternates by case. Small suites are useful for debugging, not performance claims.
- Exit status is 0 on success, 1 with `--fail-on-loss` if any previously retrieved expected note disappears (even if another improves), and 2 on invalid input or an unusable cache. CI can archive stdout as JSON.
