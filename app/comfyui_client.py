"""Local-only ComfyUI API workflow runner for free image generation."""
import json
import os
from io import BytesIO
import secrets
import time
import urllib.parse
import urllib.request
from pathlib import Path
from PIL import Image
from urllib.parse import urlparse

class ComfyUIUnavailable(Exception):
    pass

def _base_url():
    url = os.getenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188").strip().rstrip("/")
    try:
        parsed = urlparse(url)
        port = parsed.port
        valid_port = port is None or 1 <= port <= 65535
        valid_path = parsed.path in {"", "/"}
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1", "host.docker.internal"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or not valid_path
            or not valid_port
        ):
            raise ValueError("invalid local endpoint")
    except (TypeError, ValueError):
        raise ComfyUIUnavailable(
            "ComfyUI URL must be plain local HTTP without credentials, path, query or fragment."
        ) from None
    return url

def _has_excessive_json_nesting(payload, max_depth=64):
    """Reject pathological JSON container nesting before invoking json.loads."""
    depth = 0
    in_string = False
    escaped = False
    for char in payload:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > max_depth:
                return True
        elif char in "]}":
            depth -= 1
    return False


def _load_api_workflow(env_name, required_placeholders=None):
    configured = os.getenv(env_name, "").strip()
    if not configured and env_name == "COMFYUI_IMAGE_WORKFLOW_PATH":
        preset = os.getenv("COMFYUI_IMAGE_WORKFLOW_PRESET", "sd15").strip().lower()
        if preset not in {"sd15", "sdxl"}:
            return None, False, "COMFYUI_IMAGE_WORKFLOW_PRESET must be sd15 or sdxl."
        path = Path(__file__).resolve().parent.parent / "workflows" / "comfyui" / f"{preset}_image_api.json"
        configured = str(path)
    elif not configured:
        return None, False, "API workflow file path is not configured."
    else:
        path = Path(configured).expanduser()
    if not path.is_file():
        return None, False, "Configured API workflow file was not found."
    try:
        # Bound owner-configured input before JSON decoding to limit parser work.
        if path.stat().st_size > 2 * 1024 * 1024:
            return None, False, "API workflow exceeds the 2 MiB size limit."
        workflow_text = path.read_text(encoding="utf-8")
        if _has_excessive_json_nesting(workflow_text):
            return None, False, "API workflow exceeds the 64-level JSON nesting limit."
        workflow = json.loads(workflow_text)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return None, False, "API workflow JSON could not be read."
    if not isinstance(workflow, dict) or not workflow:
        return None, False, "API workflow must be a non-empty ComfyUI API node dictionary."
    if len(workflow) > 500:
        return None, False, "API workflow exceeds the 500-node limit."
    for node_id, node in workflow.items():
        class_type = node.get("class_type") if isinstance(node, dict) else None
        inputs = node.get("inputs") if isinstance(node, dict) else None
        if (not isinstance(node_id, str) or not node_id or len(node_id) > 64
                or not isinstance(class_type, str) or not class_type or len(class_type) > 128
                or not isinstance(inputs, dict) or len(inputs) > 512):
            return None, False, "API workflow node " + str(node_id)[:64] + " must contain bounded class_type and inputs."
    required = required_placeholders or ("__SINTU_PROMPT__",)
    serialized = json.dumps(workflow)
    missing = [placeholder for placeholder in required if placeholder not in serialized]
    if missing:
        return None, False, "API workflow is missing required placeholders: " + ", ".join(missing)
    return workflow, True, None




