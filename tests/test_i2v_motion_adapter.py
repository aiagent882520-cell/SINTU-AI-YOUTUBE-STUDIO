"""Self-hosted I2V adapter: no GPU or external requests required."""
import json
from unittest.mock import patch
import pytest
from fastapi import HTTPException
from app.pro_video_adapters import ComfyUIWanAdapter


def test_workflow_requires_image_and_prompt(monkeypatch, tmp_path):
    path = tmp_path / "workflow.json"
    path.write_text(json.dumps({"1": {"class_type": "LoadImage", "inputs": {"image": "{{IMAGE}}"}}}))
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("SINTU_I2V_WORKFLOW", str(path))
    with pytest.raises(HTTPException) as exc:
        ComfyUIWanAdapter().submit("move", "source.png")
    assert exc.value.status_code == 503


def test_workflow_substitutes_image_and_prompt(monkeypatch, tmp_path):
    path = tmp_path / "workflow.json"
    path.write_text(json.dumps({"1": {"class_type": "Example", "inputs": {"image": "{{IMAGE}}", "text": "{{PROMPT}}"}}}))
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://127.0.0.1:8188")
    monkeypatch.setenv("SINTU_I2V_WORKFLOW", str(path))
    adapter = ComfyUIWanAdapter()
    with patch.object(adapter, "request", return_value={"prompt_id": "job"}) as request:
        result = adapter.submit("gentle motion", "source.png")
    assert result["job_id"] == "job"
    inputs = request.call_args.args[2]["prompt"]["1"]["inputs"]
    assert inputs == {"image": "source.png", "text": "gentle motion"}
