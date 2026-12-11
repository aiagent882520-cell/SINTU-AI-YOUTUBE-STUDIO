#!/data/data/com.termux/files/usr/bin/bash
# SINTU safe installer/status wrapper. Existing project data and .env are preserved.
set -Eeuo pipefail
APP_DIR="\${SINTU_APP_DIR:-$HOME/SINTU-AI-YOUTUBE-STUDIO}"
LOG_DIR="$HOME/.sintu"
ACTION="\${1:---install}"

usage() {
  cat <<'EOF'
Usage:
  bash scripts/termux_install.sh --install
  bash scripts/termux_install.sh --status

Install delegates to the repository's existing termux_one_command.sh.
This wrapper does not delete project data, reset Git, or overwrite .env.
EOF
}

status() {
  echo "SINTU project: $APP_DIR"
  if [ -d "$APP_DIR/.git" ]; then
    git -C "$APP_DIR" status -sb
    git -C "$APP_DIR" log -1 --format='HEAD: %h %s'
  else
    echo "Repository not found."
  fi
  if [ -f "$LOG_DIR/server.pid" ] && kill -0 "$(cat "$LOG_DIR/server.pid")" 2>/dev/null; then
    echo "Server process: RUNNING (PID $(cat "$LOG_DIR/server.pid"))"
  else
    echo "Server process: NOT RUNNING"
  fi
  if command -v curl >/dev/null 2>&1; then
    code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 3 http://127.0.0.1:8000/api/health 2>/dev/null || true)"
    echo "Health endpoint HTTP: \${code:-unavailable}"
  fi
  [ ! -f "$LOG_DIR/server.log" ] || { echo "Recent server log:"; tail -n 20 "$LOG_DIR/server.log"; }
}

case "$ACTION" in
  --install)
    [ -n "\${PREFIX:-}" ] || { echo "Run this script inside Termux." >&2; exit 2; }
    [ -d "$APP_DIR/.git" ] || { echo "Repository missing at $APP_DIR. Run termux_one_command.sh first." >&2; exit 2; }
    [ -f "$APP_DIR/scripts/termux_one_command.sh" ] || { echo "Existing bootstrap script missing." >&2; exit 2; }
    exec bash "$APP_DIR/scripts/termux_one_command.sh"
    ;;
  --status)
    status
    ;;
  -h|--help)
    usage
    ;;
  *)
    usage >&2
    exit 2
    ;;
esac