def _reference_conditioning_error(workflow):
    """Require a real LoadImage-to-reference-conditioning connection."""
    reference_nodes = []
    for node_id, node in workflow.items():
        if not isinstance(node, dict) or node.get("class_type") != "LoadImage":
            continue
        inputs = node.get("inputs", {})
        if isinstance(inputs, dict) and inputs.get("image") == "__SINTU_REFERENCE_IMAGE__":
            reference_nodes.append(str(node_id))
    if len(reference_nodes) != 1:
        return "Reference workflow must contain exactly one LoadImage node using __SINTU_REFERENCE_IMAGE__."
    source_id = reference_nodes[0]
    conditioning_nodes = []
    for node_id, node in workflow.items():
        if str(node_id) == source_id or not isinstance(node, dict):
            continue
        class_type = str(node.get("class_type", "")).lower()
        if not any(token in class_type for token in ("ipadapter", "redux", "reference")):
            continue
        inputs = node.get("inputs", {})
        if not isinstance(inputs, dict):
            continue
        connected = any(
            isinstance(value, list) and len(value) >= 2
            and str(value[0]) == source_id
            for value in inputs.values()
        )
        if connected:
            conditioning_nodes.append(str(node_id))
    if not conditioning_nodes:
        return "Reference image must feed a connected IPAdapter, Redux or reference-conditioning node."
    for conditioning_id in conditioning_nodes:
        consumed = False
        for node_id, node in workflow.items():
            if str(node_id) == conditioning_id or not isinstance(node, dict):
                continue
            inputs = node.get("inputs", {})
            if isinstance(inputs, dict) and any(
                isinstance(value, list) and len(value) >= 2
                and str(value[0]) == conditioning_id
                for value in inputs.values()
            ):
                consumed = True
                break
        if consumed:
            return None
    return "Reference-conditioning output must connect to a downstream generation node."


def _missing_model_files(workflow, object_info):
    """Check configured model-name inputs against ComfyUI's advertised choices."""
    model_input_tokens = ("model", "checkpoint", "ckpt", "vae", "lora", "control_net", "upscale")
    missing = []
    for node_id, node in workflow.items():
        node_type = node.get("class_type")
        info = object_info.get(node_type, {})
        input_info = info.get("input", {}) if isinstance(info, dict) else {}
        for section in ("required", "optional"):
            definitions = input_info.get(section, {}) if isinstance(input_info, dict) else {}
            for input_name, value in node.get("inputs", {}).items():
                if not any(token in input_name.lower() for token in model_input_tokens):
                    continue
                definition = definitions.get(input_name) if isinstance(definitions, dict) else None
                if not isinstance(definition, list) or len(definition) < 2 or not isinstance(definition[1], dict):
                    continue
                choices = definition[1].get("options")
                if isinstance(choices, list) and isinstance(value, str) and not value.startswith("__SINTU_") and value not in choices:
                    missing.append({"node_id": str(node_id), "node_type": node_type,
                                    "input": input_name, "configured": value})
    return missing


def _image_to_video_workflow_error(workflow):
    """Require a connected reference -> I2V -> video-file output workflow."""
    reference_nodes = []
    for node_id, node in workflow.items():
        if not isinstance(node, dict) or node.get("class_type") != "LoadImage":
            continue
        inputs = node.get("inputs", {})
        if isinstance(inputs, dict) and inputs.get("image") == "__SINTU_IMAGE__":
            reference_nodes.append(str(node_id))
    if len(reference_nodes) != 1:
        return "Image-to-video workflow must contain exactly one LoadImage node using __SINTU_IMAGE__."

    target_tokens = ("img2vid", "image_to_video", "imagetovideo", "wanimage", "svd")
    targets = {
        str(node_id) for node_id, node in workflow.items()
        if isinstance(node, dict)
        and any(token in str(node.get("class_type", "")).lower() for token in target_tokens)
    }
    if not targets:
        return "Image-to-video workflow must include a supported image-to-video conditioning node (SVD, Wan or equivalent)."

    downstream = {str(node_id): set() for node_id in workflow}
    for node_id, node in workflow.items():
        inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
        if not isinstance(inputs, dict):
            continue
        for value in inputs.values():
            if (isinstance(value, list) and len(value) >= 2
                    and isinstance(value[0], (str, int))):
                source_id = str(value[0])
                if source_id in downstream:
                    downstream[source_id].add(str(node_id))

    def reaches_target(start, target_set):
        pending, visited = [start], set()
        while pending:
            current = pending.pop()
            if current in visited:
                continue
            visited.add(current)
            if current in target_set:
                return True
            pending.extend(downstream.get(current, ()))
        return False

    reference_input_names = {
        "image", "images", "start_image", "init_image", "reference_image",
        "reference", "latent_image", "pixels",
    }
    reachable_targets = set()
    for target in targets:
        node = workflow.get(target, {})
        inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
        if not isinstance(inputs, dict):
            continue
        for input_name, value in inputs.items():
            if input_name.lower() not in reference_input_names:
                continue
            if (isinstance(value, list) and len(value) >= 2
                    and isinstance(value[0], (str, int))
                    and reaches_target(reference_nodes[0], {str(value[0])})):
                reachable_targets.add(target)
                break
    if not reachable_targets:
        return (
            "Image-to-video reference is disconnected from the uploaded reference image: it must feed an image, start_image, "
            "init_image, reference_image or latent_image input of the I2V conditioning node."
        )

    output_tokens = ("savevideo", "vhs_videocombine", "videocombine")
    outputs = {
        str(node_id) for node_id, node in workflow.items()
        if isinstance(node, dict)
        and any(token in str(node.get("class_type", "")).lower() for token in output_tokens)
    }
    if not outputs:
        return "Image-to-video workflow must include a video file output node (SaveVideo or VideoCombine)."
    # The output must descend from the SAME I2V node that receives the uploaded
    # reference. Independent, disconnected branches must never satisfy the gate.
    if not any(reaches_target(target, outputs) for target in reachable_targets):
        return "Video file output node is not connected downstream of the reference-conditioned image-to-video node."
    return None


