"""Phase 2: zero-cost Hindi voice, subtitles, documentary images and FFmpeg film jobs.

The one-click full documentary path requires real Cloudflare FLUX images. Legacy
manual/standalone workflows may still use licensed Commons or procedural fallbacks.
"""
from __future__ import annotations

import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
from threading import Lock, local
from types import SimpleNamespace
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import shlex
import shutil
import tempfile
import uuid
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import phase1_studio, durable_render_queue, chunk_auto_editor
from .render_verifier import verify_render
from . import comfyui_client, image_generator, video_generator

router = APIRouter(prefix="/api/phase2", tags=["Phase 2 Visuals Voice Audio"])
logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
AUDIO_DIR = DATA_DIR / "generated_audio" / "phase2"
IMAGE_DIR = DATA_DIR / "generated_images" / "phase2"
VIDEO_DIR = DATA_DIR / "videos"
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_UPLOAD_IMAGE_BYTES = 15 * 1024 * 1024
MAX_SCENES = 80
_RENDER_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sintu-render")
_RENDER_JOBS: dict[str, dict] = {}
_RENDER_JOBS_LOCK = Lock()
_RENDER_LOCAL = local()


def _persist_auto_film_job(job_id: str) -> None:
    with _RENDER_JOBS_LOCK:
        snapshot = dict(_RENDER_JOBS.get(job_id) or {})
    if snapshot and isinstance(snapshot.get("payload"), dict):
        durable_render_queue.save_auto_film_job(snapshot)



def _check_auto_film_cancelled(job_id: str | None = None) -> None:
    active_job_id = job_id or getattr(_RENDER_LOCAL, "job_id", None)
    if not active_job_id:
        return
    with _RENDER_JOBS_LOCK:
        job = _RENDER_JOBS.get(active_job_id)
        if job and job.get("cancel_requested"):
            raise HTTPException(status_code=409, detail="Owner ने Auto Film job cancel किया।")


def _job_progress_step(message: str) -> None:
    job_id = getattr(_RENDER_LOCAL, "job_id", None)
    if not job_id:
        return
    _check_auto_film_cancelled(job_id)
    completed = int(getattr(_RENDER_LOCAL, "completed", 0)) + 1
    total = max(1, int(getattr(_RENDER_LOCAL, "total", 1)))
    _RENDER_LOCAL.completed = completed
    base = int(getattr(_RENDER_LOCAL, "progress_base", 25))
    span = int(getattr(_RENDER_LOCAL, "progress_span", 30))
    with _RENDER_JOBS_LOCK:
        job = _RENDER_JOBS.get(job_id)
        if job:
            job["progress"] = min(base + span, base + int(span * completed / total))
            job["message"] = message
    _persist_auto_film_job(job_id)


VOICE_MAP = {
    "pratham": "hi-IN-MadhurNeural",
    "male": "hi-IN-MadhurNeural",
    "priyamvada": "hi-IN-SwaraNeural",
    "female": "hi-IN-SwaraNeural",
}


def _db_path() -> Path:
    """Resolve the shared database path at request time, matching Phase 1 configuration."""
    base = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base / "sintu_studio.db"


def _connect():
    """Open the shared studio database without requiring Phase 1 tables or projects."""
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS phase2_assets (
                id TEXT PRIMARY KEY,
                owner_username TEXT NOT NULL,
                project_id TEXT NOT NULL,
                scene_number INTEGER NOT NULL,
                asset_type TEXT NOT NULL,
                path TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_phase2_assets_owner_project ON phase2_assets(owner_username, project_id, created_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS phase2_flow_workspace (project_id TEXT NOT NULL, owner_username TEXT NOT NULL, workspace_json TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(project_id, owner_username))""")


def _owner(request: Request) -> str:
    return str((getattr(request.state, "user", None) or {}).get("username") or "local")[:120]


def _project(project_id: str, request: Request) -> dict:
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="गलत Phase 1 project ID.")
    try:
        project = phase1_studio.get_project(project_id, request)
    except HTTPException:
        raise
    if not project.get("output") or not isinstance(project["output"].get("scenes"), list):
        raise HTTPException(status_code=409, detail="इस Phase 1 प्रोजेक्ट में scenes नहीं हैं। पहले Phase 1 में CREATE करें।")
    # Backward compatibility: normalize legacy projects created before character-bible validation.
    project["output"]["character_bible"] = phase1_studio.normalize_character_bible(
        project["output"].get("character_bible")
    )
    return project


class VoiceRequest(BaseModel):
    voice: str = Field(default="pratham", min_length=3, max_length=20)
    rate: str = Field(default="+0%", pattern=r"^[+-](?:[0-9]|[1-9][0-9]|100)%$")

class AutoProduceRequest(BaseModel):
    voice: str = Field(default="pratham", min_length=3, max_length=20)
    visual_style: str = Field(default="2d", pattern=r"^(2d|3d)$")
    rate: str = Field(default="+0%", pattern=r"^[+-](?:[0-9]|[1-9][0-9]|100)%$")
    aspect: str = Field(default="portrait", pattern=r"^(portrait|landscape|square)$")


def _ensure_documentary_visual_style(prompt: str, visual_style: str) -> str:
    required = "hand-crafted 2D cinematic documentary film illustration" if visual_style == "2d" else "photorealistic 3D CGI documentary render"
    value = str(prompt or "").strip()
    if required.casefold() not in value.casefold():
        value = (value.rstrip(" .") + ". " if value else "") + required + "."
    return value


def _watermark_filter(text: str = "SINTU AI", position: str = "bottom_right", opacity: float = 0.75) -> str:
    positions = {"top_left": ("24", "24"), "top_right": ("w-text_w-24", "24"),
                 "bottom_left": ("24", "h-text_h-24"), "bottom_right": ("w-text_w-24", "h-text_h-24")}
    x, y = positions.get(position, positions["bottom_right"])
    safe = str(text or "SINTU AI")[:60]
    for old, new in (("\\", "\\\\"), ("'", "\\'"), (":", "\\:"), ("%", "\\%"), (",", "\\,")):
        safe = safe.replace(old, new)
    alpha = min(1.0, max(0.1, float(opacity)))
    return f"drawtext=text='{safe}':fontcolor=white@{alpha:.3f}:fontsize=h/28:box=1:boxcolor=black@0.28:boxborderw=10:x={x}:y={y}"


class RenderVideoRequest(BaseModel):
    aspect: str = Field(default="landscape", pattern=r"^(portrait|landscape|square)$")
    video_format: str | None = Field(default=None, pattern=r"^(short|long|documentary|film|series)$")
    visual_style: str | None = Field(default=None, pattern=r"^(2d|3d)$")
    voice: str | None = Field(default=None, pattern=r"^(pratham|priyamvada)$")
    camera_moves: list[str] = Field(default_factory=list, max_length=80)
    engine_mode: str = Field(default="phone", pattern=r"^(phone|self_hosted_gpu|pro_api)$")
    watermark_text: str = Field(default="SINTU AI", max_length=60)
    watermark_position: str = Field(default="bottom_right", pattern=r"^(top_left|top_right|bottom_left|bottom_right)$")
    watermark_opacity: float = Field(default=0.75, ge=0.1, le=1.0)
    watermark_logo_data: str = Field(default="", max_length=7_000_000)
    # Ordered editor manifest; scene numbers always refer to original Phase 1 scene IDs.
    scene_edits: list[dict] = Field(default_factory=list, max_length=80)


class CoDirectorRequest(BaseModel):
    scene_number: int = Field(ge=1, le=80)
    prompt: str = Field(default="", max_length=5000)
    camera: str = Field(default="Static", max_length=40)
    instruction: str = Field(default="Improve this documentary scene and suggest a camera shot.", max_length=1200)


class FrameGenerationRequest(BaseModel):
    frame_type: str = Field(pattern=r"^(start|end)$")
    provider: str = Field(default="cloudflare_flux", pattern=r"^(cloudflare_flux|comfyui|veo)$")
    prompt: str = Field(min_length=5, max_length=4000)
    aspect: str = Field(default="landscape", pattern=r"^(portrait|landscape|square)$")


class FlowWorkspaceRequest(BaseModel):
    workspace: dict = Field(default_factory=dict)

class FlowAudioUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=180)
    audio_data: str = Field(min_length=1, max_length=28_000_000)

class FlowVideoUploadRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=180)
    video_data: str = Field(min_length=1, max_length=140_000_000)

class FrameUploadRequest(BaseModel):
    frame_type: str = Field(pattern=r"^(start|end)$")
    image_data: str = Field(min_length=100, max_length=22_000_000)


class ScenePromptUpdateRequest(BaseModel):
    scene_number: int = Field(ge=1, le=80)
    prompt: str = Field(min_length=5, max_length=5000)
    narration_devanagari: str | None = Field(default=None, max_length=4000)


class AutoFilmRequest(BaseModel):
    topic: str = Field(min_length=3, max_length=4000)
    video_format: str = Field(default="documentary", pattern=r"^(short|long|documentary|film|series)$")
    target_duration_minutes: int = Field(default=5, ge=1, le=180)
    language: str = Field(default="hindi", pattern=r"^(hindi|english)$")
    tone: str = Field(default="documentary", min_length=2, max_length=80)
    provider: str = Field(default="auto", pattern=r"^(auto|local|gemini|groq)$")
    visual_style: str = Field(default="2d", pattern=r"^(2d|3d)$")
    voice: str = Field(default="pratham", pattern=r"^(pratham|priyamvada)$")
    rate: str = Field(default="+0%", pattern=r"^[+-](?:[0-9]|[1-9][0-9]|100)%$")
    aspect: str = Field(default="landscape", pattern=r"^(landscape|portrait)$")
    watermark_text: str = Field(default="SINTU AI", max_length=60)
    watermark_position: str = Field(default="bottom_right", pattern=r"^(top_left|top_right|bottom_left|bottom_right)$")
    watermark_opacity: float = Field(default=0.75, ge=0.1, le=1.0)
    watermark_logo_data: str = Field(default="", max_length=7_000_000)


def _tts_provider_label() -> str:
    return "Piper local (offline)" if os.getenv("SINTU_TTS_ENGINE", "edge").strip().lower() == "piper" else "Microsoft Edge TTS online"


def _tts_model_label() -> str:
    return "Piper Hindi medium (Pratham/Priyamvada)" if os.getenv("SINTU_TTS_ENGINE", "edge").strip().lower() == "piper" else "Microsoft Neural Hindi"


def _subtitle_timing_label() -> str:
    if os.getenv("SINTU_TTS_ENGINE", "edge").strip().lower() == "piper":
        return "Scene-level captions timed to each MP3's actual FFprobe duration; Piper does not emit word boundaries."
    return "Edge TTS WordBoundary timestamps with actual MP3 duration"


def _audio_duration_seconds(path: Path, boundary_duration: float | None = None) -> tuple[float, str]:
    """Use encoded MP3 duration, or Edge WordBoundary span; never planned scene time."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=12, check=False,
        )
        if result.returncode == 0:
            duration = float(result.stdout.strip())
            if 0 < duration <= 3600:
                return round(duration, 3), "ffprobe_mp3_duration"
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    if boundary_duration is not None and 0 < boundary_duration <= 3600:
        return round(boundary_duration, 3), "edge_tts_word_boundary_span"
    raise HTTPException(
        status_code=503,
        detail="MP3 की वास्तविक duration नहीं पढ़ी जा सकी। FFprobe या TTS word timestamps उपलब्ध कराएँ; planned duration से गलत SRT नहीं बनाया गया।",
    )


def _build_audio_synced_srt(prepared: list[dict], max_words: int = 7) -> str:
    """Build SRT cues from word boundaries, or scene text over actual MP3 duration."""
    entries = []
    timeline = 0.0
    for item in prepared:
        duration = float(item["duration_seconds"])
        boundaries = item.get("word_boundaries") or []
        if boundaries:
            for offset in range(0, len(boundaries), max_words):
                group = boundaries[offset:offset + max_words]
                caption = " ".join(str(word.get("text", "")).strip() for word in group).strip()
                if not caption:
                    continue
                local_start = min(max(0.0, float(group[0]["start_seconds"])), duration)
                local_end = min(max(local_start + 0.08, float(group[-1]["end_seconds"])), duration)
                entries.append(
                    f"{len(entries) + 1}\n{_srt_timestamp(timeline + local_start)} --> "
                    f"{_srt_timestamp(timeline + local_end)}\n{caption}"
                )
        else:
            caption = str(item.get("text", "")).strip()
            if caption:
                entries.append(
                    f"{len(entries) + 1}\n{_srt_timestamp(timeline)} --> "
                    f"{_srt_timestamp(timeline + duration)}\n{caption}"
                )
        timeline += duration
    if not entries:
        raise ValueError("Edge TTS से कोई subtitle text या WordBoundary नहीं मिला।")
    return "\n\n".join(entries) + "\n"


def _auto_scene_visual_prompt(project: dict, index: int) -> str:
    scene = project["output"]["scenes"][index - 1]
    prompts = project["output"].get("storyboard_prompts", [])
    number = scene.get("scene", index)
    record = next((item for item in prompts if isinstance(item, dict)
                   and str(item.get("scene")) == str(number)), {})
    subject = str(scene.get("image_prompt") or scene.get("visual_prompt") or record.get("prompt") or scene.get("visual_description") or "").strip()
    if not subject:
        subject = str(scene.get("dialogue_or_narration") or scene.get("narration") or "").strip()
    if not subject:
        raise ValueError(f"Scene {index} का visual subject उपलब्ध नहीं है।")
    return (subject + " Documentary visual, scene-specific composition, historically grounded "
            "details where relevant, no text, no subtitles, no logo, no watermark.")[:3000]


def _future_paid_auto_image(prompt: str, width: int, height: int) -> tuple[bytes, str] | None:
    """Paid image API is opt-in only; disabling zero-cost mode alone never enables billing."""
    if os.getenv("SINTU_ZERO_COST_MODE", "true").strip().lower() != "false":
        return None
    if os.getenv("ENABLE_PAID_MEDIA_GENERATION", "false").strip().lower() != "true":
        return None
    if not os.getenv("OPENAI_API_KEY") or not os.getenv("MEDIA_GENERATION_TOKEN"):
        return None
    from .policy import paid_upgrades_allowed
    if not paid_upgrades_allowed():
        return None
    try:
        from openai import OpenAI
        client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=120.0, max_retries=1)
        response = client.images.generate(
            model=os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1"),
            prompt=prompt, size="1024x1536" if height > width else "1536x1024",
            quality="medium", output_format="png",
        )
        import base64
        encoded = response.data[0].b64_json
        if not encoded:
            return None
        return base64.b64decode(encoded, validate=True), os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-1")
    except Exception:
        # An unavailable/failed optional paid provider is never allowed to leave a scene blank.
        return None



def _cloudflare_workers_ai_image(prompt: str) -> tuple[bytes, str] | None:
    """Call Cloudflare FLUX.1 schnell only when both credentials are configured."""
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not api_token:
        return None
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,128}", account_id):
        return None
    endpoint = (
        "https://api.cloudflare.com/client/v4/accounts/"
        + account_id
        + "/ai/run/@cf/black-forest-labs/flux-1-schnell"
    )
    body = json.dumps({"prompt": prompt[:2048], "steps": 4}).encode("utf-8")
    req = urllib.request.Request(
        endpoint, data=body, method="POST",
        headers={"Authorization": "Bearer " + api_token,
                 "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            payload = json.loads(response.read(30 * 1024 * 1024).decode("utf-8"))
        encoded = (payload.get("result") or {}).get("image")
        if payload.get("success") is not True or not isinstance(encoded, str) or not encoded:
            return None
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) < 128 or len(raw) > 20 * 1024 * 1024:
            return None
        return raw, "@cf/black-forest-labs/flux-1-schnell"
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError,
            ValueError, TypeError, KeyError, json.JSONDecodeError):
        return None


