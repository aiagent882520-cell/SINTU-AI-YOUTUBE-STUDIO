#!/usr/bin/env bash
# Loopback-only ComfyUI launcher for an already installed Linux host.
set -Eeuo pipefail
COMFYUI_DIR="${SINTU_COMFYUI_HOME:-$HOME/ComfyUI}"
[[ "$(uname -s)" == "Linux" ]] || { echo "Linux host required." >&2; exit 2; }
[[ -x "$COMFYUI_DIR/.venv/bin/python" && -f "$COMFYUI_DIR/main.py" ]] || {
  echo "ComfyUI installation not found at $COMFYUI_DIR" >&2; exit 2;
}
if ! "$COMFYUI_DIR/.venv/bin/python" -c 'import torch; assert torch.cuda.is_available()' >/dev/null 2>&1; then
  echo "CUDA PyTorch is unavailable; refusing to start ComfyUI." >&2
  exit 2
fi
exec "$COMFYUI_DIR/.venv/bin/python" "$COMFYUI_DIR/main.py" --listen 127.0.0.1 --port 8188
