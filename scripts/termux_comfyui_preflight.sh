#!/usr/bin/env bash
# Read-only Termux/ComfyUI diagnostics for SINTU. Does not install, start,
# download, modify, or delete anything. Safe to run before live inference.
set -u

ROOT="${SINTU_REPO_ROOT:-$HOME/SINTU-AI-YOUTUBE-STUDIO}"
COMFY="${COMFYUI_ROOT:-$HOME/ComfyUI}"
BASE="${COMFYUI_BASE_URL:-http://127.0.0.1:8188}"

section() { printf '\n========== %s ==========\n' "$1"; }
have() { command -v "$1" >/dev/null 2>&1; }

section "DEVICE"
printf 'date: '; date -Is 2>/dev/null || date
printf 'termux: '; if [ -n "${PREFIX:-}" ]; then echo yes; else echo no; fi
printf 'arch: '; uname -m
printf 'kernel: '; uname -r
if [ -r /proc/meminfo ]; then
  awk '/^(MemTotal|MemAvailable|SwapTotal|SwapFree):/ {print}' /proc/meminfo
fi
if have df; then df -h "$HOME" 2>/dev/null | tail -n 1; fi

section "TOOLS"
for bin in bash git python python3 pip ffmpeg ffprobe curl termux-info; do
  if have "$bin"; then printf '%-14s %s\n' "$bin" "$(command -v "$bin")"; else printf '%-14s MISSING\n' "$bin"; fi
done
python3 --version 2>&1 || true
ffmpeg -version 2>/dev/null | head -n 1 || true

section "SINTU REPOSITORY"
if [ -d "$ROOT/.git" ]; then
  printf 'repo: %s\n' "$ROOT"
  git -C "$ROOT" status --short --branch 2>/dev/null || true
  git -C "$ROOT" log -1 --format='commit: %h %s' 2>/dev/null || true
  printf 'image mode: '
  if [ -f "$ROOT/.env" ]; then
    grep -E '^SINTU_IMAGE_GENERATION_MODE=' "$ROOT/.env" | sed -E 's/=.*/=<configured>/' || echo 'not explicitly set'
  else
    echo '.env absent (defaults are used)'
  fi
else
  echo "SINTU repo not found at $ROOT"
fi

section "COMFYUI INSTALLATION"
if [ -d "$COMFY" ]; then
  printf 'ComfyUI: %s\n' "$COMFY"
  [ -f "$COMFY/main.py" ] && echo 'main.py: present' || echo 'main.py: MISSING'
  [ -d "$COMFY/models/checkpoints" ] && {
    echo 'checkpoint files:'
    find "$COMFY/models/checkpoints" -maxdepth 1 -type f \( -iname '*.safetensors' -o -iname '*.ckpt' \) -printf '%f (%s bytes)\n' 2>/dev/null | head -n 20
  } || echo 'models/checkpoints: MISSING'
  [ -d "$COMFY/custom_nodes" ] && printf 'custom node folders: %s\n' "$(find "$COMFY/custom_nodes" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)" || true
else
  echo "ComfyUI directory not found at $COMFY"
fi
pgrep -af 'ComfyUI/main.py|main.py.*8188' 2>/dev/null | head -n 8 || echo 'ComfyUI process: not detected'

section "PYTHON DEPENDENCIES"
python3 - <<'PY'
import importlib.util, sys
print("python:", sys.executable)
for name in ("torch", "safetensors", "PIL", "aiohttp", "yaml", "numpy", "comfy"):
    try:
        found = importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        found = False
    print(f"{name}: {'available' if found else 'missing'}")
try:
    import torch
    print("torch_version:", torch.__version__)
    print("cuda_available:", torch.cuda.is_available())
except Exception as exc:
    print("torch_import_error:", type(exc).__name__, str(exc)[:180])
PY

section "COMFYUI HTTP PREFLIGHT"
python3 - "$BASE" <<'PY'
import json, sys, urllib.request, urllib.error
base = sys.argv[1].rstrip("/")
for endpoint in ("/system_stats", "/object_info"):
    url = base + endpoint
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=4) as response:
            raw = response.read(20 * 1024 * 1024 + 1)
            if len(raw) > 20 * 1024 * 1024:
                print(endpoint, "FAIL: response exceeded 20 MiB safety limit")
                continue
            data = json.loads(raw.decode("utf-8"))
        print(endpoint, "PASS")
        if endpoint == "/system_stats":
            devices = data.get("devices", []) if isinstance(data, dict) else []
            print("device_count:", len(devices))
            for item in devices[:4]:
                print("device:", {k: item.get(k) for k in ("name", "type", "vram_total", "vram_free") if k in item})
        else:
            print("node_type_count:", len(data) if isinstance(data, dict) else "invalid")
            node = data.get("CheckpointLoaderSimple", {}) if isinstance(data, dict) else {}
            inputs = node.get("input", {}).get("required", {}) if isinstance(node, dict) else {}
            choices = inputs.get("ckpt_name", [[]])[0] if isinstance(inputs, dict) else []
            print("advertised_checkpoints:", choices[:20] if isinstance(choices, list) else "not advertised")
    except Exception as exc:
        print(endpoint, "FAIL:", type(exc).__name__, str(exc)[:180])
PY

section "RESULT"
echo "This report is diagnostic only. It does not run image inference."
echo "AI acceptance still requires scripts/live_e2e.py --generate-image with a real checkpoint."
