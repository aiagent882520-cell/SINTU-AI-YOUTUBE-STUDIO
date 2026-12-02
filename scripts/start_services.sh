#!/data/data/com.termux/files/usr/bin/bash
# Start SINTU API and its allowlisted local bridge worker.
set -Eeuo pipefail
DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO"
if [ -d "$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN/.git" ]; then
  DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN"
fi
APP_DIR="${SINTU_APP_DIR:-$DEFAULT_APP_DIR}"
LOG_DIR="$HOME/.sintu"
mkdir -p "$LOG_DIR"
cd "$APP_DIR"
# Keep child workers, watchdog recovery and delayed restarts on this checkout.
export SINTU_APP_DIR="$APP_DIR"
export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"
