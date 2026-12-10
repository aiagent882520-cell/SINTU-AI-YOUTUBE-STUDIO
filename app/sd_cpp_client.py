"""Optional local stable-diffusion.cpp CLI backend for constrained Termux devices.

This adapter is deliberately opt-in: it requires an owner-supplied sd-cli binary
and SD 1.x checkpoint, and refuses to start below a conservative RAM threshold.
It never downloads models, invokes a shell, or silently falls back to illustration.
"""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image


class SDCppUnavailable(Exception):
    """The optional stable-diffusion.cpp runtime is not ready."""


def available_memory_mb(meminfo: Path = Path("/proc/meminfo")) -> int:
    """Return MemAvailable in MiB; fail closed when the kernel value is absent."""
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                fields = line.split()
                if len(fields) >= 2:
                    return int(fields[1]) // 1024
    except (OSError, UnicodeError, ValueError):
        pass
    raise SDCppUnavailable("Cannot read MemAvailable from /proc/meminfo.")


def _configured_paths() -> tuple[Path | None, Path | None]:
    binary_value = os.getenv("SINTU_SD_CPP_BIN", "").strip()
    binary_value = binary_value or shutil.which("sd-cli") or ""
    model_value = os.getenv("SINTU_SD_CPP_MODEL", "").strip()
    if not model_value:
        comfy_root = Path(os.getenv("COMFYUI_ROOT", "~/ComfyUI")).expanduser()
        candidate = comfy_root / "models" / "checkpoints" / "v1-5-pruned-emaonly-fp16.safetensors"
        model_value = str(candidate) if candidate.is_file() else ""
    binary = Path(binary_value).expanduser().resolve() if binary_value else None
    model = Path(model_value).expanduser().resolve() if model_value else None
    return binary, model


def sd_cpp_status() -> dict:
    """Return readiness diagnostics without loading model weights."""
    binary, model = _configured_paths()
    try:
        minimum_mb = int(os.getenv("SINTU_SD_CPP_MIN_AVAILABLE_MB", "2048"))
    except ValueError:
        minimum_mb = 2048
    # The safety floor is not owner-configurable below 2 GiB.
    minimum_mb = max(2048, min(minimum_mb, 32768))
    try:
        available_mb = available_memory_mb()
        memory_ok = available_mb >= minimum_mb
        memory_reason = None if memory_ok else (
            f"Only {available_mb} MiB RAM is available; {minimum_mb} MiB is required."
        )
    except SDCppUnavailable as exc:
        available_mb = None
        memory_ok = False
        memory_reason = str(exc)

    binary_ok = bool(binary and binary.is_file() and os.access(binary, os.X_OK))
    model_ok = bool(model and model.is_file() and model.stat().st_size > 1024 * 1024)
    reason = None
    if not binary_ok:
        reason = "sd-cli executable is not configured or is not executable."
    elif not model_ok:
        reason = "A local SD 1.x checkpoint is not configured or is missing."
    elif not memory_ok:
        reason = memory_reason

    tae_value = os.getenv("SINTU_SD_CPP_TAESD", "").strip()
    tae = Path(tae_value).expanduser().resolve() if tae_value else None
    tae_ok = bool(tae and tae.is_file())
    return {
        "available": bool(binary_ok and model_ok and memory_ok),
        "binary_configured": binary_ok,
        "model_configured": model_ok,
        "model": model.name if model else None,
        "available_memory_mb": available_mb,
        "minimum_available_mb": minimum_mb,
        "memory_ok": memory_ok,
        "taesd_configured": tae_ok,
        "reason": reason,
    }


def _generation_dimensions(width: int, height: int, max_edge: int = 512) -> tuple[int, int]:
    """Bound SD 1.x inference resolution, preserving aspect ratio and 8px alignment."""
    scale = min(1.0, max_edge / max(width, height))
    out_w = max(64, int(round((width * scale) / 8)) * 8)
    out_h = max(64, int(round((height * scale) / 8)) * 8)
    return min(out_w, max_edge), min(out_h, max_edge)


def generate_image_bytes(prompt: str, width: int, height: int) -> bytes:
    """Run one bounded local SD 1.x inference and return a PNG payload."""
    status = sd_cpp_status()
    if not status["available"]:
        raise SDCppUnavailable(status.get("reason") or "stable-diffusion.cpp is not ready.")

    binary, model = _configured_paths()
    if binary is None or model is None:
        raise SDCppUnavailable("sd-cli binary or model path is unavailable.")
    try:
        steps = int(os.getenv("SINTU_SD_CPP_STEPS", "20"))
        timeout = int(os.getenv("SINTU_SD_CPP_TIMEOUT_SECONDS", "1800"))
        threads = int(os.getenv("SINTU_SD_CPP_THREADS", "4"))
    except ValueError:
        raise SDCppUnavailable("sd.cpp steps, timeout and thread settings must be integers.") from None
    if not 1 <= steps <= 50 or not 60 <= timeout <= 3600 or not 1 <= threads <= 8:
        raise SDCppUnavailable("sd.cpp inference settings are outside their safe bounds.")

    gen_w, gen_h = _generation_dimensions(width, height)
    with tempfile.TemporaryDirectory(prefix="sintu-sd-cpp-") as work_dir:
        output = Path(work_dir) / "generated.png"
        args = [
            str(binary), "-m", str(model), "-p", prompt,
            "-W", str(gen_w), "-H", str(gen_h),
            "--steps", str(steps), "--seed", str(secrets.randbelow(2**31)),
            "--backend", "cpu", "--type", "q4_0",
            "--flash-attn", "on", "--vae-tiling",
            "--threads", str(threads), "--output", str(output),
        ]
        tae_value = os.getenv("SINTU_SD_CPP_TAESD", "").strip()
        if tae_value:
            tae = Path(tae_value).expanduser().resolve()
            if not tae.is_file():
                raise SDCppUnavailable("Configured TAESD file does not exist.")
            args.extend(["--taesd", str(tae)])

        child_env = os.environ.copy()
        child_env["OMP_NUM_THREADS"] = str(threads)
        try:
            result = subprocess.run(
                args, cwd=work_dir, env=child_env, shell=False,
                capture_output=True, text=True, timeout=timeout, check=False,
            )
        except subprocess.TimeoutExpired:
            raise SDCppUnavailable("stable-diffusion.cpp inference timed out.") from None
        except OSError as exc:
            raise SDCppUnavailable(
                "Could not execute sd-cli (" + type(exc).__name__ + ")."
            ) from None
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            detail = " ".join(detail.split())[-400:]
            raise SDCppUnavailable(
                "stable-diffusion.cpp failed with exit code "
                + str(result.returncode) + (": " + detail if detail else ".")
            )
        if not output.is_file() or output.stat().st_size <= 0 or output.stat().st_size > 15 * 1024 * 1024:
            raise SDCppUnavailable("sd-cli did not create a bounded image output.")
        try:
            with Image.open(output) as image:
                image.load()
                image = image.convert("RGB")
                if image.size != (width, height):
                    image = image.resize((width, height), Image.Resampling.LANCZOS)
                from io import BytesIO
                buffer = BytesIO()
                image.save(buffer, format="PNG", optimize=True)
                payload = buffer.getvalue()
        except (OSError, ValueError, Image.DecompressionBombError):
            raise SDCppUnavailable("sd-cli output was not a valid safe image.") from None
        if not payload or len(payload) > 15 * 1024 * 1024:
            raise SDCppUnavailable("Normalized sd-cli image exceeded the output limit.")
        return payload