def _generate_auto_scene_image(project: dict, index: int, request: Request,
                               aspect: str, audio_duration: float, visual_style: str = "2d") -> dict:
    prompt = _auto_scene_visual_prompt(project, index)
    width, height = {
        "portrait": (768, 1360), "landscape": (1360, 768), "square": (1024, 1024),
    }[aspect]
    raw = None
    provenance = None
    provider = None
    source = None
    notice = None

    prompt = _ensure_documentary_visual_style(prompt, visual_style)
    style_suffix = ("hand-crafted 2D cinematic documentary film illustration, dramatic lighting, rich architectural detail, 16:9, dramatic lighting, rich depth, 16:9 widescreen, no text, no watermark, no logos" if visual_style == "2d" else "photorealistic 3D CGI documentary render, Unreal Engine 5 cinematic lighting, aerial perspective, dramatic lighting, rich depth, 16:9 widescreen, no text, no watermark, no logos")
    cloudflare_prompt = (prompt[:1500].rstrip() + " " + style_suffix + ", no random close-up faces, no unrelated monks, no text, no watermark, no logos")
    if not os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip() or not os.getenv("CLOUDFLARE_API_TOKEN", "").strip():
        raise HTTPException(status_code=503, detail="Cloudflare FLUX सेट नहीं है। .env में CLOUDFLARE_ACCOUNT_ID और CLOUDFLARE_API_TOKEN दोनों भरें; फिर worker restart करें। Auto mode में Wikimedia/Procedural fallback नहीं होगा।")
    cloudflare = _cloudflare_workers_ai_image(cloudflare_prompt)
    if cloudflare is None:
        raise HTTPException(status_code=502, detail="Cloudflare FLUX image generation असफल हुई (API/quota/network/invalid response)। कोई Wikimedia/Procedural fallback नहीं किया गया। Cloudflare dashboard में Workers AI quota और token permissions जाँचें।")
    raw, model = cloudflare
    provider = "Cloudflare Workers AI (Flux Schnell)"
    source = "cloudflare_workers_ai_flux_schnell"
    notice = "असली AI image Cloudflare Workers AI FLUX.1 schnell से बनी।"

    image_id, image, path = image_generator._save_generated_image(raw)
    metadata = {
        "image_id": image_id, "provider": provider, "source": source,
        "prompt": prompt, "visual_style": visual_style, "scene": index, "aspect": aspect,
        "width": image.width, "height": image.height, "format": "JPEG",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "auto_produced": True, "audio_duration_seconds": audio_duration,
        "ai_generated_by_sintu": source in {"openai_image_api", "cloudflare_workers_ai_flux_schnell"},
        "notice": notice,
    }
    if provenance is not None:
        metadata["license_provenance"] = provenance
    try:
        image_generator._write_image_sidecar(path, metadata)
        asset_id = _save_asset(_owner(request), project["id"], index, "image", path, metadata)
    except Exception:
        path.unlink(missing_ok=True)
        path.with_suffix(".source.json").unlink(missing_ok=True)
        raise
    return {
        "scene": index, "asset_id": asset_id,
        "url": f"/api/phase2/assets/{asset_id}",
        "download_url": f"/api/phase2/assets/{asset_id}?download=1",
        "provider": provider, "source": source,
        "width": image.width, "height": image.height,
        "audio_duration_seconds": audio_duration,
        "license_provenance": provenance,
        "ai_generated_by_sintu": metadata["ai_generated_by_sintu"],
        "notice": notice,
    }


def _srt_timestamp(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, ms = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def build_scene_srt(scenes: list[dict]) -> str:
    """Legacy scene-duration formatter; generated Phase 2 voice flows use Edge WordBoundary SRT."""
    entries = []
    cursor = 0.0
    for index, scene in enumerate(scenes, 1):
        text = str(scene.get("dialogue_or_narration") or scene.get("narration") or "").strip()
        if not text:
            continue
        duration = scene.get("duration_seconds", 8)
        try:
            duration = max(2.0, min(600.0, float(duration)))
        except (TypeError, ValueError):
            duration = 8.0
        entries.append(f"{len(entries) + 1}\n{_srt_timestamp(cursor)} --> {_srt_timestamp(cursor + duration)}\n{text}")
        cursor += duration
    if not entries:
        raise ValueError("किसी भी scene में dialogue_or_narration नहीं मिला।")
    return "\n\n".join(entries) + "\n"


def _build_timeline_srt(scenes: list[dict], durations: list[float], transitions: list[str]) -> str:
    """Build subtitle cues on the same overlap-aware timeline as the FFmpeg transition graph."""
    if not scenes or len(scenes) != len(durations):
        raise ValueError("Subtitle scenes and rendered durations must match.")
    if len(transitions) != max(0, len(scenes) - 1):
        raise ValueError("Subtitle transitions must match the timeline boundaries.")
    entries = []
    cursor = 0.0
    for index, (scene, duration) in enumerate(zip(scenes, durations), 1):
        text = str(scene.get("dialogue_or_narration") or scene.get("narration") or "").strip()
        try:
            span = float(duration)
        except (TypeError, ValueError):
            raise ValueError("Subtitle duration must be numeric.") from None
        if not math.isfinite(span) or span <= 0:
            raise ValueError("Subtitle duration must be finite and positive.")
        if text:
            entries.append(
                f"{len(entries) + 1}\n{_srt_timestamp(cursor)} --> {_srt_timestamp(cursor + span)}\n{text}"
            )
        cursor += span
        if index <= len(transitions):
            mode = transitions[index - 1]
            overlap = {"cut": 0.0, "crossfade": 0.6, "fade_black": 0.5}.get(mode)
            if overlap is None:
                raise ValueError("Unsupported subtitle transition.")
            cursor -= min(overlap, max(0.0, span - 0.1))
    if not entries:
        raise ValueError("किसी भी scene में dialogue_or_narration नहीं मिला।")
    return "\n\n".join(entries) + "\n"


def _safe_store(path: Path, base: Path):
    resolved = path.resolve()
    if path.is_symlink() or not resolved.is_relative_to(base.resolve()) or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Media file नहीं मिली।")
    return resolved


def _save_asset(owner: str, project_id: str, scene_number: int, asset_type: str, path: Path, metadata: dict) -> str:
    # Direct helper calls (including background/test flows) may bypass the HTTP routes
    # that normally initialize Phase 2. Make asset persistence self-initializing.
    ensure_schema()
    asset_id = uuid.uuid4().hex
    with _connect() as conn:
        conn.execute(
            "INSERT INTO phase2_assets(id,owner_username,project_id,scene_number,asset_type,path,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (asset_id, owner, project_id, scene_number, asset_type, str(path), json.dumps(metadata, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
        )
    return asset_id


def _scene_text(scene: dict, require_devanagari: bool = False) -> str:
    text = str(scene.get("dialogue_or_narration") or scene.get("narration") or "").strip()
    if not text or len(text) > 4000:
        raise HTTPException(status_code=422, detail="हर scene का dialogue 1 से 4000 characters का होना चाहिए।")
    if require_devanagari and re.search(r"[A-Za-z]", text):
        raise HTTPException(status_code=422, detail="Hindi TTS सुरक्षा: Roman Hinglish/English अक्षर मिले। Pratham/Priyामvada को भेजने से पहले Phase 1 में narration को देवनागरी हिंदी में सुधारें।")
    return text


def _generate_piper_mp3(text: str, voice: str, rate: str, output: Path) -> tuple[int, list[dict]]:
    """Use native Termux Piper CLI (Bionic); its output is float32 raw PCM at 22050 Hz."""
    import shutil
    alias = "priyamvada" if voice == "hi-IN-SwaraNeural" else "pratham"
    model = Path.home() / ".sintu" / "voices" / "hindi" / f"hi_IN-{alias}-medium.onnx"
    private_piper = Path.home() / ".sintu" / "bin" / "piper"
    executable = os.getenv("PIPER_EXECUTABLE") or (str(private_piper) if private_piper.is_file() else shutil.which("piper"))
    if not executable:
        raise HTTPException(status_code=503, detail="Native Termux Piper missing. Run scripts/setup_piper_hindi_termux.sh.")
    if not model.is_file() or not Path(str(model) + ".json").is_file():
        raise HTTPException(status_code=503, detail="Piper Hindi model missing. Run scripts/setup_piper_hindi_termux.sh.")
    raw = output.with_suffix(".piper.raw")
    env = dict(os.environ)
    prefix = os.getenv("PREFIX", "")
    private_root = Path.home() / ".sintu" / "piper-native"
    private_lib = next(iter(private_root.glob("**/libonnxruntime.so")), None)
    private_lib = private_lib.parent if private_lib else None
    library_paths = ([str(private_lib)] if private_lib and private_lib.is_dir() else [])
    if prefix:
        library_paths.append(prefix + "/lib")
    if library_paths:
        env["LD_LIBRARY_PATH"] = ":".join(library_paths + [env.get("LD_LIBRARY_PATH", "")])
        espeak_data = Path(prefix) / "share" / "espeak-ng-data"
        if espeak_data.is_dir():
            env["ESPEAK_DATA_PATH"] = str(espeak_data)
    env["PIPER_VOICE_PATH"] = str(model.parent)
    try:
        subprocess.run([executable, "-m", model.stem, "-f", str(raw)],
                       input=text + "\n", text=True, capture_output=True,
                       timeout=180, check=True, env=env)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", "22050",
                        "-ac", "1", "-i", str(raw), "-codec:a", "libmp3lame",
                        "-q:a", "3", str(output)], capture_output=True, timeout=90, check=True)
        size = output.stat().st_size
        if size < 128:
            raise ValueError("empty Piper audio")
        return size, []
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        output.unlink(missing_ok=True)
        detail = str(exc).strip().replace("\\n", " ")[:180]
        raise HTTPException(status_code=503, detail="Local Piper Hindi failed: " + type(exc).__name__ + (": " + detail if detail else "")) from None
    finally:
        raw.unlink(missing_ok=True)


def _generate_local_voice_fallback(
    text: str, voice: str, rate: str, output: Path, edge_error: str,
    piper_failure: Exception | None = None,
) -> tuple[int, list[dict]]:
    """Use matching Hindi Piper first; eSpeak NG is a disclosed Pratham-only fallback."""
    piper_error = ""
    if piper_failure is None:
        try:
            result = _generate_piper_mp3(text, voice, rate, output)
            _RENDER_LOCAL.voice_fallback_notice = "Edge TTS असफल हुआ; matching Hindi Piper voice से offline narration बनाई गई।"
            return result
        except (HTTPException, FileNotFoundError, OSError) as exc:
            piper_failure = exc

    if piper_failure is not None:
        detail = piper_failure.detail if isinstance(piper_failure, HTTPException) else str(piper_failure)
        piper_error = f"{type(piper_failure).__name__}: {str(detail).strip()[:180]}"
        output.unlink(missing_ok=True)
        logger.warning("Piper Hindi unavailable for %s; evaluating speaker-safe fallback: %s", voice, piper_error)

    if voice != VOICE_MAP["pratham"]:
        raise HTTPException(
            status_code=503,
            detail=(
                "Edge TTS और Priyamvada के matching Piper model दोनों असफल/अनुपलब्ध हैं। "
                "Priyamvada के लिए speaker बदलना सुरक्षित नहीं होगा; eSpeak की male voice से replace नहीं किया गया। "
                f"Edge: {edge_error[:160]} · Piper: {piper_error[:160]}"
            ),
        ) from None

    executable = shutil.which("espeak-ng") or shutil.which("espeak")
    if not executable:
        raise HTTPException(
            status_code=502,
            detail=f"Edge TTS और Piper असफल हुए; Pratham के लिए eSpeak NG भी उपलब्ध नहीं है। Edge: {edge_error[:160]} · Piper: {piper_error[:120]}",
        ) from None
    wav = output.with_suffix(".espeak.wav")
    try:
        probe = subprocess.run([executable, "--voices=hi"], capture_output=True, text=True, timeout=10, check=False)
        if probe.returncode != 0 or not any(line.split() and line.split()[1].lower() == "hi" for line in probe.stdout.splitlines()[1:]):
            raise ValueError("Hindi voice pack missing")
        subprocess.run([executable, "-v", "hi", "-s", "135", "-w", str(wav), "--stdin"],
                       input=text + "\n", text=True, capture_output=True, timeout=180, check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav), "-codec:a", "libmp3lame", "-q:a", "3", str(output)],
                       capture_output=True, timeout=90, check=True)
        if not output.is_file() or output.stat().st_size < 128:
            raise ValueError("empty eSpeak MP3")
        _RENDER_LOCAL.voice_fallback_notice = (
            "Edge TTS असफल हुआ और Piper binary/model उपलब्ध नहीं है; Pratham के लिए eSpeak NG की "
            "synthetic Hindi male voice उपयोग हुई। यह Pratham neural voice नहीं है; publishing से पहले audio सुनकर जाँचें।"
        )
        logger.warning("Pratham voice used disclosed eSpeak NG fallback after Edge/Piper failure. Edge: %s · Piper: %s",
                       edge_error[:160], piper_error[:160])
        return output.stat().st_size, []
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=503, detail=f"Edge TTS, Piper और eSpeak NG fallback असफल: {type(exc).__name__}.") from None
    finally:
        wav.unlink(missing_ok=True)


def _generate_edge_mp3_with_boundaries(text: str, voice: str, rate: str, output: Path) -> tuple[int, list[dict]]:
    """Stream Edge TTS MP3 and WordBoundary events together for accurate subtitle timing."""
    if os.getenv("SINTU_TTS_ENGINE", "edge").strip().lower() == "piper":
        try:
            return _generate_piper_mp3(text, voice, rate, output)
        except (HTTPException, FileNotFoundError, OSError) as exc:
            logger.warning("Configured Piper Hindi engine failed (%s); using speaker-safe local fallback: %s",
                           type(exc).__name__, str(exc)[:180])
            return _generate_local_voice_fallback(
                text, voice, rate, output, "Edge TTS bypassed by explicit Piper engine selection",
                piper_failure=exc,
            )
    try:
        import edge_tts
    except ImportError as exc:
        logger.warning("Edge TTS package unavailable on this runtime (%s): %s", type(exc).__name__, str(exc)[:180])
        return _generate_local_voice_fallback(text, voice, rate, output, "edge_tts module missing")

    boundaries = []
    last_error = None

    async def run():
        communicate = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
        with output.open("wb") as stream:
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio":
                    data = chunk.get("data", b"")
                    if data:
                        stream.write(data)
                elif chunk.get("type") == "WordBoundary":
                    # Edge timestamps use 100-nanosecond ticks relative to this MP3.
                    start = max(0.0, float(chunk.get("offset", 0)) / 10_000_000)
                    span = max(0.0, float(chunk.get("duration", 0)) / 10_000_000)
                    word = str(chunk.get("text", "")).strip()
                    if word:
                        boundaries.append({
                            "text": word, "start_seconds": start,
                            "end_seconds": start + max(span, 0.08),
                        })

    # Mobile networks can reset Edge's websocket. Retry with bounded exponential
    # backoff and log each sanitized failure before choosing a local fallback.
    import time
    for attempt in range(1, 4):
        boundaries.clear()
        output.unlink(missing_ok=True)
        try:
            asyncio.run(asyncio.wait_for(run(), timeout=90))
            last_error = None
            break
        except Exception as exc:
            last_error = exc
            output.unlink(missing_ok=True)
            reason = " ".join(str(exc).split())[:240] or type(exc).__name__
            logger.warning("Edge TTS attempt %s/3 failed (%s): %s", attempt, type(exc).__name__, reason)
            if attempt < 3:
                time.sleep(2 ** (attempt - 1))

    if last_error is not None:
        reason = " ".join(str(last_error).split())[:240] or type(last_error).__name__
        logger.error("Edge TTS exhausted retries; starting speaker-safe fallback (%s): %s",
                     type(last_error).__name__, reason)
        return _generate_local_voice_fallback(text, voice, rate, output, reason)

    try:
        size = output.stat().st_size
        with output.open("rb") as stream:
            header = stream.read(4)
    except OSError:
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail="Edge TTS ने MP3 file नहीं बनाई। Storage की जगह और अनुमति जाँचें।") from None
    if size < 44 or size > MAX_AUDIO_BYTES or not (header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0)):
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail="Edge TTS की MP3 file जाँच में असफल हुई। दोबारा प्रयास करें।")
    return size, boundaries


def _generate_edge_mp3(text: str, voice: str, rate: str, output: Path):
    """Backward-compatible MP3 helper; timing-aware routes use WordBoundary."""
    return _generate_edge_mp3_with_boundaries(text, voice, rate, output)[0]



# Standalone media assets use a reserved project key; ownership is still enforced
# on every read/write and the sentinel is never exposed as a Phase 1 project.
STANDALONE_PROJECT_ID = "0" * 32


class StandaloneVoiceRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str = Field(default="pratham", min_length=3, max_length=20)
    rate: str = Field(default="+0%", pattern=r"^[+-](?:[0-9]|[1-9][0-9]|100)%$")
    duration_seconds: float = Field(default=8.0, ge=2.0, le=600.0)


class StandaloneImageRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=3000)
    aspect: str = Field(default="portrait", pattern=r"^(portrait|landscape|square)$")


def _standalone_image_asset(raw: bytes, request: Request, metadata: dict):
    ensure_schema()
    try:
        image_id, image, path = image_generator._save_generated_image(raw)
        metadata = {
            **metadata, "image_id": image_id, "width": image.width,
            "height": image.height, "format": "JPEG",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "ai_generated_by_sintu": False,
        }
        image_generator._write_image_sidecar(path, metadata)
        asset_id = _save_asset(_owner(request), STANDALONE_PROJECT_ID, 0, "image", path, metadata)
    except image_generator.ImageGenerationFailed as exc:
        raise HTTPException(status_code=415, detail=f"Image मान्य नहीं है: {exc}") from None
    except OSError:
        raise HTTPException(status_code=503, detail="Image सुरक्षित नहीं हो सकी। Storage की जगह और अनुमति जाँचें।") from None
    return {
        "asset_id": asset_id, "url": f"/api/phase2/assets/{asset_id}",
        "download_url": f"/api/phase2/assets/{asset_id}?download=1",
        "provider": metadata.get("provider"), "width": image.width, "height": image.height,
        "ai_generated_by_sintu": metadata.get("ai_generated_by_sintu", False),
        "notice": metadata.get("notice", "Image सुरक्षित हो गई।"),
    }


