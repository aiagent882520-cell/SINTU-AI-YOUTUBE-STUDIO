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


def _validate_reference_conditioning_graph(workflow):
    """Require the reference image to reach IP-Adapter.image and its MODEL output to sampler.model."""
    image_loaders = [
        node_id for node_id, node in workflow.items()
        if node.get("class_type") == "LoadImage"
        and isinstance(node.get("inputs"), dict)
        and node["inputs"].get("image") == "__SINTU_REFERENCE_IMAGE__"
    ]
    if not image_loaders:
        return False, "Reference placeholder must be the image input on a ComfyUI LoadImage node."

    def link(value, source_id, socket_index):
        return (
            isinstance(value, list) and len(value) == 2
            and value[0] == source_id and value[1] == socket_index
        )

    def reaches_loader_image(value, loader_id, seen=None):
        if not (isinstance(value, list) and len(value) == 2
                and isinstance(value[0], str) and isinstance(value[1], int)
                and not isinstance(value[1], bool)):
            return False
        source_id, output_index = value
        if source_id == loader_id:
            return output_index == 0
        if source_id not in workflow:
            return False
        seen = set() if seen is None else seen
        if source_id in seen:
            return False
        seen.add(source_id)
        source = workflow[source_id]
        source_type = str(source.get("class_type", "")).lower()
        # Image-preparation nodes may transform the source image before IP-Adapter.
        if not any(token in source_type for token in ("prepimage", "imageresize", "imagescale")):
            return False
        return any(
            reaches_loader_image(input_value, loader_id, seen.copy())
            for input_value in source.get("inputs", {}).values()
        )

    for loader_id in image_loaders:
        for adapter_id, adapter in workflow.items():
            if "ipadapter" not in str(adapter.get("class_type", "")).lower().replace("_", ""):
                continue
            adapter_inputs = adapter.get("inputs")
            if not isinstance(adapter_inputs, dict) or not reaches_loader_image(
                adapter_inputs.get("image"), loader_id
            ):
                continue
            # IP-Adapter changes the MODEL stream. It must reach a sampler's
            # model socket (not merely any arbitrary input such as positive).
            for sampler in workflow.values():
                sampler_type = str(sampler.get("class_type", "")).lower()
                sampler_inputs = sampler.get("inputs")
                if ("ksampler" in sampler_type and isinstance(sampler_inputs, dict)
                        and link(sampler_inputs.get("model"), adapter_id, 0)):
                    return True, None
    return False, (
        "Reference image must feed an IP-Adapter image input, and that adapter's "
        "MODEL output socket 0 must connect directly to a KSampler model input."
    )


def _load_api_workflow(env_name, required_placeholders=None, *, require_reference_conditioning=False):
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
    if require_reference_conditioning:
        valid_reference, reference_reason = _validate_reference_conditioning_graph(workflow)
        if not valid_reference:
            return None, False, reference_reason
    return workflow, True, None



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


def video_workflow_status():
    return _engine_status("COMFYUI_VIDEO_WORKFLOW_PATH")

def _replace_placeholders(value, prompt, negative, width, height, seed, checkpoint=None, reference_image=None):
    if isinstance(value, dict):
        return {key: _replace_placeholders(item, prompt, negative, width, height, seed, checkpoint, reference_image) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_placeholders(item, prompt, negative, width, height, seed, checkpoint, reference_image) for item in value]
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
    if value == "__SINTU_REFERENCE_IMAGE__":
        return reference_image or ""
    return value

def _request(url, data=None, timeout=30):
    request = urllib.request.Request(url, data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()

_MAX_REFERENCE_IMAGE_BYTES = 15 * 1024 * 1024


def _reference_image_content_type(payload: bytes) -> str:
    """Accept only common raster formats before uploading a reference to local ComfyUI."""
    if not isinstance(payload, bytes) or not payload or len(payload) > _MAX_REFERENCE_IMAGE_BYTES:
        raise ComfyUIUnavailable("Reference image must be non-empty and no larger than 15 MiB.")
    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if payload.startswith((b"RIFF",)) and payload[8:12] == b"WEBP":
        return "image/webp"
    raise ComfyUIUnavailable("Reference image must be PNG, JPEG or WebP.")


def _upload_reference_image(base_url: str, payload: bytes) -> str:
    """Upload a bounded reference image to ComfyUI's private input area."""
    content_type = _reference_image_content_type(payload)
    extension = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[content_type]
    boundary = "----SINTU" + secrets.token_hex(16)
    fields = (
        ("type", b"input"),
        ("overwrite", b"false"),
    )
    chunks = []
    for name, value in fields:
        chunks.extend((f"--{boundary}\r\n".encode(), f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(), value, b"\r\n"))
    chunks.extend((
        f"--{boundary}\r\n".encode(),
        f'Content-Disposition: form-data; name="image"; filename="sintu-reference.{extension}"\r\n'.encode(),
        f"Content-Type: {content_type}\r\n\r\n".encode(),
        payload,
        b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ))
    request = urllib.request.Request(
        base_url + "/upload/image",
        data=b"".join(chunks),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read())
    except Exception as exc:
        raise ComfyUIUnavailable("ComfyUI reference image upload failed (" + type(exc).__name__ + ").") from None
    name = result.get("name") if isinstance(result, dict) else None
    if not isinstance(name, str) or not name.strip() or len(name) > 512 or name.startswith("/") or ".." in name.replace(chr(92), "/").split("/"):
        raise ComfyUIUnavailable("ComfyUI returned an invalid reference image identifier.")
    return name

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


def generate_image_bytes(prompt, width, height, timeout_seconds=240, *, reference_image=None):
    _validate_generation_request(prompt, width, height, timeout_seconds)
    status = image_workflow_status()
    if not status["available"]:
        raise ComfyUIUnavailable("Free ComfyUI image workflow is not configured. Set COMFYUI_IMAGE_WORKFLOW_PATH to an API-format workflow JSON.")
    required = ("__SINTU_PROMPT__", "__SINTU_WIDTH__", "__SINTU_HEIGHT__")
    if reference_image is not None:
        required += ("__SINTU_REFERENCE_IMAGE__",)
    workflow, valid, reason = _load_api_workflow(
        "COMFYUI_IMAGE_WORKFLOW_PATH", required,
        require_reference_conditioning=reference_image is not None,
    )
    if not valid:
        raise ComfyUIUnavailable(reason or "ComfyUI image workflow is invalid.")
    base = status["base_url"]
    reference_name = None
    if reference_image is not None:
        # Refuse before upload unless the configured workflow explicitly consumes the
        # reference placeholder; silently ignoring a user's reference would be unsafe.
        reference_name = _upload_reference_image(base, reference_image)
    workflow = _replace_placeholders(workflow, prompt,
        "text, watermark, low quality, distorted, malformed, extra limbs",
        width, height, secrets.randbelow(2**31 - 1), status.get("selected_checkpoint"),
        reference_name)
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
