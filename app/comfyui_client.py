"""Local-only ComfyUI API workflow runner for free image generation."""
import json
import os
import secrets
import time
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

class ComfyUIUnavailable(Exception):
    pass

def _base_url():
    url = os.getenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188").rstrip("/")
    parsed = urlparse(url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1", "host.docker.internal"}:
        raise ComfyUIUnavailable("ComfyUI must use localhost or the Docker host bridge.")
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
        path = Path(__file__).resolve().parent.parent / "workflows" / "comfyui" / "sd15_image_api.json"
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



def _system_hardware_summary(payload):
    """Return a bounded, allowlisted hardware summary from ComfyUI /system_stats."""
    if not isinstance(payload, dict):
        return {}
    system = payload.get("system", {})
    if not isinstance(system, dict):
        system = {}

    def number(source, key):
        value = source.get(key) if isinstance(source, dict) else None
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    summary = {
        "host_ram_total_bytes": number(system, "ram_total"),
        "host_ram_free_bytes": number(system, "ram_free"),
        "devices": [],
    }
    devices = payload.get("devices", [])
    if isinstance(devices, list):
        for item in devices[:8]:
            if not isinstance(item, dict):
                continue
            device = {}
            for key, limit in (("name", 120), ("type", 32)):
                value = item.get(key)
                if isinstance(value, str) and value.strip():
                    device[key] = value.strip()[:limit]
            for source_key, target_key in (
                ("index", "index"),
                ("vram_total", "vram_total_bytes"),
                ("vram_free", "vram_free_bytes"),
                ("torch_vram_total", "torch_vram_total_bytes"),
                ("torch_vram_free", "torch_vram_free_bytes"),
            ):
                value = number(item, source_key)
                if value is not None:
                    device[target_key] = value
            if device:
                summary["devices"].append(device)
    if summary["host_ram_total_bytes"] is None and summary["host_ram_free_bytes"] is None and not summary["devices"]:
        return {}
    return summary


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


def _reference_conditioning_status(workflow, object_info=None):
    """Fail closed unless reference-image sockets are present and connected.

    This is a structural preflight only; it does not claim face consistency or
    perform reference-image upload/inference.
    """
    object_info = object_info if isinstance(object_info, dict) else {}

    def input_names(node_type):
        info = object_info.get(node_type, {})
        schema = info.get("input", {}) if isinstance(info, dict) else {}
        names = set()
        if isinstance(schema, dict):
            for section in ("required", "optional"):
                definitions = schema.get(section, {})
                if isinstance(definitions, dict):
                    names.update(name for name in definitions if isinstance(name, str))
        return names

    loader_ids = []
    conditioning_ids = []
    for node_id, node in workflow.items():
        if not isinstance(node, dict):
            continue
        class_type = node.get("class_type", "")
        inputs = node.get("inputs", {})
        if class_type == "LoadImage" and isinstance(inputs, dict) and inputs.get("image") == "__SINTU_REFERENCE_IMAGE__":
            loader_ids.append(str(node_id))
        lowered = class_type.lower() if isinstance(class_type, str) else ""
        if "ipadapter" in lowered or "faceid" in lowered:
            conditioning_ids.append(str(node_id))

    connected_ids = []
    invalid_sockets = []
    for node_id in conditioning_ids:
        node = workflow.get(node_id, {})
        node_type = node.get("class_type") if isinstance(node, dict) else None
        inputs = node.get("inputs", {}) if isinstance(node, dict) else {}
        accepted = input_names(node_type)
        if not ({"image", "reference_image"} & accepted):
            invalid_sockets.append(node_id)
            continue
        for input_name, value in inputs.items() if isinstance(inputs, dict) else ():
            if (input_name in {"image", "reference_image"}
                    and isinstance(value, list) and len(value) == 2
                    and str(value[0]) in loader_ids):
                connected_ids.append(node_id)
                break

    required_types = {
        workflow[node_id].get("class_type")
        for node_id in loader_ids + conditioning_ids
        if node_id in workflow and isinstance(workflow[node_id], dict)
    }
    missing_nodes = sorted(node_type for node_type in required_types if node_type not in object_info)
    loader_schema_missing = bool(loader_ids) and "image" not in input_names("LoadImage")
    connected = bool(loader_ids and connected_ids)
    installed = bool(object_info) and not missing_nodes and not loader_schema_missing and not invalid_sockets
    supported = bool(connected and installed and len(connected_ids) == len(conditioning_ids))
    reason = None
    if not loader_ids:
        reason = "Workflow has no LoadImage node using __SINTU_REFERENCE_IMAGE__."
    elif not conditioning_ids:
        reason = "Workflow has no IPAdapter or FaceID conditioning node."
    elif not object_info:
        reason = "Installed ComfyUI nodes have not been verified."
    elif missing_nodes:
        reason = "Required reference-conditioning nodes are missing: " + ", ".join(missing_nodes)
    elif loader_schema_missing:
        reason = "Installed LoadImage node does not advertise an image input."
    elif invalid_sockets:
        reason = "Installed IPAdapter/FaceID nodes do not advertise an image or reference_image input: " + ", ".join(invalid_sockets)
    elif not connected:
        reason = "Reference LoadImage output is not wired to an advertised IPAdapter/FaceID image input."
    return {
        "configured": bool(loader_ids and conditioning_ids),
        "supported": supported,
        "reference_loader_nodes": loader_ids,
        "conditioning_nodes": conditioning_ids,
        "connected_conditioning_nodes": sorted(set(connected_ids)),
        "missing_nodes": missing_nodes,
        "reason": reason,
    }


def _engine_status(env_name):
    required = ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__")
    if env_name == "COMFYUI_VIDEO_WORKFLOW_PATH":
        required += ("__SINTU_FRAMES__", "__SINTU_FPS__")
    using_bundled_image_workflow = env_name == "COMFYUI_IMAGE_WORKFLOW_PATH" and not os.getenv(env_name, "").strip()
    if using_bundled_image_workflow:
        required += ("__SINTU_NEGATIVE__", "__SINTU_SEED__", "__SINTU_CHECKPOINT__")
    workflow, configured, reason = _load_api_workflow(env_name, required)
    valid = bool(configured and workflow is not None)
    workflow = workflow or {}
    try:
        base = _base_url()
    except ComfyUIUnavailable:
        return {"available": False, "server_reachable": False, "workflow_configured": configured,
                "workflow_valid": valid, "nodes_verified": False, "missing_nodes": [],
                "workflow_node_types": [], "system_info": {}, "reason": "ComfyUI URL must use localhost or the Docker host bridge."}
    if not configured:
        return {"available": False, "server_reachable": False, "workflow_configured": False,
                "workflow_valid": valid, "nodes_verified": False, "missing_nodes": [],
                "workflow_node_types": [], "system_info": {}, "base_url": base, "reason": reason}
    hardware_info = {}
    try:
        response = json.loads(_request(base + "/system_stats", timeout=2))
        reachable = isinstance(response, dict)
        if reachable:
            hardware_info = _system_hardware_summary(response)
    except Exception:
        reachable = False
    node_types = sorted({node["class_type"] for node in workflow.values()})
    nodes_verified = False
    missing_nodes = []
    missing_models = []
    selected_checkpoint = None
    reference_conditioning = _reference_conditioning_status(workflow)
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
                    reference_conditioning = _reference_conditioning_status(workflow, object_info)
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
            "selected_checkpoint": selected_checkpoint, "system_info": hardware_info,
            "reference_conditioning": reference_conditioning}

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


