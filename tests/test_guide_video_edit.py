from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import main


class FakeUploadRequest:
    def __init__(self, chunks):
        self.chunks = chunks

    async def stream(self):
        for chunk in self.chunks:
            yield chunk


@pytest.mark.anyio
async def test_guide_video_edit_creates_branded_copy_using_owner_format(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_studio_owner", lambda request: "owner")
    monkeypatch.setattr(main, "_conversation_owner_id", lambda request: 27)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "get_guide_preferences", lambda owner_id: {
        "format": "youtube-short", "watermark": "sintu-configured"
    })
    monkeypatch.setattr(main, "detect_silence_edit_segments", lambda path: {
        "segments": [{"trim_start": 0.0, "trim_end": 12.0}],
        "removed_silence_seconds": 3.0,
        "reason": "test silence trim",
    })
    captured = {}

    def fake_render(**kwargs):
        captured.update(kwargs)
        return {
            "video_id": "a" * 32, "filename": "a" * 32 + ".mp4",
            "url": "/api/videos/" + "a" * 32, "duration_seconds": 15.0,
            "resolution": "720x1280", "video_codec": "H.264 / libx264",
        }

    monkeypatch.setattr(main, "render_mixed_timeline", fake_render)
    request = FakeUploadRequest([b"original-video-bytes"])

    response = await main.studio_guide_video_edit(request, filename="original.mp4")

    assert response["edit"]["original_preserved"] is True
    assert response["edit"]["automatic_publish"] is False
    assert response["edit"]["owner_preferences_applied"]["resolution"] == "720x1280"
    assert captured["items"][0]["kind"] == "video"
    assert captured["items"][0]["audio_volume"] == 0.8
    assert response["edit"]["silence_edit"]["removed_seconds"] == 3.0
    assert not list(tmp_path.glob("guide-edit-source-*"))


@pytest.mark.anyio
async def test_guide_video_edit_rejects_non_mp4_without_rendering(monkeypatch):
    monkeypatch.setattr(main, "_studio_owner", lambda request: "owner")
    request = FakeUploadRequest([b"video"])
    with pytest.raises(HTTPException) as error:
        await main.studio_guide_video_edit(request, filename="clip.mov")
    assert error.value.status_code == 415


@pytest.mark.anyio
async def test_guide_video_edit_rejects_empty_upload(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "_studio_owner", lambda request: "owner")
    monkeypatch.setattr(main, "_conversation_owner_id", lambda request: 27)
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    request = FakeUploadRequest([])
    with pytest.raises(HTTPException) as error:
        await main.studio_guide_video_edit(request, filename="empty.mp4")
    assert error.value.status_code == 400
    assert not list(tmp_path.glob("guide-edit-source-*"))
