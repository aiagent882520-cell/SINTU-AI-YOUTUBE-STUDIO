"""Local ComfyUI plus offline procedural art, with explicitly gated paid image generation."""
import base64
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from .policy import paid_upgrades_allowed
from PIL import Image, UnidentifiedImageError
from .comfyui_client import image_workflow_status, generate_image_bytes, ComfyUIUnavailable
from .procedural_art import generate_procedural_scene_bytes
from .commons_image_source import fetch_documentary_image, CommonsImageUnavailable

DATA_DIR = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve()
IMAGE_DIR = DATA_DIR / "generated_images"
MAX_IMAGE_BYTES = 15 * 1024 * 1024


class ImageUnavailable(Exception):
    pass


class ImageGenerationFailed(Exception):
    pass


def _save_generated_image(raw: bytes):
    """Validate image bytes before decoding and storing a normalized JPEG."""
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise ImageGenerationFailed("Image provider returned no image data.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ImageGenerationFailed("Generated image exceeded the allowed size.")
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"}:
                raise ImageGenerationFailed("Generated image format is not supported.")
            width, height = source.size
            if (width < 64 or height < 64 or width > 4096 or height > 4096
                    or width * height > 16_777_216):
                raise ImageGenerationFailed("Generated image dimensions are outside the safe limits.")
            source.verify()
        with Image.open(BytesIO(raw)) as source:
            source.load()
            image = source.convert("RGB")
    except ImageGenerationFailed:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ImageGenerationFailed("Image provider returned invalid or unsafe image data.") from None

    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    image_id = uuid.uuid4().hex
    output = IMAGE_DIR / f"{image_id}.jpg"
    try:
        image.save(output, format="JPEG", quality=92, optimize=True)
    except OSError:
        output.unlink(missing_ok=True)
        raise ImageGenerationFailed("Generated image could not be stored safely.") from None
    return image_id, image, output



def save_reference_image(raw: bytes) -> dict:
    """Validate and store a user-supplied PNG/JPEG/WebP as a local reference asset."""
    if not isinstance(raw, (bytes, bytearray)) or not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ImageGenerationFailed("Reference image must be non-empty and no larger than 15 MiB.")
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP"}:
                raise ImageGenerationFailed("Reference image must be PNG, JPEG or WebP.")
            width, height = source.size
            if (width < 64 or height < 64 or width > 4096 or height > 4096
                    or width * height > 16_777_216):
                raise ImageGenerationFailed("Reference image dimensions are outside the safe limits.")
            source.verify()
    except ImageGenerationFailed:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        raise ImageGenerationFailed("Reference image is invalid or unsafe.") from None
    image_id, image, output = _save_generated_image(bytes(raw))
    metadata = {
        "image_id": image_id,
        "provider": "User-supplied local reference image",
        "source_type": "user_upload",
        "kind": "reference",
        "width": image.width,
        "height": image.height,
        "format": "JPEG",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "reference_conditioning": "stored_only_not_yet_conditioned",
        "notice": "Uploaded reference asset. Identity preservation requires a compatible connected ComfyUI conditioning workflow and visual QA.",
    }
    try:
        _write_image_sidecar(output, metadata)
    except (OSError, TypeError, ValueError):
        output.unlink(missing_ok=True)
        raise ImageGenerationFailed("Reference image provenance could not be stored safely.") from None
    return {"image_id": image_id, "url": f"/api/images/{image_id}",
            "width": image.width, "height": image.height, "format": "JPEG",
            "size_bytes": output.stat().st_size, "provider": metadata["provider"],
            "reference_conditioning": metadata["reference_conditioning"],
            "notice": metadata["notice"]}

def _write_image_sidecar(output: Path, metadata: dict) -> Path:
    """Atomically persist image provenance so a saved asset is never silently orphaned."""
    destination = output.with_suffix(".source.json")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output.stem}-", suffix=".tmp", dir=output.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(metadata, stream, ensure_ascii=False, indent=2)
            stream.write(chr(10))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, destination)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
    return destination


