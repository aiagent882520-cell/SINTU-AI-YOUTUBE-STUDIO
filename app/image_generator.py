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


def _read_reference_image(reference_image_id: str) -> bytes:
    """Load only a managed SINTU image asset as a bounded ComfyUI reference."""
    if not isinstance(reference_image_id, str) or not re.fullmatch(r"[a-f0-9]{32}", reference_image_id):
        raise ValueError("Reference image ID must be a valid SINTU image ID.")
    path = IMAGE_DIR / f"{reference_image_id}.jpg"
    if path.is_symlink():
        raise ValueError("Reference image is not a managed SINTU asset.")
    try:
        resolved_dir = IMAGE_DIR.resolve()
        resolved_path = path.resolve(strict=True)
        if resolved_path.parent != resolved_dir or not resolved_path.is_file():
            raise ValueError("Reference image is not a managed SINTU asset.")
        if resolved_path.stat().st_size > MAX_IMAGE_BYTES:
            raise ValueError("Reference image exceeds the allowed size.")
        raw = resolved_path.read_bytes()
        with Image.open(BytesIO(raw)) as source:
            if source.format != "JPEG":
                raise ValueError("Reference image must be a managed JPEG asset.")
            width, height = source.size
            if width < 64 or height < 64 or width > 4096 or height > 4096 or width * height > 16_777_216:
                raise ValueError("Reference image dimensions are outside safe limits.")
            source.verify()
        return raw
    except FileNotFoundError:
        raise ValueError("Reference image was not found.") from None
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("Reference image is invalid or unsafe.") from None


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
    local_available = True  # Procedural illustration capability; not proof of AI readiness.
    documentary_source = os.getenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", "").strip().lower()
    commons_enabled = documentary_source == "wikimedia"
    paid_available = bool(enabled and configured and token_configured)
    engine = ("ComfyUI (local generative AI)" if comfy["available"] else
              "Wikimedia Commons (licensed real photographs)" if commons_enabled else
              "AI image engine not ready (procedural illustration is opt-in)")
    return {
        "available": bool(ai_available or commons_enabled or paid_available),
        "local_available": local_available,
        "procedural_available": local_available,
        "ai_available": ai_available,
        "reference_image_supported": bool(comfy.get("reference_image_supported", False)),
        "ai_engine": "ComfyUI (local generative AI)" if ai_available else None,
        "local_engine": engine,
        "comfyui_available": comfy["available"],
        "procedural_fallback_available": True,
        "default_generation_mode": "ai",
        "production_image_ready": ai_available,
        "commons_enabled": commons_enabled,
        "paid_available": paid_available,
        "local_workflow_configured": comfy["workflow_configured"],
        "local_diagnostics": {key: comfy.get(key) for key in ("server_reachable", "workflow_valid", "nodes_verified", "missing_nodes", "missing_models", "selected_checkpoint", "reason")},
        "enabled_by_admin": enabled,
        "provider_configured": configured,
        "access_token_configured": token_configured,
        "provider": "ComfyUI local AI / explicitly selected Wikimedia Commons photos / opt-in procedural illustration / optional OpenAI",
        "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
        "formats": ["jpeg"],
        "notice": "Procedural art is not generative AI. Production image generation defaults to real local generative AI and requires a verified ComfyUI workflow and installed model. Procedural art is available only when explicitly selected for offline tests or illustration workflows. Paid image generation remains locked until revenue and explicit approval.",
    }


