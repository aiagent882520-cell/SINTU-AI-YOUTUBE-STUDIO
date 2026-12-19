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


def test_ambient_mix_keeps_narration_level_and_applies_minus_18db_drone():
    """The generated bed must sit 18 dB below narration without auto-attenuating it."""
    import math
    import struct

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is not installed in this environment.")
    narration = "aevalsrc=0.20*sin(2*PI*440*t):s=48000:d=2"
    drone = "aevalsrc=0.20*sin(2*PI*55*t):s=48000:d=2"
    graph = (
        "[1:a]volume=0.126[amb];"
        "[0:a][amb]amix=inputs=2:duration=first:dropout_transition=2:"
        "normalize=0[mix]"
    )
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error",
         "-f", "lavfi", "-i", narration,
         "-f", "lavfi", "-i", drone,
         "-filter_complex", graph, "-map", "[mix]",
         "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"],
        capture_output=True, timeout=20, check=False,
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", errors="replace")
    assert len(result.stdout) >= 48000 * 2 * 4
    samples = struct.unpack("<" + "f" * (len(result.stdout) // 4), result.stdout[:len(result.stdout) // 4 * 4])
    rms = math.sqrt(sum(sample * sample for sample in samples) / len(samples))
    # 0.20-amplitude narration alone has RMS ~= 0.1414; the -18 dB bed
    # adds a small amount while normalize=0 preserves the narration gain.
    assert 0.139 < rms < 0.146, f"unexpected mixed RMS: {rms:.6f}"
