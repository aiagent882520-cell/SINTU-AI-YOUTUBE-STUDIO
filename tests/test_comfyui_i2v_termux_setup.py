import json
import os
import stat
import subprocess
import sys
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "setup_comfyui_i2v_termux.sh"


def _workflow(*, connected=True, include_target=True):
    workflow = {
        "1": {"class_type": "LoadImage", "inputs": {"image": "__SINTU_IMAGE__"}},
        "2": {"class_type": "WanImageToVideo" if include_target else "CLIPTextEncode",
              "inputs": {"image": ["1", 0] if connected else ["3", 0],
                         "prompt": "__SINTU_PROMPT__", "width": "__SINTU_WIDTH__",
                         "height": "__SINTU_HEIGHT__", "num_frames": "__SINTU_FRAMES__",
                         "fps": "__SINTU_FPS__"}},
        "3": {"class_type": "SaveVideo", "inputs": {"video": ["2", 0]}},
    }
    return workflow


def _run_setup(tmp_path, workflow):
    app = tmp_path / "app"
    python = app / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    workflow_path = tmp_path / "i2v.json"
    workflow_path.write_text(json.dumps(workflow), encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text("OWNER_TOKEN=keep-this-secret\nSINTU_IMAGE_GENERATION_MODE=procedural\n", encoding="utf-8")
    env = os.environ.copy()
    env.update({"SINTU_APP_DIR": str(app), "SINTU_ENV_FILE": str(env_file),
                "COMFYUI_BASE_URL": "http://127.0.0.1:8188"})
    result = subprocess.run(["bash", str(SCRIPT), str(workflow_path)], env=env,
                            capture_output=True, text=True, check=False)
    return result, env_file


def test_setup_configures_verified_local_i2v_and_preserves_existing_secrets(tmp_path):
    result, env_file = _run_setup(tmp_path, _workflow())
    assert result.returncode == 0, result.stderr
    text = env_file.read_text(encoding="utf-8")
    assert "OWNER_TOKEN=keep-this-secret" in text
    assert "SINTU_IMAGE_GENERATION_MODE=ai" in text
    assert "COMFYUI_IMAGE_TO_VIDEO_WORKFLOW_PATH=" in text
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_setup_rejects_disconnected_reference_image(tmp_path):
    result, _ = _run_setup(tmp_path, _workflow(connected=False))
    assert result.returncode != 0
    assert "not connected" in result.stderr


def test_setup_rejects_workflow_without_i2v_conditioning_node(tmp_path):
    result, _ = _run_setup(tmp_path, _workflow(include_target=False))
    assert result.returncode != 0
    assert "image-to-video node" in result.stderr


def test_setup_rejects_non_local_comfyui_endpoint(tmp_path):
    app = tmp_path / "app"
    python = app / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.symlink_to(sys.executable)
    workflow_path = tmp_path / "i2v.json"
    workflow_path.write_text(json.dumps(_workflow()), encoding="utf-8")
    env = os.environ.copy()
    env.update({"SINTU_APP_DIR": str(app), "SINTU_ENV_FILE": str(tmp_path / ".env"),
                "COMFYUI_BASE_URL": "https://example.com"})
    result = subprocess.run(["bash", str(SCRIPT), str(workflow_path)], env=env,
                            capture_output=True, text=True, check=False)
    assert result.returncode != 0
    assert "Only local" in result.stderr

def test_setup_rejects_workflow_without_video_file_output_node(tmp_path):
    workflow = _workflow()
    workflow.pop("3")
    result, _ = _run_setup(tmp_path, workflow)
    assert result.returncode != 0
    assert "video file output node" in result.stderr


def test_setup_rejects_video_output_disconnected_from_i2v_node(tmp_path):
    workflow = _workflow()
    workflow["3"]["inputs"]["video"] = ["1", 0]
    result, _ = _run_setup(tmp_path, workflow)
    assert result.returncode != 0
    assert "not connected downstream" in result.stderr