def _engine_status(env_name):
    required = ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__")
    if env_name in {"COMFYUI_VIDEO_WORKFLOW_PATH", "COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH"}:
        required += ("__SINTU_FRAMES__", "__SINTU_FPS__")
    if env_name == "COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH":
        required += ("__SINTU_IMAGE__",)
    if env_name == "COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH":
        required += ("__SINTU_REFERENCE_IMAGE__",)
    using_bundled_image_workflow = env_name == "COMFYUI_IMAGE_WORKFLOW_PATH" and not os.getenv(env_name, "").strip()
    if using_bundled_image_workflow:
        preset = os.getenv("COMFYUI_IMAGE_WORKFLOW_PRESET", "sd15").strip().lower()
        if preset not in {"sd15", "sdxl"}:
            return {"available": False, "server_reachable": False, "workflow_configured": False,
                    "workflow_valid": False, "nodes_verified": False, "missing_nodes": [],
                    "workflow_node_types": [], "reason": "COMFYUI_IMAGE_WORKFLOW_PRESET must be sd15 or sdxl."}
        required += ("__SINTU_NEGATIVE__", "__SINTU_SEED__", "__SINTU_CHECKPOINT__")
    workflow, configured, reason = _load_api_workflow(env_name, required)
    valid = bool(configured and workflow is not None)
    workflow = workflow or {}
    if valid and env_name == "COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH":
        image_to_video_error = _image_to_video_workflow_error(workflow)
        if image_to_video_error:
            valid = False
            reason = image_to_video_error
    if valid and env_name == "COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH":
        reference_error = _reference_conditioning_error(workflow)
        if reference_error:
            valid = False
            reason = reference_error
    try:
        base = _base_url()
    except ComfyUIUnavailable:
        return {"available": False, "server_reachable": False, "workflow_configured": configured,
                "workflow_valid": valid, "nodes_verified": False, "missing_nodes": [],
                "workflow_node_types": [], "reason": "ComfyUI URL must use localhost or the Docker host bridge."}
    if not configured:
        return {"available": False, "server_reachable": False, "workflow_configured": False,
                "workflow_valid": valid, "nodes_verified": False, "missing_nodes": [],
                "workflow_node_types": [], "base_url": base, "reason": reason}
    try:
        response = json.loads(_request(base + "/system_stats", timeout=2))
        reachable = isinstance(response, dict)
    except Exception:
        reachable = False
    node_types = sorted({node["class_type"] for node in workflow.values()})
    nodes_verified = False
    missing_nodes = []
    missing_models = []
    selected_checkpoint = None
    if reachable:
        try:
            object_info = json.loads(_request(base + "/object_info", timeout=10))
            if isinstance(object_info, dict):
                nodes_verified = True
                missing_nodes = [node_type for node_type in node_types if node_type not in object_info]
                # Check every installed node independently: one missing custom node
                # must not hide a separate missing checkpoint/LoRA on another node.
                if env_name == "COMFYUI_IMAGE_WORKFLOW_PATH":
                    selected_checkpoint = _select_image_checkpoint(workflow, object_info, missing_models)
                missing_models.extend(_missing_model_files(workflow, object_info))
        except Exception:
            nodes_verified = False
    if not reachable:
        reason = "ComfyUI server did not respond at the configured local URL."
    elif not nodes_verified:
        reason = "ComfyUI is online, but its installed node types could not be verified."
    elif not valid:
        reason = reason or "ComfyUI API workflow is invalid."
    elif missing_nodes:
        reason = "ComfyUI is missing required workflow nodes: " + ", ".join(missing_nodes)
    elif missing_models:
        reason = "ComfyUI does not list configured model files: " + ", ".join(item["configured"] for item in missing_models)
    else:
        reason = None
    available = bool(configured and valid and reachable and nodes_verified and not missing_nodes and not missing_models)
    return {"available": available, "server_reachable": reachable,
            "workflow_configured": configured, "workflow_valid": valid,
            "nodes_verified": nodes_verified, "missing_nodes": missing_nodes,
            "missing_models": missing_models,
            "workflow_node_types": node_types, "base_url": base, "reason": reason,
            "selected_checkpoint": selected_checkpoint}

