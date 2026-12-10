"""Regression tests for the guarded Termux ComfyUI launcher."""
import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "scripts" / "start_comfyui_termux.py"
SPEC = importlib.util.spec_from_file_location("sintu_termux_comfy_launcher", LAUNCHER)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_available_memory_reads_memavailable_in_mib(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(
        "MemTotal:       3800000 kB\nMemFree:         100000 kB\n"
        "MemAvailable:  2097152 kB\n",
        encoding="ascii",
    )
    assert MODULE.available_memory_mb(meminfo) == 2048


def test_available_memory_fails_closed_when_memavailable_is_missing(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemFree: 123 kB\n", encoding="ascii")
    with pytest.raises(RuntimeError, match="refusing ComfyUI startup"):
        MODULE.available_memory_mb(meminfo)


def test_launcher_blocks_low_memory_before_importing_runtime(tmp_path, monkeypatch):
    comfy = tmp_path / "ComfyUI"
    comfy.mkdir()
    (comfy / "main.py").write_text("# test entrypoint\n", encoding="utf-8")
    monkeypatch.setenv("COMFYUI_ROOT", str(comfy))
    monkeypatch.setenv("SINTU_COMFYUI_MIN_AVAILABLE_MB", "2048")
    monkeypatch.setattr(MODULE, "available_memory_mb", lambda: 1200)

    def unexpected_import():
        pytest.fail("tokenizers compatibility must not run when memory gate blocks")

    monkeypatch.setattr(MODULE, "_install_termux_tokenizers_compat", unexpected_import)
    with pytest.raises(SystemExit, match="insufficient available RAM"):
        MODULE.main()


def test_launcher_rejects_non_loopback_listener(tmp_path, monkeypatch):
    comfy = tmp_path / "ComfyUI"
    comfy.mkdir()
    (comfy / "main.py").write_text("# test entrypoint\n", encoding="utf-8")
    monkeypatch.setenv("COMFYUI_ROOT", str(comfy))
    monkeypatch.setenv("COMFYUI_LISTEN", "0.0.0.0")
    monkeypatch.setattr(MODULE, "available_memory_mb", lambda: 4096)
    monkeypatch.setattr(MODULE, "_install_termux_tokenizers_compat", lambda: None)

    with pytest.raises(SystemExit, match="only permits loopback"):
        MODULE.main()


def test_launcher_uses_cpu_fp16_weights_fp32_vae_and_local_bind(tmp_path, monkeypatch):
    comfy = tmp_path / "ComfyUI"
    comfy.mkdir()
    (comfy / "main.py").write_text("# test entrypoint\n", encoding="utf-8")
    monkeypatch.setenv("COMFYUI_ROOT", str(comfy))
    monkeypatch.setenv("COMFYUI_PORT", "8190")
    monkeypatch.setattr(MODULE, "available_memory_mb", lambda: 4096)
    monkeypatch.setattr(MODULE, "_install_termux_tokenizers_compat", lambda: None)
    captured = {}

    def fake_run_path(path, run_name):
        captured["path"] = path
        captured["run_name"] = run_name
        captured["argv"] = list(MODULE.sys.argv)

    monkeypatch.setattr(MODULE.runpy, "run_path", fake_run_path)
    assert MODULE.main() == 0
    assert captured["run_name"] == "__main__"
    assert captured["argv"] == [
        "main.py", "--cpu", "--fp16-unet", "--fp16-text-enc", "--fp32-vae",
        "--disable-async-offload", "--disable-pinned-memory",
        "--disable-auto-launch", "--disable-all-custom-nodes",
        "--listen", "127.0.0.1", "--port", "8190",
    ]
