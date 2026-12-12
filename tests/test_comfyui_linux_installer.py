from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def test_linux_installer_is_syntax_valid_and_never_downloads_model_weights():
    script = ROOT / "scripts" / "install_comfyui_linux.sh"
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    content = script.read_text(encoding="utf-8")
    assert 'Type INSTALL to continue' in content
    assert 'git clone --depth 1 https://github.com/Comfy-Org/ComfyUI.git' in content
    assert 'sd_xl_base_1.0.safetensors' not in content
    assert 'models/checkpoints' in content
    assert 'torch.cuda.is_available()' in content
    assert 'pip install -r' in content


def test_linux_launcher_is_syntax_valid_and_loopback_only():
    script = ROOT / "scripts" / "run_comfyui_linux.sh"
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    content = script.read_text(encoding="utf-8")
    assert '--listen 127.0.0.1' in content
    assert '--listen 0.0.0.0' not in content
    assert 'torch.cuda.is_available()' in content
