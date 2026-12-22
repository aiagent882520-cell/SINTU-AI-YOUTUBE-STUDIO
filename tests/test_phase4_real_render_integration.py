"""Real FFmpeg integration test for the Phase 4 project render endpoint.

This test creates temporary, valid MP3/JPEG/SRT scene assets, invokes the real
FastAPI render route without mocking FFmpeg, and verifies the resulting MP4.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from PIL import Image

from app import phase1_studio, phase2_studio


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


def test_subtitle_filter_path_uses_ffmpeg_filter_escaping_without_nested_quotes(tmp_path):
    subtitle = tmp_path / "captions with spaces.srt"
    escaped = phase2_studio._escape_subtitle_filter_path(subtitle)
    expression = f"subtitles={escaped}:force_style='FontName=Noto Sans Devanagari,FontSize=24'"
    assert escaped == str(subtitle.resolve())
    assert "filename='" not in expression
    assert expression.startswith("subtitles=/")




@pytest.mark.skipif(not FFMPEG, reason="FFmpeg is required to validate SRT demuxing")
def test_timeline_srt_uses_real_newlines_and_is_accepted_by_ffmpeg(tmp_path):
    generated = phase2_studio._build_timeline_srt(
        [
            {"dialogue_or_narration": "पहला दृश्य।"},
            {"dialogue_or_narration": "दूसरा दृश्य।"},
        ],
        [1.2, 1.2],
        ["cut"],
    )
    assert "\\n" not in generated
    assert generated == (
        "1\n00:00:00,000 --> 00:00:01,200\nपहला दृश्य।\n\n"
        "2\n00:00:01,200 --> 00:00:02,400\nदूसरा दृश्य।\n"
    )
    subtitle = tmp_path / "captions.srt"
    subtitle.write_text(generated, encoding="utf-8", newline="\n")
    parsed = subprocess.run(
        [
            FFPROBE,
            "-v", "error",
            "-show_entries", "stream=codec_name",
            "-of", "default=nw=1:nk=1",
            "-f", "srt",
            str(subtitle),
        ],
        capture_output=True, text=True, timeout=15, check=False,
    )
    assert parsed.returncode == 0, (
        f"FFprobe rejected generated SRT: {parsed.stderr}; "
        f"srt_repr={subtitle.read_text(encoding='utf-8', errors='replace')!r}"
    )
    assert parsed.stdout.strip() == "subrip", (
        f"Expected FFprobe codec 'subrip', got {parsed.stdout!r}; "
        f"stderr={parsed.stderr!r}"
    )


@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="FFmpeg and FFprobe are required")
def test_phase4_project_endpoint_renders_and_decodes_real_mp4(monkeypatch, tmp_path):
    # Fail early with a clear skip if this FFmpeg build lacks the required encoders.
    capabilities = subprocess.run(
        [FFMPEG, "-hide_banner", "-encoders"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    if "libx264" not in capabilities.stdout or "libmp3lame" not in capabilities.stdout:
        pytest.skip("FFmpeg build lacks libx264 or libmp3lame")

    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    app = FastAPI()
    app.include_router(phase1_studio.router)
    app.include_router(phase2_studio.router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user = {"username": request.headers.get("x-test-user", "render-owner")}
        return await call_next(request)

    client = TestClient(app)
    phase1_studio.ensure_schema()
    project_id = "b" * 32
    output = {
        "research_outline": [],
        "script": "यह वास्तविक FFmpeg integration test है।",
        "scenes": [
            {"scene": 1, "duration_seconds": 1.25, "purpose": "पहला दृश्य",
             "visual_description": "पहला परीक्षण दृश्य", "image_prompt": "A cinematic test scene",
             "visual_prompt": "A cinematic test scene",
             "dialogue_or_narration": "पहला दृश्य।"},
            {"scene": 2, "duration_seconds": 1.25, "purpose": "दूसरा दृश्य",
             "visual_description": "दूसरा परीक्षण दृश्य", "image_prompt": "Another cinematic test scene",
             "visual_prompt": "Another cinematic test scene",
             "dialogue_or_narration": "दूसरा दृश्य।"},
        ],
        "character_bible": [],
        "storyboard_prompts": [],
        "camera_direction": [],
        "seo": {},
    }
    with phase1_studio._connect() as conn:
        conn.execute(
            "INSERT INTO phase1_projects(id,owner_username,topic,video_format,language,tone,mode,output_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (project_id, "render-owner", "Phase 4 real render integration", "documentary",
             "hindi", "serious", "CREATE", json.dumps(output, ensure_ascii=False), "now", "now"),
        )

    audio_dir = tmp_path / "audio"
    image_dir = tmp_path / "images"
    video_dir = tmp_path / "videos"
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", video_dir)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", image_dir)
    audio_dir.mkdir(parents=True)
    image_dir.mkdir(parents=True)
    phase2_studio.ensure_schema()

    for scene in (1, 2):
        audio = audio_dir / f"real-scene-{scene}.mp3"
        generated = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", f"sine=frequency={440 + scene * 110}:duration=1.25",
             "-codec:a", "libmp3lame", "-q:a", "5", str(audio)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        assert generated.returncode == 0, generated.stderr
        image = image_dir / f"real-scene-{scene}.jpg"
        Image.new("RGB", (640, 360), (25 * scene, 40, 90)).save(image, format="JPEG")
        phase2_studio._save_asset(
            "render-owner", project_id, scene, "audio", audio,
            {"duration_seconds": 1.25},
        )
        phase2_studio._save_asset("render-owner", project_id, scene, "image", image, {})

    subtitle = audio_dir / "real-captions.srt"
    subtitle.write_text(
        "1\n00:00:00,000 --> 00:00:01,200\nपहला दृश्य\n\n"
        "2\n00:00:01,200 --> 00:00:02,400\nदूसरा दृश्य\n",
        encoding="utf-8",
    )
    phase2_studio._save_asset(
        "render-owner", project_id, 0, "subtitle", subtitle, {"format": "SRT"},
    )

    response = client.post(
        f"/api/phase2/projects/{project_id}/render",
        json={"aspect": "landscape"},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["renderer"] == "FFmpeg"
    assert result["audio_stream_verified"] is True
    assert result["width"] == 1280 and result["height"] == 720
    assert result["size_bytes"] > 1000
    with phase2_studio._connect() as conn:
        row = conn.execute(
            "SELECT metadata_json FROM phase2_assets WHERE id=? AND owner_username=?",
            (result["asset_id"], "render-owner"),
        ).fetchone()
    assert row is not None
    verification = json.loads(row["metadata_json"])["ffprobe_verification"]
    assert verification["verified"] is True, verification
    assert verification["decode_ok"] is True, verification
    assert verification["video_codec"] == "h264", verification
    assert verification["audio_codec"] == "aac", verification
    assert client.get(result["url"]).status_code == 200
    assert client.get(result["url"], headers={"x-test-user": "not-owner"}).status_code == 404