@router.post("/standalone/voice")
def create_standalone_voice(payload: StandaloneVoiceRequest, request: Request):
    """Create standalone Hindi voice MP3 and MP3-duration-synchronized SRT."""
    ensure_schema()
    key = payload.voice.strip().casefold()
    if key not in VOICE_MAP:
        raise HTTPException(status_code=400, detail="केवल Pratham (पुरुष) या Priyamvada (महिला) चुनें।")
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    audio_path = AUDIO_DIR / f"{uuid.uuid4().hex}.mp3"
    try:
        size, boundaries = _generate_edge_mp3_with_boundaries(
            payload.text.strip(), VOICE_MAP[key], payload.rate, audio_path
        )
        boundary_duration = max((word["end_seconds"] for word in boundaries), default=None)
        duration, duration_method = _audio_duration_seconds(audio_path, boundary_duration)
        prepared = [{
            "scene": 1, "text": payload.text.strip(), "duration_seconds": duration,
            "duration_method": duration_method, "word_boundaries": boundaries,
        }]
        srt_text = _build_audio_synced_srt(prepared)
    except HTTPException:
        audio_path.unlink(missing_ok=True)
        raise
    except (OSError, ValueError):
        audio_path.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail="Hindi Voice/SRT तैयार नहीं हो पाया। Text और storage जाँचें।") from None
    voice_alias = "Pratham" if key in {"pratham", "male"} else "Priyamvada"
    audio_metadata = {
        "voice_alias": voice_alias, "voice_id": VOICE_MAP[key],
        "provider": _tts_provider_label(), "model": _tts_model_label(),
        "size_bytes": size, "rate": payload.rate, "standalone": True,
        "duration_seconds": duration, "duration_method": duration_method,
        "word_boundary_count": len(boundaries),
    }
    audio_id = _save_asset(_owner(request), STANDALONE_PROJECT_ID, 1, "audio", audio_path, audio_metadata)
    srt_path = AUDIO_DIR / f"{uuid.uuid4().hex}.srt"
    srt_path.write_text(srt_text, encoding="utf-8")
    subtitle_id = _save_asset(_owner(request), STANDALONE_PROJECT_ID, 0, "subtitle", srt_path, {
        "format": "SRT", "timing": _subtitle_timing_label(),
        "provider": "SINTU local subtitle formatter", "standalone": True,
    })
    return {
        "voice": key, "voice_alias": voice_alias, "voice_id": VOICE_MAP[key],
        "provider": _tts_provider_label(),
        "audio": [{"scene": 1, "asset_id": audio_id,
            "url": f"/api/phase2/assets/{audio_id}",
            "download_url": f"/api/phase2/assets/{audio_id}?download=1", **audio_metadata}],
        "subtitle": {"asset_id": subtitle_id, "url": f"/api/phase2/assets/{subtitle_id}",
            "download_url": f"/api/phase2/assets/{subtitle_id}?download=1",
            "timing": _subtitle_timing_label()},
        "notice": ("Piper local offline voice तैयार है। SRT captions वास्तविक MP3 duration से timed हैं।" if os.getenv("SINTU_TTS_ENGINE", "edge").strip().lower() == "piper" else "Edge TTS ऑनलाइन है। SRT वास्तविक MP3 duration और WordBoundary timestamps से synchronized है।"),
    }



@router.post("/standalone/images/upload")
async def upload_standalone_image(request: Request):
    """Save a user-provided image without requiring a Phase 1 scene."""
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="केवल JPG, PNG या WEBP image upload करें।")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="Image 15 MB से छोटी होनी चाहिए।")
        except ValueError:
            raise HTTPException(status_code=400, detail="Upload size header गलत है।") from None
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_UPLOAD_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image 15 MB से छोटी होनी चाहिए।")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="Upload खाली है।")
    return _standalone_image_asset(raw, request, {
        "provider": "User-uploaded image", "source": "manual_upload",
        "standalone": True, "notice": "आपकी image सुरक्षित हुई; इसे SINTU ने AI-generate नहीं किया।",
    })


@router.post("/standalone/images/{provider}")
def generate_standalone_image(provider: str, payload: StandaloneImageRequest, request: Request):
    """Generate a Wikimedia documentary photo or offline procedural illustration."""
    if provider not in {"wikimedia", "procedural"}:
        raise HTTPException(status_code=400, detail="Image विकल्प Manual Upload, Wikimedia या Procedural में से चुनें।")
    prompt = payload.prompt.strip()
    width, height = {
        "portrait": (768, 1360), "landscape": (1360, 768), "square": (1024, 1024),
    }[payload.aspect]
    provenance = None
    try:
        if provider == "wikimedia":
            raw, provenance = image_generator.fetch_documentary_image(prompt)
            provider_label = "Wikimedia Commons (licensed real photograph)"
            notice = "यह Wikimedia Commons की वास्तविक फोटो है, AI-generated image नहीं। License और attribution देखें।"
        else:
            raw = image_generator.generate_procedural_scene_bytes(prompt, width, height)
            provider_label = "SINTU Procedural Art (offline)"
            notice = "यह offline procedural illustration है, generative-AI image नहीं।"
    except image_generator.CommonsImageUnavailable as exc:
        raise HTTPException(status_code=503, detail=f"Wikimedia से image नहीं मिली: {exc}") from None
    except (ValueError, OSError, image_generator.ImageGenerationFailed) as exc:
        raise HTTPException(status_code=502, detail=f"Image नहीं बन पाई: {exc}") from None
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Image provider में समस्या ({type(exc).__name__})। दोबारा प्रयास करें।") from None
    metadata = {
        "provider": provider_label, "source": provider,
        "prompt": prompt, "aspect": payload.aspect, "standalone": True,
        "notice": notice,
    }
    if provenance is not None:
        metadata["license_provenance"] = provenance
    return _standalone_image_asset(raw, request, metadata)



@router.get("/projects")
def projects(request: Request):
    return phase1_studio.list_projects(request)


@router.get("/projects/{project_id}")
def load_project(project_id: str, request: Request):
    project = _project(project_id, request)
    return {
        "id": project["id"], "topic": project["topic"], "language": project["language"],
        "visual_style": project["output"].get("visual_style", "2d"),
        "research": project["output"].get("research", {}),
        "script": project["output"].get("script", ""),
        "scenes": project["output"]["scenes"],
        "character_bible": project["output"].get("character_bible", []),
        "storyboard_prompts": project["output"].get("storyboard_prompts", []),
        "voice": {"pratham": "hi-IN-MadhurNeural", "priyamvada": "hi-IN-SwaraNeural"},
    }


@router.post("/projects/{project_id}/voice")
def create_project_voice(project_id: str, payload: VoiceRequest, request: Request):
    ensure_schema()
    project = _project(project_id, request)
    key = payload.voice.strip().casefold()
    if key not in VOICE_MAP:
        raise HTTPException(status_code=400, detail="Voice Pratham (male) या Priyamvada (female) चुनें।")
    voice_id = VOICE_MAP[key]
    scenes = project["output"]["scenes"]
    if not scenes or len(scenes) > MAX_SCENES:
        raise HTTPException(status_code=400, detail=f"Scenes की संख्या 1 से {MAX_SCENES} होनी चाहिए।")
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    generated = []
    try:
        for index, scene in enumerate(scenes, 1):
            _check_auto_film_cancelled()
            text = _scene_text(scene, require_devanagari=(project.get("language") == "hindi"))
            audio_path = AUDIO_DIR / f"{uuid.uuid4().hex}.mp3"
            size, boundaries = _generate_edge_mp3_with_boundaries(text, voice_id, payload.rate, audio_path)
            boundary_duration = max((word["end_seconds"] for word in boundaries), default=None)
            duration, duration_method = _audio_duration_seconds(audio_path, boundary_duration)
            generated.append({
                "scene": index, "path": audio_path, "text": text,
                "duration_seconds": duration, "duration_method": duration_method,
                "word_boundaries": boundaries, "size_bytes": size,
            })
            _job_progress_step(f"Hindi voice Scene {index}/{len(scenes)} तैयार।")
    except Exception as exc:
        for item in generated:
            item["path"].unlink(missing_ok=True)
        if "audio_path" in locals():
            audio_path.unlink(missing_ok=True)
        if isinstance(exc, HTTPException):
            raise HTTPException(status_code=exc.status_code, detail=f"Scene {locals().get('index', '?')} audio: {exc.detail}") from None
        reason = str(exc).strip().replace("\\n", " ")[:240] or type(exc).__name__
        raise HTTPException(status_code=502, detail=f"Scene {locals().get('index', '?')} audio generation failed ({type(exc).__name__}): {reason}") from None

    owner = _owner(request)
    audio_assets = []
    for item in generated:
        metadata = {
            "voice_alias": "Pratham" if key in {"pratham", "male"} else "Priyamvada",
            "voice_id": voice_id, "provider": _tts_provider_label(),
            "model": _tts_model_label(), "scene": item["scene"],
            "size_bytes": item["size_bytes"], "rate": payload.rate,
            "duration_seconds": item["duration_seconds"],
            "duration_method": item["duration_method"],
            "word_boundary_count": len(item["word_boundaries"]),
        }
        asset_id = _save_asset(owner, project_id, item["scene"], "audio", item["path"], metadata)
        audio_assets.append({
            "scene": item["scene"], "asset_id": asset_id,
            "url": f"/api/phase2/assets/{asset_id}",
            "download_url": f"/api/phase2/assets/{asset_id}?download=1", **metadata,
        })

    srt_path = AUDIO_DIR / f"{uuid.uuid4().hex}.srt"
    srt_path.write_text(_build_audio_synced_srt(generated), encoding="utf-8")
    srt_id = _save_asset(owner, project_id, 0, "subtitle", srt_path, {
        "format": "SRT", "timing": _subtitle_timing_label(),
        "provider": "SINTU local subtitle formatter",
    })
    return {"project_id": project_id, "voice": key, "voice_id": voice_id,
        "provider": _tts_provider_label(), "audio": audio_assets,
        "subtitle": {"asset_id": srt_id, "url": f"/api/phase2/assets/{srt_id}",
            "download_url": f"/api/phase2/assets/{srt_id}?download=1",
            "timing": _subtitle_timing_label()},
        "notice": ("Hindi MP3 और SRT तैयार हैं। Piper local voice offline चला; SRT वास्तविक MP3 duration से timed है।" if os.getenv("SINTU_TTS_ENGINE", "edge").strip().lower() == "piper" else "Hindi MP3 और SRT तैयार हैं। SRT Edge TTS WordBoundary timestamps और वास्तविक MP3 duration से synchronized है।")}


@router.post("/projects/{project_id}/auto-produce")
def auto_produce_project(project_id: str, payload: AutoProduceRequest, request: Request):
    """Generate every scene's Hindi narration/SRT first, then auto-attach a fallback-safe image."""
    ensure_schema()
    project = _project(project_id, request)
    key = payload.voice.strip().casefold()
    if key not in VOICE_MAP:
        raise HTTPException(status_code=400, detail="केवल Pratham (पुरुष) या Priyamvada (महिला) चुनें।")
    scenes = project["output"]["scenes"]
    if not scenes or len(scenes) > MAX_SCENES:
        raise HTTPException(status_code=400, detail=f"Scenes की संख्या 1 से {MAX_SCENES} होनी चाहिए।")

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    prepared = []
    try:
        # Phase A: complete all narration files before starting any image request.
        for index, scene in enumerate(scenes, 1):
            text = _scene_text(scene, require_devanagari=(project.get("language") == "hindi"))
            audio_path = AUDIO_DIR / f"{uuid.uuid4().hex}.mp3"
            size, boundaries = _generate_edge_mp3_with_boundaries(text, VOICE_MAP[key], payload.rate, audio_path)
            boundary_duration = max((word["end_seconds"] for word in boundaries), default=None)
            duration, duration_method = _audio_duration_seconds(audio_path, boundary_duration)
            prepared.append({
                "scene": index, "path": audio_path, "text": text,
                "duration_seconds": duration, "duration_method": duration_method,
                "word_boundaries": boundaries, "size_bytes": size,
            })
    except Exception as exc:
        for item in prepared:
            item["path"].unlink(missing_ok=True)
        if "audio_path" in locals():
            audio_path.unlink(missing_ok=True)
        if isinstance(exc, HTTPException):
            raise HTTPException(status_code=exc.status_code, detail=f"Scene {locals().get('index', '?')} audio: {exc.detail}") from None
        reason = str(exc).strip().replace("\\n", " ")[:240] or type(exc).__name__
        raise HTTPException(status_code=502, detail=f"Scene {locals().get('index', '?')} audio generation failed ({type(exc).__name__}): {reason}") from None

    owner = _owner(request)
    audio_assets = []
    for item in prepared:
        metadata = {
            "voice_alias": "Pratham" if key in {"pratham", "male"} else "Priyamvada",
            "voice_id": VOICE_MAP[key], "provider": _tts_provider_label(),
            "model": _tts_model_label(), "scene": item["scene"],
            "size_bytes": item["size_bytes"], "rate": payload.rate,
            "duration_seconds": item["duration_seconds"],
            "duration_method": item["duration_method"],
            "word_boundary_count": len(item["word_boundaries"]),
        }
        asset_id = _save_asset(owner, project_id, item["scene"], "audio", item["path"], metadata)
        audio_assets.append({
            "scene": item["scene"], "asset_id": asset_id,
            "url": f"/api/phase2/assets/{asset_id}",
            "download_url": f"/api/phase2/assets/{asset_id}?download=1", **metadata,
        })

    srt_path = AUDIO_DIR / f"{uuid.uuid4().hex}.srt"
    srt_path.write_text(_build_audio_synced_srt(prepared), encoding="utf-8")
    subtitle_id = _save_asset(owner, project_id, 0, "subtitle", srt_path, {
        "format": "SRT", "timing": _subtitle_timing_label(),
        "provider": "SINTU local subtitle formatter",
    })

    # Phase B: Cloudflare FLUX only. No silent Wikimedia/Procedural fallback.
    images = []
    try:
        for item in prepared:
            _check_auto_film_cancelled()
            images.append(_generate_auto_scene_image(
                project, item["scene"], request, payload.aspect, item["duration_seconds"], payload.visual_style
            ))
            _job_progress_step(f"AI image Scene {item['scene']}/{len(prepared)} तैयार।")
    except Exception as exc:
        if isinstance(exc, HTTPException):
            raise HTTPException(status_code=exc.status_code, detail=f"Scene {len(images) + 1}: {exc.detail} पहले बने audio/SRT सुरक्षित हैं।") from None
        raise HTTPException(status_code=502, detail=f"Auto image generation Scene {len(images) + 1} पर असफल हुई ({type(exc).__name__})। पहले बने audio/SRT सुरक्षित हैं; कोई fallback नहीं किया गया।") from None

    return {
        "project_id": project_id, "mode": "zero_cost_auto",
        "voice": key, "voice_id": VOICE_MAP[key],
        "provider": _tts_provider_label(),
        "audio": audio_assets,
        "subtitle": {
            "asset_id": subtitle_id, "url": f"/api/phase2/assets/{subtitle_id}",
            "download_url": f"/api/phase2/assets/{subtitle_id}?download=1",
            "timing": _subtitle_timing_label(),
        },
        "images": images,
        "notice": "Hindi MP3/SRT तैयार हुए और हर scene की image Cloudflare Workers AI FLUX.1 schnell से बनी। Wikimedia/Procedural fallback disabled है।",
    }


def _scene_prompt_package(project: dict, index: int) -> dict:
    scenes = project["output"]["scenes"]
    if index < 1 or index > len(scenes):
        raise HTTPException(status_code=404, detail="Scene नहीं मिला।")
    scene = scenes[index - 1]
    prompts = project["output"].get("storyboard_prompts", [])
    scene_number = scene.get("scene", index)
    prompt_record = next((p for p in prompts if isinstance(p, dict) and str(p.get("scene")) == str(scene_number)), {})
    base_prompt = str(scene.get("image_prompt") or scene.get("visual_prompt") or prompt_record.get("prompt") or scene.get("visual_description") or "").strip()
    if not base_prompt:
        raise HTTPException(status_code=409, detail="इस scene का visual prompt उपलब्ध नहीं है।")
    characters = project["output"].get("character_bible", [])
    character_lock = " ".join(
        str(c.get("image_appearance_en") or c.get("appearance", "")) + " "
        + str(c.get("visual_continuity_en") or c.get("continuity_rules", ""))
        for c in characters if isinstance(c, dict)
    ).strip()
    visual_style = project["output"].get("visual_style", "2d")
    style_lock = (
        ("hand-crafted 2D cinematic documentary film illustration, dramatic lighting, rich architectural detail, 16:9, rich depth, widescreen, no text, no watermark, no logos. " if visual_style == "2d" else "photorealistic 3D CGI documentary render, Unreal Engine 5 cinematic lighting, aerial perspective, 16:9, dramatic lighting, rich depth, 16:9 widescreen, no text, no watermark, no logos. ")
        + "Keep the same character identity and costume across every scene; preserve consistent visual identity and color grading. Prioritize the real subject, exterior architecture, aerial context, pillars and carvings. No random close-up faces, no unrelated monks, no invented domes or mismatched architecture. "
    )
    ship_lock = ""
    topic_and_scene = " ".join((
        str(project.get("topic") or ""),
        str(scene.get("dialogue_or_narration") or scene.get("narration") or ""),
        base_prompt,
    ))
    if re.search(r"ship|cargo|container|rudder|propeller|जहाज़|जहाज|पोत|मालवाहक|कंटेनर|रडर|प्रोपेलर", topic_and_scene, re.IGNORECASE):
        ship_lock = (
            " Accurate vessel lock: modern steel container/cargo ship, stacked intermodal containers, steel hull, "
            "no wooden sailing ship, no sail, no mast, no pirate vessel, no white studio background, no ship steering wheel. "
        )
        if re.search(r"rudder|रडर|पतवार", topic_and_scene, re.IGNORECASE):
            ship_lock += (
                " Exact subject: modern steel cargo ship rudder underwater at the stern, a vertical steel steering blade/fin "
                "behind the propeller; show the underwater stern assembly, never a wooden steering wheel. "
            )
        if re.search(r"propeller|प्रोपेलर", topic_and_scene, re.IGNORECASE):
            ship_lock += " Exact subject: stern propeller blades of the same modern steel cargo ship, viewed underwater. "
    safety_suffix = " strictly no text, no letters, no words on hull; no lettering, labels, logos, subtitles or watermarks."
    full_prompt = (
        style_lock + "Character continuity: " + character_lock +
        ship_lock + " Scene: " + base_prompt + safety_suffix
    ).strip()
    full_prompt = full_prompt[:3000 - len(safety_suffix)] + safety_suffix
    return {"scene": index, "scene_number": scene_number, "prompt": full_prompt,
            "character_consistency": bool(character_lock), "style_consistency": True}


