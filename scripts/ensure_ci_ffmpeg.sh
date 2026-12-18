#!/usr/bin/env bash
# Prefer the hosted runner's FFmpeg; use APT only when a required binary/filter is missing.
set -euo pipefail

has_required_ffmpeg() {
  command -v ffmpeg >/dev/null 2>&1 &&
    command -v ffprobe >/dev/null 2>&1 &&
    ffmpeg -hide_banner -filters 2>/dev/null | grep -Eq '[[:space:]]subtitles[[:space:]]'
}

if has_required_ffmpeg; then
  echo "Using runner-provided FFmpeg/FFprobe with subtitles filter."
  ffmpeg -version | head -n 1
  ffprobe -version | head -n 1
  exit 0
fi

echo "Required FFmpeg tools/filter are missing; installing from Ubuntu archive."
sudo find /etc/apt -type f \( -name '*.list' -o -name '*.sources' \) -exec sed -i \
  -e 's|http://us-east-2.ec2.archive.ubuntu.com/ubuntu|https://archive.ubuntu.com/ubuntu|g' \
  -e 's|https://us-east-2.ec2.archive.ubuntu.com/ubuntu|https://archive.ubuntu.com/ubuntu|g' \
  -e 's|http://security.ubuntu.com/ubuntu|https://archive.ubuntu.com/ubuntu|g' \
  -e 's|https://security.ubuntu.com/ubuntu|https://archive.ubuntu.com/ubuntu|g' {} +

timeout 600 sudo apt-get \
  -o Acquire::Retries=5 \
  -o Acquire::http::Timeout=30 \
  -o Acquire::https::Timeout=30 \
  -o Acquire::Languages=none \
  update -qq

# GitHub-hosted runners in some regions download Ubuntu media packages very slowly.
# Keep a finite but realistic ceiling so this setup does not fail after a partial install.
timeout 2400 sudo apt-get \
  -o Acquire::Retries=5 \
  -o Acquire::http::Timeout=60 \
  -o Acquire::https::Timeout=60 \
  install -y --no-install-recommends ffmpeg

ffmpeg -version
ffprobe -version
ffmpeg -hide_banner -filters | grep -Eq '[[:space:]]subtitles[[:space:]]'
