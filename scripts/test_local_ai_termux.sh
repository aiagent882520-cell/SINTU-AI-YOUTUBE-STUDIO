#!/usr/bin/env bash
# Starts the existing SINTU Qwen2.5 local server, tests a real chat completion, then stops it.
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${SINTU_LOCAL_AI_TEST_PORT:-18081}"
LOG="${TMPDIR:-/tmp}/sintu-local-ai-smoke-$$.log"
PID=""
cleanup() {
  if [[ -n "$PID" ]]; then kill "$PID" >/dev/null 2>&1 || true; wait "$PID" 2>/dev/null || true; fi
  rm -f "$LOG"
}
trap cleanup EXIT
[[ "${PREFIX:-}" == /data/data/com.termux* ]] || { echo "Run this only inside Termux." >&2; exit 2; }
command -v curl >/dev/null 2>&1 || { echo "curl missing." >&2; exit 2; }
MODEL="${SINTU_LOCAL_MODEL_PATH:-$HOME/.sintu/models/qwen2.5-0.5b-instruct-q4_k_m.gguf}"
[[ -s "$MODEL" ]] || { echo "Qwen2.5 GGUF model missing; run setup_local_ai_termux.sh." >&2; exit 2; }
if (echo >/dev/tcp/127.0.0.1/"$PORT") >/dev/null 2>&1; then
  echo "Port $PORT already in use; refusing to stop or replace another process." >&2
  exit 2
fi
SINTU_LOCAL_AI_PORT="$PORT" SINTU_LOCAL_AI_CONTEXT=512 \
  bash "$ROOT/scripts/start_local_ai_termux.sh" >"$LOG" 2>&1 &
PID=$!
READY=0
for _ in $(seq 1 90); do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "llama-server exited; inspect $LOG" >&2; cat "$LOG" >&2 || true; exit 1
  fi
  if curl --fail --silent --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null; then READY=1; break; fi
  sleep 2
done
(( READY == 1 )) || { echo "Local model did not become ready within 180 seconds." >&2; cat "$LOG" >&2 || true; exit 1; }
RESPONSE="$(curl --fail --silent --show-error --max-time 120 \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen2.5-0.5B-Instruct","messages":[{"role":"user","content":"Reply with exactly: SINTU_LOCAL_MODEL_OK"}],"temperature":0,"max_tokens":32}' \
  "http://127.0.0.1:$PORT/v1/chat/completions")"
python -c 'import json,sys; r=json.loads(sys.argv[1]); c=r["choices"][0]["message"]["content"]; assert isinstance(c,str) and c.strip(), r; print("Qwen2.5 real local inference PASS:", c[:160])' "$RESPONSE"