def image_status():
    enabled = os.getenv("ENABLE_PAID_MEDIA_GENERATION", "false").strip().lower() == "true" and paid_upgrades_allowed()
    configured = bool(os.getenv("OPENAI_API_KEY"))
    token_configured = bool(os.getenv("MEDIA_GENERATION_TOKEN"))
    comfy = image_workflow_status()
    # Keep AI availability distinct from the always-available illustration fallback.
    ai_available = bool(comfy["available"])
    local_available = True  # Offline procedural illustration only; not generative AI.
    commons_enabled = os.getenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", "procedural").strip().lower() == "wikimedia"
    engine = ("ComfyUI" if comfy["available"] else "Wikimedia Commons (licensed real photographs)" if commons_enabled else "SINTU Procedural Art (offline fallback)")
    return {
        "available": local_available or (enabled and configured and token_configured),
        "local_available": local_available,
        "ai_available": ai_available,
        "ai_engine": "ComfyUI (local generative AI)" if ai_available else None,
        "local_engine": engine,
        "comfyui_available": comfy["available"],
        "procedural_fallback_available": True,
        "local_workflow_configured": comfy["workflow_configured"],
        "local_diagnostics": {key: comfy.get(key) for key in ("server_reachable", "workflow_valid", "nodes_verified", "missing_nodes", "missing_models", "selected_checkpoint", "reason")},
        "enabled_by_admin": enabled,
        "provider_configured": configured,
        "access_token_configured": token_configured,
        "provider": "ComfyUI local AI / SINTU Procedural Art offline / optional OpenAI",
        "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
        "formats": ["jpeg"],
        "notice": "Procedural art is not generative AI; it is an illustration fallback only. Generative AI images require a ready local ComfyUI workflow. Paid image generation remains locked until revenue and explicit approval.",
    }


