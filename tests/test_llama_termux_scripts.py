from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def _script(name):
    path = ROOT / "scripts" / name
    result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return path.read_text(encoding="utf-8")


def test_termux_model_installer_is_resource_gated_and_integrity_checked():
    content = _script("setup_llama_termux.sh")
    assert "MemAvailable:" in content
    assert "MIN_AVAILABLE_KIB" in content
    assert "MIN_DISK_KIB" in content
    assert "Type DOWNLOAD to continue" in content
    assert "sha256sum -c" in content
    assert "47475546" in content
    assert "Qwen3-0.6B-Q4_K_M.gguf" in content


def test_termux_llama_server_binds_loopback_and_uses_bounded_context():
    content = _script("start_llama_termux.sh")
    assert "--host 127.0.0.1" in content
    assert "--ctx-size 1024" in content
    assert "--n-gpu-layers 0" in content
    assert "--host 0.0.0.0" not in content


def test_termux_model_smoke_test_checks_real_chat_completion_and_safe_cleanup():
    content = _script("test_llama_termux.sh")
    assert "/health" in content
    assert "/v1/chat/completions" in content
    assert "trap cleanup EXIT" in content
    assert "127.0.0.1" in content
