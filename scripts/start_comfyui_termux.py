"""Termux-safe ComfyUI launcher for SINTU's local CPU image backend.

This launcher does not install packages, download models, or modify ComfyUI.
It keeps the listener on loopback and refuses startup below a configurable
MemAvailable threshold. Passing the gate is not a guarantee that inference fits.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path


def available_memory_mb(meminfo: Path = Path("/proc/meminfo")) -> int:
    """Return Linux MemAvailable in MiB; fail closed if the kernel omits it."""
    try:
        for line in meminfo.read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                fields = line.split()
                if len(fields) >= 2:
                    return int(fields[1]) // 1024
    except (OSError, UnicodeError, ValueError):
        pass
    raise RuntimeError("Cannot read MemAvailable from /proc/meminfo; refusing ComfyUI startup.")


def _install_termux_tokenizers_compat() -> None:
    """Expose the Android-built tokenizers extension's modules under expected names."""
    import tokenizers.tokenizers as native

    for name in (
        "models", "decoders", "normalizers",
        "pre_tokenizers", "processors", "trainers",
    ):
        module = getattr(native, name, None)
        if module is None:
            raise RuntimeError(
                "Termux tokenizers extension is missing required module: " + name
            )
        sys.modules[f"tokenizers.{name}"] = module


def main() -> int:
    comfy_root = Path(os.environ.get("COMFYUI_ROOT", "~/ComfyUI")).expanduser().resolve()
    if not (comfy_root / "main.py").is_file():
        raise SystemExit(f"BLOCKED: ComfyUI main.py not found: {comfy_root}")

    try:
        minimum_mb = int(os.environ.get("SINTU_COMFYUI_MIN_AVAILABLE_MB", "2048"))
    except ValueError:
        raise SystemExit("BLOCKED: SINTU_COMFYUI_MIN_AVAILABLE_MB must be an integer.")
    if minimum_mb < 512 or minimum_mb > 32768:
        raise SystemExit("BLOCKED: memory threshold must be between 512 and 32768 MiB.")

    available_mb = available_memory_mb()
    print(f"SINTU ComfyUI memory gate: {available_mb} MiB available; {minimum_mb} MiB required.", flush=True)
    if available_mb < minimum_mb:
        raise SystemExit(
            "BLOCKED: insufficient available RAM. Close other apps and retry later; "
            "the threshold is a safety gate, not an inference-memory guarantee."
        )

    listen = os.environ.get("COMFYUI_LISTEN", "127.0.0.1")
    if listen not in {"127.0.0.1", "::1", "localhost"}:
        raise SystemExit("BLOCKED: Termux ComfyUI launcher only permits loopback listeners.")
    try:
        port = int(os.environ.get("COMFYUI_PORT", "8188"))
    except ValueError:
        raise SystemExit("BLOCKED: COMFYUI_PORT must be an integer.")
    if not 1 <= port <= 65535:
        raise SystemExit("BLOCKED: COMFYUI_PORT must be between 1 and 65535.")

    os.chdir(comfy_root)
    sys.path.insert(0, str(comfy_root))
    _install_termux_tokenizers_compat()

    sys.argv = [
        "main.py",
        "--cpu",
        "--fp16-unet",
        "--fp16-text-enc",
        "--fp32-vae",
        "--disable-async-offload",
        "--disable-pinned-memory",
        "--disable-auto-launch",
        "--disable-all-custom-nodes",
        "--listen", listen,
        "--port", str(port),
    ]
    print(
        "Starting ComfyUI in CPU mode. FP16 flags do not guarantee FP16 CPU compute; "
        "ComfyUI may still cast operations to FP32.",
        flush=True,
    )
    runpy.run_path(str(comfy_root / "main.py"), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
