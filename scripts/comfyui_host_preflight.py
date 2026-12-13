#!/usr/bin/env python3
"""Read-only Linux/NVIDIA host suitability check for SINTU ComfyUI + SDXL.

This tool never installs software, downloads weights, or starts a server.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

GIB = 1024 ** 3
MIN_AVAILABLE_RAM = 16 * GIB
MIN_FREE_DISK = 40 * GIB
MIN_GPU_VRAM = 10 * GIB


def _available_ram() -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def _free_disk(path: Path) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _nvidia() -> dict:
    binary = shutil.which("nvidia-smi")
    if not binary:
        return {"available": False, "reason": "nvidia-smi not found"}
    try:
        result = subprocess.run(
            [binary, "--query-gpu=name,memory.total,driver_version,compute_cap",
             "--format=csv,noheader,nounits"],
            check=True, capture_output=True, text=True, timeout=8,
        )
        devices = []
        for line in result.stdout.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) != 4:
                continue
            try:
                devices.append({
                    "name": parts[0],
                    "vram_bytes": int(float(parts[1]) * 1024**2),
                    "driver_version": parts[2],
                    "compute_capability": parts[3],
                })
            except ValueError:
                continue
        return {"available": bool(devices), "devices": devices,
                "reason": None if devices else "No parseable NVIDIA GPU was reported"}
    except (OSError, subprocess.SubprocessError):
        return {"available": False, "reason": "nvidia-smi query failed"}


def build_report(root: Path | None = None) -> dict:
    root = (root or Path.home()).expanduser()
    system = platform.system()
    ram = _available_ram()
    disk = _free_disk(root)
    gpu = _nvidia() if system == "Linux" else {
        "available": False, "reason": "A Linux NVIDIA host is required by this setup"
    }
    reasons = []
    if system != "Linux":
        reasons.append("Host OS must be Linux.")
    if os.getenv("PREFIX", "").startswith("/data/data/com.termux"):
        reasons.append("Android/Termux is not an eligible ComfyUI host.")
    if ram is None or ram < MIN_AVAILABLE_RAM:
        reasons.append("At least 16 GiB currently available system RAM is required.")
    if disk is None or disk < MIN_FREE_DISK:
        reasons.append("At least 40 GiB free disk space is required for code, models and outputs.")
    if not gpu.get("available"):
        reasons.append("A working NVIDIA GPU and nvidia-smi are required.")
    devices = gpu.get("devices", [])
    if devices and max(item["vram_bytes"] for item in devices) < MIN_GPU_VRAM:
        reasons.append("At least 10 GiB VRAM on one GPU is required for this SDXL profile.")
    ready = not reasons
    return {
        "host": {"os": system, "architecture": platform.machine(),
                 "available_ram_bytes": ram, "free_disk_bytes": disk},
        "gpu": gpu,
        "requirements": {"available_ram_bytes": MIN_AVAILABLE_RAM,
                         "free_disk_bytes": MIN_FREE_DISK,
                         "single_gpu_vram_bytes": MIN_GPU_VRAM},
        "status": "eligible_for_manual_install" if ready else "blocked",
        "eligible_for_manual_install": ready,
        "install_performed": False,
        "model_download_performed": False,
        "reasons": reasons,
        "next_step": (
            "Install ComfyUI in an isolated Python environment, install a CUDA-matched PyTorch build, "
            "then obtain the SDXL checkpoint after reviewing its license."
            if ready else "Resolve the listed host blockers; this read-only check did not change the machine."
        ),
    }


def main() -> int:
    report = build_report()
    print(json.dumps(report, indent=2))
    return 0 if report["eligible_for_manual_install"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
