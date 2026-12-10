from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app import sd_cpp_client


def _ready_paths(tmp_path, monkeypatch):
    binary = tmp_path / "sd-cli"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o700)
    model = tmp_path / "sd15.safetensors"
    model.write_bytes(b"x" * (2 * 1024 * 1024))
    monkeypatch.setattr(sd_cpp_client, "_configured_paths", lambda: (binary, model))
    monkeypatch.setattr(sd_cpp_client, "available_memory_mb", lambda: 4096)
    return binary, model


def test_sd_cpp_status_fails_closed_when_binary_or_checkpoint_missing(monkeypatch):
    monkeypatch.setattr(sd_cpp_client, "_configured_paths", lambda: (None, None))
    monkeypatch.setattr(sd_cpp_client, "available_memory_mb", lambda: 4096)
    status = sd_cpp_client.sd_cpp_status()
    assert status["available"] is False
    assert status["binary_configured"] is False
    assert status["model_configured"] is False
    assert "sd-cli" in status["reason"]


def test_sd_cpp_status_blocks_when_available_memory_is_below_gate(tmp_path, monkeypatch):
    _ready_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(sd_cpp_client, "available_memory_mb", lambda: 1024)
    status = sd_cpp_client.sd_cpp_status()
    assert status["available"] is False
    assert status["memory_ok"] is False
    assert status["available_memory_mb"] == 1024
    assert "2048 MiB" in status["reason"]


def test_sd_cpp_generation_uses_bounded_quantized_cpu_command_and_resizes(tmp_path, monkeypatch):
    _ready_paths(tmp_path, monkeypatch)
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["kwargs"] = kwargs
        output = Path(args[args.index("--output") + 1])
        buffer = BytesIO()
        Image.new("RGB", (288, 512), (80, 40, 120)).save(buffer, format="PNG")
        output.write_bytes(buffer.getvalue())

        class Result:
            returncode = 0
            stdout = ""
            stderr = ""

        return Result()

    monkeypatch.setattr(sd_cpp_client.subprocess, "run", fake_run)
    payload = sd_cpp_client.generate_image_bytes("A cinematic Indian fort at dawn", 768, 1360)

    assert payload.startswith(b"\x89PNG\r\n\x1a\n")
    from PIL import Image as PILImage
    with PILImage.open(BytesIO(payload)) as image:
        assert image.size == (768, 1360)
    args = captured["args"]
    assert args[args.index("--backend") + 1] == "cpu"
    assert args[args.index("--type") + 1] == "q4_0"
    assert args[args.index("--flash-attn") + 1] == "on"
    assert "--vae-tiling" in args
    assert args[args.index("-W") + 1] == "288"
    assert args[args.index("-H") + 1] == "512"
    assert captured["kwargs"]["shell"] is False
    assert captured["kwargs"]["timeout"] == 1800


def test_sd_cpp_generation_never_spawns_when_memory_gate_fails(tmp_path, monkeypatch):
    _ready_paths(tmp_path, monkeypatch)
    monkeypatch.setattr(sd_cpp_client, "available_memory_mb", lambda: 1024)

    def forbidden_run(*args, **kwargs):
        raise AssertionError("sd-cli must not start below the memory gate")

    monkeypatch.setattr(sd_cpp_client.subprocess, "run", forbidden_run)
    with pytest.raises(sd_cpp_client.SDCppUnavailable, match="2048 MiB"):
        sd_cpp_client.generate_image_bytes("A fort", 512, 512)


def test_sd_cpp_memory_safety_floor_cannot_be_lowered_by_environment(tmp_path, monkeypatch):
    _ready_paths(tmp_path, monkeypatch)
    monkeypatch.setenv("SINTU_SD_CPP_MIN_AVAILABLE_MB", "512")
    monkeypatch.setattr(sd_cpp_client, "available_memory_mb", lambda: 1536)
    status = sd_cpp_client.sd_cpp_status()
    assert status["minimum_available_mb"] == 2048
    assert status["available"] is False
