#!/usr/bin/env bash
# Start the low-memory Qwen3 local text model on loopback only.
set -Eeuo pipefail
MODEL_DIR="${SINTU_MODEL_DIR:-$HOME/.sintu/models}"
MODEL="$MODEL_DIR/Qwen3-0.6B-Q4_K_M.gguf"
PORT="${SINTU_LLAMA_PORT:-8080}"
THREADS="${SINTU_LLAMA_THREADS:-4}"
[[ "${PREFIX:-}" == /data/data/com.termux* ]] || { echo "Run this only inside Termux." >&2; exit 2; }
command -v llama-server >/dev/null 2>&1 || { echo "llama-server is not installed." >&2; exit 2; }
[[ -s "$MODEL" ]] || { echo "Model not found. Run scripts/setup_llama_termux.sh first." >&2; exit 2; }
[[ "$PORT" =~ ^[0-9]+$ ]] && (( PORT >= 1024 && PORT <= 65535 )) || { echo "Invalid port." >&2; exit 2; }
[[ "$THREADS" =~ ^[1-8]$ ]] || { echo "Threads must be between 1 and 8." >&2; exit 2; }
exec llama-server --model "$MODEL" --host 127.0.0.1 --port "$PORT" \
  --ctx-size 1024 --threads "$THREADS" --batch-size 128 --ubatch-size 64 \
  --n-gpu-layers 0
