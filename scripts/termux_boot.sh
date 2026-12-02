#!/data/data/com.termux/files/usr/bin/bash
# Termux:Boot entrypoint. Install via scripts/termux_one_command.sh.
set -eu
DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO"
if [ -d "$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN/.git" ]; then
  DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN"
fi
APP_DIR="${SINTU_APP_DIR:-$DEFAULT_APP_DIR}"
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
fi
if [ -x "$APP_DIR/scripts/start_services.sh" ]; then
  export SINTU_APP_DIR="$APP_DIR"
  export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"
  nohup "$APP_DIR/scripts/start_services.sh" >>"$HOME/.sintu/boot.log" 2>&1 </dev/null &
fi
