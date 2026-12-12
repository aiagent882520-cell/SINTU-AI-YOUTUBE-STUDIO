import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "comfyui_host_preflight", ROOT / "scripts" / "comfyui_host_preflight.py"
)
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


def test_preflight_blocks_termux_even_if_resources_are_large(monkeypatch, tmp_path):
    monkeypatch.setattr(probe.platform, "system", lambda: "Linux")
    monkeypatch.setattr(probe, "_available_ram", lambda: 32 * probe.GIB)
    monkeypatch.setattr(probe, "_free_disk", lambda path: 100 * probe.GIB)
    monkeypatch.setattr(probe, "_nvidia", lambda: {
        "available": True, "devices": [{"name": "GPU", "vram_bytes": 16 * probe.GIB}]
    })
    monkeypatch.setenv("PREFIX", "/data/data/com.termux/files/usr")
    report = probe.build_report(tmp_path)
    assert report["status"] == "blocked"
    assert report["eligible_for_manual_install"] is False
    assert any("Termux" in reason for reason in report["reasons"])
    assert report["install_performed"] is False
    assert report["model_download_performed"] is False


def test_preflight_accepts_suitable_linux_nvidia_host(monkeypatch, tmp_path):
    monkeypatch.setattr(probe.platform, "system", lambda: "Linux")
    monkeypatch.setattr(probe, "_available_ram", lambda: 24 * probe.GIB)
    monkeypatch.setattr(probe, "_free_disk", lambda path: 80 * probe.GIB)
    monkeypatch.setattr(probe, "_nvidia", lambda: {
        "available": True,
        "devices": [{"name": "GPU", "vram_bytes": 12 * probe.GIB}],
    })
    monkeypatch.delenv("PREFIX", raising=False)
    report = probe.build_report(tmp_path)
    assert report["status"] == "eligible_for_manual_install"
    assert report["eligible_for_manual_install"] is True
    assert report["install_performed"] is False


def test_preflight_blocks_missing_gpu_and_low_memory(monkeypatch, tmp_path):
    monkeypatch.setattr(probe.platform, "system", lambda: "Linux")
    monkeypatch.setattr(probe, "_available_ram", lambda: 8 * probe.GIB)
    monkeypatch.setattr(probe, "_free_disk", lambda path: 10 * probe.GIB)
    monkeypatch.setattr(probe, "_nvidia", lambda: {
        "available": False, "reason": "nvidia-smi not found"
    })
    monkeypatch.delenv("PREFIX", raising=False)
    report = probe.build_report(tmp_path)
    assert report["status"] == "blocked"
    assert len(report["reasons"]) == 3


def test_preflight_blocks_gpu_with_insufficient_vram(monkeypatch, tmp_path):
    monkeypatch.setattr(probe.platform, "system", lambda: "Linux")
    monkeypatch.setattr(probe, "_available_ram", lambda: 24 * probe.GIB)
    monkeypatch.setattr(probe, "_free_disk", lambda path: 80 * probe.GIB)
    monkeypatch.setattr(probe, "_nvidia", lambda: {
        "available": True, "devices": [{"name": "GPU", "vram_bytes": 8 * probe.GIB}]
    })
    monkeypatch.delenv("PREFIX", raising=False)
    report = probe.build_report(tmp_path)
    assert report["status"] == "blocked"
    assert any("VRAM" in reason for reason in report["reasons"])
