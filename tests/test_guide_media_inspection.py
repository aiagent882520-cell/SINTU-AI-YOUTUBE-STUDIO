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



def test_contact_sheet_contains_six_timestamped_frames(tmp_path, monkeypatch):
    import base64

    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video bytes")
    metadata = {
        "format": {"duration": "12.0", "format_name": "mp4"},
        "streams": [{"codec_type": "video", "codec_name": "h264",
                     "width": 1280, "height": 720, "r_frame_rate": "30/1"}],
    }
    calls = {"count": 0}

    def fake_run(command, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return SimpleNamespace(returncode=0, stdout=json.dumps(metadata), stderr="")
        return SimpleNamespace(returncode=0, stdout=b"\xff\xd8sample-jpeg\xff\xd9", stderr=b"")

    monkeypatch.setattr(inspection.subprocess, "run", fake_run)
    monkeypatch.setattr(inspection.shutil, "which", lambda name: name)
    result = inspection.extract_contact_sheet(video, ffmpeg="ffmpeg")

    assert result["frame_count"] == 6
    assert len(result["frame_timestamps_seconds"]) == 6
    assert result["ai_visual_understanding"] is False
    assert base64.b64decode(result["image_base64"]).startswith(b"\xff\xd8")


def test_contact_sheet_rejects_invalid_ffmpeg_output(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video bytes")
    metadata = {
        "format": {"duration": "8.0", "format_name": "mp4"},
        "streams": [{"codec_type": "video", "codec_name": "h264",
                     "width": 640, "height": 360, "r_frame_rate": "24/1"}],
    }
    calls = {"count": 0}

    def fake_run(command, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return SimpleNamespace(returncode=0, stdout=json.dumps(metadata), stderr="")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"failed")

    monkeypatch.setattr(inspection.subprocess, "run", fake_run)
    monkeypatch.setattr(inspection.shutil, "which", lambda name: name)
    with pytest.raises(inspection.GuideVideoInspectionError, match="valid contact sheet"):
        inspection.extract_contact_sheet(video, ffmpeg="ffmpeg")



def test_silence_edit_keeps_edges_and_removes_only_long_silence_interior(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video bytes")
    monkeypatch.setattr(inspection, "inspect_video_file", lambda path: {
        "duration_seconds": 20.0, "audio": [{"codec": "aac"}]
    })
    monkeypatch.setattr(inspection.subprocess, "run", lambda *args, **kwargs:
        SimpleNamespace(returncode=0, stderr="silence_start: 5.000\\nsilence_end: 12.000 | silence_duration: 7.000"))

    result = inspection.detect_silence_edit_segments(video, ffmpeg="ffmpeg")

    assert result["segments"] == [
        {"trim_start": 0.0, "trim_end": 5.25},
        {"trim_start": 11.75, "trim_end": 20.0},
    ]
    assert result["removed_silence_seconds"] == 6.5


def test_silence_edit_preserves_original_timing_without_audio(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video bytes")
    monkeypatch.setattr(inspection, "inspect_video_file", lambda path: {
        "duration_seconds": 8.0, "audio": []
    })
    result = inspection.detect_silence_edit_segments(video, ffmpeg="ffmpeg")
    assert result["segments"] == [{"trim_start": 0.0, "trim_end": 8.0}]
    assert result["removed_silence_seconds"] == 0.0


def test_silence_edit_preserves_timing_when_no_long_silence_is_detected(tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"video bytes")
    monkeypatch.setattr(inspection, "inspect_video_file", lambda path: {
        "duration_seconds": 8.0, "audio": [{"codec": "aac"}]
    })
    monkeypatch.setattr(inspection.subprocess, "run", lambda *args, **kwargs:
        SimpleNamespace(returncode=0, stderr=""))
    result = inspection.detect_silence_edit_segments(video, ffmpeg="ffmpeg")
    assert result["segments"] == [{"trim_start": 0.0, "trim_end": 8.0}]
    assert result["removed_silence_seconds"] == 0.0
