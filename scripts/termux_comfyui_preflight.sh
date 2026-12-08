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
  printf 'ComfyUI: %s\\n' "$COMFY"
  [ -f "$COMFY/main.py" ] && echo 'main.py: present' || echo 'main.py: MISSING'
  python3 - "$COMFY" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
checkpoints = root / "models" / "checkpoints"
print("checkpoint_directory:", "present" if checkpoints.is_dir() else "MISSING")
if checkpoints.is_dir():
    files = sorted(p for p in checkpoints.iterdir()
                   if p.is_file() and p.suffix.lower() in {".safetensors", ".ckpt"})
    print("checkpoint_count:", len(files))
    for path in files[:20]:
        print(f"checkpoint: {path.name} ({path.stat().st_size} bytes)")
nodes = root / "custom_nodes"
if nodes.is_dir():
    print("custom_node_folder_count:", sum(1 for p in nodes.iterdir() if p.is_dir()))
else:
    print("custom_node_folder_count: 0")
PY
else
  echo "ComfyUI directory not found at $COMFY"
fi
if have pgrep; then
  if pgrep -af 'ComfyUI/main.py|main.py.*8188' 2>/dev/null; then :; else echo 'ComfyUI process: not detected'; fi
else
  echo 'pgrep: unavailable; process check skipped'
fi

section "PYTHON DEPENDENCIES"
python3 - "$COMFY" <<'PY'
import importlib.util, os, sys
root = sys.argv[1]
if os.path.isfile(os.path.join(root, "main.py")):
    os.chdir(root)
    sys.path.insert(0, root)
print("python:", sys.executable)
print("comfyui_root_on_python_path:", os.path.isfile(os.path.join(root, "main.py")))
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
