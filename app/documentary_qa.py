"""Independent QA for Hindi documentary MP4 renders and subtitle pixel boundaries."""
from __future__ import annotations

import json
import hashlib
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from .video_renderer import (
    OUTPUT_DIR,
    _create_subtitle_track,
    verify_publishable_mp4,
)


def audit_subtitle_pixel_bounds(
    subtitles: list[str],
    durations: list[float],
    width: int,
    height: int,
    *,
    safe_margin_ratio: float = 0.06,
    safe_vertical_margin_ratio: float = 0.04,
) -> dict:
    """Burn each exact subtitle onto black via libass and inspect rendered glyph pixels.

    This is intentionally a pixel test, not a character-count or text-width heuristic.
    A black background isolates subtitle glyphs from scene art and the SINTU watermark.
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Subtitle pixel audit requires FFmpeg.")
    if not subtitles or len(subtitles) != len(durations):
        raise ValueError("Subtitle and duration counts must match and be non-empty.")
    if (not 0 < safe_margin_ratio < 0.25
            or not 0 < safe_vertical_margin_ratio < 0.25):
        raise ValueError("Subtitle safe margin ratio is invalid.")

    minimum_x = round(width * safe_margin_ratio)
    maximum_x = width - minimum_x - 1
    minimum_y = round(height * safe_vertical_margin_ratio)
    maximum_y = height - minimum_y - 1
    cues = []
    with tempfile.TemporaryDirectory(prefix="sintu-subtitle-pixel-audit-") as temporary:
        work = Path(temporary)
        baseline_path = work / "baseline.png"
        baseline_command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r=1:d=1",
            "-frames:v", "1", str(baseline_path),
        ]
        baseline_result = subprocess.run(
            baseline_command, capture_output=True, text=True, timeout=45, check=False,
        )
        if baseline_result.returncode or not baseline_path.is_file():
            raise RuntimeError("Subtitle pixel audit could not render its black reference frame.")
        with Image.open(baseline_path) as baseline_image:
            baseline = baseline_image.convert("RGB").copy()
        for index, (subtitle, duration) in enumerate(zip(subtitles, durations), start=1):
            if not isinstance(subtitle, str) or not subtitle.strip():
                raise ValueError(f"Subtitle {index} is empty.")
            cue_work = work / f"cue-{index:02d}"
            cue_work.mkdir()
            subtitle_file, subtitle_filter = _create_subtitle_track(
                cue_work, [subtitle], [float(duration)],
                width, height, ffmpeg,
            )
            if subtitle_file is None or not subtitle_filter:
                raise RuntimeError(f"Subtitle {index} could not be prepared for pixel audit.")
            frame_path = work / f"cue-{index:02d}.png"
            command = [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r=1:d=1",
                "-vf", subtitle_filter, "-frames:v", "1", str(frame_path),
            ]
            rendered = subprocess.run(
                command, capture_output=True, text=True, timeout=45, check=False,
            )
            if rendered.returncode or not frame_path.is_file():
                raise RuntimeError(
                    f"Subtitle {index} pixel render failed: {(rendered.stderr or '')[-500:]}"
                )
            with Image.open(frame_path) as frame:
                rendered_rgb = frame.convert("RGB")
                difference = ImageChops.difference(rendered_rgb, baseline)
                gray = difference.convert("L")
                glyph_mask = gray.point(lambda value: 255 if value >= 12 else 0)
                bounds = glyph_mask.getbbox()
            if bounds is None:
                raise AssertionError(f"Subtitle {index} produced no visible glyph pixels.")
            left, top, right, bottom = bounds
            passed = (
                left >= minimum_x and right - 1 <= maximum_x
                and top >= minimum_y and bottom - 1 <= maximum_y
            )
            cues.append({
                "index": index,
                "text": subtitle,
                "pixel_bounds": [left, top, right, bottom],
                "safe_x_bounds": [minimum_x, maximum_x],
                "safe_y_bounds": [minimum_y, maximum_y],
                "passed": passed,
            })
            if not passed:
                raise AssertionError(
                    f"Subtitle {index} clips the safe pixel area: "
                    f"pixels x={left}..{right - 1}, y={top}..{bottom - 1}; "
                    f"allowed x={minimum_x}..{maximum_x}, y={minimum_y}..{maximum_y}."
                )
    return {
        "passed": all(cue["passed"] for cue in cues),
        "method": "FFmpeg libass burn on black + Pillow glyph-pixel bounding box",
        "resolution": f"{width}x{height}",
        "safe_margin_ratio": safe_margin_ratio,
        "safe_vertical_margin_ratio": safe_vertical_margin_ratio,
        "cue_count": len(cues),
        "cues": cues,
    }



def audit_audio_quality(video_path: Path) -> dict:
    """Measure final AAC loudness and true peak with FFmpeg EBU R128 analysis."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Audio quality audit requires FFmpeg.")
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", str(video_path),
         "-filter_complex", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode:
        raise RuntimeError(f"Final audio loudness analysis failed: {(result.stderr or '')[-1200:]}")
    integrated = re.search(
        r"Integrated loudness:.*?I:[ ]+(-?[0-9]+[.]?[0-9]*)[ ]+LUFS",
        result.stderr, re.S,
    )
    true_peak = re.search(
        r"True peak:.*?Peak:[ ]+(-?[0-9]+[.]?[0-9]*)[ ]+dBFS",
        result.stderr, re.S,
    )
    if not integrated or not true_peak:
        raise RuntimeError("FFmpeg did not return complete integrated-loudness and true-peak measurements.")
    integrated_lufs = float(integrated.group(1))
    true_peak_dbfs = float(true_peak.group(1))
    passed = -18.0 <= integrated_lufs <= -14.0 and true_peak_dbfs <= -1.0
    return {
        "passed": passed,
        "method": "FFmpeg EBU R128 integrated loudness and true-peak analysis",
        "integrated_lufs": integrated_lufs,
        "true_peak_dbfs": true_peak_dbfs,
        "accepted_integrated_lufs": [-18.0, -14.0],
        "maximum_true_peak_dbfs": -1.0,
    }

