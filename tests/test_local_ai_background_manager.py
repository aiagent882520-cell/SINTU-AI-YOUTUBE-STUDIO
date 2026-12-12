from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "manage_local_ai_termux.sh"


def test_local_ai_background_manager_has_valid_bash_syntax():
    result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


def test_local_ai_background_manager_keeps_server_loopback_only():
    content = SCRIPT.read_text(encoding="utf-8")
    assert "127.0.0.1" in content
    assert "start_local_ai_termux.sh" in content
    assert "--host" in content
    assert "0.0.0.0" not in content


def test_local_ai_background_manager_has_safe_pid_and_port_guards():
    content = SCRIPT.read_text(encoding="utf-8")
    assert "is_our_server" in content
    assert "refusing to kill it" in content
    assert "refusing to replace it" in content
    assert "PID_FILE" in content
    assert "chmod 600" in content


def test_local_ai_background_manager_supports_session_free_lifecycle():
    content = SCRIPT.read_text(encoding="utf-8")
    assert "nohup bash" in content
    assert "start_server" in content
    assert "stop_server" in content
    assert "status_server" in content
    assert "restart)" in content
    assert "/health" in content
