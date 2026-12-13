#!/usr/bin/env bash
# Explicit, guarded Linux/NVIDIA ComfyUI bootstrap. Never downloads model weights.
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
COMFYUI_DIR="${SINTU_COMFYUI_HOME:-$HOME/ComfyUI}"
TORCH_INDEX="https://download.pytorch.org/whl/cu130"

fail() { echo "ERROR: $*" >&2; exit 1; }
[[ "$(uname -s)" == "Linux" ]] || fail "This installer supports Linux hosts only."
[[ "${PREFIX:-}" != /data/data/com.termux* ]] || fail "Android/Termux is not a supported diffusion host."
[[ "$EUID" -ne 0 ]] || fail "Do not run as root; use a dedicated unprivileged account."
command -v git >/dev/null 2>&1 || fail "Install git with your Linux distribution package manager first."
command -v nvidia-smi >/dev/null 2>&1 || fail "NVIDIA driver and nvidia-smi are required."
command -v python3.13 >/dev/null 2>&1 && PYTHON=python3.13 || {
  command -v python3.12 >/dev/null 2>&1 && PYTHON=python3.12 || fail "Python 3.13 or 3.12 is required."
}

python3 "$REPO_ROOT/scripts/comfyui_host_preflight.py" || fail "Host preflight blocked installation. No packages were installed."
[[ ! -e "$COMFYUI_DIR" ]] || fail "Target already exists: $COMFYUI_DIR (no existing files or environments were changed)."

echo "This will clone official ComfyUI source and install CUDA 13.0 PyTorch + Python requirements."
echo "It will NOT download SDXL checkpoints, custom nodes, LoRAs, or other model weights."
echo "Check that your NVIDIA driver supports CUDA 13.0 before proceeding."
read -r -p "Type INSTALL to continue: " answer
[[ "$answer" == "INSTALL" ]] || fail "Cancelled; no installation performed."

mkdir -p "$(dirname "$COMFYUI_DIR")"
git clone --depth 1 https://github.com/Comfy-Org/ComfyUI.git "$COMFYUI_DIR"
"$PYTHON" -m venv "$COMFYUI_DIR/.venv"
"$COMFYUI_DIR/.venv/bin/python" -m pip install --upgrade pip
"$COMFYUI_DIR/.venv/bin/python" -m pip install torch torchvision torchaudio --extra-index-url "$TORCH_INDEX"
"$COMFYUI_DIR/.venv/bin/python" -m pip install -r "$COMFYUI_DIR/requirements.txt"

"$COMFYUI_DIR/.venv/bin/python" - <<'PY'
import sys
try:
    import torch
except Exception as exc:
    raise SystemExit(f"PyTorch import failed: {type(exc).__name__}: {exc}")
print("PyTorch:", torch.__version__)
print("CUDA available:", torch.cuda.is_available())
if not torch.cuda.is_available():
    raise SystemExit("CUDA is unavailable. Check driver/PyTorch compatibility; refusing CPU fallback.")
print("GPU:", torch.cuda.get_device_name(0))
print("VRAM bytes:", torch.cuda.get_device_properties(0).total_memory)
PY

mkdir -p "$COMFYUI_DIR/models/checkpoints"
echo
echo "ComfyUI source and CUDA environment installed."
echo "Next: obtain a checkpoint only after reviewing its license, then place it in:"
echo "  $COMFYUI_DIR/models/checkpoints/"
echo "Start safely with:"
echo "  cd \"$COMFYUI_DIR\" && .venv/bin/python main.py --listen 127.0.0.1 --port 8188"
echo "Do not bind ComfyUI to 0.0.0.0 or expose its unauthenticated API publicly."
