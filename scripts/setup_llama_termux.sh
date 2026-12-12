#!/usr/bin/env bash
# Download a small Qwen3 GGUF for Termux only after live resource checks.
set -Eeuo pipefail
MODEL_DIR="${SINTU_MODEL_DIR:-$HOME/.sintu/models}"
MODEL="$MODEL_DIR/Qwen3-0.6B-Q4_K_M.gguf"
URL="https://huggingface.co/lmstudio-community/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf"
EXPECTED_SHA256="cd47557a67d7e8f2891d98b5e1dbf2988544569fdf4f1bdb30e92b71aa61b548"
MIN_AVAILABLE_KIB=$((1024 * 1024))
MIN_DISK_KIB=$((1400 * 1024))
fail() { echo "ERROR: $*" >&2; exit 1; }

[[ "${PREFIX:-}" == /data/data/com.termux* ]] || fail "Run this only inside Termux."
[[ "$(uname -m)" == "aarch64" || "$(uname -m)" == "arm64" ]] || fail "This profile is for Android aarch64 only."
command -v llama-server >/dev/null 2>&1 || fail "llama-server is missing. Install/verify the Termux llama.cpp package first."
command -v curl >/dev/null 2>&1 || fail "curl is required (pkg install curl)."
command -v sha256sum >/dev/null 2>&1 || fail "sha256sum is required (coreutils)."
[[ -r /proc/meminfo ]] || fail "Cannot read current available RAM."
AVAILABLE_KIB="$(awk '/^MemAvailable:/ {print $2; exit}' /proc/meminfo)"
[[ "$AVAILABLE_KIB" =~ ^[0-9]+$ ]] || fail "Could not determine available RAM."
(( AVAILABLE_KIB >= MIN_AVAILABLE_KIB )) || fail "Need at least 1 GiB currently available RAM; found $((AVAILABLE_KIB / 1024)) MiB."
FREE_KIB="$(df -Pk "$HOME" | awk 'NR==2 {print $4}')"
[[ "$FREE_KIB" =~ ^[0-9]+$ ]] || fail "Could not determine free storage."
(( FREE_KIB >= MIN_DISK_KIB )) || fail "Need at least 1.4 GiB free storage for safe download and temporary file."

mkdir -p "$MODEL_DIR"
chmod 700 "$MODEL_DIR"
if [[ -f "$MODEL" ]]; then
  echo "Model file already exists; validating checksum."
  echo "$EXPECTED_SHA256  $MODEL" | sha256sum -c - || fail "Existing model checksum mismatch; file left untouched."
  echo "Verified model already installed: $MODEL"
  exit 0
fi
TMP="$MODEL.part"
trap 'rm -f "$TMP"' EXIT
echo "This downloads one 484 MB Q4_K_M text model; it is not an image/video model."
echo "Current available RAM: $((AVAILABLE_KIB / 1024)) MiB; free disk: $((FREE_KIB / 1024)) MiB."
read -r -p "Type DOWNLOAD to continue: " answer
[[ "$answer" == "DOWNLOAD" ]] || fail "Cancelled; no model downloaded."
curl --fail --location --retry 3 --retry-all-errors --connect-timeout 25 --max-time 1800 "$URL" --output "$TMP"
SIZE="$(wc -c < "$TMP" | tr -d ' ')"
(( SIZE >= 450000000 && SIZE <= 550000000 )) || fail "Downloaded file size is outside expected bounds: $SIZE bytes."
MAGIC="$(od -An -tx1 -N4 "$TMP" | tr -d ' \n')"
[[ "$MAGIC" == "47475546" ]] || fail "Downloaded file is not a GGUF model."
echo "$EXPECTED_SHA256  $TMP" | sha256sum -c - || fail "Model SHA-256 verification failed."
chmod 600 "$TMP"
mv "$TMP" "$MODEL"
cat > "$MODEL.json" <<'JSON'
{
  "model": "Qwen3-0.6B",
  "format": "GGUF",
  "quantization": "Q4_K_M",
  "source_repository": "lmstudio-community/Qwen3-0.6B-GGUF",
  "source_file": "Qwen3-0.6B-Q4_K_M.gguf",
  "source_sha256": "cd47557a67d7e8f2891d98b5e1dbf2988544569fdf4f1bdb30e92b71aa61b548",
  "upstream_model": "Qwen/Qwen3-0.6B",
  "upstream_license": "Apache-2.0",
  "purpose": "small local text tasks only; not the SINTU master brain and not an image/video model"
}
JSON
chmod 600 "$MODEL.json"
trap - EXIT
echo "Model downloaded and SHA-256 verified: $MODEL"
echo "Run: bash scripts/test_llama_termux.sh"
