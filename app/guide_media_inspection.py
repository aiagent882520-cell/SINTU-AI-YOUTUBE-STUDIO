"""Safe technical inspection of owner-uploaded videos for Guide Agent.

This extracts container/stream metadata only. It does not claim semantic visual
understanding; sampled-frame vision is a separate capability.
"""
from __future__ import annotations

import base64
import json
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

MAX_GUIDE_VIDEO_BYTES = 256 * 1024 * 1024
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}


class GuideVideoInspectionError(ValueError):
    pass


def inspect_video_file(path: Path, *, ffprobe: str | None = None) -> dict[str, Any]:
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise GuideVideoInspectionError("Video file missing or unsafe.")
    if source.suffix.lower() not in VIDEO_EXTENSIONS:
        raise GuideVideoInspectionError("Supported video formats: MP4, MOV, MKV, WEBM, AVI.")
    size = source.stat().st_size
    if size <= 0 or size > MAX_GUIDE_VIDEO_BYTES:
        raise GuideVideoInspectionError("Video must be between 1 byte and 256 MiB.")
    executable = ffprobe or shutil.which("ffprobe")
    if not executable:
        raise GuideVideoInspectionError("FFprobe is not installed; video metadata inspection is unavailable.")
    command = [
        executable, "-v", "error", "-show_entries",
        "format=duration,format_name,size:stream=index,codec_type,codec_name,width,height,r_frame_rate,channels,sample_rate",
        "-of", "json", str(source),
    ]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise GuideVideoInspectionError("FFprobe could not inspect this video.") from None
    if result.returncode != 0:
        raise GuideVideoInspectionError("Video container or streams could not be read.")
    try:
        payload = json.loads(result.stdout)
        streams = payload.get("streams", [])
        fmt = payload.get("format", {})
        duration = float(fmt.get("duration", 0))
    except (TypeError, ValueError, json.JSONDecodeError):
        raise GuideVideoInspectionError("FFprobe returned invalid video metadata.") from None
    if not math.isfinite(duration) or duration <= 0 or not streams:
        raise GuideVideoInspectionError("No valid video duration or media streams were found.")
    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    if not video_streams:
        raise GuideVideoInspectionError("The uploaded file has no video stream.")
    video = video_streams[0]
    return {
        "filename": source.name,
        "size_bytes": size,
        "duration_seconds": round(duration, 3),
        "container": str(fmt.get("format_name", "unknown"))[:120],
        "video": {
            "codec": str(video.get("codec_name", "unknown"))[:40],
            "width": int(video.get("width", 0) or 0),
            "height": int(video.get("height", 0) or 0),
            "frame_rate": str(video.get("r_frame_rate", "unknown"))[:30],
        },
        "audio": [
            {
                "codec": str(stream.get("codec_name", "unknown"))[:40],
                "channels": int(stream.get("channels", 0) or 0),
                "sample_rate": str(stream.get("sample_rate", ""))[:20],
            }
            for stream in audio_streams[:4]
        ],
        "stream_count": len(streams),
        "analysis_scope": "technical-metadata-only",
        "visual_content_reviewed": False,
    }



def extract_contact_sheet(path: Path, *, ffmpeg: str | None = None) -> dict[str, Any]:
    """Create a small six-frame JPEG contact sheet for an owner-facing preview."""
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise GuideVideoInspectionError("Video file missing or unsafe.")
    if source.suffix.lower() not in VIDEO_EXTENSIONS:
        raise GuideVideoInspectionError("Unsupported video extension.")
    executable = ffmpeg or shutil.which("ffmpeg")
    if not executable:
        raise GuideVideoInspectionError("FFmpeg is not installed; frame preview is unavailable.")
    metadata = inspect_video_file(source)
    duration = metadata["duration_seconds"]
    interval = max(duration / 6.0, 0.1)
    fps = 1.0 / interval
    command = [
        executable, "-hide_banner", "-loglevel", "error", "-i", str(source),
        "-vf", f"fps={fps:.8f},scale=320:180:force_original_aspect_ratio=decrease,"
               "pad=320:180:(ow-iw)/2:(oh-ih)/2,tile=3x2",
        "-frames:v", "1", "-q:v", "7", "-f", "image2pipe", "-vcodec", "mjpeg", "pipe:1",
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=45, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise GuideVideoInspectionError("FFmpeg could not create a frame preview.") from None
    if result.returncode != 0 or not result.stdout.startswith(b"\\xff\\xd8") or len(result.stdout) > 2 * 1024 * 1024:
        raise GuideVideoInspectionError("Could not extract a valid contact sheet from this video.")
    timestamps = [round(min(duration, duration * (index + 0.5) / 6), 2) for index in range(6)]
    return {
        "mime_type": "image/jpeg",
        "image_base64": base64.b64encode(result.stdout).decode("ascii"),
        "frame_timestamps_seconds": timestamps,
        "frame_count": 6,
        "analysis_scope": "visual-preview-for-owner-only",
        "ai_visual_understanding": False,
    }