def generate_image(prompt: str, kind: str = "scene", aspect: str = "portrait", seed: int | None = None, reference_image_id: str | None = None) -> dict:
    status = image_status()
    if kind not in {"scene", "thumbnail"}:
        raise ValueError("Image kind must be scene or thumbnail.")
    if aspect not in {"portrait", "landscape", "square"}:
        raise ValueError("Unsupported image aspect ratio.")
    prompt = prompt.strip()
    if not prompt or len(prompt) > 3000:
        raise ValueError("Image prompt must contain 1 to 3000 characters.")
    configured_mode = os.getenv("SINTU_IMAGE_GENERATION_MODE", "").strip().lower()
    documentary_source = os.getenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", "").strip().lower()
    # Real AI is the safe production default. A licensed-photo source remains
    # available when explicitly selected; procedural art is never an implicit fallback.
    generation_mode = configured_mode or ("wikimedia" if documentary_source == "wikimedia" else "ai")
    if generation_mode not in {"auto", "ai", "procedural", "wikimedia"}:
        raise ValueError("SINTU_IMAGE_GENERATION_MODE must be auto, ai, procedural or wikimedia.")
    if seed is not None and (isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**31):
        raise ValueError("Image seed must be an integer from 0 to 2147483647.")
    if seed is not None and generation_mode not in {"auto", "ai"}:
        raise ValueError("Explicit image seeds are supported only by AI image generation.")
    reference_image_bytes = None
    if reference_image_id is not None:
        if generation_mode not in {"auto", "ai"}:
            raise ValueError("Reference images are supported only by local AI generation.")
        reference_image_bytes = _read_reference_image(reference_image_id)
    size = {"portrait": "1024x1536", "landscape": "1536x1024", "square": "1024x1024"}[aspect]
    clean_prompt = prompt
    generation_details = None
    if kind == "scene":
        clean_prompt += " Clean text-free video frame: no text, no letters, no words, no subtitles, no captions, no logo, no watermark. The final SINTU AI YOUTUBE STUDIO watermark is added by the renderer."
    if kind == "thumbnail" and aspect != "landscape":
        raise ValueError("YouTube thumbnails must use landscape aspect ratio.")
    width, height = {"portrait": (768, 1360), "landscape": (1360, 768), "square": (1024, 1024)}[aspect]
    if generation_mode == "procedural":
        try:
            raw = generate_procedural_scene_bytes(clean_prompt, width, height)
            provider = "SINTU Procedural Art (offline)"
            notice = "Original procedural illustration; not a generative-AI image. No network, account, model download or paid API required."
        except (ValueError, OSError) as exc:
            raise ImageGenerationFailed(str(exc)) from None
    elif generation_mode == "wikimedia":
        try:
            raw, provenance = fetch_documentary_image(prompt)
            provider = "Wikimedia Commons (licensed real photograph)"
            notice = "Real-world documentary photograph. Follow the recorded licence and attribution; see the generated image provenance JSON sidecar."
        except CommonsImageUnavailable as exc:
            raise ImageUnavailable(str(exc)) from None
        except (ValueError, OSError) as exc:
            raise ImageGenerationFailed(str(exc)) from None
    else:
        if not status.get("comfyui_available", False):
            reason = (status.get("local_diagnostics") or {}).get("reason") or "Configure and start the local ComfyUI SDXL workflow with an installed checkpoint."
            raise ImageUnavailable("AI image generation is required, but ComfyUI is not ready: " + reason +
                                   " Select SINTU_IMAGE_GENERATION_MODE=procedural or wikimedia only to explicitly use a non-generative source.")
        try:
            generation_options = {"seed": seed, "return_metadata": True}
            if reference_image_bytes is not None:
                generation_options["reference_image"] = reference_image_bytes
            raw, generation_details = generate_image_bytes(
                clean_prompt, width, height, **generation_options
            )
            provider = "ComfyUI (local AI)"
            notice = "Locally generated AI image. Review model license and likeness rights before publishing."
        except ComfyUIUnavailable as exc:
            raise ImageUnavailable(str(exc)) from None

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
    }
    if provider == "Wikimedia Commons (licensed real photograph)":
        metadata["source"] = provenance
    if provider == "ComfyUI (local AI)":
        metadata["generation"] = generation_details
        if reference_image_id is not None:
            metadata["reference_image_id"] = reference_image_id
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
            "provider": provider,
            "local": provider in {"ComfyUI (local AI)", "SINTU Procedural Art (offline)"},
            "notice": notice,
            "metadata": metadata,
            **({"source": provenance} if provider == "Wikimedia Commons (licensed real photograph)" else {})}
