import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import guide_media_inspection as inspection


def test_inspection_reports_technical_metadata_only(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video bytes")
    payload = {
        "format": {"duration": "12.5", "format_name": "mov,mp4,m4a", "size": str(video.stat().st_size)},
        "streams": [
            {"index": 0, "codec_type": "video", "codec_name": "h264",
             "width": 1920, "height": 1080, "r_frame_rate": "30/1"},
            {"index": 1, "codec_type": "audio", "codec_name": "aac",
             "channels": 2, "sample_rate": "48000"},
        ],
    }
    monkeypatch.setattr(
        inspection.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
    )
    result = inspection.inspect_video_file(video, ffprobe="ffprobe")

    assert result["duration_seconds"] == 12.5
    assert result["video"]["width"] == 1920
    assert result["audio"][0]["codec"] == "aac"
    assert result["analysis_scope"] == "technical-metadata-only"
    assert result["visual_content_reviewed"] is False


def test_inspection_rejects_unsupported_and_symlinked_files(tmp_path):
    unsupported = tmp_path / "clip.txt"
    unsupported.write_text("not a video")
    with pytest.raises(inspection.GuideVideoInspectionError, match="Supported video"):
        inspection.inspect_video_file(unsupported, ffprobe="ffprobe")

    original = tmp_path / "original.mp4"
    original.write_bytes(b"data")
    link = tmp_path / "link.mp4"
    link.symlink_to(original)
    with pytest.raises(inspection.GuideVideoInspectionError, match="unsafe"):
        inspection.inspect_video_file(link, ffprobe="ffprobe")


def test_inspection_rejects_empty_and_oversized_files(tmp_path):
    empty = tmp_path / "empty.mp4"
    empty.touch()
    with pytest.raises(inspection.GuideVideoInspectionError, match="between 1 byte"):
        inspection.inspect_video_file(empty, ffprobe="ffprobe")

    large = tmp_path / "large.mp4"
    with large.open("wb") as stream:
        stream.truncate(inspection.MAX_GUIDE_VIDEO_BYTES + 1)
    with pytest.raises(inspection.GuideVideoInspectionError, match="between 1 byte"):
        inspection.inspect_video_file(large, ffprobe="ffprobe")


def test_inspection_rejects_video_without_video_stream(tmp_path, monkeypatch):
    video = tmp_path / "audio-only.mp4"
    video.write_bytes(b"data")
    monkeypatch.setattr(
        inspection.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"format": {"duration": "4"}, "streams": [
                {"codec_type": "audio", "codec_name": "aac"}
            ]}),
            stderr="",
        ),
    )
    with pytest.raises(inspection.GuideVideoInspectionError, match="no video stream"):
        inspection.inspect_video_file(video, ffprobe="ffprobe")


def test_inspection_reports_missing_ffprobe(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"data")
    monkeypatch.setattr(inspection.shutil, "which", lambda _: None)
    with pytest.raises(inspection.GuideVideoInspectionError, match="FFprobe is not installed"):
        inspection.inspect_video_file(video)
