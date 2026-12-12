from pathlib import Path

from scripts import comfyui_termux_preflight as preflight


def test_read_meminfo_converts_kilobytes_to_bytes(tmp_path):
    source = tmp_path / "meminfo"
    source.write_text("MemTotal:  1024 kB\nMemAvailable: 512 kB\nHugePages_Total: 4\n", encoding="utf-8")
    assert preflight.read_meminfo(source) == {
        "MemTotal": 1024 * 1024,
        "MemAvailable": 512 * 1024,
        "HugePages_Total": 4,
    }


def test_model_inventory_lists_names_and_sizes_without_reading_contents(tmp_path):
    checkpoint_dir = tmp_path / "models" / "checkpoints"
    checkpoint_dir.mkdir(parents=True)
    (checkpoint_dir / "test.safetensors").write_bytes(b"model")
    (checkpoint_dir / "ignore.txt").write_text("not a model", encoding="utf-8")

    result = preflight.model_inventory(tmp_path)

    assert result == [{"folder": "checkpoints", "name": "test.safetensors", "bytes": 5}]


def test_probe_runtime_reports_missing_python(monkeypatch, tmp_path):
    monkeypatch.setattr(preflight.shutil, "which", lambda _: None)

    result = preflight.probe_runtime(tmp_path, "not-a-real-python")

    assert result["passed"] is False
    assert result["error"] == "Python executable not found."


def test_probe_runtime_isolated_timeout(monkeypatch, tmp_path):
    def timeout(*args, **kwargs):
        raise preflight.subprocess.TimeoutExpired(args[0], kwargs.get("timeout", 45))

    monkeypatch.setattr(preflight.subprocess, "run", timeout)
    result = preflight.probe_runtime(tmp_path, preflight.sys.executable, timeout=3)
    assert result == {"passed": False, "error": "Runtime import probe exceeded 3 seconds."}


def test_build_report_does_not_claim_generation_or_installation(tmp_path, monkeypatch):
    (tmp_path / "main.py").write_text("# ComfyUI entry point", encoding="utf-8")
    monkeypatch.setattr(preflight, "read_meminfo", lambda: {"MemAvailable": 1024})
    monkeypatch.setattr(preflight, "probe_runtime", lambda *_: {"passed": False, "error": "test"})
    monkeypatch.setattr(preflight.shutil, "disk_usage", lambda _: type("Usage", (), {"free": 123})())

    report = preflight.build_report(tmp_path, "python")

    assert report["comfyui"]["main_py_found"] is True
    assert report["comfyui"]["runtime_import_probe"]["passed"] is False
    assert report["execution"] == {
        "packages_installed": False,
        "models_downloaded": False,
        "server_started": False,
        "generation_started": False,
    }
    assert any("Less than 2 GiB" in warning for warning in report["warnings"])
    assert any("No checkpoint" in warning for warning in report["warnings"])


def test_build_report_skips_import_probe_when_comfyui_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(preflight, "probe_runtime", lambda *_: (_ for _ in ()).throw(AssertionError("must not run")))
    report = preflight.build_report(tmp_path / "missing", "python")
    assert report["comfyui"]["main_py_found"] is False
    assert report["comfyui"]["runtime_import_probe"]["passed"] is False