def audit_visual_scene_content(video_path: Path, *, minimum_color_ratio: float = 0.06) -> dict:
    """Reject black/text-only frames by measuring actual colored scene-pixel coverage."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("Visual scene audit requires FFmpeg.")
    if not 0.01 <= minimum_color_ratio <= 0.5:
        raise ValueError("Minimum visual color ratio is outside the safe range.")
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(video_path),
         "-vf", "fps=1,scale=64:64", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True, text=False, timeout=90, check=False,
    )
    frame_bytes = 64 * 64 * 3
    if result.returncode or not result.stdout or len(result.stdout) % frame_bytes:
        raise RuntimeError("Visual scene audit could not decode complete frame samples.")
    samples = []
    for offset in range(0, len(result.stdout), frame_bytes):
        frame = result.stdout[offset:offset + frame_bytes]
        colored = 0
        luminance = 0
        for pixel in range(0, frame_bytes, 3):
            red, green, blue = frame[pixel], frame[pixel + 1], frame[pixel + 2]
            luminance += (red + green + blue) / 3
            if max(red, green, blue) >= 40 and max(red, green, blue) - min(red, green, blue) >= 18:
                colored += 1
        color_ratio = colored / (64 * 64)
        mean_luminance = luminance / (64 * 64)
        samples.append({"color_pixel_ratio": round(color_ratio, 4),
                        "mean_luminance": round(mean_luminance, 2),
                        "passed": color_ratio >= minimum_color_ratio and mean_luminance >= 12})
    passed_count = sum(1 for item in samples if item["passed"])
    required = max(1, int(len(samples) * 0.85 + 0.999))
    passed = passed_count >= required
    if not passed:
        raise AssertionError(
            f"Documentary visual audit failed: {passed_count}/{len(samples)} frames contain substantial colored scene imagery; "
            "black frames, monochrome subtitle cards, and text-only visuals are not accepted."
        )
    return {"passed": True, "method": "1 fps decoded RGB sampling; colored-pixel occupancy and mean luminance",
            "sampled_frames": len(samples), "scene_frames_passed": passed_count,
            "minimum_color_pixel_ratio": minimum_color_ratio, "samples": samples}


def audit_scene_image_sequence(image_paths: list[Path]) -> dict:
    """Audit scene-image integrity, duplicate reuse and visual-style continuity signals.

    This is a deterministic image-sequence heuristic. It does not identify faces
    or prove character identity; that requires a dedicated vision/identity model.
    """
    if not isinstance(image_paths, list) or not 1 <= len(image_paths) <= 25:
        raise ValueError("Scene image QA requires 1–25 image paths.")
    records = []
    seen_hashes = {}
    duplicate_scenes = []
    for index, raw_path in enumerate(image_paths, start=1):
        path = Path(raw_path)
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Scene {index} image is missing or unsafe.")
        digest_builder = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest_builder.update(chunk)
        digest = digest_builder.hexdigest()
        if digest in seen_hashes:
            duplicate_scenes.append({"scene": index, "same_as_scene": seen_hashes[digest]})
        else:
            seen_hashes[digest] = index
        with Image.open(path) as opened:
            opened.load()
            rgb = opened.convert("RGB")
            width, height = rgb.size
            if width < 256 or height < 256:
                raise RuntimeError(f"Scene {index} image is below the minimum 256px dimension.")
            gray = rgb.convert("L").resize((9, 8))
            pixels = list(gray.getdata())
            dhash = 0
            for y in range(8):
                for x in range(8):
                    dhash = (dhash << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
            histogram = rgb.resize((128, 128)).histogram()
            total = float(sum(histogram)) or 1.0
            normalized = [value / total for value in histogram]
            stat = ImageStat.Stat(rgb)
            records.append({
                "scene": index, "sha256": digest, "size_bytes": path.stat().st_size,
                "width": width, "height": height, "aspect_ratio": round(width / height, 4),
                "dhash": dhash, "histogram": normalized,
                "mean_rgb": [round(value, 2) for value in stat.mean],
                "contrast_rgb": [round(value, 2) for value in stat.stddev],
            })
    adjacent = []
    for left, right in zip(records, records[1:]):
        hamming = (left["dhash"] ^ right["dhash"]).bit_count()
        histogram_distance = 0.5 * sum(
            abs(a - b) for a, b in zip(left["histogram"], right["histogram"])
        )
        adjacent.append({
            "from_scene": left["scene"], "to_scene": right["scene"],
            "perceptual_hash_distance": hamming,
            "color_histogram_distance": round(histogram_distance, 4),
            "near_duplicate_warning": hamming <= 2,
            "style_shift_warning": histogram_distance >= 0.72,
        })
    passed = not duplicate_scenes
    return {
        "passed": passed,
        "method": "SHA-256 integrity, image dimensions, 64-bit difference hash and normalized RGB histogram",
        "scene_count": len(records),
        "duplicate_scenes": duplicate_scenes,
        "adjacent_scene_comparisons": adjacent,
        "warnings": {
            "near_duplicate_pairs": sum(1 for item in adjacent if item["near_duplicate_warning"]),
            "large_color_style_shifts": sum(1 for item in adjacent if item["style_shift_warning"]),
        },
        "character_identity_verified": False,
        "character_identity_note": "Visual similarity heuristics do not verify face or character identity. Use a configured reference-conditioned vision workflow and human review for that acceptance gate.",
        "passed_checks": ["all scene images are readable and non-symlink files", "all scene images meet minimum dimensions", "no exact duplicate scene image files"],
    }


def _frame_motion_score(left: Image.Image, right: Image.Image) -> float:
    """Return mean per-channel pixel change after normalizing two decoded frames."""
    a = left.convert("RGB").resize((64, 64))
    b = right.convert("RGB").resize((64, 64))
    difference = ImageChops.difference(a, b)
    return round(sum(ImageStat.Stat(difference).mean) / 3.0, 4)


def audit_ai_clip_boundaries(
    video_paths: list[Path],
    transitions: list[str],
    *,
    expected_fps: int = 30,
) -> dict:
    """Decode each clip's opening/closing frames and record every scene boundary.

    Boundary distance is descriptive, not a quality score: a cut may intentionally
    join visually different scenes. A fade request is recorded for renderer
    provenance; actual perceptual smoothness requires a separate temporal model.
    """
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("AI clip boundary QA requires FFmpeg and FFprobe.")
    if not isinstance(video_paths, list) or not 1 <= len(video_paths) <= 25:
        raise ValueError("AI clip boundary QA requires 1–25 clips.")
    if len(transitions) != len(video_paths) or any(item not in {"cut", "fade"} for item in transitions):
        raise ValueError("One valid cut/fade transition is required per AI clip.")
    if not isinstance(expected_fps, int) or not 1 <= expected_fps <= 120:
        raise ValueError("Expected FPS is outside the supported range.")

    def describe_frame(frame_path: Path) -> dict:
        with Image.open(frame_path) as opened:
            opened.load()
            rgb = opened.convert("RGB")
            width, height = rgb.size
            gray = rgb.resize((9, 8)).convert("L")
            pixels = list(gray.getdata())
            dhash = 0
            for y in range(8):
                for x in range(8):
                    dhash = (dhash << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
            histogram = rgb.resize((64, 64)).histogram()
            total = float(sum(histogram)) or 1.0
            normalized = [value / total for value in histogram]
            return {
                "width": width, "height": height, "dhash": dhash,
                "histogram": normalized,
            }

    clip_records = []
    with tempfile.TemporaryDirectory(prefix="sintu-boundary-qa-") as temp:
        work = Path(temp)
        for index, raw_path in enumerate(video_paths, start=1):
            path = Path(raw_path)
            if path.is_symlink() or not path.is_file():
                raise RuntimeError(f"AI clip {index} is missing or unsafe.")
            probe = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=width,height,avg_frame_rate",
                 "-select_streams", "v:0", "-of", "json", str(path)],
                capture_output=True, text=True, timeout=30, check=False,
            )
            if probe.returncode:
                raise RuntimeError(f"AI clip {index} metadata could not be decoded.")
            try:
                metadata = json.loads(probe.stdout)
                duration = float(metadata["format"]["duration"])
                stream = metadata["streams"][0]
                width, height = int(stream["width"]), int(stream["height"])
                rate_text = stream.get("avg_frame_rate", "0/1")
                numerator, denominator = rate_text.split("/", 1)
                fps = float(numerator) / max(float(denominator), 1.0)
            except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
                raise RuntimeError(f"AI clip {index} has invalid video metadata.") from None
            if not (0 < duration <= 600 and width >= 256 and height >= 256 and fps > 0):
                raise RuntimeError(f"AI clip {index} duration, dimensions, or FPS is invalid.")
            frame_records = []
            decoded_frames: list[Image.Image] = []
            sample_positions = (
                ("opening", 0.10),
                ("motion_20_percent", duration * 0.20),
                ("motion_50_percent", duration * 0.50),
                ("motion_80_percent", duration * 0.80),
                ("closing", max(0.0, duration - 0.10)),
            )
            for label, seconds in sample_positions:
                frame_path = work / f"clip-{index:02d}-{label}.png"
                decoded = subprocess.run(
                    [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{seconds:.3f}",
                     "-i", str(path), "-frames:v", "1", "-y", str(frame_path)],
                    capture_output=True, timeout=30, check=False,
                )
                if decoded.returncode or not frame_path.is_file() or frame_path.stat().st_size == 0:
                    raise RuntimeError(f"AI clip {index} {label} frame could not be decoded.")
                frame_records.append({"position": label, **describe_frame(frame_path)})
                with Image.open(frame_path) as opened:
                    decoded_frames.append(opened.convert("RGB").copy())
            motion_scores = [
                _frame_motion_score(left, right)
                for left, right in zip(decoded_frames, decoded_frames[1:])
            ]
            motion_interval_count = sum(score >= 1.0 for score in motion_scores)
            # One isolated frame glitch can create a false positive. Require measurable
            # change across at least two of the four consecutive temporal intervals.
            motion_detected = motion_interval_count >= 2
            clip_records.append({
                "scene": index, "filename": path.name, "duration_seconds": round(duration, 3),
                "width": width, "height": height, "fps": round(fps, 3),
                "fps_matches_target": abs(fps - expected_fps) <= max(1.0, expected_fps * 0.03),
                "opening_frame": frame_records[0], "closing_frame": frame_records[-1],
                "temporal_motion_detected": motion_detected,
                "motion_interval_count": motion_interval_count,
                "motion_interval_total": len(motion_scores),
                "sampled_frame_mean_absolute_differences": motion_scores,
            })

    boundaries = []
    for index, (left, right) in enumerate(zip(clip_records, clip_records[1:]), start=1):
        a, b = left["closing_frame"], right["opening_frame"]
        histogram_distance = 0.5 * sum(abs(x - y) for x, y in zip(a["histogram"], b["histogram"]))
        boundaries.append({
            "from_scene": index, "to_scene": index + 1,
            "transition_requested": transitions[index - 1],
            "left_clip_end_decoded": True, "right_clip_start_decoded": True,
            "resolution_matches": (left["width"], left["height"]) == (right["width"], right["height"]),
            "perceptual_hash_distance": (a["dhash"] ^ b["dhash"]).bit_count(),
            "color_histogram_distance": round(histogram_distance, 4),
            "visual_smoothness": "not_measured",
        })
    return {
        "passed": all(item["fps_matches_target"] and item["temporal_motion_detected"] for item in clip_records)
                  and all(item["resolution_matches"] for item in boundaries),
        "method": "FFprobe metadata plus five FFmpeg-decoded temporal samples and frame-difference motion screening per clip",
        "clip_count": len(clip_records), "clips": clip_records,
        "scene_boundaries": boundaries,
        "temporal_motion_verified": all(item["temporal_motion_detected"] for item in clip_records),
        "temporal_smoothness_verified": False,
        "note": "Five decoded samples per clip verify measurable temporal pixel change, decodability and metadata. This is not proof of AI provenance, cinematic smoothness or semantic continuity.",
    }


def audit_rendered_transition_boundaries(
    rendered_video_path: Path,
    clip_durations: list[float],
    transitions: list[str],
    *,
    expected_fps: int = 30,
) -> dict:
    """Decode final-render frames immediately before and after each scene join."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    path = Path(rendered_video_path)
    if not ffmpeg or not ffprobe:
        raise RuntimeError("Rendered transition QA requires FFmpeg and FFprobe.")
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Rendered MP4 is missing or unsafe.")
    if not clip_durations or len(clip_durations) > 25 or len(transitions) != len(clip_durations):
        raise ValueError("Rendered transition QA requires matching clip durations and transitions.")
    if any(not isinstance(value, (int, float)) or not 0 < value <= 600 for value in clip_durations):
        raise ValueError("Clip duration evidence is invalid.")
    if any(value not in {"cut", "fade"} for value in transitions):
        raise ValueError("Transition evidence contains an unsupported value.")
    probe = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=width,height",
         "-select_streams", "v:0", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if probe.returncode:
        raise RuntimeError("Final MP4 transition metadata could not be decoded.")
    try:
        metadata = json.loads(probe.stdout)
        duration = float(metadata["format"]["duration"])
        stream = metadata["streams"][0]
        width, height = int(stream["width"]), int(stream["height"])
    except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError):
        raise RuntimeError("Final MP4 transition metadata is invalid.") from None
    expected_duration = sum(float(value) for value in clip_durations)
    if abs(duration - expected_duration) > max(1.0, expected_duration * 0.03):
        raise RuntimeError("Final MP4 duration does not match the scene clip timeline.")
    boundaries = []
    with tempfile.TemporaryDirectory(prefix="sintu-rendered-boundary-") as temp:
        work = Path(temp)
        timestamp = 0.0
        for index, (clip_duration, transition) in enumerate(zip(clip_durations[:-1], transitions[:-1]), start=1):
            timestamp += float(clip_duration)
            delta = min(0.10, float(clip_duration) / 4, float(clip_durations[index]) / 4)
            samples = []
            for label, at in (("before", timestamp - delta), ("after", timestamp + delta)):
                frame_path = work / f"join-{index:02d}-{label}.png"
                decoded = subprocess.run(
                    [ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{at:.4f}",
                     "-i", str(path), "-frames:v", "1", "-y", str(frame_path)],
                    capture_output=True, timeout=30, check=False,
                )
                if decoded.returncode or not frame_path.is_file() or frame_path.stat().st_size == 0:
                    raise RuntimeError(f"Final MP4 scene join {index} {label} frame could not be decoded.")
                with Image.open(frame_path) as opened:
                    opened.load()
                    frame = opened.convert("RGB")
                    if frame.size != (width, height):
                        raise RuntimeError(f"Final MP4 scene join {index} frame dimensions changed.")
                    gray = frame.resize((9, 8)).convert("L")
                    pixels = list(gray.getdata())
                    dhash = 0
                    for y in range(8):
                        for x in range(8):
                            dhash = (dhash << 1) | int(pixels[y * 9 + x] > pixels[y * 9 + x + 1])
                    samples.append({"position": label, "timestamp_seconds": round(at, 3),
                                    "dhash": dhash, "decoded": True})
            boundaries.append({
                "from_scene": index, "to_scene": index + 1,
                "transition_requested": transition,
                "before_frame": samples[0], "after_frame": samples[1],
                "perceptual_change_distance": (samples[0]["dhash"] ^ samples[1]["dhash"]).bit_count(),
                "frame_decode_verified": True,
                "visual_smoothness": "not_measured",
            })
    return {
        "passed": len(boundaries) == max(0, len(clip_durations) - 1),
        "method": "FFprobe final timeline validation plus FFmpeg frame decoding on both sides of every scene join",
        "rendered_video": path.name, "duration_seconds": round(duration, 3),
        "expected_scene_duration_seconds": round(expected_duration, 3),
        "resolution": f"{width}x{height}", "fps_target": expected_fps,
        "scene_boundaries": boundaries,
        "temporal_smoothness_verified": False,
        "note": "This verifies final-render join frame decodability and timeline alignment; it does not score cinematic smoothness.",
    }