@router.get("/projects/{project_id}/scenes/{scene_index}/prompt")
def get_scene_image_prompt(project_id: str, scene_index: int, request: Request):
    project = _project(project_id, request)
    return _scene_prompt_package(project, scene_index)


@router.post("/projects/{project_id}/scenes/{scene_index}/upload-image")
async def upload_scene_image(project_id: str, scene_index: int, request: Request):
    """Import an image created in ChatGPT/Gemini mobile apps; never calls an image API."""
    ensure_schema()
    project = _project(project_id, request)
    if scene_index < 1 or scene_index > len(project["output"]["scenes"]):
        raise HTTPException(status_code=404, detail="Scene नहीं मिला।")
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="केवल JPG, PNG या WEBP image upload करें।")
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_IMAGE_BYTES:
                raise HTTPException(status_code=413, detail="Image 15 MB से छोटी होनी चाहिए।")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid Content-Length.") from None
    chunks = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_UPLOAD_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image 15 MB से छोटी होनी चाहिए।")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="Upload खाली है।")
    try:
        image_id, image, path = image_generator._save_generated_image(raw)
    except image_generator.ImageGenerationFailed as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from None
    metadata = {
        "image_id": image_id, "provider": "User-uploaded image from ChatGPT/Gemini or device",
        "source": "manual_app_bridge_upload", "scene": scene_index,
        "width": image.width, "height": image.height, "format": "JPEG",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "ai_generated_by_sintu": False,
    }
    try:
        image_generator._write_image_sidecar(path, metadata)
        asset_id = _save_asset(_owner(request), project_id, scene_index, "image", path, metadata)
    except Exception:
        path.unlink(missing_ok=True)
        path.with_suffix(".source.json").unlink(missing_ok=True)
        raise
    return {"scene": scene_index, "asset_id": asset_id,
            "url": f"/api/phase2/assets/{asset_id}",
            "download_url": f"/api/phase2/assets/{asset_id}?download=1",
            "provider": metadata["provider"], "ai_generated_by_sintu": False,
            "width": image.width, "height": image.height}


@router.get("/projects/{project_id}/assets")
def list_project_image_assets(project_id: str, request: Request):
    """Return saved scene images so previews survive reloads."""
    _project(project_id, request)
    ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,scene_number,asset_type,path,metadata_json,created_at FROM phase2_assets "
            "WHERE owner_username=? AND project_id=? AND asset_type IN ('image','audio','subtitle') "
            "ORDER BY scene_number,created_at",
            (_owner(request), project_id),
        ).fetchall()
    images, audio, subtitles = [], [], []
    for row in rows:
        path = Path(row["path"])
        kind = row["asset_type"]
        base = image_generator.IMAGE_DIR if kind == "image" else AUDIO_DIR
        _safe_store(path, base)
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        item = {
            "scene": row["scene_number"], "asset_id": row["id"],
            "url": f"/api/phase2/assets/{row['id']}",
            "download_url": f"/api/phase2/assets/{row['id']}?download=1",
            "provider": metadata.get("provider", "Saved " + kind),
            "created_at": row["created_at"],
        }
        if kind == "image":
            item.update(width=metadata.get("width"), height=metadata.get("height"))
            images.append(item)
        elif kind == "audio":
            item.update(duration_seconds=metadata.get("duration_seconds"),
                        voice_alias=metadata.get("voice_alias"), voice_id=metadata.get("voice_id"))
            audio.append(item)
        else:
            item.update(format=metadata.get("format", "SRT"), timing=metadata.get("timing", ""))
            subtitles.append(item)
    return {"project_id": project_id, "images": images, "audio": audio, "subtitles": subtitles}


@router.get("/image-providers")
def image_provider_status():
    """Report only providers verified as zero-cost; never make a billable probe call."""
    local = comfyui_client.image_workflow_status()
    from .ai_brain import resolve_runtime_providers
    runtime = resolve_runtime_providers()
    cloudflare_ready = bool(runtime["image"]["cloudflare_configured"])
    return {
        "zero_cost_mode": os.getenv("SINTU_ZERO_COST_MODE", "true").strip().lower() == "true",
        "runtime_providers": runtime,
        "frame_generation": {
            "cloudflare_flux": {"status": "configured_unverified_quota" if cloudflare_ready else "needs_setup",
                                "label": "Cloudflare FLUX Schnell",
                                "reason": "Credentials मिले हैं, लेकिन Free-plan entitlement और शेष Neurons की पुष्टि API से नहीं होती।" if cloudflare_ready else "CLOUDFLARE_ACCOUNT_ID और CLOUDFLARE_API_TOKEN सेट करें।"},
            "comfyui": {"status": "available" if local.get("available") else "not_ready",
                        "label": "ComfyUI Local", "reason": local.get("reason") or "Local workflow/model required."},
            "veo": {"status": "locked", "label": "Veo 3.1", "reason": "Paid provider locked; कोई paid request नहीं भेजी जाएगी।"},
        },
        "default_provider": "cloudflare_workers_ai_flux_schnell",
        "automatic_provider": "cloudflare_workers_ai_flux_schnell_only_fail_closed",
        "providers": [
            {"id": "cloudflare_workers_ai_flux_schnell", "label": "Cloudflare Workers AI · FLUX Schnell (plan/quota check required)",
             "status": "configured" if os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip() and os.getenv("CLOUDFLARE_API_TOKEN", "").strip() else "needs_setup",
             "zero_cost": False, "automatic": True, "optional": False,
             "reason": "Credentials are configured, but account plan and remaining daily Neurons are not verified. Workers Free includes 10,000 Neurons/day; Workers Paid usage above the allowance can be billed."},
            {"id": "comfyui_local", "label": "ComfyUI Local AI (Optional)", "status": "available" if local.get("available") else "not_ready",
             "zero_cost": True, "automatic": False, "optional": True, "reason": local.get("reason") or "Local model and workflow required."},
            {"id": "gemini_image_api", "label": "Gemini API Image", "status": "locked",
             "zero_cost": False, "automatic": False, "reason": "Official API pricing currently lists no free tier for image-generation models."},
            {"id": "huggingface_inference", "label": "Hugging Face Inference", "status": "locked",
             "zero_cost": False, "automatic": False, "reason": "Free users currently have no included Inference Providers credits; pay-as-you-go can bill."},
            {"id": "pollinations", "label": "Pollinations API", "status": "locked",
             "zero_cost": False, "automatic": False, "reason": "Current API flow requires a secret key; free quota and zero-billing entitlement are not verified."},
            {"id": "chatgpt_app_upload", "label": "ChatGPT/Gemini App Upload", "status": "manual",
             "zero_cost": True, "automatic": False, "default": True, "reason": "Generate in the mobile app yourself, then upload the resulting image to the selected scene."},
            {"id": "openai_paid_image", "label": "OpenAI Paid Image API", "status": "locked",
             "zero_cost": False, "automatic": False, "reason": "Blocked while SINTU_ZERO_COST_MODE=true; no automatic paid fallback."}
        ],
        "notice": "Automatic documentary mode calls only Cloudflare Workers AI FLUX.1 schnell and stops on failure; it does not fall back to Wikimedia or procedural art. Credentials do not prove zero-cost access. Verify Workers Free plan and remaining daily Neurons before live generation; Workers Paid usage above the included allowance can be billed."
    }


@router.post("/projects/{project_id}/images")
def create_project_images(project_id: str, request: Request):
    ensure_schema()
    project = _project(project_id, request)
    status = comfyui_client.image_workflow_status()
    if not status.get("available"):
        raise HTTPException(status_code=503, detail="Local ComfyUI AI अभी तैयार नहीं है। कोई external/paid API या procedural image इस्तेमाल नहीं हुई। ComfyUI server और SDXL/SD1.5 workflow/model तैयार करें।")
    scenes = project["output"]["scenes"]
    prompts = project["output"].get("storyboard_prompts", [])
    characters = project["output"].get("character_bible", [])
    character_lock = " ".join(str(c.get("appearance", "")) + " " + str(c.get("continuity_rules", "")) for c in characters if isinstance(c, dict))
    style_lock = "Consistent cinematic documentary visual language, realistic lighting, coherent color grade, same character identity and costume across all scenes. "
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for index, scene in enumerate(scenes, 1):
        prompt_package = _scene_prompt_package(project, index)
        full_prompt = prompt_package["prompt"]
        prompt_record = next((p for p in prompts if isinstance(p, dict) and str(p.get("scene")) == str(scene.get("scene", index))), {})
        if not full_prompt:
            continue
        width, height = (768, 1360) if str(prompt_record.get("aspect_ratio", "9:16")) in {"9:16", "portrait"} else (1360, 768)
        try:
            raw = comfyui_client.generate_image_bytes(full_prompt, width, height)
            image_id, image, path = image_generator._save_generated_image(raw)
            metadata = {"image_id": image_id, "provider": "ComfyUI local generative AI",
                "scene": index, "prompt": full_prompt, "width": image.width, "height": image.height,
                "format": "JPEG", "created_at": datetime.now(timezone.utc).isoformat(),
                "consistency": "Shared character appearance and style prompt appended to each scene."}
            image_generator._write_image_sidecar(path, metadata)
            asset_id = _save_asset(_owner(request), project_id, index, "image", path, metadata)
            results.append({"scene": index, "asset_id": asset_id,
                "url": f"/api/phase2/assets/{asset_id}", "download_url": f"/api/phase2/assets/{asset_id}?download=1",
                "provider": metadata["provider"], "width": image.width, "height": image.height})
        except comfyui_client.ComfyUIUnavailable as exc:
            raise HTTPException(status_code=503, detail="ComfyUI generation failed: " + str(exc)) from None
        except image_generator.ImageGenerationFailed as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from None
    return {"project_id": project_id, "provider": "ComfyUI local generative AI", "images": results,
        "notice": "ये वास्तविक local AI images हैं। Character consistency prompt-based है, biometric/LoRA identity guarantee नहीं।"}



def _latest_project_assets(project_id: str, owner: str, asset_type: str) -> dict[int, dict]:
    """Return the newest owner-scoped asset for each scene."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,scene_number,path,metadata_json,created_at FROM phase2_assets "
            "WHERE owner_username=? AND project_id=? AND asset_type=? ORDER BY created_at DESC",
            (owner, project_id, asset_type),
        ).fetchall()
    latest = {}
    for row in rows:
        number = int(row["scene_number"])
        if number not in latest:
            try:
                metadata = json.loads(row["metadata_json"] or "{}")
            except (TypeError, ValueError):
                metadata = {}
            latest[number] = {"id": row["id"], "path": row["path"], "metadata": metadata}
    return latest


def _transition_crossfade_seconds(transitions):
    """Return configured overlap; Cut has no overlap."""
    durations = {"cut": 0.0, "crossfade": 0.6, "fade_black": 0.5}
    return max((durations.get(str(mode or "crossfade").lower(), 0.6) for mode in transitions), default=0.0)


def _timeline_transition_graph(scene_durations, transitions):
    filters=[]; pv,pa='[0:v]','[0:a]'; cumulative=float(scene_durations[0]); overlap_total=0.0
    for i in range(1,len(scene_durations)):
        mode=transitions[i-1] if i-1<len(transitions) else 'crossfade'
        if mode not in {'cut','crossfade','fade_black'}: raise ValueError('unsupported transition')
        overlap=0.001 if mode=='cut' else min(0.8,max(0.05,min(scene_durations[i-1],scene_durations[i])/3.0))
        name='fadeblack' if mode=='fade_black' else 'fade'; vl,al=f'[v{i}]',f'[a{i}]'; offset=max(0.0,cumulative-overlap)
        filters.append(f'{pv}[{i}:v]xfade=transition={name}:duration={overlap:.3f}:offset={offset:.3f}{vl}')
        filters.append(f'{pa}[{i}:a]acrossfade=d={overlap:.3f}:c1=tri:c2=tri{al}')
        pv,pa=vl,al; cumulative+=float(scene_durations[i]); overlap_total+=overlap
    return filters,pv,pa,max(0.1,sum(scene_durations)-overlap_total)

def _custom_audio_mix_filter(duration):
    return (f'[0:v]{{subtitle_filter}}[v];[0:a]aformat=sample_rates=48000:channel_layouts=stereo[main];'
            f'[1:a]volume=0.126,atrim=duration={duration:.3f},asetpts=PTS-STARTPTS[custom];'
            f'[custom][main]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[ducked];'
            f'[main][ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a]')

def _has_roman_hindi(text):
    return bool(re.search(r'[A-Za-z]',str(text or '')))

def _escape_subtitle_filter_path(path: Path) -> str:
    value = str(path.resolve()).replace("\\", "\\\\")
    for char in (":", "'", ",", "[", "]"):
        value = value.replace(char, "\\" + char)
    return value

def _write_render_subtitles(work: Path, content: str) -> Path:
    """Persist non-empty UTF-8 SRT captions before invoking FFmpeg/libass."""
    work.mkdir(parents=True, exist_ok=True)
    subtitle_path = work / "captions.srt"
    encoded = str(content or "").strip()
    if not encoded:
        raise ValueError("Render subtitles are empty; refusing to start FFmpeg.")
    with subtitle_path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(encoded + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    if not subtitle_path.is_file() or subtitle_path.stat().st_size == 0:
        raise OSError("Render captions.srt was not persisted.")
    return subtitle_path


def _run_render_command(command: list[str], timeout: int = 900, cwd: Path | None = None):
    """Run FFmpeg and include reproducible file/path diagnostics on failure."""
    working_directory = Path(cwd).resolve() if cwd is not None else Path.cwd().resolve()
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout,
            check=False, cwd=str(working_directory),
        )
    except FileNotFoundError:
        raise HTTPException(status_code=503, detail="FFmpeg/FFprobe उपलब्ध नहीं है। Termux में pkg install ffmpeg करें।") from None
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=504, detail="FFmpeg render 15 मिनट में पूरा नहीं हुआ। Scenes कम करके फिर प्रयास करें।") from None
    if result.returncode != 0:
        reason = (result.stderr or result.stdout or "unknown FFmpeg error").strip()[-1200:]
        srt_path = working_directory / "captions.srt"
        srt_exists = os.path.exists(srt_path)
        srt_size_bytes = srt_path.stat().st_size if srt_exists and srt_path.is_file() else None
        try:
            srt_repr = repr(srt_path.read_text(encoding="utf-8", errors="replace")) if srt_exists else None
        except OSError as exc:
            srt_repr = f"<read failed: {type(exc).__name__}: {exc}>"
        force_style = next(
            (part.split("force_style=", 1)[1] for part in command if "force_style=" in str(part)),
            None,
        )
        srt_validation = None
        if srt_exists:
            try:
                validation = subprocess.run(
                    [str(command[0]), "-hide_banner", "-loglevel", "error",
                     "-f", "srt", "-i", str(srt_path), "-f", "null", "-"],
                    capture_output=True, text=True, timeout=15, check=False,
                )
                srt_validation = {
                    "returncode": validation.returncode,
                    "stderr": (validation.stderr or "").strip()[-800:],
                }
            except (OSError, subprocess.SubprocessError) as exc:
                srt_validation = {"error": f"{type(exc).__name__}: {exc}"}
        diagnostics = (
            f" | command={shlex.join([str(part) for part in command])}"
            f" | cwd={working_directory}"
            f" | os.path.exists(srt_path)={srt_exists}"
            f" | srt_size_bytes={srt_size_bytes}"
            f" | srt_repr={srt_repr}"
            f" | force_style={force_style}"
            f" | srt_demux_validation={srt_validation}"
            f" | srt_path={srt_path}"
        )
        raise HTTPException(status_code=502, detail=f"FFmpeg render असफल हुआ: {reason}{diagnostics}")
    job_id = getattr(_RENDER_LOCAL, "job_id", None)
    if job_id:
        with _RENDER_JOBS_LOCK:
            job = _RENDER_JOBS.get(job_id)
            if job:
                completed = int(job.get("completed_steps", 0)) + 1
                total = max(1, int(job.get("total_steps", 1)))
                job["completed_steps"] = completed
                base = int(job.get("progress_base", 10))
                span = int(job.get("progress_span", 85))
                job["progress"] = min(95, base + int(span * completed / total))
                job["message"] = f"FFmpeg चरण {completed}/{total} पूरे हुए।"


@router.post("/projects/{project_id}/co-director")
def co_director(project_id: str, payload: CoDirectorRequest, request: Request):
    """Use the configured free text provider to analyze and improve one scene."""
    project = _project(project_id, request)
    scenes = project["output"]["scenes"]
    if payload.scene_number > len(scenes):
        raise HTTPException(status_code=404, detail="यह scene project में नहीं मिला।")
    scene = scenes[payload.scene_number - 1]
    from .ai_brain import generate_text
    context = {
        "topic": project.get("topic"),
        "research_outline": project["output"].get("research_outline", [])[:12],
        "scene": scene,
        "current_prompt": payload.prompt or scene.get("image_prompt") or scene.get("visual_prompt") or "",
        "camera": payload.camera,
    }
    instruction = (
        "You are SINTU documentary AI Co-Director. Analyze only the supplied project context. "
        "Do not invent facts or names. Return JSON with keys: analysis (Hindi), improvements (array of "
        "short Hindi strings), camera_shot (exactly one of Static, Slow Push-In, Pull-Out, Dolly Zoom, Pan Left, "
        "Pan Right, Tilt Up, Tilt Down, Orbit, Drone Aerial), updated_prompt (English visual prompt), narration_devanagari (complete pure Hindi narration in Devanagari script). "
        "Rewrite Roman Hinglish naturally and do not leave Latin letters. The updated_prompt must be specific, scene-relevant, text-free, "
        "and preserve historical accuracy. Context: " + json.dumps(context, ensure_ascii=False) +
        " User request: " + payload.instruction
    )
    try:
        result = generate_text(instruction, workflow="phase2_co_director")
        raw = str(result.get("output") or "").strip()
        candidate = phase1_studio._json_object_candidate(raw)
        parsed = json.loads(candidate)
        if not all(key in parsed for key in ("analysis", "improvements", "camera_shot", "updated_prompt")):
            raise ValueError("missing response fields")
        narration = str(parsed.get("narration_devanagari") or scene.get("dialogue_or_narration") or scene.get("narration") or "").strip()
        if narration and _has_roman_hindi(narration):
            raise HTTPException(status_code=422, detail="AI Co-Director narration में Roman/Hinglish अक्षर हैं; देवनागरी में rewrite करें।")
        parsed["narration_devanagari"] = narration
        parsed["narration_is_devanagari"] = bool(narration)
        parsed["provider"] = result.get("provider", "configured free provider")
        parsed["model"] = result.get("model")
        return parsed
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail="AI Co-Director उपलब्ध नहीं: free AI provider configure/online करें। कोई नकली सुझाव नहीं बनाया गया (" + type(exc).__name__ + ")।") from None


@router.put("/projects/{project_id}/scene-prompt")
def update_scene_prompt(project_id: str, payload: ScenePromptUpdateRequest, request: Request):
    """Persist a Co-Director-approved visual prompt into the owner's Phase 1 project."""
    project = _project(project_id, request)
    scenes = project["output"]["scenes"]
    if payload.scene_number > len(scenes):
        raise HTTPException(status_code=404, detail="यह scene project में नहीं मिला।")
    scene = scenes[payload.scene_number - 1]
    scene["image_prompt"] = payload.prompt.strip()
    scene["visual_prompt"] = payload.prompt.strip()
    if payload.narration_devanagari is not None:
        narration = payload.narration_devanagari.strip()
        if not narration or _has_roman_hindi(narration):
            raise HTTPException(status_code=422, detail="Narration केवल देवनागरी हिंदी में सेव हो सकती है।")
        scene["dialogue_or_narration"] = narration
        scene["narration"] = narration
    phase1_studio.ensure_schema()
    with phase1_studio._connect() as conn:
        cursor = conn.execute(
            "UPDATE phase1_projects SET output_json=?, updated_at=? WHERE id=? AND owner_username=?",
            (json.dumps(project["output"], ensure_ascii=False), datetime.now(timezone.utc).isoformat(),
             project_id, _owner(request)),
        )
        if cursor.rowcount != 1:
            raise HTTPException(status_code=404, detail="Project save नहीं हुआ; owner access verify करें।")
    return {"saved": True, "scene_number": payload.scene_number, "prompt": payload.prompt.strip()}


