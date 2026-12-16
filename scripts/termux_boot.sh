#!/data/data/com.termux/files/usr/bin/bash
# Termux:Boot entrypoint. Runs only when the Termux:Boot Android add-on is enabled.
set -Eeuo pipefail

DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO"
if [ ! -d "$DEFAULT_APP_DIR/.git" ] && [ -d "$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN/.git" ]; then
  DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN"
fi
APP_DIR="${SINTU_APP_DIR:-$DEFAULT_APP_DIR}"
LOG_DIR="$HOME/.sintu"
mkdir -p "$LOG_DIR"

if [ ! -x "$APP_DIR/scripts/start_services.sh" ]; then
  printf '[SINTU BOOT] Service launcher not found in %s\n' "$APP_DIR" >>"$LOG_DIR/boot.log"
  exit 1
fi

# Hold a partial CPU wake lock when Termux:API is installed. Android battery
# restrictions must still be disabled by the device owner for reliable uptime.
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock >>"$LOG_DIR/boot.log" 2>&1 || true
else
  printf '[SINTU BOOT] termux-wake-lock unavailable; install Termux:API for CPU wake lock.\n' >>"$LOG_DIR/boot.log"
fi

export SINTU_APP_DIR="$APP_DIR"
export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"
cd "$APP_DIR"
nohup bash "$APP_DIR/scripts/start_services.sh" >>"$LOG_DIR/boot.log" 2>&1 </dev/null &
printf '[SINTU BOOT] Startup requested for %s at %s\n' "$APP_DIR" "$(date -Iseconds)" >>"$LOG_DIR/boot.log"
