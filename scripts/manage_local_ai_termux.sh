#!/data/data/com.termux/files/usr/bin/bash
# Manage SINTU's loopback-only llama.cpp server without occupying a Termux session.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
ACTION="${1:-start}"
PORT="${SINTU_LOCAL_AI_PORT:-8080}"
STATE_DIR="$HOME/.sintu"
PID_FILE="$STATE_DIR/local-ai-server.pid"
LOG_FILE="$STATE_DIR/local-ai-server.log"
HEALTH_URL="http://127.0.0.1:$PORT/health"

fail() { printf '[SINTU LOCAL AI] ERROR: %s\n' "$*" >&2; exit 1; }
say() { printf '[SINTU LOCAL AI] %s\n' "$*"; }

[[ "$PORT" =~ ^[0-9]{1,5}$ ]] && (( PORT >= 1024 && PORT <= 65535 )) || fail "Invalid port: $PORT"
command -v curl >/dev/null 2>&1 || fail "curl is required."
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"

read_pid() {
  [[ -f "$PID_FILE" ]] || return 1
  local value
  value="$(cat "$PID_FILE" 2>/dev/null || true)"
  [[ "$value" =~ ^[0-9]+$ ]] || return 1
  printf '%s' "$value"
}

is_our_server() {
  local pid="$1"
  [[ "$pid" =~ ^[0-9]+$ && -r "/proc/$pid/cmdline" ]] || return 1
  local -a argv=()
  mapfile -d '' -t argv < "/proc/$pid/cmdline" 2>/dev/null || true
  local has_server=0 has_host=0 has_port=0
  for ((i=0; i<${#argv[@]}; i++)); do
    [[ "${argv[$i]##*/}" == "llama-server" ]] && has_server=1
    [[ "${argv[$i]}" == "--host" && "${argv[$((i+1))]:-}" == "127.0.0.1" ]] && has_host=1
    [[ "${argv[$i]}" == "--port" && "${argv[$((i+1))]:-}" == "$PORT" ]] && has_port=1
  done
  (( has_server && has_host && has_port ))
}

healthy() {
  curl --fail --silent --show-error --max-time 2 "$HEALTH_URL" >/dev/null 2>&1
}

write_pid() {
  local pid="$1" temporary="$PID_FILE.tmp.$$"
  printf '%s\n' "$pid" > "$temporary"
  chmod 600 "$temporary"
  mv -f "$temporary" "$PID_FILE"
}

start_server() {
  local pid=""
  if pid="$(read_pid)"; then
    if kill -0 "$pid" 2>/dev/null; then
      is_our_server "$pid" || fail "PID file points to a different process; refusing to stop or replace it."
      for _ in $(seq 1 30); do
        healthy && { say "Already running (PID $pid): $HEALTH_URL"; say "Log: $LOG_FILE"; return 0; }
        sleep 1
        kill -0 "$pid" 2>/dev/null || break
      done
      kill -0 "$pid" 2>/dev/null && fail "Existing llama-server is still starting or unhealthy. Inspect $LOG_FILE."
    fi
    rm -f "$PID_FILE"
  fi

  if healthy; then
    say "A healthy server already answers on $HEALTH_URL (PID not managed by this script)."
    return 0
  fi
  if (echo >/dev/tcp/127.0.0.1/"$PORT") >/dev/null 2>&1; then
    fail "Port $PORT is occupied by an unverified process; refusing to replace it."
  fi

  : >> "$LOG_FILE"
  chmod 600 "$LOG_FILE"
  say "Starting llama-server in background; this Termux session will remain available."
  nohup bash "$ROOT/scripts/start_local_ai_termux.sh" >> "$LOG_FILE" 2>&1 </dev/null &
  pid=$!
  write_pid "$pid"

  for _ in $(seq 1 90); do
    if healthy; then
      say "READY: $HEALTH_URL"
      say "PID: $pid"
      say "Log: $LOG_FILE"
      return 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$PID_FILE"
      tail -n 40 "$LOG_FILE" >&2 || true
      fail "llama-server exited before becoming healthy."
    fi
    sleep 2
  done
  if is_our_server "$pid"; then kill "$pid" 2>/dev/null || true; fi
  rm -f "$PID_FILE"
  tail -n 40 "$LOG_FILE" >&2 || true
  fail "Server did not become healthy within 180 seconds."
}

stop_server() {
  local pid=""
  if ! pid="$(read_pid)"; then
    rm -f "$PID_FILE"
    say "No managed local AI PID file exists."
    return 0
  fi
  if ! kill -0 "$pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    say "Removed stale PID file."
    return 0
  fi
  is_our_server "$pid" || fail "PID $pid is not the expected loopback llama-server; refusing to kill it."
  kill "$pid"
  for _ in $(seq 1 15); do
    if ! kill -0 "$pid" 2>/dev/null; then
      rm -f "$PID_FILE"
      say "Stopped local AI server (PID $pid)."
      return 0
    fi
    sleep 1
  done
  fail "Server did not stop gracefully; PID file retained for safe recovery."
}

status_server() {
  local pid=""
  if pid="$(read_pid)" && kill -0 "$pid" 2>/dev/null && is_our_server "$pid"; then
    if healthy; then say "RUNNING (PID $pid): $HEALTH_URL"; else say "STARTING/UNHEALTHY (PID $pid); inspect $LOG_FILE"; fi
    return 0
  fi
  if healthy; then say "HEALTHY: $HEALTH_URL (process is not managed by this script)"; return 0; fi
  say "STOPPED: $HEALTH_URL"
}

case "$ACTION" in
  start) start_server ;;
  stop) stop_server ;;
  restart) stop_server; start_server ;;
  status) status_server ;;
  *) fail "Usage: bash scripts/manage_local_ai_termux.sh [start|stop|restart|status]" ;;
esac