@router.post("/projects/{project_id}/scenes/{scene_number}/frames/generate")
def generate_scene_frame(project_id: str, scene_number: int, payload: FrameGenerationRequest, request: Request):
    project = _project(project_id, request)
    if scene_number > len(project["output"]["scenes"]):
        raise HTTPException(status_code=404, detail="यह scene project में नहीं मिला।")
    if payload.provider == "veo":
        raise HTTPException(status_code=403, detail="Veo 3.1 Paid Locked है। अभी ₹0 mode में कोई paid request नहीं भेजी गई। Revenue और Owner की स्पष्ट मंजूरी के बाद ही unlock होगा।")
    width, height = {"portrait": (768, 1360), "landscape": (1360, 768), "square": (1024, 1024)}[payload.aspect]
    prompt = payload.prompt + " Cinematic documentary frame, scene-specific composition, no text, no subtitles, no watermark."
    try:
        if payload.provider == "cloudflare_flux":
            generated = _cloudflare_workers_ai_image(prompt)
            if generated is None:
                raise HTTPException(status_code=503, detail="Cloudflare FLUX उपलब्ध नहीं हुआ। CLOUDFLARE_ACCOUNT_ID और CLOUDFLARE_API_TOKEN, Workers AI permission तथा quota जाँचें।")
            raw, model = generated
            provider = "Cloudflare Workers AI · FLUX.1 schnell"
        else:
            status = comfyui_client.image_workflow_status()
            if not status.get("available"):
                raise HTTPException(status_code=503, detail="ComfyUI तैयार नहीं है: " + str(status.get("reason") or "API workflow configure करें।"))
            raw = comfyui_client.generate_image_bytes(prompt, width, height)
            model = "configured ComfyUI workflow"
            provider = "ComfyUI Local AI"
        image_id, image, path = image_generator._save_generated_image(raw)
        metadata = {"image_id": image_id, "provider": provider, "model": model,
                    "source": "scene_frame_generation", "frame_type": payload.frame_type,
                    "scene": scene_number, "prompt": payload.prompt,
                    "ai_generated_by_sintu": True, "created_at": datetime.now(timezone.utc).isoformat()}
        image_generator._write_image_sidecar(path, metadata)
        asset_id = _save_asset(_owner(request), project_id, scene_number,
                               payload.frame_type + "_frame", path, metadata)
        return {"asset_id": asset_id, "url": f"/api/phase2/assets/{asset_id}",
                "provider": provider, "model": model, "frame_type": payload.frame_type,
                "notice": "असली image provider से frame बना और project में सुरक्षित हुआ।"}
    except HTTPException:
        raise
    except comfyui_client.ComfyUIUnavailable as exc:
        raise HTTPException(status_code=502, detail="ComfyUI frame generation असफल: " + str(exc)) from None
    except Exception as exc:
        provider_name = "Cloudflare FLUX" if payload.provider == "cloudflare_flux" else "ComfyUI"
        raise HTTPException(status_code=502, detail=f"{provider_name} frame generation में त्रुटि ({type(exc).__name__})। कोई silent fallback नहीं किया गया। Provider logs, credentials और quota जाँचें।") from None


@router.post("/projects/{project_id}/scenes/{scene_number}/frames/upload")
def upload_scene_frame(project_id: str, scene_number: int, payload: FrameUploadRequest, request: Request):
    project = _project(project_id, request)
    if scene_number > len(project["output"]["scenes"]):
        raise HTTPException(status_code=404, detail="यह scene project में नहीं मिला।")
    match = re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)", payload.image_data)
    if not match:
        raise HTTPException(status_code=422, detail="केवल PNG/JPG/WEBP frame स्वीकार है।")
    try:
        raw = base64.b64decode(match.group(2), validate=True)
        if not 128 <= len(raw) <= MAX_UPLOAD_IMAGE_BYTES:
            raise ValueError("image size")
        image_id, image, path = image_generator._save_generated_image(raw)
        metadata = {"image_id": image_id, "provider": "User upload", "source": "user_frame_upload",
                    "frame_type": payload.frame_type, "scene": scene_number,
                    "ai_generated_by_sintu": False, "created_at": datetime.now(timezone.utc).isoformat()}
        image_generator._write_image_sidecar(path, metadata)
        asset_id = _save_asset(_owner(request), project_id, scene_number,
                               payload.frame_type + "_frame", path, metadata)
        return {"asset_id": asset_id, "url": f"/api/phase2/assets/{asset_id}", "provider": "User upload"}
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=422, detail="Frame image invalid या unreadable है: " + str(exc)[:160]) from None


