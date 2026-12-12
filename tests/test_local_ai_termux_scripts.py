from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def _syntax(path):
    result = subprocess.run(["bash", "-n", str(path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return path.read_text(encoding="utf-8")


def test_existing_termux_local_ai_setup_is_resource_gated_and_integrity_checked():
    content = _syntax(ROOT / "scripts" / "setup_local_ai_termux.sh")
    assert "MIN_RAM_KB=900000" in content
    assert "MIN_DISK_KB=1250000" in content
    assert "sha256sum --check --status" in content
    assert "47475546" in content
    assert "retry-all-errors" in content
    assert "trap 'rm -f \"$temp_file\"' EXIT" in content


def test_local_ai_launcher_is_loopback_only_and_memory_bounded():
    content = _syntax(ROOT / "scripts" / "start_local_ai_termux.sh")
    assert "--host 127.0.0.1" in content
    assert "MIN_RAM_KB=900000" in content
    assert "--ctx-size" in content
    assert "--host 0.0.0.0" not in content


def test_local_ai_smoke_test_requests_real_chat_completion_and_cleans_up():
    content = _syntax(ROOT / "scripts" / "test_local_ai_termux.sh")
    assert "/health" in content
    assert "/v1/chat/completions" in content
    assert "trap cleanup EXIT" in content
    assert "127.0.0.1" in content