def generate_image(prompt: str, kind: str = "scene", aspect: str = "portrait", reference_image_id: str | None = None, require_ai: bool = False) -> dict:
    status = image_status()
    if kind not in {"scene", "thumbnail"}:
        raise ValueError("Image kind must be scene or thumbnail.")
    if aspect not in {"portrait", "landscape", "square"}:
        raise ValueError("Unsupported image aspect ratio.")
    prompt = prompt.strip()
    if not prompt or len(prompt) > 3000:
        raise ValueError("Image prompt must contain 1 to 3000 characters.")
    generation_mode = os.getenv("SINTU_IMAGE_GENERATION_MODE", "auto").strip().lower()
    if generation_mode not in {"auto", "ai", "procedural", "wikimedia"}:
        raise ValueError("SINTU_IMAGE_GENERATION_MODE must be auto, ai, procedural or wikimedia.")
    if not isinstance(require_ai, bool):
        raise ValueError("require_ai must be a boolean.")
    if require_ai and not status.get("comfyui_available", False):
        reason = (status.get("local_diagnostics") or {}).get("reason") or "Configure a ready local ComfyUI workflow."
        raise ImageUnavailable("This production stage requires real local AI; no procedural or Wikimedia fallback is allowed. " + reason)
    size = {"portrait": "1024x1536", "landscape": "1536x1024", "square": "1024x1024"}[aspect]
    clean_prompt = prompt
    if kind == "scene":
        clean_prompt += " Clean text-free video frame: no text, no letters, no words, no subtitles, no captions, no logo, no watermark. The final SINTU AI YOUTUBE STUDIO watermark is added by the renderer."
    if kind == "thumbnail" and aspect != "landscape":
        raise ValueError("YouTube thumbnails must use landscape aspect ratio.")
    width, height = {"portrait": (768, 1360), "landscape": (1360, 768), "square": (1024, 1024)}[aspect]
    reference_image = None
    if reference_image_id is not None:
        if not isinstance(reference_image_id, str) or not re.fullmatch(r"[a-f0-9]{32}", reference_image_id):
            raise ValueError("Reference image ID is invalid.")
        reference_path = IMAGE_DIR / f"{reference_image_id}.jpg"
        if reference_path.is_symlink() or not reference_path.is_file():
            raise ImageUnavailable("Reference image was not found in SINTU's local image library.")
        try:
            if reference_path.stat().st_size > 15 * 1024 * 1024:
                raise ImageUnavailable("Reference image exceeds the 15 MiB conditioning limit.")
            reference_image = reference_path.read_bytes()
        except OSError:
            raise ImageUnavailable("Reference image could not be read safely.") from None
        if not status.get("comfyui_available", False):
            raise ImageUnavailable("Reference-conditioned generation requires a ready local ComfyUI workflow.")
    if (generation_mode == "ai" or require_ai) and not status.get("comfyui_available", False):
        reason = (status.get("local_diagnostics") or {}).get("reason") or "Configure and start the local ComfyUI SDXL workflow."
        raise ImageUnavailable("AI-only mode is enabled but ComfyUI is not ready: " + reason)
    if (generation_mode == "ai" or require_ai) and status.get("comfyui_available", False):
        try:
            raw = (generate_image_bytes(clean_prompt, width, height)
                   if reference_image is None else
                   generate_image_bytes(clean_prompt, width, height, reference_image=reference_image))
            provider = "ComfyUI (local AI)"
            notice = "Locally generated AI image. Review model license and likeness rights before publishing."
        except ComfyUIUnavailable as exc:
            raise ImageUnavailable(str(exc)) from None
    elif status.get("comfyui_available", False):
        try:
            raw = (generate_image_bytes(clean_prompt, width, height)
                   if reference_image is None else
                   generate_image_bytes(clean_prompt, width, height, reference_image=reference_image))
            provider = "ComfyUI (local AI)"
            notice = "Locally generated AI image. Review model license and likeness rights before publishing."
        except ComfyUIUnavailable as exc:
            raise ImageUnavailable(str(exc)) from None
    elif (generation_mode == "wikimedia" or (generation_mode == "auto" and kind == "scene" and os.getenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", "procedural").strip().lower() == "wikimedia")):
        try:
            raw, provenance = fetch_documentary_image(prompt)
            provider = "Wikimedia Commons (licensed real photograph)"
            notice = "Real-world documentary photograph. Follow the recorded licence and attribution; see the generated image provenance JSON sidecar."
        except CommonsImageUnavailable as exc:
            raise ImageUnavailable(str(exc)) from None
        except (ValueError, OSError) as exc:
            raise ImageGenerationFailed(str(exc)) from None
    elif status["local_available"] and generation_mode in {"auto", "procedural"}:
        try:
            raw = generate_procedural_scene_bytes(clean_prompt, width, height)
            provider = "SINTU Procedural Art (offline)"
            notice = "Original procedural illustration; not a generative-AI image. No network, account, model download or paid API required."
        except (ValueError, OSError) as exc:
            raise ImageGenerationFailed(str(exc)) from None
    else:
        if generation_mode == "ai":
            raise ImageUnavailable("Local generative AI is not ready. Start ComfyUI and configure its SDXL checkpoint; procedural fallback is disabled in AI-only mode.")
        if not status["enabled_by_admin"]:
            raise ImageUnavailable("Free image generation is unavailable and paid generation remains locked.")
        if not status["provider_configured"] or not status["access_token_configured"]:
            raise ImageUnavailable("Optional paid image provider credentials are not configured.")
        try:
            from openai import OpenAI
            client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=120.0, max_retries=1)
            response = client.images.generate(model=status["model"], prompt=clean_prompt,
                size=size, quality="medium", output_format="png")
            encoded = response.data[0].b64_json
            if not encoded:
                raise ImageGenerationFailed("Image provider returned no image data.")
            raw = base64.b64decode(encoded, validate=True)
            provider = status["model"]
            notice = "AI-generated image. Check facts, likeness rights, and platform thumbnail policies before publishing."
        except (ImageUnavailable, ImageGenerationFailed, ValueError):
            raise
        except (UnidentifiedImageError, OSError, base64.binascii.Error):
            raise ImageGenerationFailed("Image provider returned invalid image data.") from None
        except Exception as exc:
            raise ImageGenerationFailed(f"Image generation failed ({type(exc).__name__}). Check API quota and model access.") from None

    image_id, image, output = _save_generated_image(raw)
    metadata = {
        "image_id": image_id,
        "provider": provider,
        "prompt": prompt,
        "kind": kind,
        "aspect": aspect,
        "width": image.width,
        "height": image.height,
        "format": "JPEG",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "notice": notice,
        **({"reference_image_id": reference_image_id,
            "reference_conditioning": "workflow_placeholder_submitted"} if reference_image_id else {}),
    }
    if provider == "Wikimedia Commons (licensed real photograph)":
        metadata["source"] = provenance
    try:
        _write_image_sidecar(output, metadata)
    except (OSError, TypeError, ValueError):
        # The image and its provenance form one deliverable. Do not leave an
        # apparently successful asset behind when its source record cannot be saved.
        output.unlink(missing_ok=True)
        raise ImageGenerationFailed("Generated image provenance could not be stored safely.") from None
    return {"image_id": image_id, "url": f"/api/images/{image_id}", "kind": kind,
            "aspect": aspect, "width": image.width, "height": image.height,
            "format": "JPEG", "size_bytes": output.stat().st_size,
            "provider": provider, "local": provider != status.get("model"), "notice": notice,
            "metadata": metadata,
            **({"source": provenance} if provider == "Wikimedia Commons (licensed real photograph)" else {})}
