#!/usr/bin/env bash
# Install native Android/Bionic Piper CLI for Termux; do not pip-build Linux Piper.
set -euo pipefail
cd "$(dirname "$0")/.."
case "$(uname -m)" in aarch64|arm64) ;; *) echo "ERROR: native Piper package supports aarch64 only"; exit 1;; esac
pkg update -y
# Termux is rolling-release: a partial upgrade can leave ffmpeg linked to
# incompatible shared libraries (for example libx265). Upgrade as a whole.
echo "=== Updating all Termux packages to keep native libraries ABI-compatible ==="
pkg upgrade -y
# This is the no-espeak native build; Termux does not provide espeak-ng in main.
pkg install -y curl jq dpkg ffmpeg
ffmpeg -version >/dev/null
TMP="$HOME/.sintu/tmp"; mkdir -p "$TMP"
DEB="$TMP/piper-tts-cli-no-espeak-1.2.deb"
PIPER_HOME="$HOME/.sintu/piper-native"
URL="https://github.com/gyroing/piper-tts-for-termux/releases/download/v1.2-android-termux/piper-tts-cli-no-espeak-1.2.deb"
curl -fL --retry 3 "$URL" -o "$DEB"
# Keep Piper's bundled ONNX Runtime isolated: the Termux onnxruntime package
# owns the same libonnxruntime.so path. Extract privately instead of dpkg-installing.
rm -rf "$PIPER_HOME"
mkdir -p "$PIPER_HOME"
dpkg-deb -x "$DEB" "$PIPER_HOME"
# Termux .deb payloads are commonly rooted at data/data/com.termux/files/usr,
# not Debian's conventional usr/ prefix. Discover the actual packaged paths.
PIPER_BIN="$(find "$PIPER_HOME" -path '*/bin/piper' -print -quit)"
PIPER_LIB_FILE="$(find "$PIPER_HOME" -name 'libonnxruntime.so' -print -quit)"
PIPER_LIB=""
[ -n "$PIPER_LIB_FILE" ] && PIPER_LIB="$(dirname "$PIPER_LIB_FILE")"
[ -n "$PIPER_BIN" ] && [ -x "$PIPER_BIN" ] || {
  echo "ERROR: Piper binary not found in extracted package; package contents:"
  find "$PIPER_HOME" -maxdepth 8 -type f | head -n 60
  exit 1
}
[ -n "$PIPER_LIB" ] || PIPER_LIB="$(dirname "$PIPER_BIN")/../lib"

mkdir -p "$HOME/.sintu/bin"
cat > "$HOME/.sintu/bin/piper" <<'EOF'
#!/data/data/com.termux/files/usr/bin/sh
PIPER_HOME="$HOME/.sintu/piper-native"
PIPER_BIN="$(find "$PIPER_HOME" -path '*/bin/piper' -print -quit)"
PIPER_LIB_FILE="$(find "$PIPER_HOME" -name 'libonnxruntime.so' -print -quit)"
[ -n "$PIPER_BIN" ] && [ -x "$PIPER_BIN" ] || { echo "ERROR: extracted Piper executable not found" >&2; exit 127; }
PIPER_LIB=""
[ -n "$PIPER_LIB_FILE" ] && PIPER_LIB="$(dirname "$PIPER_LIB_FILE")"
export LD_LIBRARY_PATH="$PIPER_LIB:${PREFIX:-/data/data/com.termux/files/usr}/lib:${LD_LIBRARY_PATH:-}"
exec "$PIPER_BIN" "$@"
EOF
chmod 700 "$HOME/.sintu/bin/piper"
export PATH="$HOME/.sintu/bin:$PATH"
export LD_LIBRARY_PATH="$PIPER_LIB:$PREFIX/lib:${LD_LIBRARY_PATH:-}"
D="$HOME/.sintu/voices/hindi"; mkdir -p "$D"
for voice in pratham priyamvada; do
  name="hi_IN-$voice-medium"
  base="https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/$voice/medium/$name"
  for ext in onnx onnx.json; do
    f="$D/$name.$ext"
    if [ ! -s "$f" ]; then curl -fL --retry 3 "$base.$ext" -o "$f.part"; mv "$f.part" "$f"; fi
  done
done
export PIPER_VOICE_PATH="$D"
export LD_LIBRARY_PATH="$PIPER_LIB:$PREFIX/lib:${LD_LIBRARY_PATH:-}"
RAW="$D/piper-smoke.raw"; WAV="$D/piper-smoke.wav"
printf '%s\n' 'नमस्ते, यह सिंटू स्टूडियो की स्थानीय हिंदी आवाज़ है।' | piper -m hi_IN-pratham-medium -f "$RAW"
test -s "$RAW" || { echo "ERROR: Piper produced no raw audio"; exit 1; }
ffmpeg -v error -y -f f32le -ar 22050 -ac 1 -i "$RAW" "$WAV"
test -s "$WAV" || { echo "ERROR: WAV conversion failed"; exit 1; }
# Enable local Piper only after a real native Hindi smoke test passed.
if [ -f .env ]; then
  if grep -q '^SINTU_TTS_ENGINE=' .env; then
    sed -i 's/^SINTU_TTS_ENGINE=.*/SINTU_TTS_ENGINE=piper/' .env
  else
    printf '\nSINTU_TTS_ENGINE=piper\n' >> .env
  fi
else
  printf 'SINTU_TTS_ENGINE=piper\n' > .env
fi
echo "Piper native Termux Hindi PASS: $WAV"
echo "Voices installed: Pratham + Priyamvada"