def audit_final_av_synchronization(video_path: Path, *, maximum_start_offset: float = 0.10,
                                  maximum_duration_delta: float = 0.50) -> dict:
    """Probe final MP4 A/V stream starts and durations, then fully decode its audio."""
    ffprobe = shutil.which("ffprobe")
    ffmpeg = shutil.which("ffmpeg")
    path = Path(video_path)
    if not ffprobe or not ffmpeg:
        raise RuntimeError("A/V synchronization audit requires FFprobe and FFmpeg.")
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("Final MP4 is missing or unsafe.")
    result = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries",
         "stream=codec_type,codec_name,start_time,duration,sample_rate,channels",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=45, check=False,
    )
    if result.returncode:
        raise RuntimeError("Final MP4 A/V stream metadata could not be read.")
    try:
        metadata = json.loads(result.stdout)
        streams = metadata["streams"]
        video = next(item for item in streams if item.get("codec_type") == "video")
        audio = next(item for item in streams if item.get("codec_type") == "audio")
        video_start = float(video.get("start_time", 0) or 0)
        audio_start = float(audio.get("start_time", 0) or 0)
        video_duration = float(video.get("duration") or metadata["format"]["duration"])
        audio_duration = float(audio.get("duration") or 0)
        if audio_duration <= 0:
            ticks = int(audio.get("duration_ts", 0) or 0)
            numerator, denominator = (
                int(part) for part in str(audio.get("time_base", "0/1")).split("/", 1)
            )
            if ticks > 0 and numerator > 0 and denominator > 0:
                audio_duration = ticks * numerator / denominator
        if video_duration <= 0:
            ticks = int(video.get("duration_ts", 0) or 0)
            numerator, denominator = (
                int(part) for part in str(video.get("time_base", "0/1")).split("/", 1)
            )
            if ticks > 0 and numerator > 0 and denominator > 0:
                video_duration = ticks * numerator / denominator
        container_duration = float(metadata["format"]["duration"])
    except (KeyError, StopIteration, TypeError, ValueError, json.JSONDecodeError):
        raise RuntimeError("Final MP4 must contain valid video and audio stream timing metadata.") from None
    if (not all(math.isfinite(value) for value in
                (video_start, audio_start, video_duration, audio_duration, container_duration))
            or video_duration <= 0 or audio_duration <= 0 or container_duration <= 0):
        raise RuntimeError("Final MP4 contains invalid or empty A/V stream timing.")
    start_offset = abs(video_start - audio_start)
    duration_delta = abs(video_duration - audio_duration)
    decode = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "null", "-"],
        capture_output=True, text=True, timeout=180, check=False,
    )
    if decode.returncode or (decode.stderr or "").strip():
        raise RuntimeError("Final MP4 audio stream failed full-duration decode.")
    passed = start_offset <= maximum_start_offset and duration_delta <= maximum_duration_delta
    return {
        "passed": passed,
        "method": "FFprobe audio/video stream start and duration comparison plus full FFmpeg audio decode",
        "video_codec": video.get("codec_name"), "audio_codec": audio.get("codec_name"),
        "video_start_seconds": round(video_start, 4),
        "audio_start_seconds": round(audio_start, 4),
        "absolute_start_offset_seconds": round(start_offset, 4),
        "video_duration_seconds": round(video_duration, 4),
        "audio_duration_seconds": round(audio_duration, 4),
        "container_duration_seconds": round(container_duration, 4),
        "absolute_stream_duration_delta_seconds": round(duration_delta, 4),
        "maximum_start_offset_seconds": maximum_start_offset,
        "maximum_duration_delta_seconds": maximum_duration_delta,
        "audio_full_decode_verified": True,
        "note": "Stream timestamp/duration checks do not replace listening tests or phoneme-level lip-sync verification.",
    }


