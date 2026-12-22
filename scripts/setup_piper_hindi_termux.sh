#!/usr/bin/env bash
# Install and smoke-test local Hindi Piper on Termux. No paid APIs.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=.venv/bin/python
test -x "$PY" || { echo "ERROR: .venv missing"; exit 1; }
D="$HOME/.sintu/voices/hindi"
mkdir -p "$D"
for voice in pratham priyamvada; do
  name="hi_IN-${voice}-medium"
  base="https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/$voice/medium"
  for ext in onnx onnx.json; do
    f="$D/$name.$ext"
    if [ ! -s "$f" ]; then
      curl -fL --retry 2 "$base/$name.$ext" -o "$f.part"
      mv "$f.part" "$f"
    fi
  done
done
if ! "$PY" -c 'import piper' 2>/dev/null; then
  "$PY" -m pip install piper-tts || { echo "ERROR: Piper install failed; Android/Python wheel may be unavailable."; exit 1; }
fi
MODEL="$D/hi_IN-pratham-medium.onnx"
printf '%s\n' 'नमस्ते, यह सिंटू स्टूडियो की हिंदी आवाज़ है।' | "$PY" -m piper -m "$MODEL" -f "$D/piper-test.wav"
test -s "$D/piper-test.wav" || { echo "ERROR: no WAV"; exit 1; }
echo "Piper Hindi local WAV PASS: $D/piper-test.wav"
echo "Note: this tests Piper only; studio integration is not verified."
