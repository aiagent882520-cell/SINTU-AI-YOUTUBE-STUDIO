"""Source-preserving image motion planning and honest I2V readiness."""
from __future__ import annotations
import os, io, uuid, sqlite3, hashlib, json, shutil
from pathlib import Path
from datetime import datetime, timezone
from fastapi import APIRouter, UploadFile, File, HTTPException
from pydantic import BaseModel, Field
from .ai_brain import generate_text, ProviderNotConfigured, ProviderRequestError

router = APIRouter(prefix="/api/i2v", tags=["I2V Studio"])
ROOT = Path(__file__).resolve().parent.parent
MAX_IMAGE = 25 * 1024 * 1024

def _now(): return datetime.now(timezone.utc).isoformat()
def _db():
    root = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / "sintu_studio.db"
def _asset_dir():
    path = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve() / "i2v_assets"
    path.mkdir(parents=True, exist_ok=True)
    return path
def ensure_schema():
    with sqlite3.connect(_db()) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS i2v_assets(asset_id TEXT PRIMARY KEY,asset_path TEXT NOT NULL,mime_type TEXT NOT NULL,sha256 TEXT NOT NULL,created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS i2v_conditioning(condition_id TEXT PRIMARY KEY,asset_id TEXT NOT NULL,frame_role TEXT NOT NULL,asset_path TEXT NOT NULL,motion_instructions TEXT NOT NULL,created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS i2v_jobs(job_id TEXT PRIMARY KEY,job_type TEXT NOT NULL,source_path TEXT NOT NULL,payload_json TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL)")

@router.post("/upload", status_code=201)
async def upload_image(file: UploadFile = File(...)):
    ensure_schema()
    extensions = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif", "image/bmp": ".bmp"}
    if file.content_type not in extensions:
        raise HTTPException(415, detail="Unsupported image type; use JPEG, PNG, WEBP, GIF or BMP.")
    raw = await file.read(MAX_IMAGE + 1)
    if not raw or len(raw) > MAX_IMAGE:
        raise HTTPException(413, detail="Image must be between 1 byte and 25 MB.")
    try:
        from PIL import Image
        Image.open(io.BytesIO(raw)).verify()
    except Exception:
        raise HTTPException(415, detail="Uploaded bytes are not a valid image.") from None
    asset_id = uuid.uuid4().hex
    path = _asset_dir() / (asset_id + extensions[file.content_type])
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    with sqlite3.connect(_db()) as conn:
        conn.execute("INSERT INTO i2v_assets VALUES(?,?,?,?,?)", (asset_id, str(path), file.content_type, digest, _now()))
    return {"asset_id": asset_id, "sha256": digest, "bytes": len(raw), "original_preserved": True}

class MotionInput(BaseModel):
    intensity: str = Field(default="natural", pattern="^(subtle|natural|medium|strong|cinematic)$")
    mode: str = Field(default="whole", pattern="^(whole|subject|background|foreground|camera_only|subject_only|camera_plus_subject)$")
    motion_instructions: str = Field(default="", max_length=2000)

@router.post("/{asset_id}/motion-plan")
def create_motion_plan(asset_id: str, payload: MotionInput):
    ensure_schema()
    with sqlite3.connect(_db()) as conn:
        row = conn.execute("SELECT asset_path FROM i2v_assets WHERE asset_id=?", (asset_id,)).fetchone()
    if not row or not Path(row[0]).is_file():
        raise HTTPException(404, detail="Uploaded image not found.")
    prompt = ("Return ONLY JSON with motion_prompt_english and suggested_camera_motion. You cannot see the image; do not describe its contents or claim visual analysis. Suggest physically plausible motion based only on the user instructions, preserving source identity. Instructions: " + payload.motion_instructions)
    try:
        result = generate_text(prompt, workflow="content")
        raw = result["output"]
        plan = json.loads(raw[raw.find("{"):raw.rfind("}") + 1])
        plan.update({"intensity": payload.intensity, "mode": payload.mode, "image_analyzed": False})
        with sqlite3.connect(_db()) as conn:
            conn.execute("INSERT INTO i2v_jobs VALUES(?,?,?,?,?,?)",
                         (uuid.uuid4().hex, "motion_plan", row[0],
                          json.dumps(plan, ensure_ascii=False), "planned", _now()))
        return {"asset_id": asset_id, "motion_plan": plan, "provider": result.get("provider"), "is_ai_video": False}
    except (ProviderNotConfigured, ProviderRequestError) as exc:
        raise HTTPException(503, detail=str(exc)) from None
    except Exception:
        raise HTTPException(502, detail="Free text provider did not return valid Motion Plan JSON.") from None

@router.post("/{asset_id}/generate")
def generate_i2v(asset_id: str):
    """Submit only to the explicitly configured self-hosted ComfyUI server."""
    from .pro_video_adapters import adapter_for
    ensure_schema()
    with sqlite3.connect(_db()) as conn:
        row = conn.execute("SELECT asset_path FROM i2v_assets WHERE asset_id=?", (asset_id,)).fetchone()
        plan = conn.execute("SELECT payload_json FROM i2v_jobs WHERE source_path=? AND job_type='motion_plan' ORDER BY created_at DESC LIMIT 1", (row[0],)).fetchone() if row else None
    if not row or not Path(row[0]).is_file():
        raise HTTPException(404, "Image not found")
    if not plan:
        raise HTTPException(422, "Create a motion plan first")
    adapter = adapter_for("comfyui_wan", {})
    instructions = json.loads(plan[0])
    prompt = str(instructions.get("motion_prompt_english", "")).strip()
    if not prompt:
        raise HTTPException(422, "Motion plan has no English motion prompt")
    job = adapter.submit_image(prompt, Path(row[0]))
    local_id = uuid.uuid4().hex
    with sqlite3.connect(_db()) as conn:
        conn.execute("INSERT INTO i2v_jobs VALUES(?,?,?,?,?,?)",
                     (local_id, "comfy_video", row[0], json.dumps(job), "submitted", _now()))
    return {"ready": True, "provider_id": "comfyui_wan", "job_id": local_id, "status": "submitted"}


@router.get("/jobs/{job_id}")
def video_job(job_id: str):
    from .pro_video_adapters import adapter_for
    ensure_schema()
    with sqlite3.connect(_db()) as conn:
        row = conn.execute("SELECT payload_json FROM i2v_jobs WHERE job_id=? AND job_type='comfy_video'", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    job = json.loads(row[0])
    result = adapter_for("comfyui_wan", {}).video_history(job["job_id"])
    if result.get("filename"):
        result["url"] = "/api/i2v/jobs/" + job_id + "/video"
    return result


@router.get("/jobs/{job_id}/video")
def video_file(job_id: str):
    from fastapi.responses import Response
    from .pro_video_adapters import adapter_for
    ensure_schema()
    with sqlite3.connect(_db()) as conn:
        row = conn.execute("SELECT payload_json FROM i2v_jobs WHERE job_id=? AND job_type='comfy_video'", (job_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Job not found")
    adapter = adapter_for("comfyui_wan", {})
    result = adapter.video_history(json.loads(row[0])["job_id"])
    if result.get("status") != "completed" or not result.get("filename"):
        raise HTTPException(409, "Video not ready")
    return Response(adapter.video_bytes(result), media_type="video/mp4")


class ConditioningInput(BaseModel):
    start_asset_id: str = Field(min_length=32, max_length=32)
    end_asset_id: str = Field(min_length=32, max_length=32)
    motion_instructions: str = Field(default="", max_length=3000)

@router.post("/conditioning")
def save_conditioning(payload: ConditioningInput):
    ensure_schema()
    with sqlite3.connect(_db()) as conn:
        rows = conn.execute("SELECT asset_id,asset_path FROM i2v_assets WHERE asset_id IN (?,?)", (payload.start_asset_id, payload.end_asset_id)).fetchall()
        if len(rows) != 2:
            raise HTTPException(404, detail="Upload both start and end frame images first.")
        paths = {r[0]: r[1] for r in rows}
        condition_id = uuid.uuid4().hex
        for role, asset_id in (("start", payload.start_asset_id), ("end", payload.end_asset_id)):
            conn.execute("INSERT INTO i2v_conditioning VALUES(?,?,?,?,?,?)", (uuid.uuid4().hex, asset_id, role, paths[asset_id], payload.motion_instructions, _now()))
    return {"condition_id": condition_id, "start_frame_preserved": True, "end_frame_preserved": True}

class V2VInput(BaseModel):
    source_video_path: str = Field(min_length=1, max_length=1000)
    instructions: str = Field(min_length=1, max_length=3000)

@router.post("/video-to-video/jobs", status_code=202)
def create_v2v_job(payload: V2VInput):
    ensure_schema()
    root = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
    source = Path(payload.source_video_path).expanduser().resolve()
    if not source.is_file() or not source.is_relative_to(root):
        raise HTTPException(400, detail="Source video must be an existing file inside SINTU data directory.")
    job_id = uuid.uuid4().hex
    with sqlite3.connect(_db()) as conn:
        conn.execute("INSERT INTO i2v_jobs VALUES(?,?,?,?,?,?)", (job_id, "video_to_video", str(source), json.dumps({"instructions": payload.instructions}), "pending", _now()))
    return {"job_id": job_id, "status": "pending", "source_preserved": True, "execution_claimed": False}

def measurable_consistency(reference_path, generated_path):
    """Return a real histogram/perceptual-hash similarity or null when either file is absent."""
    reference, generated = Path(reference_path), Path(generated_path)
    if not reference.is_file() or not generated.is_file():
        return {"score": None, "note": "measurable_comparison_unavailable", "major_visual_drift": None}
    try:
        from PIL import Image
        a = Image.open(reference).convert("RGB").resize((128, 128))
        b = Image.open(generated).convert("RGB").resize((128, 128))
        ha, hb = a.histogram(), b.histogram()
        denom = sum(max(x, y) for x, y in zip(ha, hb)) or 1
        histogram_similarity = 1 - sum(abs(x-y) for x, y in zip(ha, hb)) / denom
        def phash(image):
            pixels = list(image.convert("L").resize((8, 8)).getdata())
            average = sum(pixels) / len(pixels)
            return [value >= average for value in pixels]
        pa, pb = phash(a), phash(b)
        distance = sum(x != y for x, y in zip(pa, pb)) / 64
        score = round(max(0, min(100, (histogram_similarity * .5 + (1-distance) * .5) * 100)), 2)
        return {"score": score, "note": "measured_histogram_and_phash", "major_visual_drift": score < 55}
    except Exception:
        return {"score": None, "note": "measurable_comparison_unavailable", "major_visual_drift": None}

@router.get("/readiness")
def i2v_readiness():
    """Check workflow configuration and ComfyUI reachability without submitting a job."""
    from .comfyui_client import _base_url, _load_api_workflow, _request, ComfyUIUnavailable
    workflow, valid, workflow_reason = _load_api_workflow("SINTU_I2V_WORKFLOW", ("{{IMAGE}}", "{{PROMPT}}"))
    result = {"ready": False, "provider_id": "comfyui_wan",
              "workflow_configured": bool(os.getenv("SINTU_I2V_WORKFLOW", "").strip()),
              "server_reachable": False, "workflow_valid": valid,
              "nodes_verified": False, "missing_nodes": [],
              "paid_api_used": False, "reason": ""}

    try:
        base = _base_url()
    except ComfyUIUnavailable:
        result["reason"] = "; ".join(x for x in (
            workflow_reason, "COMFYUI_BASE_URL is invalid; use a local or private HTTP(S) host."
        ) if x)
        return result

    # Probe independently of workflow configuration. Previously, a missing
    # workflow caused an early return that made server_reachable look false
    # without actually checking the ComfyUI server.
    try:
        stats = json.loads(_request(base + "/system_stats", timeout=3))
        if not isinstance(stats, dict):
            raise ValueError("Invalid server response")
        result["server_reachable"] = True
    except (OSError, ValueError):
        result["reason"] = "; ".join(x for x in (
            workflow_reason, "ComfyUI server did not respond at the configured URL."
        ) if x)
        return result

    if not valid:
        result["reason"] = (workflow_reason or "ComfyUI API workflow is invalid.") + " ComfyUI server is reachable."
        return result

    try:
        info = json.loads(_request(base + "/object_info", timeout=10))
        if not isinstance(info, dict):
            raise ValueError("Invalid node list")
        result["nodes_verified"] = True
        result["missing_nodes"] = sorted({n["class_type"] for n in workflow.values()} - set(info))
        result["ready"] = not result["missing_nodes"]
        result["reason"] = ("Node types available; model files and actual generation still need a test."
                            if result["ready"] else "Required workflow nodes are missing.")
    except (OSError, ValueError):
        result["reason"] = "ComfyUI is reachable, but its installed node list could not be verified."
    return result