def audit_subtitle_timeline(subtitles: list[str], durations: list[float]) -> dict:
    """Reconstruct the renderer's sequential SRT cue timing and validate Hindi text evidence."""
    if not isinstance(subtitles, list) or not subtitles or len(subtitles) != len(durations):
        raise ValueError("Subtitle timeline requires one caption per scene and matching durations.")
    cues = []
    cursor = 0.0
    devanagari = 0
    letters = 0
    for index, (raw_text, raw_duration) in enumerate(zip(subtitles, durations), start=1):
        if not isinstance(raw_text, str) or not raw_text.strip() or len(raw_text) > 1000:
            raise ValueError(f"Subtitle cue {index} is empty or exceeds 1000 characters.")
        duration = float(raw_duration)
        if not math.isfinite(duration) or not 0 < duration <= 600:
            raise ValueError(f"Subtitle cue {index} has an invalid scene duration.")
        text_value = raw_text.strip()
        letters_in_cue = [char for char in text_value if char.isalpha()]
        devanagari_in_cue = sum(1 for char in letters_in_cue if "\u0900" <= char <= "\u097f")
        letters += len(letters_in_cue)
        devanagari += devanagari_in_cue
        cues.append({
            "scene": index, "start_seconds": round(cursor, 3),
            "end_seconds": round(cursor + duration, 3),
            "duration_seconds": round(duration, 3),
            "text_characters": len(text_value),
            "devanagari_letter_ratio": round(
                devanagari_in_cue / len(letters_in_cue), 4
            ) if letters_in_cue else None,
        })
        cursor += duration
    ratio = devanagari / letters if letters else 0.0
    return {
        "passed": len(cues) == len(durations) and all(
            cue["end_seconds"] > cue["start_seconds"] for cue in cues
        ),
        "method": "Sequential scene-duration cue reconstruction matching the renderer's SRT timing",
        "cue_count": len(cues), "timeline_duration_seconds": round(cursor, 3),
        "total_devanagari_letter_ratio": round(ratio, 4) if letters else None,
        "hindi_first_target_ratio": 0.90,
        "hindi_first_target_met": ratio >= 0.90 if letters else False,
        "cues": cues,
        "note": "Timing is verified against the render schedule; this is not OCR proof that every caption glyph appears in the final MP4.",
    }


def audit_documentary_mp4(
    video_path: Path,
    subtitles: list[str],
    durations: list[float],
    width: int,
    height: int,
) -> dict:
    """Run publish-grade MP4 checks plus an independent rendered subtitle pixel audit."""
    video_path = Path(video_path)
    media = verify_publishable_mp4(video_path)
    if media["resolution"] != f"{width}x{height}":
        raise AssertionError("Final documentary MP4 resolution differs from the requested profile.")
    subtitle_pixels = audit_subtitle_pixel_bounds(
        subtitles, durations, width, height,
    )
    audio_quality = audit_audio_quality(video_path)
    visual_scenes = audit_visual_scene_content(video_path)
    report = {
        "passed": bool(media["verified"] and subtitle_pixels["passed"] and audio_quality["passed"] and visual_scenes["passed"]),
        "video": media,
        "subtitle_pixel_audit": subtitle_pixels,
        "audio_quality": audio_quality,
        "visual_scene_audit": visual_scenes,
    }
    report_path = video_path.with_name(f"{video_path.stem}-qa.json")
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    report["report_path"] = str(report_path)
    return report