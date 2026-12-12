#!/usr/bin/env bash
# Run on the SINTU/Termux device. Creates a private SSH tunnel; never exposes ComfyUI publicly.
set -Eeuo pipefail
HOST="${1:-}"
REMOTE_USER="${2:-}"
REMOTE_PORT="${3:-8188}"
LOCAL_PORT="${4:-8188}"
if [[ -z "$HOST" || -z "$REMOTE_USER" ]]; then
  echo "Usage: bash scripts/comfyui_ssh_tunnel.sh <linux-host> <ssh-user> [remote-port] [local-port]" >&2
  exit 2
fi
for value in "$REMOTE_PORT" "$LOCAL_PORT"; do
  [[ "$value" =~ ^[0-9]+$ ]] && (( value >= 1024 && value <= 65535 )) || {
    echo "Ports must be integers between 1024 and 65535." >&2; exit 2;
  }
done
command -v ssh >/dev/null 2>&1 || { echo "OpenSSH client is required (pkg install openssh)." >&2; exit 2; }
if (echo >/dev/tcp/127.0.0.1/"$LOCAL_PORT") >/dev/null 2>&1; then
  echo "Local port $LOCAL_PORT is already in use; refusing to replace it." >&2
  exit 2
fi
echo "Forwarding localhost:$LOCAL_PORT to $REMOTE_USER@$HOST:127.0.0.1:$REMOTE_PORT"
echo "ComfyUI remains bound to loopback on the Linux host; this tunnel is encrypted by SSH."
echo "Keep this process running. Stop it with Ctrl-C."
exec ssh -N -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 -L "127.0.0.1:$LOCAL_PORT:127.0.0.1:$REMOTE_PORT" \
  "$REMOTE_USER@$HOST"
