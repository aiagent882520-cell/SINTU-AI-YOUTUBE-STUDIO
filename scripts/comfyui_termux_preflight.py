#!/usr/bin/env python3
"""Read-only ComfyUI/Termux preflight. Never installs packages, downloads models, or starts a server."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

_IMPORT_PROBE = r"""
import importlib.util
import json
import traceback
result = {"modules": {}, "torch": None, "comfy_model_management": None}
for name in ("torch", "psutil", "scipy", "aiohttp", "tokenizers",
             "transformers", "huggingface_hub", "regex", "requests"):
    try:
        result["modules"][name] = importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        result["modules"][name] = False
try:
    import torch
    result["torch"] = {
        "version": str(torch.__version__),
        "cuda_available": bool(torch.cuda.is_available()),
        "device_count": int(torch.cuda.device_count()) if torch.cuda.is_available() else 0,
    }
except Exception as exc:
    result["torch_error"] = type(exc).__name__ + ": " + str(exc)[:300]
try:
    import comfy.model_management
    result["comfy_model_management"] = "imported"
except Exception as exc:
    result["comfy_model_management"] = "failed"
    result["comfy_import_error"] = type(exc).__name__ + ": " + str(exc)[:500]
    result["comfy_traceback"] = traceback.format_exc()[-5000:]
print(json.dumps(result))
"""


def read_meminfo(path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    """Return Linux memory values in bytes; unavailable fields are omitted."""
    values: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            fields = rest.strip().split()
            if fields and fields[0].isdigit():
                values[key] = int(fields[0]) * (1024 if len(fields) > 1 and fields[1] == "kB" else 1)
    except OSError:
        pass
    return values


def model_inventory(root: Path) -> list[dict]:
    """List model filenames and sizes only; never read model contents."""
    folders = ("checkpoints", "vae", "loras", "clip", "text_encoders", "diffusion_models")
    result = []
    models_root = root / "models"
    for folder in folders:
        directory = models_root / folder
        if not directory.is_dir():
            continue
        try:
            for path in sorted(directory.iterdir()):
                if path.is_file() and path.suffix.lower() in {
                    ".safetensors", ".ckpt", ".pt", ".pth", ".gguf"
                }:
                    try:
                        result.append({
                            "folder": folder,
                            "name": path.name,
                            "bytes": path.stat().st_size,
                        })
                    except OSError:
                        continue
        except OSError:
            continue
    return result


def probe_runtime(root: Path, python_executable: str, timeout: int = 45) -> dict:
    """Import-test Torch and ComfyUI in a child process to isolate crashes."""
    if not shutil.which(python_executable) and not Path(python_executable).is_file():
        return {"passed": False, "error": "Python executable not found."}
    try:
        completed = subprocess.run(
            [python_executable, "-c", _IMPORT_PROBE],
            cwd=str(root),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"passed": False, "error": f"Runtime import probe exceeded {timeout} seconds."}
    except OSError as exc:
        return {"passed": False, "error": type(exc).__name__ + ": " + str(exc)[:300]}

    output = None
    for line in reversed(completed.stdout.splitlines()):
        try:
            output = json.loads(line)
            break
        except json.JSONDecodeError:
            continue
    if not isinstance(output, dict):
        return {
            "passed": False,
            "exit_code": completed.returncode,
            "error": "Runtime probe returned no valid JSON.",
            "stdout_tail": completed.stdout[-2000:],
            "stderr_tail": completed.stderr[-2000:],
        }
    output["exit_code"] = completed.returncode
    output["passed"] = (
        completed.returncode == 0
        and output.get("torch") is not None
        and output.get("comfy_model_management") == "imported"
    )
    if completed.stderr:
        output["stderr_tail"] = completed.stderr[-2000:]
    return output


def build_report(comfyui_root: Path, python_executable: str = sys.executable) -> dict:
    root = comfyui_root.expanduser().resolve()
    memory = read_meminfo()
    try:
        disk_free = shutil.disk_usage(root if root.exists() else root.parent).free
    except OSError:
        disk_free = None

    main_exists = (root / "main.py").is_file()
    models = model_inventory(root) if root.is_dir() else []
    runtime = probe_runtime(root, python_executable) if main_exists else {
        "passed": False,
        "error": "ComfyUI main.py was not found; runtime import probe was not run.",
    }
    checkpoint_count = sum(1 for item in models if item["folder"] == "checkpoints")
    available_ram = memory.get("MemAvailable")
    warnings = []
    if available_ram is not None and available_ram < 2 * 1024**3:
        warnings.append("Less than 2 GiB RAM is currently available; CPU diffusion may be extremely slow or fail.")
    if disk_free is not None and disk_free < 10 * 1024**3:
        warnings.append("Less than 10 GiB free storage is available.")
    if not checkpoint_count:
        warnings.append("No checkpoint model file was found in ComfyUI/models/checkpoints.")

    return {
        "project": "SINTU ComfyUI read-only preflight",
        "comfyui_root": str(root),
        "python_executable": python_executable,
        "host": {
            "termux": os.getenv("PREFIX", "").startswith("/data/data/com.termux"),
            "available_ram_bytes": available_ram,
            "total_ram_bytes": memory.get("MemTotal"),
            "free_disk_bytes": disk_free,
        },
        "comfyui": {
            "main_py_found": main_exists,
            "runtime_import_probe": runtime,
            "model_files": models,
            "checkpoint_count": checkpoint_count,
            "image_generation_model_present": checkpoint_count > 0,
        },
        "warnings": warnings,
        "execution": {
            "packages_installed": False,
            "models_downloaded": False,
            "server_started": False,
            "generation_started": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comfyui-root", type=Path, default=Path.home() / "ComfyUI")
    parser.add_argument("--python", default=os.getenv("COMFYUI_PYTHON", sys.executable))
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON only.")
    args = parser.parse_args()
    report = build_report(args.comfyui_root, args.python)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("SINTU COMFYUI PREFLIGHT")
        print("ComfyUI root:", report["comfyui_root"])
        print("main.py:", "FOUND" if report["comfyui"]["main_py_found"] else "MISSING")
        runtime = report["comfyui"]["runtime_import_probe"]
        print("Torch + ComfyUI import:", "PASS" if runtime.get("passed") else "FAIL")
        if runtime.get("torch"):
            print("Torch:", runtime["torch"].get("version"), "| CUDA:", runtime["torch"].get("cuda_available"))
        if runtime.get("comfy_traceback"):
            print("\nComfyUI import traceback (tail):\n" + runtime["comfy_traceback"])
        print("Checkpoint models:", report["comfyui"]["checkpoint_count"])
        for warning in report["warnings"]:
            print("WARNING:", warning)
        print("\nNo packages, models, services, or generated media were changed.")
    runtime_ok = report["comfyui"]["runtime_import_probe"].get("passed", False)
    return 0 if report["comfyui"]["main_py_found"] and runtime_ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