@router.post("/projects/{project_id}/render")
def render_final_video(project_id: str, payload: RenderVideoRequest, request: Request):
    """Render owner-scoped Phase 2 MP3 + still images + SRT into a real FFmpeg MP4."""
    ensure_schema()
    project = _project(project_id, request)
    scenes = project["output"]["scenes"]
    owner = _owner(request)
    with _connect() as conn:
        workspace_row = conn.execute("SELECT workspace_json FROM phase2_flow_workspace WHERE project_id=? AND owner_username=?", (project_id, owner)).fetchone()
    workspace = json.loads(workspace_row["workspace_json"]) if workspace_row else {}
    timeline_scenes = workspace.get("scenes") if isinstance(workspace, dict) else None
    if not scenes or len(scenes) > MAX_SCENES:
        raise HTTPException(status_code=400, detail=f"Scenes की संख्या 1 से {MAX_SCENES} होनी चाहिए।")
    if payload.engine_mode == "pro_api":
        if os.getenv("ALLOW_PAID_UPGRADES", "false").lower() != "true" or os.getenv("SINTU_PAID_OWNER_APPROVED", "false").lower() != "true":
            raise HTTPException(status_code=403, detail="Pro API Mode locked: paid upgrades और server-side owner approval दोनों जरूरी हैं।")
        raise HTTPException(status_code=503, detail="Paid video provider इस build में wired नहीं है; कोई paid request नहीं भेजी गई।")
    if payload.engine_mode == "self_hosted_gpu" and not comfyui_client.video_workflow_status().get("available"):
        raise HTTPException(status_code=503, detail="Self-Hosted GPU Mode के लिए COMFYUI_BASE_URL और COMFYUI_VIDEO_WORKFLOW_PATH जरूरी हैं।")
    ffmpeg = os.getenv("SINTU_FFMPEG_BIN", "ffmpeg")
    ffprobe = os.getenv("SINTU_FFPROBE_BIN", "ffprobe")
    try:
        probe = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=8, check=False)
    except (OSError, subprocess.SubprocessError):
        raise HTTPException(status_code=503, detail="FFmpeg उपलब्ध नहीं है। Termux में pkg install ffmpeg करें।") from None
    if probe.returncode != 0:
        raise HTTPException(status_code=503, detail="FFmpeg executable शुरू नहीं हुआ। Termux package जाँचें।")

    audio_assets = _latest_project_assets(project_id, owner, "audio")
    image_assets = _latest_project_assets(project_id, owner, "image")
    start_frames = _latest_project_assets(project_id, owner, "start_frame")
    end_frames = _latest_project_assets(project_id, owner, "end_frame")
    subtitle_assets = _latest_project_assets(project_id, owner, "subtitle")
    if timeline_scenes:
        edits = [{"number":int(x.get("sourceNumber") or x.get("number") or 0),"trim_in":x.get("trimIn",0),"trim_out":x.get("trimOut",x.get("duration",0)),"camera":x.get("camera","Static"),"duration":x.get("duration",0),"transition":x.get("transition") or workspace.get("config",{}).get("transition","crossfade"),"external_clip_asset_id":x.get("externalClipAssetId")} for x in timeline_scenes if isinstance(x,dict)]
    else:
        edits = payload.scene_edits or [{"number":i,"trim_in":0,"trim_out":0,"camera":"","transition":"crossfade"} for i in range(1,len(scenes)+1)]
    if not edits or len(edits) > MAX_SCENES:
        raise HTTPException(status_code=422, detail=f"Timeline manifest में 1 से {MAX_SCENES} clips हो सकते हैं।")
    seen = set()
    normalized_edits = []
    for item in edits:
        if not isinstance(item, dict):
            raise HTTPException(status_code=422, detail="Timeline manifest का scene record गलत है।")
        try:
            number = int(item.get("number"))
            trim_in = float(item.get("trim_in", 0))
            trim_out = float(item.get("trim_out", 0))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="Timeline scene number और trim values valid होने चाहिए।") from None
        if number < 1 or number > len(scenes) or not 0 <= trim_in <= 3600 or not 0 <= trim_out <= 3660:
            raise HTTPException(status_code=422, detail="Timeline में invalid scene number या trim range है।")
        camera = str(item.get("camera") or "")[:40]
        allowed_cameras = {"Static", "Slow Push-In", "Pull-Out", "Dolly Zoom", "Pan Left", "Pan Right",
                           "Tilt Up", "Tilt Down", "Orbit", "Drone Aerial"}
        if camera and camera not in allowed_cameras:
            raise HTTPException(status_code=422, detail=f"Scene {number}: चुना गया camera motion मान्य नहीं है।")
        if trim_out > 0 and trim_out <= trim_in:
            raise HTTPException(status_code=422, detail=f"Scene {number}: Trim Out, Trim In से आगे होना चाहिए।")
        transition = str(item.get("transition") or "crossfade")
        if transition not in {"cut","crossfade","fade_black"}: raise HTTPException(status_code=422, detail="Timeline transition invalid.")
        normalized_edits.append({"number":number,"trim_in":trim_in,"trim_out":trim_out,"camera":camera,"duration":float(item.get("duration") or 0),"transition":transition,"external_clip_asset_id":str(item.get("external_clip_asset_id") or "")})
    edits = normalized_edits
    missing_audio = [e["number"] for e in edits if e["number"] not in audio_assets]
    missing_images = [e["number"] for e in edits if not e.get("external_clip_asset_id") and e["number"] not in image_assets and e["number"] not in start_frames]
    if missing_audio or missing_images or not subtitle_assets:
        details = []
        if missing_audio:
            details.append("MP3 नहीं: " + ", ".join(map(str, missing_audio)))
        if missing_images:
            details.append("Image नहीं: " + ", ".join(map(str, missing_images)))
        if not subtitle_assets:
            details.append("SRT नहीं")
        raise HTTPException(status_code=409, detail="पहले Phase 2 में 1-Click Auto पूरा करें। " + " · ".join(details))

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    render_aspect = str(workspace.get("config", {}).get("aspect", "16:9")) if workspace else payload.aspect
    aspect_key = "portrait" if render_aspect == "9:16" else "landscape" if render_aspect == "16:9" else payload.aspect
    width, height = {"landscape": (1280, 720), "portrait": (720, 1280), "square": (1080, 1080)}[aspect_key]
    fps = 24
    output_path = VIDEO_DIR / f"sintu-phase4-{uuid.uuid4().hex}.mp4"
    try:
        with tempfile.TemporaryDirectory(prefix="render-", dir=str(VIDEO_DIR)) as workdir:
            work = Path(workdir)
            scene_clips = []
            scene_durations = []
            total_duration = 0.0
            for timeline_index, edit in enumerate(edits, 1):
                index = edit["number"]
                audio = _safe_store(Path(audio_assets[index]["path"]), AUDIO_DIR)
                external_clip = None
                if edit.get("external_clip_asset_id"):
                    with _connect() as conn:
                        clip_row = conn.execute("SELECT id,path FROM phase2_assets WHERE id=? AND owner_username=? AND project_id=? AND asset_type='external_clip'", (edit["external_clip_asset_id"], owner, project_id)).fetchone()
                    if not clip_row:
                        raise HTTPException(status_code=404, detail=f"Scene {index}: attached external MP4 clip नहीं मिला।")
                    external_clip = _safe_store(Path(clip_row["path"]), VIDEO_DIR)
                selected_frame = start_frames.get(index) or image_assets.get(index)
                image = _safe_store(Path(selected_frame["path"]), image_generator.IMAGE_DIR) if selected_frame else None
                try:
                    source_duration = float(audio_assets[index]["metadata"].get("duration_seconds") or 0)
                except (TypeError, ValueError):
                    source_duration = 0.0
                if source_duration <= 0 or source_duration > 3600:
                    source_duration, _ = _audio_duration_seconds(audio)
                trim_in = min(edit["trim_in"], max(0.0, source_duration - 0.1))
                trim_out = edit["trim_out"] if edit["trim_out"] > 0 else source_duration
                # Trim-out beyond source audio is an intentional visual extension; audio is padded with silence.
                duration = max(0.5, edit["duration"] if edit["duration"] > 0 and edit["trim_out"] <= 0 else trim_out - trim_in)
                if duration > 600:
                    raise HTTPException(status_code=422, detail="एक scene की timeline duration अधिकतम 600 सेकंड हो सकती है।")
                total_duration += duration
                frames = max(1, int(round(duration * fps)))
                scene_mp4 = work / f"scene-{index:03d}.mp4"
                if external_clip:
                    clip_cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-stream_loop", "-1",
                        "-ss", f"{trim_in:.3f}", "-i", str(external_clip), "-ss", f"{trim_in:.3f}", "-i", str(audio),
                        "-filter_complex",
                        f"[0:v]scale={width*2}:{height*2}:force_original_aspect_ratio=increase,crop={width*2}:{height*2},fps={fps},trim=duration={duration:.3f},setpts=PTS-STARTPTS,format=yuv420p[v];"
                        f"[1:a]atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,apad=whole_dur={duration:.3f}[a]",
                        "-map", "[v]", "-map", "[a]", "-t", f"{duration:.3f}", "-r", str(fps),
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-shortest",
                        "-movflags", "+faststart", str(scene_mp4)]
                    _run_render_command(clip_cmd, timeout=600)
                    scene_clips.append(scene_mp4)
                    scene_durations.append(duration)
                    continue
                if payload.engine_mode == "self_hosted_gpu":
                    original_scene = scenes[index - 1]
                    visual_prompt = _ensure_documentary_visual_style(
                        str(original_scene.get("image_prompt") or original_scene.get("visual_prompt") or original_scene.get("visual_description") or project.get("topic") or "Documentary scene"),
                        project.get("output", {}).get("visual_style", "2d"),
                    )
                    if frames > 1200:
                        raise HTTPException(status_code=422, detail=f"Scene {index}: self-hosted GPU workflow supports at most 1200 frames per scene.")
                    try:
                        generated_video = comfyui_client.generate_video_bytes(visual_prompt, width, height, frames, fps=fps, timeout_seconds=600)
                    except comfyui_client.ComfyUIUnavailable as exc:
                        raise HTTPException(status_code=502, detail=f"Self-hosted ComfyUI video failed for scene {index}: {exc}") from None
                    generated_path = work / f"gpu-scene-{index:03d}.mp4"
                    generated_path.write_bytes(generated_video)
                    _run_render_command([
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(generated_path),
                        "-ss", f"{trim_in:.3f}", "-i", str(audio),
                        "-vf", f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},fps={fps},format=yuv420p",
                        "-af", f"atrim=duration={duration:.3f},apad=whole_dur={duration:.3f}",
                        "-map", "0:v:0", "-map", "1:a:0", "-t", f"{duration:.3f}",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-shortest",
                        "-movflags", "+faststart", str(scene_mp4),
                    ], timeout=600)
                    scene_clips.append(scene_mp4)
                    scene_durations.append(duration)
                    continue
                # Use the editor's per-scene camera choice when supplied. These are
                # deterministic 2D FFmpeg moves, not a claim of 3D camera simulation.
                requested_motion = edit["camera"] or (payload.camera_moves[index - 1] if index - 1 < len(payload.camera_moves) else "")
                center_x = "iw/2-(iw/zoom/2)"
                center_y = "ih/2-(ih/zoom/2)"
                phase = f"on/{max(1, frames - 1)}"
                motion_map = {
                    "Static": ("static hold", "1.0", center_x, center_y),
                    "Slow Push-In": ("slow push-in", "min(zoom+0.0010,1.16)", center_x, center_y),
                    "Dolly Zoom": ("dolly-zoom-style 2D approximation", "min(zoom+0.0010,1.16)", center_x, center_y),
                    "Pan Left": ("pan left", "1.12", f"(iw-iw/zoom)*(1-{phase})", center_y),
                    "Pan Right": ("pan right", "1.12", f"(iw-iw/zoom)*({phase})", center_y),
                    "Tilt Up": ("tilt up", "1.12", center_x, f"(ih-ih/zoom)*(1-{phase})"),
                    "Tilt Down": ("tilt down", "1.12", center_x, f"(ih-ih/zoom)*({phase})"),
                    "Orbit": ("orbit-style 2D drift", "1.12", f"(iw-iw/zoom)*(0.5+0.18*sin(2*PI*{phase}))", f"(ih-ih/zoom)*(0.5+0.10*cos(2*PI*{phase}))"),
                    "Drone Aerial": ("drone-aerial-style 2D pullback", f"max(1.0,1.14-0.0007*on)", center_x, f"(ih-ih/zoom)*(0.5-0.15*{phase})"),
                }
                if requested_motion in motion_map:
                    motion_name, zoom_expr, x_expr, y_expr = motion_map[requested_motion]
                else:
                    motion_kind = (index - 1) % 4
                    if motion_kind == 0:
                        motion_name, zoom_expr, x_expr, y_expr = "slow zoom-in", "min(zoom+0.0010,1.16)", center_x, center_y
                    elif motion_kind == 1:
                        motion_name, zoom_expr, x_expr, y_expr = "slow zoom-out", "max(1.0,1.16-on*0.0010)", center_x, center_y
                    elif motion_kind == 2:
                        motion_name, zoom_expr, x_expr, y_expr = "slow pan right-to-left", "1.12", f"(iw-iw/zoom)*(1-{phase})", center_y
                    else:
                        motion_name, zoom_expr, x_expr, y_expr = "slow pan left-to-right", "1.12", f"(iw-iw/zoom)*({phase})", center_y
                zoom = (
                    f"scale={width*2}:{height*2}:force_original_aspect_ratio=increase,"
                    f"crop={width*2}:{height*2},"
                    f"zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':"
                    f"d={frames}:s={width}x{height}:fps={fps},format=yuv420p"
                )
                end_frame = end_frames.get(index)
                if end_frame:
                    end_image = _safe_store(Path(end_frame["path"]), image_generator.IMAGE_DIR)
                    end_offset = max(0.0, duration - min(0.8, duration / 3.0))
                    transition = min(0.8, duration / 3.0)
                    frame_filter = (
                        f"[0:v]{zoom}[v0];[1:v]{zoom}[v1];"
                        f"[v0][v1]xfade=transition=fade:duration={transition:.3f}:"
                        f"offset={end_offset:.3f}[v];"
                        f"[2:a]atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,"
                        f"apad=whole_dur={duration:.3f}[a]"
                    )
                    _run_render_command([
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-loop", "1", "-framerate", str(fps), "-i", str(image),
                        "-loop", "1", "-framerate", str(fps), "-i", str(end_image),
                        "-ss", f"{trim_in:.3f}", "-i", str(audio),
                        "-filter_complex", frame_filter, "-map", "[v]", "-map", "[a]",
                        "-t", f"{duration:.3f}", "-r", str(fps), "-c:v", "libx264",
                        "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                        "-shortest", "-movflags", "+faststart", str(scene_mp4),
                    ], timeout=600)
                else:
                    _run_render_command([
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-loop", "1", "-framerate", str(fps), "-i", str(image),
                        "-ss", f"{trim_in:.3f}", "-i", str(audio), "-vf", zoom,
                        "-af", f"apad=whole_dur={duration:.3f}", "-map", "0:v:0", "-map", "1:a:0",
                        "-t", f"{duration:.3f}", "-r", str(fps), "-c:v", "libx264",
                        "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                        "-shortest", "-movflags", "+faststart", str(scene_mp4),
                    ], timeout=600)
                scene_clips.append(scene_mp4)
                scene_durations.append(duration)

            joined = work / "joined.mp4"
            filters, final_video, final_audio, actual_render_duration = _timeline_transition_graph(scene_durations, [e.get("transition", "crossfade") for e in edits[:-1]])
            # Use the graph helper duration: mixed Cut/Crossfade/Fade Black transitions
            # have different overlaps, and a one-scene render has no transition overlap.
            crossfade_seconds = _transition_crossfade_seconds([e.get("transition", "crossfade") for e in edits[:-1]])
            if len(scene_clips) == 1:
                _run_render_command([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(scene_clips[0]), "-c", "copy", str(joined)], timeout=300)
            else:
                inputs = []
                for clip in scene_clips:
                    inputs.extend(["-i", str(clip)])
                _run_render_command([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *inputs,
                    "-filter_complex", ";".join(filters), "-map", final_video, "-map", final_audio,
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(joined)], timeout=600)
            # Rebuild subtitle timing in the exact edited timeline order. Trimmed/extended
            # scenes use their visible narration span; source audio remains the authoritative voice track.
            edited_scenes = [scenes[edit["number"] - 1] for edit in edits]
            srt_copy = _write_render_subtitles(
                work,
                _build_timeline_srt(
                    edited_scenes, scene_durations,
                    [edit.get("transition", "crossfade") for edit in edits[:-1]],
                ),
            )
            # FFmpeg runs with cwd=work below; use the verified local filename so
            # libass does not need to parse a temporary absolute path.
            if not srt_copy.is_file() or srt_copy.stat().st_size == 0:
                raise HTTPException(status_code=500, detail=f"Subtitle file missing before FFmpeg: {srt_copy}")
            # libass resolves subtitle files independently of subprocess cwd on some FFmpeg builds.
            # Use FFmpeg filter-option escaping directly; wrapping an escaped path in
            # single quotes causes libavfilter to pass quote characters to libass.
            subtitle_filter_path = _escape_subtitle_filter_path(srt_copy)
            subtitle_filter = f"subtitles={subtitle_filter_path}:force_style='FontName=Noto Sans Devanagari,FontSize=24,Outline=2,Shadow=1,Alignment=2'"
            actual_render_duration = max(0.1, actual_render_duration)
            custom_audio_id = workspace.get("custom_audio_asset_id") if workspace else None
            custom_audio = None
            if custom_audio_id:
                with _connect() as conn:
                    custom_row = conn.execute("SELECT id,path,metadata_json FROM phase2_assets WHERE id=? AND owner_username=? AND project_id=? AND asset_type='custom_audio'", (custom_audio_id, owner, project_id)).fetchone()
                if custom_row:
                    custom_audio = {"id": custom_row["id"], "path": custom_row["path"], "metadata": json.loads(custom_row["metadata_json"] or "{}")}
            elif not workspace:
                custom_assets = _latest_project_assets(project_id, owner, "custom_audio")
                custom_audio = next(iter(custom_assets.values()), None)
            if custom_audio:
                custom_path = _safe_store(Path(custom_audio["path"]), AUDIO_DIR)
                graph = _custom_audio_mix_filter(actual_render_duration).replace("{subtitle_filter}", subtitle_filter)
                _run_render_command([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(joined),
                    "-stream_loop", "-1", "-i", str(custom_path), "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(output_path)], timeout=900, cwd=work)
            else:
                ambience_value = os.getenv("SINTU_DOCUMENTARY_AMBIENCE_FILE", "").strip()
                ambience_path = Path(ambience_value).expanduser() if ambience_value else None
                if ambience_path and ambience_path.is_file() and not ambience_path.is_symlink():
                    fade_out_start = max(0.0, actual_render_duration - 1.0)
                    filter_graph = (
                        f"[0:v]{subtitle_filter}[v];"
                        f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo[main];"
                        f"[1:a]volume=0.126,atrim=duration={actual_render_duration:.3f},"
                        f"asetpts=PTS-STARTPTS[amb];"
                        f"[main][amb]amix=inputs=2:duration=first:dropout_transition=2:normalize=0,"
                        f"afade=t=in:st=0:d=1,afade=t=out:st={fade_out_start:.3f}:d=1[a]"
                    )
                    _run_render_command([
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                        "-i", str(joined), "-stream_loop", "-1", "-i", str(ambience_path),
                        "-filter_complex", filter_graph, "-map", "[v]", "-map", "[a]",
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
                        "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
                        str(output_path),
                    ], timeout=900, cwd=work)
                else:
                    _run_render_command([
                        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(joined),
                        "-f", "lavfi", "-i",
                        f"aevalsrc=0.14*sin(2*PI*55*t)+0.09*sin(2*PI*82.41*t)+0.06*sin(2*PI*110*t)+0.035*sin(2*PI*164.81*t)+0.02*sin(2*PI*220*t)+0.012*sin(2*PI*329.63*t)+0.02*sin(2*PI*0.08*t)*sin(2*PI*110*t):s=48000:d={actual_render_duration:.3f}",
                        "-filter_complex",
                        f"[0:v]{subtitle_filter}[v];"
                        f"[0:a]aformat=sample_rates=48000:channel_layouts=stereo[main];"
                        f"[1:a]aformat=sample_rates=48000:channel_layouts=stereo,lowpass=f=900,"
                        f"volume=0.126,afade=t=in:st=0:d=2,"
                        f"afade=t=out:st={max(0.0, actual_render_duration - 2.0):.3f}:d=2[amb];"
                        f"[main][amb]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a]",
                        "-map", "[v]", "-map", "[a]", 
                        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart",
                        str(output_path),
                    ], timeout=900, cwd=work)
        watermark_text = payload.watermark_text.strip() or "SINTU AI"
        logo_path = None
        watermarked_path = VIDEO_DIR / f"sintu-watermarked-{uuid.uuid4().hex}.mp4"
        if payload.watermark_logo_data:
            try:
                header, encoded = payload.watermark_logo_data.split(",", 1)
                if header != "data:image/png;base64":
                    raise ValueError("Only transparent PNG logos are supported.")
                logo_bytes = base64.b64decode(encoded, validate=True)
                if not logo_bytes.startswith(b"\x89PNG\r\n\x1a\n") or len(logo_bytes) > 5 * 1024 * 1024:
                    raise ValueError("PNG logo is invalid or exceeds 5 MB.")
                logo_path = VIDEO_DIR / f"sintu-watermark-{uuid.uuid4().hex}.png"
                logo_path.write_bytes(logo_bytes)
            except (ValueError, TypeError) as exc:
                raise HTTPException(status_code=422, detail=f"Watermark PNG invalid: {str(exc)[:140]}") from None
        text_filter = _watermark_filter(watermark_text, payload.watermark_position, payload.watermark_opacity)
        if logo_path:
            x, y = {"top_left": ("24","24"), "top_right": ("W-w-24","24"),
                    "bottom_left": ("24","H-h-24"), "bottom_right": ("W-w-24","H-h-24")}[payload.watermark_position]
            graph = f"[0:v]{text_filter}[base];[1:v]format=rgba,colorchannelmixer=aa={payload.watermark_opacity:.3f}[logo];[base][logo]overlay=x={x}:y={y}[marked]"
        else:
            graph = f"[0:v]{text_filter}[marked]"
        try:
            _run_render_command([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(output_path),
                *(["-i", str(logo_path)] if logo_path else []),
                "-filter_complex", graph, "-map", "[marked]", "-map", "0:a:0",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-c:a", "copy", "-movflags", "+faststart", str(watermarked_path),
            ], timeout=600)
            if not watermarked_path.is_file() or watermarked_path.stat().st_size < 1024:
                raise HTTPException(status_code=502, detail="SINTU watermark render ने valid MP4 नहीं बनाया।")
            os.replace(watermarked_path, output_path)
        finally:
            watermarked_path.unlink(missing_ok=True)
            if logo_path:
                logo_path.unlink(missing_ok=True)
        if not output_path.is_file() or output_path.stat().st_size < 1024:
            raise HTTPException(status_code=502, detail="FFmpeg ने valid MP4 output नहीं बनाया।")
        verify = subprocess.run([
            ffprobe, "-v", "error", "-show_entries", "format=duration,format_name:stream=codec_type",
            "-of", "json", str(output_path),
        ], capture_output=True, text=True, timeout=20, check=False)
        if verify.returncode != 0:
            raise HTTPException(status_code=502, detail="बनी MP4 FFprobe validation में असफल हुई।")
        probe_data = json.loads(verify.stdout or "{}")
        stream_types = {item.get("codec_type") for item in probe_data.get("streams", [])}
        if not {"video", "audio"}.issubset(stream_types):
            raise HTTPException(status_code=502, detail="Final MP4 में video और audio दोनों streams अनिवार्य हैं; audio/BGM gate असफल।")
        info = json.loads(verify.stdout or "{}")
        actual_duration = float(info.get("format", {}).get("duration") or 0)
        if actual_duration <= 0 or "mp4" not in str(info.get("format", {}).get("format_name", "")):
            raise HTTPException(status_code=502, detail="Output container MP4 नहीं है या duration invalid है।")
        strict_verification = verify_render(output_path, expected_duration=actual_render_duration,
                                            resolution=(width, height), audio_expected=True, tolerance_s=2.0)
        with _connect() as verification_conn:
            verification_conn.execute("""CREATE TABLE IF NOT EXISTS render_verification_events(
                id INTEGER PRIMARY KEY AUTOINCREMENT, project_id TEXT NOT NULL, owner_username TEXT NOT NULL,
                output_path TEXT NOT NULL, verified INTEGER NOT NULL, failure_reason TEXT,
                verification_json TEXT NOT NULL, created_at TEXT NOT NULL)""")
            verification_conn.execute("INSERT INTO render_verification_events(project_id,owner_username,output_path,verified,failure_reason,verification_json,created_at) VALUES(?,?,?,?,?,?,?)",
                (project_id, owner, str(output_path), int(strict_verification["verified"]),
                 strict_verification.get("failure_reason"), json.dumps(strict_verification),
                 datetime.now(timezone.utc).isoformat()))
        if not strict_verification["verified"]:
            output_path.unlink(missing_ok=True)
            raise HTTPException(status_code=502, detail={"render_verified": False,
                "failure_reason": strict_verification.get("failure_reason") or "FFprobe verification failed."})
        with _connect() as conn:
            image_rows = conn.execute("SELECT metadata_json FROM phase2_assets WHERE owner_username=? AND project_id=? AND asset_type IN ('image','start_frame','end_frame') ORDER BY scene_number", (owner, project_id)).fetchall()
        image_sources = [json.loads(row["metadata_json"]).get("source", "unknown") for row in image_rows]
        metadata = {
            "renderer": "ComfyUI + FFmpeg" if payload.engine_mode == "self_hosted_gpu" else "FFmpeg",
            "render_label": "Self-hosted ComfyUI AI video + FFmpeg" if payload.engine_mode == "self_hosted_gpu" else "FFmpeg Motion (Ken Burns / crossfade; not AI video)",
            "source_mode": "self_hosted_comfyui_video" if payload.engine_mode == "self_hosted_gpu" else "ffmpeg_motion",
            "video_source": "self_hosted_comfyui_video" if payload.engine_mode == "self_hosted_gpu" else "ffmpeg_motion",
            "is_image_to_video": payload.engine_mode == "self_hosted_gpu",
            "ai_video_generated": payload.engine_mode == "self_hosted_gpu",
            "image_sources": image_sources,
            "topic": project.get("topic", "Untitled documentary"),
            "visual_style": payload.visual_style or project.get("output", {}).get("visual_style", "2d"),
            "video_format": payload.video_format,
            "selected_voice": payload.voice,
            "watermark_text": watermark_text, "watermark_position": payload.watermark_position,
            "watermark_opacity": payload.watermark_opacity, "engine_mode": payload.engine_mode,
            "aspect": payload.aspect, "width": width, "height": height, "fps": fps,
            "timeline_order": [edit["number"] for edit in edits],
            "timeline_edits_applied": True,
            "start_frames_used": [e["number"] for e in edits if e["number"] in start_frames],
            "end_frames_used": [e["number"] for e in edits if e["number"] in end_frames],
            "end_frames_saved": [e["number"] for e in edits if e["number"] in end_frames],
            "timeline_scene_edits": [
                {"scene": e["number"], "trim_in": e["trim_in"], "trim_out": e["trim_out"],
                 "camera": e["camera"]} for e in edits
            ],
            "duration_seconds": actual_duration, "expected_audio_seconds": round(total_duration, 3),
            "audio_video_sync": "per-scene MP3 muxed with its scene image; scene duration measured from MP3",
            "motion": "ComfyUI-generated moving video per scene" if payload.engine_mode == "self_hosted_gpu" else "mandatory per-scene Ken Burns slow zoom-in, slow zoom-out, pan right-to-left and pan left-to-right", "motion_scene_count": len(scene_clips), "ambient_music_db": -18, "audio_stream_verified": True, "transitions": f"smooth FFmpeg xfade/acrossfade, target 0.8 seconds (actual {crossfade_seconds:.3f}s)", "ambience": "FFmpeg-generated multi-harmonic cinematic ambient music pad mixed at -18 dB; no external music file required", "subtitles": "SRT burned into video",
            "codec": "H.264 yuv420p + AAC 48 kHz stereo", "size_bytes": output_path.stat().st_size, "ffprobe_verification": strict_verification,
        }
        video_id = _save_asset(owner, project_id, 0, "video", output_path, metadata)
    except HTTPException:
        output_path.unlink(missing_ok=True)
        raise
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        output_path.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=f"Video render नहीं बन पाया ({type(exc).__name__}): {str(exc)[:300]}") from None

    return {
        "project_id": project_id, "asset_id": video_id,
        "url": f"/api/phase2/assets/{video_id}",
        "download_url": f"/api/phase2/assets/{video_id}?download=1",
        "renderer": metadata["renderer"], "render_label": metadata["render_label"],
        "source_mode": metadata["source_mode"], "video_source": metadata["video_source"],
        "is_image_to_video": metadata["is_image_to_video"], "ai_video_generated": metadata["ai_video_generated"],
        "image_sources": metadata["image_sources"],
        "aspect": payload.aspect, "width": width, "height": height,
        "duration_seconds": actual_duration, "size_bytes": metadata["size_bytes"],
        "codec": metadata["codec"], "motion": metadata["motion"],
        "motion_scene_count": metadata["motion_scene_count"],
        "timeline_order": metadata["timeline_order"],
        "timeline_scene_edits": metadata["timeline_scene_edits"],
        "start_frames_used": metadata["start_frames_used"],
        "end_frames_used": metadata["end_frames_used"],
        "ambient_music_db": metadata["ambient_music_db"],
        "watermark_text": metadata["watermark_text"], "watermark_position": metadata["watermark_position"],
        "watermark_opacity": metadata["watermark_opacity"], "engine_mode": metadata["engine_mode"],
        "audio_stream_verified": metadata["audio_stream_verified"],
        "notice": ("यह MP4 आपके self-hosted ComfyUI GPU workflow से scene-wise moving video और FFmpeg audio/subtitle/watermark assembly के साथ बनी है।" if payload.engine_mode == "self_hosted_gpu" else "यह MP4 FFmpeg से render हुई है। हर scene में वास्तविक MP3 audio, Ken Burns zoom/pan, smooth scene crossfade, SRT subtitles और auto-generated -18 dB multi-harmonic cinematic ambient music शामिल है।") + " FFprobe ने video और audio दोनों streams की पुष्टि की है।",
    }


def _run_render_job(job_id: str, project_id: str, payload: RenderVideoRequest, owner: str):
    with _RENDER_JOBS_LOCK:
        _RENDER_JOBS[job_id].update(status="running", progress=10, progress_base=10, progress_span=85, message="FFmpeg scene clips, motion, transitions और audio mix तैयार कर रहा है।")
    fake_request = SimpleNamespace(state=SimpleNamespace(user={"username": owner}))
    try:
        project = _project(project_id, fake_request)
        _RENDER_LOCAL.job_id = job_id
        _RENDER_LOCAL.total = len(project["output"]["scenes"]) + 2
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id]["total_steps"] = _RENDER_LOCAL.total
            _RENDER_JOBS[job_id]["completed_steps"] = 0
        result = render_final_video(project_id, payload, fake_request)
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(status="completed", progress=100, message="MP4 तैयार और FFprobe से validate हुई।", result=result)
    except HTTPException as exc:
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(status="failed", progress=100, message=str(exc.detail), error=str(exc.detail))
    except Exception as exc:
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(status="failed", progress=100, message=f"Render failed ({type(exc).__name__}).", error=f"{type(exc).__name__}: {str(exc)[:300]}")
    finally:
        _RENDER_LOCAL.job_id = None
        _RENDER_LOCAL.total = 0