def _select_image_checkpoint(workflow, object_info, missing_models):
    """Resolve the bundled checkpoint placeholder to an installed ComfyUI model."""
    configured = os.getenv("COMFYUI_IMAGE_CHECKPOINT", "").strip()
    for node_id, node in workflow.items():
        if node.get("class_type") != "CheckpointLoaderSimple":
            continue
        inputs = node.get("inputs", {})
        for input_name, value in list(inputs.items()):
            if value != "__SINTU_CHECKPOINT__":
                if input_name == "ckpt_name" and isinstance(value, str):
                    return value
                continue
            info = object_info.get("CheckpointLoaderSimple", {})
            sections = info.get("input", {}) if isinstance(info, dict) else {}
            definition = (sections.get("required", {}) or {}).get(input_name, [])
            choices = definition[1].get("options", []) if isinstance(definition, list) and len(definition) > 1 and isinstance(definition[1], dict) else []
            selected = configured or (choices[0] if isinstance(choices, list) and choices else "")
            if not selected:
                missing_models.append({"node_id": str(node_id), "node_type": "CheckpointLoaderSimple",
                                       "input": input_name, "configured": "No installed checkpoint found"})
                return None
            inputs[input_name] = selected
            if isinstance(choices, list) and selected not in choices:
                missing_models.append({"node_id": str(node_id), "node_type": "CheckpointLoaderSimple",
                                       "input": input_name, "configured": selected})
            return selected
    return None


def image_workflow_status():
    return _engine_status("COMFYUI_IMAGE_WORKFLOW_PATH")


def image_consistency_workflow_status():
    """Check an optional IPAdapter/Redux-style workflow with a reference-image input."""
    return _engine_status("COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH")


def video_workflow_status():
    return _engine_status("COMFYUI_VIDEO_WORKFLOW_PATH")


def image_to_video_workflow_status():
    """Check a separately configured ComfyUI workflow that consumes a reference image."""
    return _engine_status("COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH")

def _replace_placeholders(value, prompt, negative, width, height, seed, checkpoint=None):
    if isinstance(value, dict):
        return {key: _replace_placeholders(item, prompt, negative, width, height, seed, checkpoint) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_placeholders(item, prompt, negative, width, height, seed, checkpoint) for item in value]
    if value == "__SINTU_PROMPT__":
        return prompt
    if value == "__SINTU_NEGATIVE__":
        return negative
    if value == "__SINTU_WIDTH__":
        return width
    if value == "__SINTU_HEIGHT__":
        return height
    if value == "__SINTU_SEED__":
        return seed
    if value == "__SINTU_CHECKPOINT__":
        return checkpoint or os.getenv("COMFYUI_IMAGE_CHECKPOINT", "")
    return value

