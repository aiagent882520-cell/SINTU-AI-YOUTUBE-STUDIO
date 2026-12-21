"""Self-hosted adapter tests; no external requests."""
import json
from unittest.mock import patch
from app.pro_video_adapters import ComfyUIWanAdapter


def test_history_reports_missing_video(monkeypatch):
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://localhost:8188")
    adapter = ComfyUIWanAdapter()
    with patch.object(adapter, "request", return_value={
        "job": {"status": {"completed": True}, "outputs": {}}
    }):
        result = adapter.video_history("job")
    assert result["status"] == "failed"


def test_history_returns_video_metadata(monkeypatch):
    monkeypatch.setenv("COMFYUI_BASE_URL", "http://localhost:8188")
    adapter = ComfyUIWanAdapter()
    with patch.object(adapter, "request", return_value={
        "job": {"status": {"completed": True}, "outputs": {
            "1": {"videos": [{"filename": "clip.mp4", "subfolder": "", "type": "output"}]}
        }}
    }):
        result = adapter.video_history("job")
    assert result["status"] == "completed"
    assert result["filename"] == "clip.mp4"
