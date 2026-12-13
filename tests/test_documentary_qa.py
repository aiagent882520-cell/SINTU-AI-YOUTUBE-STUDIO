"""Pixel-level regression tests for Hindi documentary subtitle rendering."""
import shutil
import subprocess

import pytest

from app.documentary_qa import audit_audio_quality, audit_subtitle_pixel_bounds, audit_visual_scene_content
from app.video_renderer import _ffmpeg_supports_subtitles


def test_hindi_subtitles_stay_inside_rendered_pixel_safe_area():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not _ffmpeg_supports_subtitles(ffmpeg):
        pytest.skip("FFmpeg libass subtitle filter is unavailable.")

    report = audit_subtitle_pixel_bounds(
        [
            "कुंभलगढ़: अरावली पर लगभग 36 किलोमीटर लंबी दीवार।",
            "इतिहास, स्थापत्य और लोककथाओं को प्रमाणों से अलग पहचानें।",
        ],
        [4.0, 4.0],
        720,
        1280,
    )

    assert report["passed"] is True
    assert report["cue_count"] == 2
    assert all(cue["pixel_bounds"][0] >= cue["safe_x_bounds"][0] for cue in report["cues"])
    assert all(cue["pixel_bounds"][2] - 1 <= cue["safe_x_bounds"][1] for cue in report["cues"])
    assert all(cue["pixel_bounds"][1] >= cue["safe_y_bounds"][0] for cue in report["cues"])
    assert all(cue["pixel_bounds"][3] - 1 <= cue["safe_y_bounds"][1] for cue in report["cues"])



def test_audio_quality_audit_measures_integrated_loudness_and_true_peak(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is unavailable.")
    output = tmp_path / "audio-quality.mp4"
    rendered = subprocess.run(
        [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "color=c=navy:s=160x284:r=24:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-shortest",
            str(output),
        ],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    report = audit_audio_quality(output)
    assert report["passed"] is True
    assert -18.0 <= report["integrated_lufs"] <= -14.0
    assert report["true_peak_dbfs"] <= -1.0


def test_subtitle_pixel_audit_rejects_vertical_clipping():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not _ffmpeg_supports_subtitles(ffmpeg):
        pytest.skip("FFmpeg libass subtitle filter is unavailable.")

    long_subtitle = "इतिहास " * 130
    with pytest.raises(AssertionError, match="safe pixel area"):
        audit_subtitle_pixel_bounds([long_subtitle], [4.0], 720, 1280)


def test_subtitle_pixel_audit_rejects_empty_cue():
    with pytest.raises(ValueError, match="empty"):
        audit_subtitle_pixel_bounds([""], [4.0], 720, 1280)


def test_visual_scene_audit_accepts_full_frame_color_scene_art(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is unavailable.")
    output = tmp_path / "color-scene.mp4"
    rendered = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "color=c=navy:s=160x284:r=24:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output)],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    report = audit_visual_scene_content(output)
    assert report["passed"] is True
    assert report["scene_frames_passed"] == report["sampled_frames"]


def test_visual_scene_audit_rejects_black_text_card(tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is unavailable.")
    output = tmp_path / "black-text-card.mp4"
    rendered = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "color=c=black:s=160x284:r=24:d=3", "-vf",
         "drawbox=x=40:y=120:w=80:h=20:color=white:t=fill", "-c:v", "libx264",
         "-pix_fmt", "yuv420p", str(output)],
        capture_output=True, text=True, timeout=45, check=False,
    )
    assert rendered.returncode == 0, rendered.stderr
    with pytest.raises(AssertionError, match="black frames.*text-only visuals"):
        audit_visual_scene_content(output)

def test_frame_motion_score_detects_static_and_changing_frames():
    from PIL import Image
    from app.documentary_qa import _frame_motion_score

    still = Image.new("RGB", (96, 96), (30, 30, 30))
    assert _frame_motion_score(still, still.copy()) == 0.0

    changed = Image.new("RGB", (96, 96), (220, 220, 220))
    assert _frame_motion_score(still, changed) > 1.0


def test_ai_clip_audit_requires_temporal_motion_not_only_valid_metadata():
    import inspect
    from app import documentary_qa

    source = inspect.getsource(documentary_qa.audit_ai_clip_boundaries)
    assert "motion_20_percent" in source
    assert "motion_50_percent" in source
    assert "motion_80_percent" in source
    assert 'item["temporal_motion_detected"]' in source

def _make_test_clip(path, source):
    import shutil
    import subprocess
    if not shutil.which("ffmpeg"):
        import pytest
        pytest.skip("FFmpeg is unavailable.")
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", source, "-t", "2",
         "-an", "-c:v", "mpeg4", "-pix_fmt", "yuv420p", "-y", str(path)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert path.is_file() and path.stat().st_size > 0


def test_ai_clip_boundary_audit_rejects_real_static_video_file(tmp_path):
    import shutil
    import pytest
    from app.documentary_qa import audit_ai_clip_boundaries

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are required.")
    clip = tmp_path / "static.mp4"
    _make_test_clip(clip, "color=c=black:s=320x320:r=30:d=2")

    report = audit_ai_clip_boundaries([clip], ["cut"], expected_fps=30)

    assert report["clip_count"] == 1
    assert report["temporal_motion_verified"] is False
    assert report["clips"][0]["temporal_motion_detected"] is False
    assert report["passed"] is False


def test_ai_clip_boundary_audit_accepts_real_moving_video_file(tmp_path):
    import shutil
    import pytest
    from app.documentary_qa import audit_ai_clip_boundaries

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg and FFprobe are required.")
    clip = tmp_path / "moving.mp4"
    _make_test_clip(clip, "testsrc2=size=320x320:rate=30:duration=2")

    report = audit_ai_clip_boundaries([clip], ["cut"], expected_fps=30)

    assert report["clip_count"] == 1
    assert report["temporal_motion_verified"] is True
    assert report["clips"][0]["temporal_motion_detected"] is True
    assert report["passed"] is True

def test_motion_screen_requires_multiple_temporal_intervals():
    import inspect
    from app import documentary_qa

    source = inspect.getsource(documentary_qa.audit_ai_clip_boundaries)
    assert "motion_interval_count >= 2" in source
    assert '"motion_interval_total": len(motion_scores)' in source