def _request(url, data=None, timeout=30):
    request = urllib.request.Request(url, data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()

_MAX_IMAGE_OUTPUT_BYTES = 25 * 1024 * 1024
_MAX_REFERENCE_IMAGE_PIXELS = 40_000_000
_MAX_VIDEO_OUTPUT_BYTES = 256 * 1024 * 1024


def _request_media(url, timeout, max_bytes, media_kind):
    """Download generated media with a hard memory bound, including lying headers."""
    request = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        headers = getattr(response, "headers", None)
        content_length = headers.get("Content-Length") if headers is not None else None
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except (TypeError, ValueError):
                raise ComfyUIUnavailable("ComfyUI returned an invalid " + media_kind + " content length.")
            if declared_size < 0 or declared_size > max_bytes:
                raise ComfyUIUnavailable("ComfyUI " + media_kind + " output exceeds the download size limit.")
        payload = response.read(max_bytes + 1)
    if not isinstance(payload, bytes) or len(payload) > max_bytes:
        raise ComfyUIUnavailable("ComfyUI " + media_kind + " output exceeds the download size limit.")
    return _require_output_bytes(payload, media_kind)

def _validate_generation_request(prompt, width, height, timeout_seconds, *, frames=None, fps=None):
    """Reject malformed or resource-excessive requests before contacting ComfyUI."""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 4000:
        raise ComfyUIUnavailable("Generation prompt must contain 1–4000 characters.")
    for name, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 64 or value > 2048 or value % 8:
            raise ComfyUIUnavailable(name.capitalize() + " must be an integer from 64 to 2048 in multiples of 8.")
    if width * height > 3_145_728:
        raise ComfyUIUnavailable("Requested image area exceeds the 3-megapixel safety limit.")
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) or not 1 <= timeout_seconds <= 900:
        raise ComfyUIUnavailable("Generation timeout must be between 1 and 900 seconds.")
    if frames is not None:
        if isinstance(frames, bool) or not isinstance(frames, int) or not 1 <= frames <= 1200:
            raise ComfyUIUnavailable("Video frame count must be an integer from 1 to 1200.")
        if isinstance(fps, bool) or not isinstance(fps, int) or not 1 <= fps <= 60:
            raise ComfyUIUnavailable("Video FPS must be an integer from 1 to 60.")


def generate_image_bytes(prompt, width, height, timeout_seconds=240, reference_image_path=None):
    _validate_generation_request(prompt, width, height, timeout_seconds)
    reference_image = reference_image_path is not None
    env_name = ("COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH" if reference_image
                else "COMFYUI_IMAGE_WORKFLOW_PATH")
    status = image_consistency_workflow_status() if reference_image else image_workflow_status()
    if not status["available"]:
        requirement = ("COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH with __SINTU_REFERENCE_IMAGE__"
                       if reference_image else "COMFYUI_IMAGE_WORKFLOW_PATH")
        raise ComfyUIUnavailable("Free ComfyUI image workflow is not ready. Set " + requirement + " to a validated API-format workflow JSON.")
    required = ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__")
    if reference_image:
        required += ("__SINTU_REFERENCE_IMAGE__",)
    workflow, valid, reason = _load_api_workflow(env_name, required)
    if not valid:
        raise ComfyUIUnavailable(reason or "ComfyUI image workflow is invalid.")
    workflow = _replace_placeholders(workflow, prompt,
        "text, watermark, low quality, distorted, malformed, extra limbs",
        width, height, secrets.randbelow(2**31 - 1), status.get("selected_checkpoint"))
    if reference_image:
        reference_name = _upload_reference_image(status["base_url"], reference_image_path)
        workflow = _replace_video_placeholders(workflow, reference_name)
    base = status["base_url"]
    try:
        submitted = json.loads(_request(base + "/prompt", json.dumps({"prompt": workflow, "client_id": secrets.token_hex(12)}).encode(), 30))
        prompt_id = submitted.get("prompt_id")
        if not prompt_id:
            raise ComfyUIUnavailable("ComfyUI did not return a prompt_id. Check workflow node connections.")
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            time.sleep(1)
            history = json.loads(_request(base + "/history/" + urllib.parse.quote(prompt_id), timeout=20))
            item = history.get(prompt_id, {})
            failure = _video_history_error(item)
            if failure:
                raise ComfyUIUnavailable("ComfyUI image workflow execution failed: " + failure)
            for image_info in _image_output_items(item):
                query = urllib.parse.urlencode({
                    "filename": image_info["filename"],
                    "subfolder": image_info.get("subfolder", ""),
                    "type": image_info.get("type", "output")
                })
                image_bytes = _request_media(
                    base + "/view?" + query, timeout=30,
                    max_bytes=_MAX_IMAGE_OUTPUT_BYTES, media_kind="image"
                )
                return _validate_generated_image(image_bytes, width, height)
        raise ComfyUIUnavailable("ComfyUI image generation timed out.")
    except ComfyUIUnavailable:
        raise
    except Exception as exc:
        raise ComfyUIUnavailable("ComfyUI local request failed (" + type(exc).__name__ + ").") from None





