"""Phase 2: zero-cost Hindi voice, subtitles and local AI image studio.

Edge TTS is an online no-key service. Images are generated only by a ready local
ComfyUI workflow; this module never calls a paid or metered image provider.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import phase1_studio
from . import comfyui_client, image_generator

router = APIRouter(prefix="/api/phase2", tags=["Phase 2 Visuals Voice Audio"])
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
AUDIO_DIR = DATA_DIR / "generated_audio" / "phase2"
IMAGE_DIR = DATA_DIR / "generated_images" / "phase2"
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_SCENES = 80
VOICE_MAP = {
    "pratham": "hi-IN-MadhurNeural",
    "male": "hi-IN-MadhurNeural",
    "priyamvada": "hi-IN-SwaraNeural",
    "female": "hi-IN-SwaraNeural",
}


def _connect():
    conn = phase1_studio._connect()
    conn.row_factory = __import__("sqlite3").Row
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
    return project


class VoiceRequest(BaseModel):
    voice: str = Field(default="pratham", min_length=3, max_length=20)
    rate: str = Field(default="+0%", pattern=r"^[+-](?:[0-9]|[1-9][0-9]|100)%$")


def _srt_timestamp(seconds: float) -> str:
    millis = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(millis, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, ms = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def build_scene_srt(scenes: list[dict]) -> str:
    """Create scene-aligned SRT; timing follows planned scene durations, not word alignment."""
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


def _safe_store(path: Path, base: Path):
    resolved = path.resolve()
    if path.is_symlink() or not resolved.is_relative_to(base.resolve()) or not resolved.is_file():
        raise HTTPException(status_code=404, detail="Media file नहीं मिली।")
    return resolved


def _save_asset(owner: str, project_id: str, scene_number: int, asset_type: str, path: Path, metadata: dict) -> str:
    asset_id = uuid.uuid4().hex
    with _connect() as conn:
        conn.execute(
            "INSERT INTO phase2_assets(id,owner_username,project_id,scene_number,asset_type,path,metadata_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (asset_id, owner, project_id, scene_number, asset_type, str(path), json.dumps(metadata, ensure_ascii=False), datetime.now(timezone.utc).isoformat()),
        )
    return asset_id


def _scene_text(scene: dict) -> str:
    text = str(scene.get("dialogue_or_narration") or scene.get("narration") or "").strip()
    if not text or len(text) > 4000:
        raise ValueError("हर scene का dialogue 1 से 4000 characters का होना चाहिए।")
    return text


def _generate_edge_mp3(text: str, voice: str, rate: str, output: Path):
    try:
        import edge_tts
    except ImportError:
        raise HTTPException(status_code=503, detail="edge-tts इंस्टॉल नहीं है। requirements.txt install करें।") from None

    async def run():
        communicate = edge_tts.Communicate(text, voice, rate=rate)
        await communicate.save(str(output))

    try:
        asyncio.run(run())
    except RuntimeError:
        # FastAPI sync endpoints normally run in a worker thread; keep a safe fallback.
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(run())
        finally:
            loop.close()
    except Exception as exc:
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail=f"Edge TTS generation failed ({type(exc).__name__}). इंटरनेट/सेवा जाँचें।") from None
    try:
        size = output.stat().st_size
        with output.open("rb") as stream:
            header = stream.read(4)
    except OSError:
        raise HTTPException(status_code=502, detail="Edge TTS ने audio file नहीं बनाई।") from None
    if size < 44 or size > MAX_AUDIO_BYTES or not (header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0)):
        output.unlink(missing_ok=True)
        raise HTTPException(status_code=502, detail="Edge TTS output MP3 validation में असफल हुआ।")
    return size


@router.get("/projects")
def projects(request: Request):
    return phase1_studio.list_projects(request)


@router.get("/projects/{project_id}")
def load_project(project_id: str, request: Request):
    project = _project(project_id, request)
    return {
        "id": project["id"], "topic": project["topic"], "language": project["language"],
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
            text = _scene_text(scene)
            asset_id = uuid.uuid4().hex
            output = AUDIO_DIR / f"{asset_id}.mp3"
            size = _generate_edge_mp3(text, voice_id, payload.rate, output)
            generated.append((index, output, {"voice_alias": "Pratham" if key in {"pratham", "male"} else "Priyamvada",
                "voice_id": voice_id, "provider": "Microsoft Edge TTS online", "model": "Neural Hindi",
                "scene": index, "size_bytes": size, "rate": payload.rate}))
    except Exception:
        for _, path, _ in generated:
            path.unlink(missing_ok=True)
        raise

    audio_assets = []
    owner = _owner(request)
    for scene_number, path, metadata in generated:
        asset_id = _save_asset(owner, project_id, scene_number, "audio", path, metadata)
        audio_assets.append({"scene": scene_number, "asset_id": asset_id, "url": f"/api/phase2/assets/{asset_id}", "download_url": f"/api/phase2/assets/{asset_id}?download=1", **metadata})

    srt_text = build_scene_srt(scenes)
    srt_path = AUDIO_DIR / f"{uuid.uuid4().hex}.srt"
    srt_path.write_text(srt_text, encoding="utf-8")
    srt_id = _save_asset(owner, project_id, 0, "subtitle", srt_path, {
        "format": "SRT", "timing": "scene-duration approximation; not word-level alignment",
        "provider": "SINTU local subtitle formatter"})
    return {"project_id": project_id, "voice": key, "voice_id": voice_id,
        "provider": "Microsoft Edge TTS online", "audio": audio_assets,
        "subtitle": {"asset_id": srt_id, "url": f"/api/phase2/assets/{srt_id}",
            "download_url": f"/api/phase2/assets/{srt_id}?download=1", "timing": "scene-duration approximation"},
        "notice": "Edge TTS online है; internet और service availability जरूरी है। SRT समय scene की planned duration पर आधारित है, शब्द-स्तर पर synchronized नहीं।"}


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
        prompt_record = next((p for p in prompts if isinstance(p, dict) and str(p.get("scene")) == str(scene.get("scene", index))), {})
        base_prompt = str(prompt_record.get("prompt") or scene.get("visual_description") or "").strip()
        if not base_prompt:
            continue
        full_prompt = (style_lock + "Character continuity: " + character_lock + " Scene: " + base_prompt
            + " No text, letters, subtitles, logos or watermarks.").strip()
        if len(full_prompt) > 3000:
            full_prompt = full_prompt[:3000]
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
    base = AUDIO_DIR if kind in {"audio", "subtitle"} else image_generator.IMAGE_DIR
    path = _safe_store(Path(row["path"]), base)
    mime = "audio/mpeg" if kind == "audio" else "application/x-subrip; charset=utf-8" if kind == "subtitle" else "image/jpeg"
    suffix = path.suffix.lower()
    filename = f"sintu-{kind}-scene-{row['scene_number']}{suffix}"
    return FileResponse(path, media_type=mime, filename=filename if download else None)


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