def video_workflow_status():
    return _engine_status("COMFYUI_VIDEO_WORKFLOW_PATH")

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

_MAX_REFERENCE_IMAGE_BYTES = 10 * 1024 * 1024


def upload_reference_image(image_bytes, filename="sintu-reference.png", timeout=30):
    """Upload a validated reference image to the local ComfyUI input folder."""
    if not isinstance(image_bytes, bytes) or not image_bytes:
        raise ComfyUIUnavailable("Reference image must be non-empty bytes.")
    if len(image_bytes) > _MAX_REFERENCE_IMAGE_BYTES:
        raise ComfyUIUnavailable("Reference image exceeds the 10 MB upload limit.")
    if not isinstance(filename, str) or len(filename) > 120:
        raise ComfyUIUnavailable("Reference image filename is invalid.")
    extension = Path(filename).suffix.lower()
    signatures = {
        ".png": (b"\\x89PNG\\r\\n\\x1a\\n", "image/png"),
        ".jpg": (b"\\xff\\xd8\\xff", "image/jpeg"),
        ".jpeg": (b"\\xff\\xd8\\xff", "image/jpeg"),
        ".webp": (b"RIFF", "image/webp"),
    }
    if extension not in signatures:
        raise ComfyUIUnavailable("Reference image must be PNG, JPEG or WebP.")
    signature, mime_type = signatures[extension]
    if not image_bytes.startswith(signature) or (extension == ".webp" and image_bytes[8:12] != b"WEBP"):
        raise ComfyUIUnavailable("Reference image content does not match its file type.")
    safe_name = "sintu-reference-" + secrets.token_hex(8) + extension
    boundary = "----SINTU" + secrets.token_hex(16)
    body = (
        ("--" + boundary + "\\r\\n").encode()
        + ('Content-Disposition: form-data; name="image"; filename="' + safe_name + '"\\r\\n').encode()
        + ("Content-Type: " + mime_type + "\\r\\n\\r\\n").encode()
        + image_bytes + ("\\r\\n--" + boundary + "--\\r\\n").encode()
    )
    url = _base_url() + "/upload/image"
    request = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "multipart/form-data; boundary=" + boundary},
        method="POST",
    )
    try:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 1 <= timeout <= 60:
            raise ComfyUIUnavailable("Reference upload timeout must be between 1 and 60 seconds.")
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read(16 * 1024 + 1))
        if not isinstance(result, dict):
            raise ComfyUIUnavailable("ComfyUI returned an invalid reference upload response.")
        returned_name = result.get("name")
        subfolder = result.get("subfolder", "")
        media_type = result.get("type", "input")
        if (not isinstance(returned_name, str) or not returned_name
                or len(returned_name) > 255 or "/" in returned_name or "\\\\" in returned_name
                or not isinstance(subfolder, str) or len(subfolder) > 255
                or subfolder.startswith("/") or "\\\\" in subfolder
                or any(part == ".." for part in subfolder.split("/"))
                or media_type != "input"):
            raise ComfyUIUnavailable("ComfyUI returned unsafe reference upload metadata.")
        return {"filename": returned_name, "subfolder": subfolder, "type": media_type}
    except ComfyUIUnavailable:
        raise
    except Exception as exc:
        raise ComfyUIUnavailable("ComfyUI reference upload failed (" + type(exc).__name__ + ").") from None