@router.post("/projects/{project_id}/render-jobs", status_code=202)
def start_render_job(project_id: str, payload: RenderVideoRequest, request: Request):
    """Queue MP4 rendering on a dedicated worker and return immediately."""
    _project(project_id, request)
    job_id = uuid.uuid4().hex
    owner = _owner(request)
    with _RENDER_JOBS_LOCK:
        _RENDER_JOBS[job_id] = {
            "job_id": job_id, "project_id": project_id, "owner": owner,
            "status": "queued", "progress": 0,
            "message": "Render queue में जोड़ा गया।", "created_at": datetime.now(timezone.utc).isoformat(),
        }
    _RENDER_EXECUTOR.submit(_run_render_job, job_id, project_id, payload, owner)
    return {"job_id": job_id, "status": "queued", "progress": 0, "message": "Background render शुरू हो गया।"}


@router.get("/projects/{project_id}/render-jobs/{job_id}")
def get_render_job(project_id: str, job_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(status_code=400, detail="Invalid render job ID.")
    with _RENDER_JOBS_LOCK:
        job = _RENDER_JOBS.get(job_id)
        if not job or job.get("project_id") != project_id or job.get("owner") != _owner(request):
            raise HTTPException(status_code=404, detail="Render job नहीं मिला।")
        return {key: value for key, value in job.items() if key != "owner"}


def _chunk_autofilm_master(job_id: str, owner: str, project_id: str, rendered: dict, scenes: list[dict]) -> dict:
    """Checkpoint the verified master as <=10s segments and reassemble it safely."""
    source_asset_id = str(rendered.get("asset_id") or "")
    with _connect() as conn:
        row = conn.execute(
            "SELECT path FROM phase2_assets WHERE id=? AND owner_username=? AND project_id=? AND asset_type='video'",
            (source_asset_id, owner, project_id),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=409, detail="Verified source MP4 asset is unavailable for chunk editing.")
    source_path = _safe_store(Path(row["path"]), VIDEO_DIR)
    audio_assets = _latest_project_assets(project_id, owner, "audio")
    image_assets = _latest_project_assets(project_id, owner, "image")
    scene_durations = []
    audio_paths = {}
    image_paths = {}
    for scene_number in range(1, len(scenes) + 1):
        audio = audio_assets.get(scene_number)
        image = image_assets.get(scene_number)
        scene_durations.append(float((audio or {}).get("metadata", {}).get("duration_seconds") or 0))
        if audio:
            audio_paths[scene_number] = str(audio.get("path") or "")
        if image:
            image_paths[scene_number] = str(image.get("path") or "")

    def report_progress(done: int, total: int, message: str) -> None:
        with _RENDER_JOBS_LOCK:
            job = _RENDER_JOBS.get(job_id)
            if job:
                job["progress"] = min(97, 90 + int(7 * done / max(1, total)))
                job["message"] = message + " · Final FFprobe Check"
                job["chunk_progress"] = {"completed": done, "total": total}
        _persist_auto_film_job(job_id)

    chunked = chunk_auto_editor.process_video(
        job_id, owner, source_path, VIDEO_DIR / "autofilm-chunks",
        duration_s=float(rendered.get("duration_seconds") or 0), scenes=scenes,
        scene_durations=scene_durations, image_paths=image_paths, audio_paths=audio_paths,
        ffmpeg=os.getenv("SINTU_FFMPEG_BIN", "ffmpeg"),
        ffprobe=os.getenv("SINTU_FFPROBE_BIN", "ffprobe"), progress=report_progress,
    )
    final_path = Path(chunked["path"])
    final_asset_id = _save_asset(owner, project_id, 0, "video", final_path, {
        "renderer": "ffmpeg_chunk_auto_editor", "render_label": "10-second checkpointed H.264/AAC chunks",
        "codec": "H.264/AAC", "ffprobe_verified": True, "duration_seconds": chunked["duration_seconds"],
        "source_asset_id": source_asset_id, "chunk_count": chunked["chunk_count"],
        "watermark_text": rendered.get("watermark_text", "SINTU AI"),
        "watermark_position": rendered.get("watermark_position", "bottom_right"),
        "watermark_opacity": rendered.get("watermark_opacity", 0.75),
        "subtitles_preserved": True, "audio_stream_verified": True,
        "transition_note": chunked["transition_note"],
    })
    final_video = dict(rendered)
    final_video.update(
        asset_id=final_asset_id, url=f"/api/phase2/assets/{final_asset_id}",
        download_url=f"/api/phase2/assets/{final_asset_id}?download=1",
        size_bytes=final_path.stat().st_size, duration_seconds=chunked["duration_seconds"],
        codec="H.264/AAC", ffprobe_verified=True, audio_stream_verified=True,
        chunk_count=chunked["chunk_count"], chunked=True,
        chunk_notice="Every segment is <=10 seconds, independently FFprobe-verified, then stitched. Original scene crossfades, voice, subtitles and watermark are preserved.",
    )
    return {"video": final_video, "chunk_source_asset_id": source_asset_id,
            "chunk_count": chunked["chunk_count"], "chunk_progress": {"completed": chunked["chunk_count"], "total": chunked["chunk_count"]}}


def _run_chunk_resume_job(job_id: str, owner: str):
    try:
        with _RENDER_JOBS_LOCK:
            job = _RENDER_JOBS[job_id]
            partial = dict(job.get("result") or {})
        project_id = str(job.get("project_id") or partial.get("project_id") or "")
        rendered = dict(partial.get("video") or {})
        source_asset_id = str(partial.get("chunk_source_asset_id") or rendered.get("asset_id") or "")
        if not project_id or not source_asset_id:
            raise HTTPException(status_code=409, detail="No saved verified source MP4 exists; this job cannot resume at the chunk stage.")
        with _connect() as conn:
            row = conn.execute("SELECT path FROM phase2_assets WHERE id=? AND owner_username=? AND project_id=? AND asset_type='video'", (source_asset_id, owner, project_id)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Saved source MP4 is missing; chunk resume is unavailable.")
        source_path = _safe_store(Path(row["path"]), VIDEO_DIR)
        fake_request = SimpleNamespace(state=SimpleNamespace(user={"username": owner}))
        project = _project(project_id, fake_request)
        scenes = project["output"]["scenes"]
        # Reuse the original source ID while the helper re-checkpoints only missing/invalid chunks.
        rendered["asset_id"] = source_asset_id
        result_chunk = _chunk_autofilm_master(job_id, owner, project_id, rendered, scenes)
        partial.update(result_chunk)
        with _RENDER_JOBS_LOCK:
            job = _RENDER_JOBS[job_id]
            job.update(status="completed", progress=100, message="All 10-second chunks stitched; final MP4 passed FFprobe.", error=None, result=partial)
        _persist_auto_film_job(job_id)
    except Exception as exc:
        with _RENDER_JOBS_LOCK:
            job = _RENDER_JOBS.get(job_id)
            if job:
                job.update(status="failed", progress=min(99, int(job.get("progress", 0))), message="Chunk resume failed.", error=str(getattr(exc, "detail", exc))[:1200])
        _persist_auto_film_job(job_id)


def _run_auto_film_job(job_id: str, payload: AutoFilmRequest, owner: str):
    fake_request = SimpleNamespace(state=SimpleNamespace(user={"username": owner}))
    try:
        _check_auto_film_cancelled(job_id)
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(status="running", progress=5, message="Step 0/1 · Wikipedia और Wikimedia research शुरू।")
        _persist_auto_film_job(job_id)
        _RENDER_LOCAL.voice_fallback_notice = ""
        generate_payload = phase1_studio.GenerateInput(
            topic=payload.topic, video_format=payload.video_format, language=payload.language,
            tone=f"{payload.tone}; target duration {payload.target_duration_minutes} minutes", mode="CREATE", provider=payload.provider,
            visual_style=payload.visual_style,
        )
        project_result = phase1_studio.generate(generate_payload, fake_request)
        _check_auto_film_cancelled(job_id)
        project_id = project_result["id"]
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(project_id=project_id, progress=25, message="Research sources मिले; original script और scene prompts सेव हुए।")
        _persist_auto_film_job(job_id)
        _RENDER_LOCAL.job_id = job_id
        _RENDER_LOCAL.progress_base = 25
        _RENDER_LOCAL.progress_span = 30
        _RENDER_LOCAL.total = len(project_result["output"]["scenes"]) * 2
        _RENDER_LOCAL.completed = 0
        auto_result = auto_produce_project(
            project_id, AutoProduceRequest(
                voice=payload.voice, rate=payload.rate, aspect=payload.aspect,
                visual_style=payload.visual_style,
            ), fake_request,
        )
        auto_result["voice_fallback_notice"] = getattr(_RENDER_LOCAL, "voice_fallback_notice", "")
        _check_auto_film_cancelled(job_id)
        rejected_images = []
        for item in auto_result.get("images", []):
            if item.get("ai_generated_by_sintu"):
                continue
            provenance = item.get("license_provenance")
            reusable_commons = (
                item.get("source") == "wikimedia"
                and isinstance(provenance, dict)
                and bool(provenance.get("license"))
                and bool(provenance.get("source_url"))
                and bool(provenance.get("file_url"))
            )
            if not reusable_commons:
                rejected_images.append(item.get("scene"))
        if rejected_images:
            raise HTTPException(
                status_code=503,
                detail="Complete Auto Film में हर scene के लिए Cloudflare FLUX AI या स्पष्ट reusable-license Wikimedia फोटो जरूरी है। बिना license/provenance वाले scenes " + ", ".join(map(str, rejected_images)) + " final MP4 में शामिल नहीं हुए।",
            )
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(progress=55, message="Voice, SRT और उपलब्ध zero-cost scene images तैयार। अब FFmpeg render शुरू।")
        _persist_auto_film_job(job_id)
        _RENDER_LOCAL.job_id = job_id
        _RENDER_LOCAL.progress_base = 60
        _RENDER_LOCAL.progress_span = 35
        _RENDER_LOCAL.total = len(project_result["output"]["scenes"]) + 2
        _RENDER_LOCAL.completed = 0
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id]["progress_base"] = 60
            _RENDER_JOBS[job_id]["progress_span"] = 35
            _RENDER_JOBS[job_id]["total_steps"] = _RENDER_LOCAL.total
            _RENDER_JOBS[job_id]["completed_steps"] = 0
        _check_auto_film_cancelled(job_id)
        rendered = render_final_video(
            project_id, RenderVideoRequest(
                aspect=payload.aspect, video_format=payload.video_format,
                visual_style=payload.visual_style, voice=payload.voice,
                watermark_text=payload.watermark_text,
                watermark_position=payload.watermark_position,
                watermark_opacity=payload.watermark_opacity,
                watermark_logo_data=payload.watermark_logo_data,
            ), fake_request
        )
        _check_auto_film_cancelled(job_id)
        # Persist the verified master before chunking so a Termux restart can resume from it.
        partial_result = {
            "project_id": project_id, "project_url": f"/phase2?project={project_id}",
            "research_source_count": project_result.get("research_source_count", 0),
            "visual_style": payload.visual_style, "video_format": payload.video_format,
            "target_duration_minutes": payload.target_duration_minutes,
            "auto_produce": auto_result, "video": rendered,
            "chunk_source_asset_id": rendered.get("asset_id"),
        }
        with _RENDER_JOBS_LOCK:
            _RENDER_JOBS[job_id].update(result=partial_result, progress=90, message="Master MP4 verified · preparing resumable 10-second chunks.")
        _persist_auto_film_job(job_id)
        chunk_result = _chunk_autofilm_master(job_id, owner, project_id, rendered, project_result["output"]["scenes"])
        result = {**partial_result, **chunk_result}
        with _RENDER_JOBS_LOCK:
            # Serialize the final success transition against Owner cancellation.
            # If cancellation won the lock first, never publish a completed result.
            job = _RENDER_JOBS[job_id]
            if job.get("cancel_requested"):
                job.update(
                    status="cancelled",
                    progress=100,
                    message="Owner ने Auto Film job cancel किया।",
                    error=None,
                )
            else:
                job.update(
                    status="completed",
                    progress=100,
                    message="Complete Auto Film pipeline finished; MP4 passed FFprobe validation.",
                    result=result,
                )
        _persist_auto_film_job(job_id)
    except HTTPException as exc:
        with _RENDER_JOBS_LOCK:
            cancelled = exc.status_code == 409 or bool(_RENDER_JOBS.get(job_id, {}).get("cancel_requested"))
            current_progress = int(_RENDER_JOBS[job_id].get("progress", 0))
            _RENDER_JOBS[job_id].update(
                status="cancelled" if cancelled else "failed",
                progress=100 if cancelled else min(99, current_progress),
                message="Owner ने Auto Film job cancel किया।" if cancelled else "Auto Film failed.",
                error=None if cancelled else str(exc.detail),
            )
        _persist_auto_film_job(job_id)
    except Exception as exc:
        with _RENDER_JOBS_LOCK:
            current_progress = int(_RENDER_JOBS[job_id].get("progress", 0))
            _RENDER_JOBS[job_id].update(
                status="failed", progress=min(99, current_progress),
                message="Auto Film failed.",
                error=f"{type(exc).__name__}: {str(exc)[:300]}",
            )
        _persist_auto_film_job(job_id)
    finally:
        _RENDER_LOCAL.job_id = None
        _RENDER_LOCAL.total = 0


@router.post("/auto-film", status_code=202)
def start_auto_film(payload: AutoFilmRequest, request: Request):
    """One-topic pipeline: live research, original script, scene media and final MP4."""
    job_id = uuid.uuid4().hex
    owner = _owner(request)
    with _RENDER_JOBS_LOCK:
        _RENDER_JOBS[job_id] = {
            "job_id": job_id, "project_id": None, "owner": owner,
            "status": "queued", "progress": 0, "cancel_requested": False,
            "payload": payload.model_dump(),
            "message": "Complete Auto Film queue में जोड़ा गया।",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
    _persist_auto_film_job(job_id)
    _RENDER_EXECUTOR.submit(_run_auto_film_job, job_id, payload, owner)
    return {"job_id": job_id, "status": "queued", "progress": 0, "message": "Complete Auto Film background job शुरू हुआ।"}


@router.post("/auto-film/{job_id}/cancel")
def cancel_auto_film_job(job_id: str, request: Request):
    """Request cooperative cancellation of the caller's Auto Film job."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(status_code=400, detail="Invalid Auto Film job ID.")
    with _RENDER_JOBS_LOCK:
        job = _RENDER_JOBS.get(job_id)
        if not job or job.get("owner") != _owner(request):
            raise HTTPException(status_code=404, detail="Auto Film job नहीं मिला।")
        if job.get("status") in {"completed", "failed", "blocked", "cancelled"}:
            return {"job_id": job_id, "status": job["status"], "cancelled": False}
        job["cancel_requested"] = True
        job["status"] = "cancelling"
        job["message"] = "Owner cancellation requested; current safe processing step will stop."
    _persist_auto_film_job(job_id)
    return {"job_id": job_id, "status": "cancelling", "cancelled": True}


@router.post("/auto-film/{job_id}/resume", status_code=202)
def resume_auto_film_job(job_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(status_code=400, detail="Invalid Auto Film job ID.")
    owner = _owner(request)
    with _RENDER_JOBS_LOCK:
        job = _RENDER_JOBS.get(job_id)
    if not job:
        job = durable_render_queue.get_auto_film_job(owner, job_id)
        if job:
            with _RENDER_JOBS_LOCK:
                _RENDER_JOBS[job_id] = dict(job)
    if not job or job.get("owner") != owner:
        raise HTTPException(status_code=404, detail="Auto Film job नहीं मिला।")
    if job.get("status") not in {"interrupted", "failed"}:
        raise HTTPException(status_code=409, detail="Only an interrupted or failed chunk job can be resumed.")
    partial = job.get("result") if isinstance(job.get("result"), dict) else {}
    if not (partial.get("chunk_source_asset_id") or (partial.get("video") or {}).get("asset_id")):
        raise HTTPException(status_code=409, detail="A verified master MP4 was not saved; resume is available only after the master render stage.")
    with _RENDER_JOBS_LOCK:
        job.update(status="queued", progress=max(90, int(job.get("progress", 0))), error=None, message="Resuming verified 10-second chunks…")
    _persist_auto_film_job(job_id)
    _RENDER_EXECUTOR.submit(_run_chunk_resume_job, job_id, owner)
    return {"job_id": job_id, "status": "queued", "message": "Saved verified chunks will be reused; only missing or invalid chunks will render."}


@router.get("/auto-film/{job_id}")
def get_auto_film_job(job_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(status_code=400, detail="Invalid Auto Film job ID.")
    owner = _owner(request)
    with _RENDER_JOBS_LOCK:
        job = _RENDER_JOBS.get(job_id)
    if not job:
        job = durable_render_queue.get_auto_film_job(owner, job_id)
        if job:
            with _RENDER_JOBS_LOCK:
                _RENDER_JOBS[job_id] = dict(job)
    if not job or job.get("owner") != owner:
        raise HTTPException(status_code=404, detail="Auto Film job नहीं मिला।")
    public_job = {key: value for key, value in job.items() if key not in {"owner", "cancel_requested", "progress_base", "progress_span", "total_steps", "completed_steps", "payload"}}
    public_job["chunks"] = [{key: row.get(key) for key in ("chunk_index", "duration_s", "status", "error", "updated_at")} for row in chunk_auto_editor.list_chunks(job_id, owner)]
    public_job["resume_available"] = bool(job.get("status") in {"interrupted", "failed"} and ((job.get("result") or {}).get("chunk_source_asset_id") or (((job.get("result") or {}).get("video") or {}).get("asset_id"))))
    return public_job


@router.get("/library/videos")
def list_saved_videos(request: Request):
    """List the signed-in user's durable MP4 library."""
    ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT a.id,a.project_id,a.path,a.metadata_json,a.created_at,p.topic "
            "FROM phase2_assets a LEFT JOIN phase1_projects p ON p.id=a.project_id "
            "WHERE a.owner_username=? AND a.asset_type='video' ORDER BY a.created_at DESC",
            (_owner(request),),
        ).fetchall()
    videos = []
    for row in rows:
        path = Path(row["path"])
        base = VIDEO_DIR if path.resolve().is_relative_to(VIDEO_DIR.resolve()) else DATA_DIR / "generated_videos" / "phase4"
        try:
            _safe_store(path, base)
            metadata = json.loads(row["metadata_json"] or "{}")
        except (HTTPException, ValueError, TypeError):
            continue
        videos.append({
            "asset_id": row["id"], "project_id": row["project_id"],
            "topic": row["topic"] or metadata.get("topic") or "Untitled documentary",
            "created_at": row["created_at"], "duration_seconds": metadata.get("duration_seconds"),
            "visual_style": metadata.get("visual_style") or metadata.get("style") or "2d",
            "aspect": metadata.get("aspect"), "width": metadata.get("width"),
            "height": metadata.get("height"), "renderer": metadata.get("renderer", "FFmpeg"),
            "url": f"/api/phase2/assets/{row['id']}",
            "download_url": f"/api/phase2/assets/{row['id']}?download=1",
        })
    return {"videos": videos, "storage": "SQLite + data/videos", "count": len(videos)}


@router.delete("/library/videos/{asset_id}")
def delete_saved_video(asset_id: str, request: Request):
    """Delete only the caller's saved MP4 and its library row."""
    if not re.fullmatch(r"[a-f0-9]{32}", asset_id):
        raise HTTPException(status_code=400, detail="Invalid video asset ID.")
    ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "SELECT path FROM phase2_assets WHERE id=? AND owner_username=? AND asset_type='video'",
            (asset_id, _owner(request)),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Saved video नहीं मिली।")
        path = Path(row["path"])
        base = VIDEO_DIR if path.resolve().is_relative_to(VIDEO_DIR.resolve()) else DATA_DIR / "generated_videos" / "phase4"
        safe_path = _safe_store(path, base)
        conn.execute("DELETE FROM phase2_assets WHERE id=? AND owner_username=?", (asset_id, _owner(request)))
    safe_path.unlink(missing_ok=True)
    return {"deleted": True, "asset_id": asset_id}


@router.get("/assets/{asset_id}")
def get_asset(asset_id: str, request: Request, download: int = 0):
    if not re.fullmatch(r"[a-f0-9]{32}", asset_id):
        raise HTTPException(status_code=400, detail="Invalid media asset ID.")
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM phase2_assets WHERE id=? AND owner_username=?", (asset_id, _owner(request))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Media asset not found.")
    kind = row["asset_type"]
    base = AUDIO_DIR if kind in {"audio", "subtitle", "custom_audio"} else image_generator.IMAGE_DIR
    stored_path = Path(row["path"])
    if kind in {"video", "external_clip"}:
        base = VIDEO_DIR if stored_path.resolve().is_relative_to(VIDEO_DIR.resolve()) else DATA_DIR / "generated_videos" / "phase4"
    path = _safe_store(stored_path, base)
    mime = ("audio/wav" if stored_path.suffix.lower() == ".wav" else "audio/mp4" if stored_path.suffix.lower() in {".m4a", ".mp4"} else "audio/mpeg") if kind in {"audio", "custom_audio"} else "application/x-subrip; charset=utf-8" if kind == "subtitle" else "video/mp4" if kind in {"video", "external_clip"} else "image/jpeg"
    suffix = path.suffix.lower()
    filename = f"sintu-{kind}-scene-{row['scene_number']}{suffix}"
    return FileResponse(path, media_type=mime, filename=filename if download else None)


