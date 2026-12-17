#!/bin/bash
# One isolated OpenClaw state dir with one gateway (port 19100) and agents conv0..conv9,
# each with its own workspace. Everything else is OpenClaw's default (memory-core,
# compaction memory flush). Tested with openclaw 2026.11.10:
#   mkdir -p ~/openclaw-eval && cd ~/openclaw-eval && npm install openclaw@2026.11.10
#   export OPENCLAW_DIR=~/openclaw-eval
#   bash openclaw_setup.sh
#   OPENCLAW_STATE_DIR=<printed state dir> $OPENCLAW_DIR/node_modules/.bin/openclaw gateway run
set -eu
D="${EVAL_OUTPUT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)/output}/openclaw"
mkdir -p "$D/state"
[ -f "$D/token" ] || python3 -c "import secrets;print(secrets.token_hex(16),end='')" > "$D/token"
python3 - "$D" "${OPENAI_BASE_URL:-https://api.openai.com/v1}" "${EVAL_EMBEDDING_MODEL:-text-embedding-3-small}" <<'PY'
import json, sys
d, base_url, embedding = sys.argv[1:]
cfg = {
  "gateway": {"mode": "local", "port": 19100, "bind": "loopback",
              "auth": {"mode": "token", "token": open(f"{d}/token").read().strip()},
              "http": {"endpoints": {"responses": {"enabled": True}}}},
  "models": {"mode": "merge", "providers": {"evalopenai": {
      "baseUrl": base_url, "apiKey": "${OPENAI_API_KEY}", "api": "openai-completions", "remote": True,
      "models": [{"id": "gpt-4.1-mini", "name": "gpt-4.1-mini", "input": ["text"],
                  "contextWindow": 1047576, "maxTokens": 32768}]}}},
  "agents": {"ownership": "explicit",
             "defaults": {"model": {"primary": "evalopenai/gpt-4.1-mini"}, "maxConcurrent": 12, "skipBootstrap": True,
                          "authInheritance": {"agentId": "conv0"}, "systemAgent": {"agentId": "conv0"}},
             "entries": {f"conv{i}": {"workspace": f"{d}/ws/conv{i}"} for i in range(10)}},
  "memory": {"search": {"provider": "openai-compatible", "model": embedding,
                        "remote": {"baseUrl": base_url, "apiKey": "${OPENAI_API_KEY}"}}},
}
json.dump(cfg, open(f"{d}/state/openclaw.json", "w"), indent=2)
PY
# Seed each workspace with OpenClaw's default templates minus BOOTSTRAP.md (hence skipBootstrap),
# front matter stripped, as a manual bootstrap would leave them.
T="$OPENCLAW_DIR/node_modules/openclaw/docs/reference/templates"
for i in $(seq 0 9); do
  mkdir -p "$D/ws/conv$i"
  for f in AGENTS IDENTITY SOUL USER; do
    awk 'NR==1 && /^---$/ {fm=1; next} fm && /^---$/ {fm=0; skip=1; next} fm {next} skip && /^$/ {skip=0; next} {skip=0; print}' \
      "$T/$f.md" > "$D/ws/conv$i/$f.md"
  done
done
echo "state dir: $D/state"