_MAX_IMAGE_OUTPUT_BYTES = 25 * 1024 * 1024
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


def _inject_reference_image(workflow, upload_metadata):
    """Replace the explicit reference sentinel in exactly one LoadImage node."""
    if not isinstance(upload_metadata, dict):
        raise ComfyUIUnavailable("Reference upload metadata is invalid.")
    filename = upload_metadata.get("filename")
    subfolder = upload_metadata.get("subfolder", "")
    media_type = upload_metadata.get("type", "input")
    if (not isinstance(filename, str) or not filename or len(filename) > 255
            or "/" in filename or "\\\\" in filename
            or not isinstance(subfolder, str) or len(subfolder) > 255
            or subfolder.startswith("/") or "\\\\" in subfolder
            or any(part == ".." for part in subfolder.split("/"))
            or media_type != "input"):
        raise ComfyUIUnavailable("Reference upload metadata is unsafe.")
    reference_value = (subfolder + "/" if subfolder else "") + filename
    matches = []
    for node_id, node in workflow.items():
        if not isinstance(node, dict) or node.get("class_type") != "LoadImage":
            continue
        inputs = node.get("inputs")
        if isinstance(inputs, dict) and inputs.get("image") == "__SINTU_REFERENCE_IMAGE__":
            matches.append(node_id)
    if len(matches) != 1:
        raise ComfyUIUnavailable("Reference workflow must contain exactly one LoadImage reference placeholder.")
    result = json.loads(json.dumps(workflow))
    result[str(matches[0])]["inputs"]["image"] = reference_value
    return result


def generate_image_bytes(prompt, width, height, timeout_seconds=240, reference_image_bytes=None):
    _validate_generation_request(prompt, width, height, timeout_seconds)
    status = image_workflow_status()
    if not status["available"]:
        raise ComfyUIUnavailable("Free ComfyUI image workflow is not configured. Set COMFYUI_IMAGE_WORKFLOW_PATH to an API-format workflow JSON.")
    workflow, valid, reason = _load_api_workflow("COMFYUI_IMAGE_WORKFLOW_PATH")
    if not valid:
        raise ComfyUIUnavailable(reason or "ComfyUI image workflow is invalid.")
    workflow = _replace_placeholders(workflow, prompt,
        "text, watermark, low quality, distorted, malformed, extra limbs",
        width, height, secrets.randbelow(2**31 - 1), status.get("selected_checkpoint"))
    if reference_image_bytes is not None:
        reference_status = status.get("reference_conditioning") or {}
        if not reference_status.get("supported"):
            raise ComfyUIUnavailable(
                "Reference conditioning is not available: " +
                str(reference_status.get("reason") or "workflow preflight failed.")
            )
        uploaded_reference = upload_reference_image(reference_image_bytes, filename="sintu-reference.jpg")
        workflow = _inject_reference_image(workflow, uploaded_reference)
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
                return _request_media(
                    base + "/view?" + query, timeout=30,
                    max_bytes=_MAX_IMAGE_OUTPUT_BYTES, media_kind="image"
                )
        raise ComfyUIUnavailable("ComfyUI image generation timed out.")
    except ComfyUIUnavailable:
        raise
    except Exception as exc:
        raise ComfyUIUnavailable("ComfyUI local request failed (" + type(exc).__name__ + ").") from None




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


def generate_video_bytes(prompt, width, height, frames, fps=24, timeout_seconds=600):
    _validate_generation_request(prompt, width, height, timeout_seconds, frames=frames, fps=fps)
    status = video_workflow_status()
    if not status["available"]:
        raise ComfyUIUnavailable("Free ComfyUI video workflow is not configured. Set COMFYUI_VIDEO_WORKFLOW_PATH to an API-format workflow JSON.")
    workflow, valid, reason = _load_api_workflow("COMFYUI_VIDEO_WORKFLOW_PATH", ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__", "__SINTU_FRAMES__", "__SINTU_FPS__"))
    if not valid:
        raise ComfyUIUnavailable(reason or "ComfyUI video workflow is invalid.")
    workflow = _replace_placeholders(workflow, prompt,
        "text, watermark, low quality, distorted, malformed",
        width, height, secrets.randbelow(2**31 - 1))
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