def _validate_generated_image(payload, expected_width, expected_height):
    """Require ComfyUI's image result to be a decodable image at requested dimensions."""
    try:
        with Image.open(BytesIO(payload)) as image:
            image_format = image.format
            actual_size = image.size
            image.verify()
    except Exception:
        raise ComfyUIUnavailable("ComfyUI returned an undecodable image artifact.") from None
    if image_format not in {"PNG", "JPEG", "WEBP"}:
        raise ComfyUIUnavailable("ComfyUI returned an unsupported image format.")
    if actual_size != (expected_width, expected_height):
        raise ComfyUIUnavailable(
            "ComfyUI image dimensions do not match the requested output dimensions."
        )
    return payload

def _image_output_items(history_entry):
    """Return valid image file descriptors from ComfyUI history output nodes."""
    outputs = history_entry.get("outputs", {}) if isinstance(history_entry, dict) else {}
    found = []
    if not isinstance(outputs, dict):
        return found
    for node in outputs.values():
        if not isinstance(node, dict):
            continue
        images = node.get("images", [])
        if not isinstance(images, list):
            continue
        for item in images:
            if not isinstance(item, dict):
                continue
            filename = item.get("filename")
            if isinstance(filename, str) and filename.strip():
                found.append(item)
    return found


def _require_output_bytes(payload, media_kind):
    """Reject missing or malformed media payloads before returning to callers."""
    if not isinstance(payload, bytes) or not payload:
        raise ComfyUIUnavailable("ComfyUI returned an empty or invalid " + media_kind + " output.")
    return payload


def _video_output_items(history_entry):
    """Return supported video files from ComfyUI history output nodes."""
    outputs = history_entry.get("outputs", {}) if isinstance(history_entry, dict) else {}
    found = []
    if not isinstance(outputs, dict):
        return found
    for node in outputs.values():
        if not isinstance(node, dict):
            continue
        for field in ("videos", "gifs"):
            items = node.get(field, [])
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                filename = item.get("filename")
                if isinstance(filename, str) and filename.lower().endswith((".mp4", ".webm", ".gif")):
                    found.append(item)
    return found


def _video_history_error(history_entry):
    """Extract a concise execution failure from ComfyUI history/status."""
    if not isinstance(history_entry, dict):
        return None
    status = history_entry.get("status", {})
    if not isinstance(status, dict):
        return None
    messages = status.get("messages", [])
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, (list, tuple)) or len(message) < 2:
            continue
        detail = message[1]
        if isinstance(detail, dict) and detail.get("exception_message"):
            return str(detail["exception_message"])[:300]
    return None


def _upload_reference_image(base, image_path):
    """Upload one validated local reference image to ComfyUI's input directory."""
    path = Path(image_path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_IMAGE_OUTPUT_BYTES:
        raise ComfyUIUnavailable("Image-to-video reference image is missing, symlinked or too large.")
    boundary = "----SINTU" + secrets.token_hex(16)
    filename = path.name
    if not filename or Path(filename).name != filename or any(ch in filename for ch in "\r\n\""):
        raise ComfyUIUnavailable("Reference image filename is unsafe.")
    suffix = path.suffix.lower()
    try:
        with Image.open(path) as image:
            image_format = image.format
            width, height = image.size
            if (not isinstance(width, int) or not isinstance(height, int)
                    or width <= 0 or height <= 0
                    or width * height > _MAX_REFERENCE_IMAGE_PIXELS):
                raise ComfyUIUnavailable("Reference image dimensions exceed the safe 40-megapixel limit.")
            image.verify()
    except ComfyUIUnavailable:
        raise
    except Exception:
        raise ComfyUIUnavailable("Reference image is not a valid supported image.") from None
    format_details = {
        "PNG": (".png", "image/png"),
        "JPEG": (".jpg", "image/jpeg"),
        "WEBP": (".webp", "image/webp"),
    }
    expected = format_details.get(image_format)
    allowed_suffixes = {".jpg", ".jpeg"} if image_format == "JPEG" else ({expected[0]} if expected else set())
    if not expected or suffix not in allowed_suffixes:
        raise ComfyUIUnavailable("Reference image format and filename extension must match PNG, JPEG or WebP.")
    image_bytes = path.read_bytes()
    parts = [
        ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"type\"\r\n\r\ninput\r\n").encode(),
        ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\nfalse\r\n").encode(),
        ("--" + boundary + "\r\nContent-Disposition: form-data; name=\"image\"; filename=\"" + filename + "\"\r\nContent-Type: " + expected[1] + "\r\n\r\n").encode(),
        image_bytes,
        ("\r\n--" + boundary + "--\r\n").encode(),
    ]
    request = urllib.request.Request(
        base + "/upload/image", data=b"".join(parts),
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read(64 * 1024).decode("utf-8"))
    except Exception as exc:
        raise ComfyUIUnavailable("ComfyUI reference image upload failed (" + type(exc).__name__ + ").") from None
    name, subfolder = result.get("name"), result.get("subfolder", "")
    if (not isinstance(name, str) or not name or Path(name).name != name
            or not isinstance(subfolder, str) or Path(subfolder).is_absolute()
            or ".." in Path(subfolder).parts or "\\" in subfolder):
        raise ComfyUIUnavailable("ComfyUI returned an unsafe reference image location.")
    return (subfolder.rstrip("/") + "/" if subfolder else "") + name

