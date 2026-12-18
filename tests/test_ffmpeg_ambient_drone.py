import shutil
import subprocess

import pytest


def test_ffmpeg_generates_soft_harmonic_ambient_drone_without_an_external_file():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is not installed in this environment.")
    source = (
        "aevalsrc=0.20*sin(2*PI*55*t)+0.10*sin(2*PI*82.41*t)"
        "+0.05*sin(2*PI*110*t):s=48000:d=3"
    )
    filters = (
        "aformat=sample_rates=48000:channel_layouts=stereo,"
        "lowpass=f=180,volume=0.126,"
        "afade=t=in:st=0:d=1,afade=t=out:st=1:d=2"
    )
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", source, "-af", filters, "-f", "null", "-"],
        capture_output=True, text=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr
