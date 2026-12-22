"""Real FFmpeg multi-scene integration smoke test.

This test invokes the installed FFmpeg/FFprobe binaries (not mocks), renders two
short scenes with a video crossfade and narration-track crossfade, then asks the
production verifier to decode and validate the resulting MP4.
"""
import shutil
import subprocess

import pytest

from app.render_verifier import verify_render


FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="FFmpeg and FFprobe are required for the real render integration test")
def test_real_two_scene_ffmpeg_render_and_full_ffprobe_decode(tmp_path):
    output = tmp_path / "sintu-two-scene-smoke.mp4"
    command = [
        FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=0x24364b:s=320x180:r=25:d=2",
        "-f", "lavfi", "-i", "color=c=0x80543b:s=320x180:r=25:d=2",
        "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=2",
        "-filter_complex",
        "[0:v]settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p[v0];"
        "[1:v]settb=AVTB,setpts=PTS-STARTPTS,format=yuv420p[v1];"
        "[v0][v1]xfade=transition=fade:duration=0.25:offset=1.75,format=yuv420p[v];"
        "[2:a][3:a]acrossfade=d=0.25:c1=tri:c2=tri[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28",
        "-pix_fmt", "yuv420p", "-r", "25",
        "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart", str(output),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=120, check=False)
    assert completed.returncode == 0, (
        "Real two-scene FFmpeg render failed: " + (completed.stderr or completed.stdout)[-2500:]
    )
    assert output.is_file() and output.stat().st_size > 1024

    result = verify_render(
        output,
        expected_duration=3.75,
        resolution=(320, 180),
        audio_expected=True,
        tolerance_s=0.35,
    )
    assert result["verified"], result.get("failure_reason")
    assert result["video_codec"] == "h264"
    assert result["audio_codec"] == "aac"
    assert result["decode_ok"] is True
    assert result["resolution"] == [320, 180]


@pytest.mark.skipif(not FFMPEG or not FFPROBE, reason="FFmpeg and FFprobe are required for the real render integration test")
def test_real_verifier_rejects_corrupt_mp4(tmp_path):
    corrupt = tmp_path / "corrupt.mp4"
    corrupt.write_bytes(b"this is not an mp4")
    result = verify_render(corrupt, audio_expected=True)
    assert result["verified"] is False
    assert result["failure_reason"]