def _replace_video_placeholders(value, reference_name):
    if isinstance(value, dict):
        return {key: _replace_video_placeholders(item, reference_name) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_video_placeholders(item, reference_name) for item in value]
    return reference_name if value in {"__SINTU_IMAGE__", "__SINTU_REFERENCE_IMAGE__"} else value


def generate_video_bytes(prompt, width, height, frames, fps=24, timeout_seconds=600,
                         reference_image_path=None):
    _validate_generation_request(prompt, width, height, timeout_seconds, frames=frames, fps=fps)
    image_to_video = reference_image_path is not None
    env_name = ("COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH" if image_to_video
                else "COMFYUI_VIDEO_WORKFLOW_PATH")
    status = image_to_video_workflow_status() if image_to_video else video_workflow_status()
    if not status["available"]:
        requirement = ("COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH with __SINTU_IMAGE__"
                       if image_to_video else "COMFYUI_VIDEO_WORKFLOW_PATH")
        raise ComfyUIUnavailable("Free ComfyUI video workflow is not configured. Set " + requirement + " to an API-format workflow JSON.")
    required = ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__", "__SINTU_FRAMES__", "__SINTU_FPS__")
    if image_to_video:
        required += ("__SINTU_IMAGE__",)
    workflow, valid, reason = _load_api_workflow(env_name, required)
    if not valid:
        raise ComfyUIUnavailable(reason or "ComfyUI video workflow is invalid.")
    workflow = _replace_placeholders(workflow, prompt,
        "text, watermark, low quality, distorted, malformed",
        width, height, secrets.randbelow(2**31 - 1))
    if image_to_video:
        reference_name = _upload_reference_image(status["base_url"], reference_image_path)
        workflow = _replace_video_placeholders(workflow, reference_name)
    def replace_video_fields(value):
        if isinstance(value, dict):
            return {key: replace_video_fields(item) for key, item in value.items()}
        if isinstance(value, list):
            return [replace_video_fields(item) for item in value]
        if value == "__SINTU_FRAMES__":
            return frames
        if value == "__SINTU_FPS__":
            return fps
        return value
    workflow = replace_video_fields(workflow)
    base = status["base_url"]
    try:
        submitted = json.loads(_request(base + "/prompt", json.dumps({"prompt": workflow, "client_id": secrets.token_hex(12)}).encode(), 30))
        prompt_id = submitted.get("prompt_id")
        if not prompt_id:
            raise ComfyUIUnavailable("ComfyUI did not return a prompt_id.")
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            time.sleep(2)
            history = json.loads(_request(base + "/history/" + urllib.parse.quote(prompt_id), timeout=20))
            history_item = history.get(prompt_id, {})
            failure = _video_history_error(history_item)
            if failure:
                raise ComfyUIUnavailable("ComfyUI video workflow execution failed: " + failure)
            candidates = _video_output_items(history_item)
            # The studio currently stores and serves generated clips as MP4.
            mp4_items = [item for item in candidates if item["filename"].lower().endswith(".mp4")]
            if mp4_items:
                item = mp4_items[0]
                query = urllib.parse.urlencode({"filename": item["filename"],
                    "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")})
                return _request_media(
                    base + "/view?" + query, timeout=90,
                    max_bytes=_MAX_VIDEO_OUTPUT_BYTES, media_kind="video"
                )
        raise ComfyUIUnavailable("ComfyUI video generation timed out.")
    except ComfyUIUnavailable:
        raise
    except Exception as exc:
        raise ComfyUIUnavailable("ComfyUI local video request failed (" + type(exc).__name__ + ").") from None
