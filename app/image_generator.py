"""Local ComfyUI plus offline procedural art, with explicitly gated paid image generation."""
import base64
import json
import os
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
from .sd_cpp_client import sd_cpp_status, generate_image_bytes as generate_sd_cpp_image_bytes, SDCppUnavailable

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
    sd_cpp = sd_cpp_status()
    # Generative AI is available only when a real local model runtime is ready.
    ai_available = bool(comfy["available"] or sd_cpp["available"])
    local_available = True  # Offline procedural illustration only; not generative AI.
    commons_enabled = os.getenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", "procedural").strip().lower() == "wikimedia"
    ai_engine = (
        "ComfyUI (local generative AI)" if comfy["available"]
        else "stable-diffusion.cpp (local generative AI)" if sd_cpp["available"]
        else None
    )
    engine = (
        "ComfyUI" if comfy["available"]
        else "stable-diffusion.cpp" if sd_cpp["available"]
        else "Wikimedia Commons (licensed real photographs)" if commons_enabled
        else "SINTU Procedural Art (offline fallback)"
    )
    return {
        "available": local_available or (enabled and configured and token_configured),
        "local_available": local_available,
        "ai_available": ai_available,
        "ai_engine": ai_engine,
        "local_engine": engine,
        "comfyui_available": comfy["available"],
        "sd_cpp_available": sd_cpp["available"],
        "sd_cpp_diagnostics": sd_cpp,
        "procedural_fallback_available": True,
        "local_workflow_configured": comfy["workflow_configured"],
        "local_diagnostics": {key: comfy.get(key) for key in ("server_reachable", "workflow_valid", "nodes_verified", "missing_nodes", "missing_models", "selected_checkpoint", "reason")},
        "enabled_by_admin": enabled,
        "provider_configured": configured,
        "access_token_configured": token_configured,
        "provider": "ComfyUI / stable-diffusion.cpp local AI / SINTU Procedural Art offline / optional OpenAI",
        "model": os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
        "formats": ["jpeg"],
        "notice": "Procedural art is not generative AI; it is an illustration fallback only. Local AI requires a ready ComfyUI or memory-gated stable-diffusion.cpp runtime. Paid image generation remains locked until revenue and explicit approval.",
    }


def generate_image(prompt: str, kind: str = "scene", aspect: str = "portrait") -> dict:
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
    size = {"portrait": "1024x1536", "landscape": "1536x1024", "square": "1024x1024"}[aspect]
    clean_prompt = prompt
    if kind == "scene":
        clean_prompt += " Clean text-free video frame: no text, no letters, no words, no subtitles, no captions, no logo, no watermark. The final SINTU AI YOUTUBE STUDIO watermark is added by the renderer."
    if kind == "thumbnail" and aspect != "landscape":
        raise ValueError("YouTube thumbnails must use landscape aspect ratio.")
    width, height = {"portrait": (768, 1360), "landscape": (1360, 768), "square": (1024, 1024)}[aspect]
    comfy_ready = bool(status.get("comfyui_available", False))
    sd_cpp_ready = bool(status.get("sd_cpp_available", False))

    def _generate_with_comfy():
        try:
            return generate_image_bytes(clean_prompt, width, height)
        except ComfyUIUnavailable as exc:
            raise ImageUnavailable(str(exc)) from None

    def _generate_with_sd_cpp():
        try:
            return generate_sd_cpp_image_bytes(clean_prompt, width, height)
        except SDCppUnavailable as exc:
            raise ImageUnavailable("stable-diffusion.cpp is unavailable: " + str(exc)) from None

    if generation_mode == "ai":
        if comfy_ready:
            raw = _generate_with_comfy()
            provider = "ComfyUI (local AI)"
            notice = "Locally generated AI image. Review model license and likeness rights before publishing."
        elif sd_cpp_ready:
            raw = _generate_with_sd_cpp()
            provider = "stable-diffusion.cpp (local AI)"
            notice = "Locally generated SD 1.x AI image using a quantized low-resolution pass. Review detail quality and model license before publishing."
        else:
            comfy_reason = (status.get("local_diagnostics") or {}).get("reason") or "ComfyUI is not ready."
            sd_reason = (status.get("sd_cpp_diagnostics") or {}).get("reason") or "stable-diffusion.cpp is not ready."
            raise ImageUnavailable(
                "AI-only mode is enabled but no local image runtime is ready. "
                + comfy_reason + " " + sd_reason
            )
    elif generation_mode == "auto" and comfy_ready:
        raw = _generate_with_comfy()
        provider = "ComfyUI (local AI)"
        notice = "Locally generated AI image. Review model license and likeness rights before publishing."
    elif generation_mode == "auto" and sd_cpp_ready:
        raw = _generate_with_sd_cpp()
        provider = "stable-diffusion.cpp (local AI)"
        notice = "Locally generated SD 1.x AI image using a quantized low-resolution pass. Review detail quality and model license before publishing."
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
        "generation_mode": generation_mode,
        "prompt": prompt,
        "kind": kind,
        "aspect": aspect,
        "width": image.width,
        "height": image.height,
        "format": "JPEG",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "notice": notice,
    }
    if provider == "ComfyUI (local AI)":
        checkpoint = (status.get("local_diagnostics") or {}).get("selected_checkpoint")
        if checkpoint:
            metadata["checkpoint"] = checkpoint
    elif provider == "stable-diffusion.cpp (local AI)":
        diagnostics = status.get("sd_cpp_diagnostics") or {}
        metadata["model"] = "Stable Diffusion 1.x"
        metadata["checkpoint"] = diagnostics.get("model")
        metadata["inference_backend"] = "stable-diffusion.cpp CPU Q4_0 with Flash Attention and VAE tiling"
    elif provider == "Wikimedia Commons (licensed real photograph)":
        metadata["source"] = provenance
    elif provider != "SINTU Procedural Art (offline)":
        metadata["model"] = provider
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
