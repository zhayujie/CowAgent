#!/bin/bash
# One isolated HERMES_HOME per LoCoMo conversation (hermes/home/conv<i>), API server on port 8650+i.
# Everything else is Hermes' default (built-in memory tool + session_search).
# Tested with Hermes Agent at commit 774a456f, installed into a virtualenv:
#   export HERMES_BIN=<venv>/bin/hermes
#   bash hermes_setup.sh            # writes the homes
#   bash hermes_setup.sh start      # starts the 10 API servers in the background
set -eu
D="${EVAL_OUTPUT_DIR:-$(cd "$(dirname "$0")/../.." && pwd)/output}/hermes"
mkdir -p "$D"
[ -f "$D/token" ] || python3 -c "import secrets;print(secrets.token_hex(16),end='')" > "$D/token"
for i in $(seq 0 9); do
  H="$D/home/conv$i"
  if [ "${1:-}" = "start" ]; then
    HERMES_HOME="$H" nohup "$HERMES_BIN" gateway run > "$H/gateway.log" 2>&1 &
    continue
  fi
  mkdir -p "$H/work"
  cat > "$H/config.yaml" <<EOF
model:
  default: gpt-4.1-mini
  provider: custom
  base_url: ${OPENAI_BASE_URL:-https://api.openai.com/v1}
  key_env: OPENAI_API_KEY
terminal:
  cwd: $H/work
EOF
  cat > "$H/.env" <<EOF
API_SERVER_ENABLED=true
API_SERVER_HOST=127.0.0.1
API_SERVER_PORT=$((8650+i))
API_SERVER_KEY=$(cat "$D/token")
EOF
done
echo "homes in $D/home"
