#!/data/data/com.termux/files/usr/bin/bash
# Enable SINTU startup after Android reboot and start services now.
set -Eeuo pipefail

[ -n "${PREFIX:-}" ] || { echo "यह कमांड Termux app के अंदर चलाएँ।" >&2; exit 1; }

DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO"
if [ ! -d "$DEFAULT_APP_DIR/.git" ] && [ -d "$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN/.git" ]; then
  DEFAULT_APP_DIR="$HOME/SINTU-AI-YOUTUBE-STUDIO-CLEAN"
fi
APP_DIR="${SINTU_APP_DIR:-$DEFAULT_APP_DIR}"
LOG_DIR="$HOME/.sintu"
BOOT_DIR="$HOME/.termux/boot"
mkdir -p "$LOG_DIR" "$BOOT_DIR"

[ -d "$APP_DIR/.git" ] || { echo "SINTU Git repository नहीं मिला: $APP_DIR" >&2; exit 1; }
[ -x "$APP_DIR/.venv/bin/uvicorn" ] || { echo "Python virtualenv/uvicorn missing. पहले SINTU installer चलाएँ।" >&2; exit 1; }
[ -f "$APP_DIR/.env" ] || { echo ".env missing. पहले SINTU setup पूरा करें।" >&2; exit 1; }
[ -x "$APP_DIR/scripts/start_services.sh" ] || { echo "Service launcher missing: scripts/start_services.sh" >&2; exit 1; }

install -m 700 "$APP_DIR/scripts/termux_boot.sh" "$BOOT_DIR/10-sintu.sh"
echo "Boot entrypoint installed: $BOOT_DIR/10-sintu.sh"

if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
  echo "CPU wake lock requested."
else
  echo "WARNING: termux-wake-lock unavailable. Install Termux:API app and run: pkg install termux-api"
fi

export SINTU_APP_DIR="$APP_DIR"
export PYTHONPATH="$APP_DIR${PYTHONPATH:+:$PYTHONPATH}"
cd "$APP_DIR"
bash scripts/start_services.sh

READY=0
for _ in $(seq 1 45); do
  if curl -fsS --max-time 3 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 2
done
if [ "$READY" -ne 1 ]; then
  echo "SINTU API health check failed. Logs:" >&2
  tail -n 60 "$LOG_DIR/server.log" "$LOG_DIR/boot.log" 2>/dev/null || true
  exit 1
fi

echo "SINTU API health: PASS (http://127.0.0.1:8000/api/health)"
for name in server bridge-worker render-worker github-relay watchdog; do
  file="$LOG_DIR/$name.pid"
  if [ -s "$file" ] && kill -0 "$(cat "$file")" 2>/dev/null; then
    echo "$name: process alive (PID $(cat "$file"))"
  else
    echo "$name: not verified; inspect $LOG_DIR/$name.log"
  fi
done
echo
echo "अगला कदम: Termux:Boot add-on install करके उसे एक बार खोलें। Android Settings में Termux और Termux:Boot की Battery = Unrestricted रखें।"
