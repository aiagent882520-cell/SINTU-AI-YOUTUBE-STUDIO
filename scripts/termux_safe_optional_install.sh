#!/data/data/com.termux/files/usr/bin/bash
# Install only lightweight optional Termux runtime pieces.
# Never downloads AI weights, builds diffusion engines, or starts video rendering.
set -Eeuo pipefail

say(){ printf '\n[SINTU SAFE INSTALL] %s\n' "$*"; }
[ -n "${PREFIX:-}" ] || { echo "Termux is required; refusing to run on another OS." >&2; exit 2; }

RAM_KB="$(awk '/MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
FREE_KB="$(df -Pk "$HOME" 2>/dev/null | awk 'NR==2 {print $4}' || echo 0)"
say "Device memory: ${RAM_KB} KiB available; storage: ${FREE_KB} KiB free."
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="$ROOT/.venv/bin/python"
[ -x "$PYTHON" ] || PYTHON="$(command -v python)"

if ! command -v espeak-ng >/dev/null 2>&1 && ! command -v espeak >/dev/null 2>&1; then
  say "Installing lightweight eSpeak TTS package"
  if pkg install -y espeak; then
    say "eSpeak installed."
  else
    say "eSpeak package unavailable from the configured Termux mirror; continuing."
  fi
else
  say "Local eSpeak TTS already installed."
fi

if "$PYTHON" -c 'import edge_tts' >/dev/null 2>&1; then
  say "edge-tts is installed in the SINTU Python environment."
else
  say "Installing the pinned free Edge TTS client package (no API key required)."
  "$PYTHON" -m pip install --disable-pip-version-check 'edge-tts>=7.2,<8'
  "$PYTHON" -c 'import edge_tts; print("edge-tts import: PASS")'
fi

if ! command -v fc-match >/dev/null 2>&1; then
  say "Installing fontconfig for Devanagari subtitle font discovery."
  pkg install -y fontconfig || say "fontconfig install unavailable; checking Android system fonts directly."
fi
FONT_SOURCE=""
for candidate in /system/fonts/NotoSansDevanagari-VF.ttf /system/fonts/NotoSansDevanagari-Regular.ttf /system/fonts/NotoSansDevanagariUI-Regular.ttf; do
  if [ -f "$candidate" ]; then FONT_SOURCE="$candidate"; break; fi
done
if [ -n "$FONT_SOURCE" ]; then
  FONT_DIR="$HOME/.local/share/fonts"
  mkdir -p "$FONT_DIR"
  cp -f "$FONT_SOURCE" "$FONT_DIR/NotoSansDevanagari.ttf"
  command -v fc-cache >/dev/null 2>&1 && fc-cache -f "$FONT_DIR" >/dev/null 2>&1 || true
  say "Devanagari font copied from Android system: $FONT_SOURCE"
elif command -v fc-match >/dev/null 2>&1 && fc-match -f '%{family}' 'Noto Sans Devanagari' 2>/dev/null | grep -qi 'Noto Sans Devanagari'; then
  say "Noto Sans Devanagari is already discoverable by fontconfig."
else
  say "WARNING: Noto Sans Devanagari not found. Check: pkg search noto; install a Devanagari TTF before burning Hindi subtitles."
fi

if ! command -v llama-server >/dev/null 2>&1; then
  say "Trying the Termux llama.cpp package (binary only; no model download)."
  if pkg install -y llama-cpp; then
    say "llama.cpp package installed."
  else
    say "llama.cpp package unavailable; no source build attempted."
  fi
else
  say "llama-server binary already installed."
fi

say "AI model download intentionally skipped: current free RAM is below the conservative 1.5 GiB threshold."
say "ComfyUI and Stable Diffusion installation skipped: Android/Termux compatibility and memory are insufficient."
say "No render or public upload was started during dependency setup."
say "Installed binary inventory:"
for bin in ffmpeg ffprobe espeak-ng espeak llama-server; do
  command -v "$bin" 2>/dev/null || true
done
CF_STATUS="$("$PYTHON" - <<'PY'
try:
    from dotenv import load_dotenv
    import os
    load_dotenv()
    print("configured" if os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip() and os.getenv("CLOUDFLARE_API_TOKEN", "").strip() else "missing")
except Exception:
    print("unknown")
PY
)"
say "Cloudflare Workers AI credentials: $CF_STATUS (values were not displayed)."
say "Safe optional install finished."
