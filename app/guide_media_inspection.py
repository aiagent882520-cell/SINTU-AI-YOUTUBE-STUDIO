"""Safe technical inspection of owner-uploaded videos for Guide Agent.

This extracts container/stream metadata only. It does not claim semantic visual
understanding; sampled-frame vision is a separate capability.
"""
from __future__ import annotations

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
