"""Strict local audio assembly and QA for Owner-approved SINTU productions."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from . import render_process
from .sound_effects import generate_scene_sound_effects


class AudioMixUnavailable(RuntimeError):
    """A required local media tool is unavailable."""


class AudioMixFailed(Exception):
    """Audio assembly or its independent verification failed."""


def _probe_audio(path: Path, ffprobe: str) -> dict:
    if path.is_symlink() or not path.is_file() or path.stat().st_size < 44:
        raise AudioMixFailed("Audio input is missing, empty, or not a safe regular file.")
    try:
        result = render_process.run_render_process(
            [ffprobe, "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,sample_rate,channels",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise AudioMixFailed("FFprobe audio inspection failed or timed out.") from None
    if result.returncode != 0:
        raise AudioMixFailed("FFprobe could not decode an audio input.")
    try:
        metadata = json.loads(result.stdout)
        duration = float(metadata["format"]["duration"])
        audio = next(stream for stream in metadata["streams"] if stream.get("codec_type") == "audio")
    except (ValueError, KeyError, TypeError, StopIteration, json.JSONDecodeError):
        raise AudioMixFailed("Audio input metadata is incomplete or invalid.") from None
    if not math.isfinite(duration) or duration <= 0:
        raise AudioMixFailed("Audio input duration must be finite and positive.")
    return {"duration_seconds": duration, **audio}


def mix_local_production_audio(
    voice_path: Path,
    music_path: Path,
    scene_prompts: list[str],
    seconds_per_scene: int,
    output_path: Path,
    *,
    voice_provider: str,
    music_volume: float = 0.16,
    sound_effects_volume: float = 0.18,
) -> dict:
    """Mix verified narration, free procedural score and original scene cues to 48 kHz stereo WAV."""
    if voice_provider != "Piper TTS":
        raise AudioMixFailed("Final production mix accepts only a previously verified local Piper TTS narration.")
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise AudioMixUnavailable("Local FFmpeg and FFprobe are required for final audio mix QA.")
    if not isinstance(scene_prompts, list) or not 1 <= len(scene_prompts) <= 25:
        raise ValueError("Audio timeline requires 1–25 scene prompts.")
    if not isinstance(seconds_per_scene, int) or not 2 <= seconds_per_scene <= 12:
        raise ValueError("Scene duration must be 2–12 seconds.")
    for value, label in ((music_volume, "music"), (sound_effects_volume, "sound effects")):
        if not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError(f"{label} volume must be between 0 and 1.")
    if any(not isinstance(scene, str) or not scene.strip() or len(scene) > 3000 for scene in scene_prompts):
        raise ValueError("Each audio scene description must contain 1–3000 characters.")

    voice_path, music_path, output_path = Path(voice_path), Path(music_path), Path(output_path)
    if voice_path.suffix.lower() != ".wav" or music_path.suffix.lower() != ".wav":
        raise AudioMixFailed("Local production narration and procedural score must be WAV files.")
    voice_info = _probe_audio(voice_path, ffprobe)
    _probe_audio(music_path, ffprobe)
    duration = len(scene_prompts) * seconds_per_scene
    if voice_info["duration_seconds"] > duration + 0.25:
        raise AudioMixFailed(
            f"Narration ({voice_info['duration_seconds']:.2f}s) exceeds the visual timeline ({duration}s); "
            "extend scene timing or shorten the narration instead of truncating speech."
        )
    if music_volume <= 0:
        raise ValueError("A background score is required for the production mix.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.is_symlink() or output_path.exists():
        raise AudioMixFailed("Refusing to overwrite an existing or symlinked audio output.")
    with tempfile.TemporaryDirectory(prefix="sintu-audio-mix-") as temporary:
        sfx_path = Path(temporary) / "scene-sound-effects.wav"
        sfx_result = (
            generate_scene_sound_effects(
                scene_prompts, [seconds_per_scene] * len(scene_prompts),
                sfx_path, volume=1.0,
            )
            if sound_effects_volume > 0 else None
        )
        command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                   "-i", str(voice_path), "-stream_loop", "-1", "-i", str(music_path)]
        filters = [
            f"[0:a]aresample=48000,apad,atrim=duration={duration}[voice]",
            f"[1:a]aresample=48000,volume={music_volume},afade=t=in:st=0:d=1.5,"
            f"afade=t=out:st={max(0, duration - 2)}:d=2,atrim=duration={duration}[music]",
        ]
        labels = ["[voice]", "[music]"]
        if sfx_result:
            command += ["-i", str(sfx_path)]
            filters.append(f"[2:a]aresample=48000,volume={sound_effects_volume},"
                           f"apad,atrim=duration={duration}[sfx]")
            labels.append("[sfx]")
        filters.append("".join(labels) +
                       f"amix=inputs={len(labels)}:duration=longest:dropout_transition=2,"
                       f"apad,atrim=duration={duration},"
                       "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=summary[aout]")
        command += [
            "-filter_complex", ";".join(filters), "-map", "[aout]",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
            "-t", f"{duration:.3f}", str(output_path),
        ]
        try:
            completed = render_process.run_render_process(
                command, capture_output=True, text=True, timeout=max(90, duration * 8), check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            output_path.unlink(missing_ok=True)
            raise AudioMixFailed("FFmpeg audio mix could not complete within its safety timeout.") from None
        if completed.returncode != 0 or not output_path.is_file():
            output_path.unlink(missing_ok=True)
            detail = (completed.stderr or "FFmpeg audio mix failed")[-800:]
            raise AudioMixFailed(detail)

    try:
        mixed_info = _probe_audio(output_path, ffprobe)
        if (mixed_info.get("codec_name") != "pcm_s16le"
                or str(mixed_info.get("sample_rate")) != "48000"
                or int(mixed_info.get("channels", 0)) != 2
                or abs(mixed_info["duration_seconds"] - duration) > 0.25):
            raise AudioMixFailed("Final mix failed PCM/48 kHz/stereo/duration verification.")
        try:
            loudness = render_process.run_render_process(
                [ffmpeg, "-hide_banner", "-nostats", "-i", str(output_path),
                 "-af", "loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json",
                 "-f", "null", "-"],
                capture_output=True, text=True, timeout=max(90, duration * 8), check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise AudioMixFailed("Independent EBU R128 loudness/true-peak analysis timed out.") from None
        if loudness.returncode != 0:
            raise AudioMixFailed("Independent EBU R128 loudness/true-peak analysis failed.")
        report_text = loudness.stderr or ""
        input_index = report_text.find('"input_i"')
        report_start = report_text.rfind("{", 0, input_index) if input_index >= 0 else -1
        report_end = report_text.find("}", input_index) + 1 if input_index >= 0 else 0
        if report_start < 0 or report_end <= report_start:
            raise AudioMixFailed("FFmpeg did not return machine-readable loudness measurements.")
        try:
            measured = json.loads(report_text[report_start:report_end])
            integrated_lufs = float(measured["input_i"])
            true_peak_dbtp = float(measured["input_tp"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise AudioMixFailed("FFmpeg EBU R128 report contains invalid loudness measurements.") from None
        if (not math.isfinite(integrated_lufs) or not math.isfinite(true_peak_dbtp)
                or not -18.0 <= integrated_lufs <= -14.0 or true_peak_dbtp > -1.0):
            raise AudioMixFailed(
                f"Audio loudness outside acceptance range: {integrated_lufs:.2f} LUFS, "
                f"{true_peak_dbtp:.2f} dBTP (target -16 LUFS / -1.5 dBTP)."
            )
    except Exception:
        output_path.unlink(missing_ok=True)
        raise
    return {
        "audio_mix_id": output_path.stem,
        "filename": output_path.name,
        "duration_seconds": round(mixed_info["duration_seconds"], 3),
        "sample_rate": 48000,
        "channels": 2,
        "codec": "PCM s16le WAV",
        "loudness_target": "-16 LUFS, -1.5 dBTP",\n        "measured_integrated_lufs": round(integrated_lufs, 2),\n        "measured_true_peak_dbtp": round(true_peak_dbtp, 2),
        "narration_provider": "Local Piper TTS",
        "music_provider": "SINTU Procedural Composer (local, original; not AI music)",
        "sound_effects_provider": "SINTU Procedural Sound Effects (local, original)",
        "sound_effect_cue_count": sfx_result["cue_count"] if sfx_result else 0,
        "verified": True,
    }
