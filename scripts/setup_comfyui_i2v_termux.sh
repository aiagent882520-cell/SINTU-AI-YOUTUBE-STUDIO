#!/data/data/com.termux/files/usr/bin/bash
# Configure SINTU for a verified local ComfyUI image-to-video API workflow.
set -Eeuo pipefail
APP_DIR="${SINTU_APP_DIR:-$HOME/SINTU-AI-YOUTUBE-STUDIO}"
ENV_FILE="${SINTU_ENV_FILE:-$APP_DIR/.env}"
WORKFLOW="${1:-${COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH:-}}"
BASE_URL="${COMFYUI_BASE_URL:-http://127.0.0.1:8188}"

case "$BASE_URL" in
  http://127.0.0.1:*|http://localhost:*|http://host.docker.internal:*) ;;
  *) echo "Only local ComfyUI URLs are allowed." >&2; exit 1 ;;
esac
[ -n "$WORKFLOW" ] || { echo "Usage: $0 /absolute/path/to/comfyui_i2v_api.json" >&2; exit 2; }
case "$WORKFLOW" in /*) ;; *) echo "Workflow path must be absolute." >&2; exit 2;; esac
[ -f "$WORKFLOW" ] && [ ! -L "$WORKFLOW" ] || { echo "Workflow must be a regular non-symlink file." >&2; exit 1; }
[ "$(wc -c < "$WORKFLOW")" -le 2097152 ] || { echo "Workflow exceeds 2 MiB." >&2; exit 1; }
mkdir -p "$(dirname "$ENV_FILE")"
python_bin="$APP_DIR/.venv/bin/python"
[ -x "$python_bin" ] || { echo "SINTU virtualenv Python not found: $python_bin" >&2; exit 1; }
"$python_bin" - "$WORKFLOW" "$ENV_FILE" "$BASE_URL" <<'PY'
from pathlib import Path
import json, os, sys, tempfile

workflow_path, env_name, base_url = map(str, sys.argv[1:])
path = Path(workflow_path)
try:
    workflow = json.loads(path.read_text(encoding="utf-8"))
except (OSError, UnicodeError, json.JSONDecodeError):
    raise SystemExit("Workflow is not readable valid UTF-8 JSON.")
if not isinstance(workflow, dict) or not workflow or len(workflow) > 500:
    raise SystemExit("Workflow must be a non-empty ComfyUI API node dictionary (max 500 nodes).")
serialized = json.dumps(workflow)
required = ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__",
            "__SINTU_FRAMES__", "__SINTU_FPS__", "__SINTU_IMAGE__")
missing = [item for item in required if item not in serialized]
if missing:
    raise SystemExit("Workflow placeholders missing: " + ", ".join(missing))
reference_nodes = []
for node_id, node in workflow.items():
    if not isinstance(node, dict):
        continue
    if node.get("class_type") == "LoadImage" and isinstance(node.get("inputs"), dict):
        if node["inputs"].get("image") == "__SINTU_IMAGE__":
            reference_nodes.append(str(node_id))
if len(reference_nodes) != 1:
    raise SystemExit("Workflow must contain exactly one LoadImage node using __SINTU_IMAGE__.")
targets = {str(node_id) for node_id, node in workflow.items()
           if isinstance(node, dict) and any(token in str(node.get("class_type", "")).lower()
           for token in ("img2vid", "image_to_video", "imagetovideo", "wanimage", "svd"))}
if not targets:
    raise SystemExit("Workflow must contain a supported SVD/Wan/equivalent image-to-video node.")
edges = {str(node_id): set() for node_id in workflow}
for node_id, node in workflow.items():
    inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
    if isinstance(inputs, dict):
        for value in inputs.values():
            if isinstance(value, list) and len(value) >= 2 and str(value[0]) in edges:
                edges[str(value[0])].add(str(node_id))
pending, visited = [reference_nodes[0]], set()
connected = False
while pending:
    current = pending.pop()
    if current in visited:
        continue
    visited.add(current)
    if current in targets:
        connected = True
        break
    pending.extend(edges.get(current, ()))
if not connected:
    raise SystemExit("The uploaded image is not connected to the image-to-video conditioning node.")
output_nodes = {str(node_id) for node_id, node in workflow.items()
                if isinstance(node, dict) and any(token in str(node.get("class_type", "")).lower()
                for token in ("savevideo", "vhs_videocombine", "videocombine"))}
if not output_nodes:
    raise SystemExit("Workflow must contain a video file output node (SaveVideo or VideoCombine).")
pending, visited, output_connected = list(targets), set(), False
while pending:
    current = pending.pop()
    if current in visited:
        continue
    visited.add(current)
    if current in output_nodes:
        output_connected = True
        break
    pending.extend(edges.get(current, ()))
if not output_connected:
    raise SystemExit("Video file output node is not connected downstream of the image-to-video conditioning node.")
env = Path(env_name)
env.parent.mkdir(parents=True, exist_ok=True)
lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
values = {
    "COMFYUI_BASE_URL": base_url,
    "COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH": str(path.resolve()),
    "SINTU_IMAGE_GENERATION_MODE": "ai",
}
for key, value in values.items():
    lines = [line for line in lines if not line.startswith(key + "=")]
    lines.append(key + "=" + value)
fd, temp_name = tempfile.mkstemp(prefix=".sintu-env-", dir=str(env.parent))
try:
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temp_name, 0o600)
    os.replace(temp_name, env)
except Exception:
    try:
        os.unlink(temp_name)
    except OSError:
        pass
    raise
print("Configured local ComfyUI image-to-video workflow; AI-only image mode remains enabled.")
print("SINTU will re-check node availability, model files, and reference connectivity at runtime.")
print("No paid provider or external endpoint was enabled.")
PY
