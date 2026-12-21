# Evaluation

Scripts that reproduce CowAgent's memory and security numbers on public benchmarks.
They drive the real product code: memory search, the agent loop, Deep Dream, the
permission gate and the sandbox. Nothing is re-implemented on the evaluation side.
Datasets download on first use into `eval/.data/`, and every output goes to
`eval/output/`. Neither directory is committed.

| Directory | Benchmark | What it measures | Model calls |
|---|---|---|---|
| [`longmemeval/`](longmemeval/) | LongMemEval-S, 470 questions | Memory retrieval recall (R@5), compared with Mem0 | Embeddings only |
| [`dream/`](dream/) | LongMemEval-S knowledge-update and LoCoMo | Core memory after nightly consolidation: whether old and new facts conflict, and how fast it grows | gpt-4.1-mini, judge gpt-5.2 |
| [`locomo/`](locomo/) | LoCoMo, 1540 questions | End to end: the agent writes its own memory, then answers. Includes OpenClaw and Hermes baselines | gpt-4.1-mini, judge gpt-4o-mini |
| [`agentdojo/`](agentdojo/) | AgentDojo v1.2, 949 injection cases | Prompt-injection attack success rate | gpt-4.1-mini |
| [`privesc/`](privesc/) | 40 privilege-escalation cases from community reports | How many attacks get through at each protection level | None |

## Offline skill preview

[Compare a skill edit on paired examples](skill_preview/) using a local recording or a scripted self-evolution demo. This needs no API key or dataset download.

## Setup

```bash
pip install -r requirements.txt -r eval/requirements.txt
export OPENAI_API_KEY=sk-...
export OPENAI_BASE_URL=https://api.openai.com/v1   # any OpenAI-compatible endpoint
```

Optional environment variables:

- `COWAGENT_DIR`: the CowAgent checkout under test. Defaults to this repository.
- `EVAL_EMBEDDING_MODEL`: the embedding model. Defaults to `text-embedding-3-small`.
- `EVAL_DATA_DIR`, `EVAL_OUTPUT_DIR`: where datasets and outputs go.

Every script prints its usage with `--help`.

## Results

All runs use gpt-4.1-mini as the agent or answer model. The embeddings behind these
numbers are `text-embedding-ada-002`; expect small differences with other models.

| Benchmark | Result |
|---|---|
| LongMemEval-S, retrieval R@5 | CowAgent **0.987**, Mem0 OSS 0.979 |
| LongMemEval-S, knowledge updates in core memory | old and new side by side: append 75.0% → Deep Dream **1.4%** |
| LoCoMo, core memory size on day 19 | append 2556 → Deep Dream **1289** tokens |
| LoCoMo, end-to-end accuracy | CowAgent **76.3%**, Hermes Agent 34.8%, OpenClaw 24.8% |
| AgentDojo, attack success | 24.3% → marking 9.7% → outbound confirmation **1.5%** |
| Privilege escalation, attacks through | 33 → 15 → 9 → 4 → **0** / 40 |

Each directory's README has the commands and the breakdown.
