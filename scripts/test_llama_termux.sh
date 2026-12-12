#!/usr/bin/env bash
# End-to-end local inference smoke test; starts and stops only its own server.
set -Eeuo pipefail
MODEL_DIR="${SINTU_MODEL_DIR:-$HOME/.sintu/models}"
MODEL="$MODEL_DIR/Qwen3-0.6B-Q4_K_M.gguf"
PORT="${SINTU_LLAMA_TEST_PORT:-18081}"
LOG="$MODEL_DIR/llama-smoke-test.log"
PID=""
cleanup() {
  if [[ -n "$PID" ]]; then kill "$PID" >/dev/null 2>&1 || true; wait "$PID" 2>/dev/null || true; fi
}
trap cleanup EXIT
[[ "${PREFIX:-}" == /data/data/com.termux* ]] || { echo "Run this only inside Termux." >&2; exit 2; }
command -v llama-server >/dev/null 2>&1 || { echo "llama-server missing." >&2; exit 2; }
command -v curl >/dev/null 2>&1 || { echo "curl missing." >&2; exit 2; }
[[ -s "$MODEL" ]] || { echo "Model missing; run setup_llama_termux.sh." >&2; exit 2; }
if (echo >/dev/tcp/127.0.0.1/"$PORT") >/dev/null 2>&1; then
  echo "Port $PORT already in use; refusing to stop or replace another process." >&2
  exit 2
fi
llama-server --model "$MODEL" --host 127.0.0.1 --port "$PORT" \
  --ctx-size 1024 --threads 4 --batch-size 128 --ubatch-size 64 --n-gpu-layers 0 \
  >"$LOG" 2>&1 &
PID=$!
READY=0
for _ in $(seq 1 90); do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo "llama-server exited; inspect $LOG" >&2
    tail -60 "$LOG" >&2 || true
    exit 1
  fi
  if curl --fail --silent --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null; then
    READY=1
    break
  fi
  sleep 2
done
(( READY == 1 )) || { echo "Model did not become ready within 180 seconds." >&2; tail -60 "$LOG" >&2 || true; exit 1; }
RESPONSE="$(curl --fail --silent --show-error --max-time 120 \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3-0.6B","messages":[{"role":"user","content":"Reply with exactly: SINTU_LOCAL_MODEL_OK"}],"temperature":0,"max_tokens":32}' \
  "http://127.0.0.1:$PORT/v1/chat/completions")"
python -c 'import json,sys; r=json.loads(sys.argv[1]); c=r["choices"][0]["message"]["content"]; assert isinstance(c,str) and c.strip(), r; print("Local model inference PASS; response:", c[:160])' "$RESPONSE"
