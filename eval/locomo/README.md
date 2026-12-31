# LoCoMo: end-to-end memory

[LoCoMo](https://github.com/snap-research/locomo) has 10 long two-person
conversations (19–32 sessions each, spread over months) with 1540 questions in
categories 1–4. The adversarial category 5 is excluded, as in Mem0's protocol.

This is the agent itself, not a retrieval pipeline. `run.py` starts a real
CowAgent with an empty workspace for each conversation (`worker.py`). It runs in
two phases:

1. **Ingest.** Each session is sent as one message: `Remember to your memory, [group chat conversation: <date>]` followed by `Speaker: text` lines. The agent decides what to write. After each session the nightly job runs, as it does in the product: a daily summary, then Deep Dream.
2. **Answer.** A fresh agent process over the same workspace (index rebuilt) gets each question in a new session: `Current date: <last session date>. Answer the question directly: <question>`. It can use `memory_search`, `memory_get`, `read`, `ls` and `current_time`.

The message formats follow OpenViking's open-source OpenClaw harness. Settings:
model gpt-4.1-mini, `workspace-write`, `agent_max_steps` 20, self-evolution off,
English prompts.

## Commands

```bash
cd eval/locomo

python run.py --tag full --clock --transcripts --snippet-chars 2000   # 76.3%
python judge.py full

# Smoke test: one conversation, 3 sessions, 5 questions
python run.py --tag smoke --convs 0 --max-sessions 3 --max-questions 5 && python judge.py smoke
```

- `--clock` replays each session at its own date, so daily files and Deep Dream follow the conversation's timeline.
- `--snippet-chars` sets `memory.snippet_max_chars` (default 500).
- `--transcripts` also keeps each raw session as a searchable file under `memory/sessions/`.

`judge.py` is Mem0's LLM judge (gpt-4o-mini, temperature 0, prompt copied verbatim).
Rejudging the same answers moves scores by about ±1 point.

The accuracy covers the `n` answers that got a label. `failed` counts questions the
agent could not answer because of an error, such as a model outage. `unjudged`
counts answers for which the judge gave no readable label. Both should be 0 before
you compare scores: run `run.py` and `judge.py` again with the same options to
retry only these.

## Baselines: OpenClaw and Hermes Agent

`baselines/run.py` sends the same messages to stock agents through their
OpenAI-compatible `/v1/responses` endpoints, with their own defaults and the same
model. Each question goes to a fresh session that is deleted afterwards, so later
questions cannot find earlier question transcripts.

```bash
cd eval/locomo/baselines

# OpenClaw 2026.11.10: one gateway, one agent per conversation. Sessions go to one
# ingest session, each followed by /compact so the memory flush runs.
export OPENCLAW_DIR=~/openclaw-eval   # where `npm install openclaw@2026.11.10` ran
bash openclaw_setup.sh
OPENCLAW_STATE_DIR=../../output/openclaw/state $OPENCLAW_DIR/node_modules/.bin/openclaw gateway run &
python run.py --system openclaw --tag openclaw      # 24.8%

# Hermes Agent 774a456f: one HERMES_HOME and API server per conversation
export HERMES_BIN=<venv>/bin/hermes
bash hermes_setup.sh && bash hermes_setup.sh start
python run.py --system hermes --tag hermes          # 34.8%

cd .. && python judge.py openclaw hermes
```