@router.get("/projects/{project_id}/flow-workspace")
def get_flow_workspace(project_id: str, request: Request):
    _project(project_id, request); ensure_schema(); owner = _owner(request)
    with _connect() as conn:
        row = conn.execute("SELECT workspace_json, updated_at FROM phase2_flow_workspace WHERE project_id=? AND owner_username=?", (project_id, owner)).fetchone()
    return {"workspace": json.loads(row["workspace_json"]) if row else {}, "updated_at": row["updated_at"] if row else None}

@router.put("/projects/{project_id}/flow-workspace")
def put_flow_workspace(project_id: str, payload: FlowWorkspaceRequest, request: Request):
    _project(project_id, request); ensure_schema(); owner = _owner(request); workspace = dict(payload.workspace)
    scenes = workspace.get("scenes", [])
    if not isinstance(scenes, list) or len(scenes) > MAX_SCENES: raise HTTPException(status_code=422, detail="अधिकतम 80 scenes सेव हो सकते हैं।")
    workspace["ingredients"] = [{k:v for k,v in item.items() if k != "image"} for item in workspace.get("ingredients", []) if isinstance(item, dict)]
    encoded = json.dumps(workspace, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > 2_000_000: raise HTTPException(status_code=413, detail="Flow workspace 2 MB से बड़ा है।")
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        existing = conn.execute("SELECT workspace_json FROM phase2_flow_workspace WHERE project_id=? AND owner_username=?", (project_id, owner)).fetchone()
        previous = json.loads(existing["workspace_json"]) if existing else {}
        if "custom_audio_asset_id" not in workspace and previous.get("custom_audio_asset_id"):
            workspace["custom_audio_asset_id"] = previous["custom_audio_asset_id"]
        encoded = json.dumps(workspace, ensure_ascii=False, separators=(",", ":"))
        conn.execute("INSERT INTO phase2_flow_workspace(project_id,owner_username,workspace_json,updated_at) VALUES(?,?,?,?) ON CONFLICT(project_id,owner_username) DO UPDATE SET workspace_json=excluded.workspace_json, updated_at=excluded.updated_at", (project_id, owner, encoded, now))
    return {"saved": True, "storage": "SQLite", "updated_at": now, "scene_count": len(scenes)}


@router.post("/projects/{project_id}/flow-audio")
def upload_flow_audio(project_id: str, payload: FlowAudioUploadRequest, request: Request):
    _project(project_id, request); ensure_schema()
    match = re.match(r"^data:(audio/(?:mpeg|wav|mp4|x-m4a));base64,([A-Za-z0-9+/=]+)$", payload.audio_data)
    if not match:
        raise HTTPException(status_code=422, detail="केवल MP3/WAV/M4A audio upload करें।")
    try:
        raw = base64.b64decode(match.group(2), validate=True)
    except Exception:
        raise HTTPException(status_code=422, detail="Audio data सही नहीं है।") from None
    if not raw or len(raw) > 20 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio 20 MB से छोटी रखें।")
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(payload.filename).name)[:100] or "custom-audio.mp3"
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    path = AUDIO_DIR / f"flow-{uuid.uuid4().hex}-{safe_name}"
    path.write_bytes(raw)
    owner = _owner(request)
    asset_id = _save_asset(owner, project_id, 0, "custom_audio", path, {"filename": safe_name, "source": "user_upload"})
    with _connect() as conn:
        row = conn.execute("SELECT workspace_json FROM phase2_flow_workspace WHERE project_id=? AND owner_username=?", (project_id, owner)).fetchone()
        workspace = json.loads(row["workspace_json"]) if row else {}
        workspace["custom_audio_asset_id"] = asset_id
        conn.execute("INSERT INTO phase2_flow_workspace(project_id,owner_username,workspace_json,updated_at) VALUES(?,?,?,?) ON CONFLICT(project_id,owner_username) DO UPDATE SET workspace_json=excluded.workspace_json,updated_at=excluded.updated_at", (project_id, owner, json.dumps(workspace, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
    return {"saved": True, "asset_id": asset_id, "url": f"/api/phase2/assets/{asset_id}", "notice": "Custom audio linked to SQLite Flow workspace and mixed under narration during Final MP4 render."}

@router.post("/projects/{project_id}/flow-video")
def upload_flow_video(project_id: str, payload: FlowVideoUploadRequest, request: Request):
    """Persist a user-supplied MP4 clip and attach it to the selected timeline scene."""
    project = _project(project_id, request)
    ensure_schema()
    match = re.match(r"^data:video/mp4;base64,([A-Za-z0-9+/=]+)$", payload.video_data)
    if not match:
        raise HTTPException(status_code=415, detail="केवल MP4 video upload करें।")
    try:
        raw = base64.b64decode(match.group(1), validate=True)
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="MP4 data सही नहीं है।") from None
    if len(raw) < 16 or len(raw) > 100 * 1024 * 1024 or b"ftyp" not in raw[:64]:
        raise HTTPException(status_code=413 if len(raw) > 100 * 1024 * 1024 else 415,
                            detail="Valid MP4 clip आवश्यक है (अधिकतम 100 MB)।")
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(payload.filename).name)[:100] or "external-clip.mp4"
    VIDEO_DIR.joinpath("clips").mkdir(parents=True, exist_ok=True)
    path = VIDEO_DIR / "clips" / f"flow-{uuid.uuid4().hex}-{safe_name}"
    path.write_bytes(raw)
    owner = _owner(request)
    asset_id = _save_asset(owner, project_id, 0, "external_clip", path,
                           {"filename": safe_name, "source": "external_editor_upload", "mime_type": "video/mp4"})
    return {"saved": True, "asset_id": asset_id, "url": f"/api/phase2/assets/{asset_id}",
            "notice": "MP4 clip SQLite में सेव हुआ। इसे Timeline scene से attach करें।"}

@router.get("/video-capabilities")
def video_capabilities():
    """Read-only video connector status; never starts a provider job."""
    return {"image_to_video": video_generator.image_to_video_status(),
            "video_generation": video_generator.video_status(),
            "ffmpeg_motion": {"available": True, "is_image_to_video": False,
                              "label": "FFmpeg Ken Burns / crossfade (not AI I2V)"}}


@router.get("/capabilities")
def capabilities():
    try:
        import edge_tts  # noqa: F401
        edge_ready = True
    except ImportError:
        edge_ready = False
    image = comfyui_client.image_workflow_status()
    return {"edge_tts_installed": edge_ready, "edge_tts_online": True,
        "voices": {"pratham": "hi-IN-MadhurNeural", "priyamvada": "hi-IN-SwaraNeural"},
        "local_ai_image_available": bool(image.get("available")),
        "image_engine": "ComfyUI local AI" if image.get("available") else None,
        "paid_api_fallback": False, "image_notice": image.get("reason") or "Images require a ready local ComfyUI workflow."}
