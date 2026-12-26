"""Owner-only Connected Apps registry and explicit publish approval queue.

This module reports configuration/readiness honestly. Queueing an approval never
uploads or publishes anything; external publishing remains behind its separate
existing policy and platform-specific approval flows.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent
def _data_dir() -> Path:
    return Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()


DATA_DIR = _data_dir()
router = APIRouter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db():
    data_dir = _data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(data_dir / "sintu_studio.db", timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def ensure_schema() -> None:
    with _db() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(connected_apps)")}
        if columns and "user_id" not in columns: conn.execute("ALTER TABLE connected_apps RENAME TO connected_apps_legacy_owner")
        conn.execute("""CREATE TABLE IF NOT EXISTS connected_apps (
            user_id INTEGER NOT NULL, connector_id TEXT NOT NULL, category TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('connected','needs_setup','approval_required','region_restricted','locked')),
            account_label TEXT NOT NULL DEFAULT '', scopes TEXT NOT NULL DEFAULT '[]', config_public_json TEXT NOT NULL DEFAULT '{}',
            last_checked_at TEXT, last_error TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL, PRIMARY KEY(user_id,connector_id))""")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='connected_apps_legacy_owner'").fetchone():
            conn.execute("""INSERT OR IGNORE INTO connected_apps
                (user_id,connector_id,category,status,account_label,scopes,config_public_json,last_checked_at,last_error,updated_at)
                SELECT owner_user_id,connector_id,category,status,account_label,scopes,config_public_json,last_checked_at,last_error,updated_at FROM connected_apps_legacy_owner""")
        qcols={row["name"] for row in conn.execute("PRAGMA table_info(publish_approval_queue)")}
        if qcols and "user_id" not in qcols: conn.execute("ALTER TABLE publish_approval_queue RENAME TO publish_approval_queue_legacy_owner")
        conn.execute("""CREATE TABLE IF NOT EXISTS publish_approval_queue (
            id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, status TEXT NOT NULL, platforms_json TEXT NOT NULL,
            payload_json TEXT NOT NULL, media_path TEXT NOT NULL, media_sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL, approved_at TEXT, approved_by TEXT NOT NULL DEFAULT '')""")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publish_approval_queue_legacy_owner'").fetchone():
            conn.execute("""INSERT OR IGNORE INTO publish_approval_queue
                (id,user_id,status,platforms_json,payload_json,media_path,media_sha256,created_at,approved_at,approved_by)
                SELECT id,user_id,status,platforms_json,payload_json,media_path,media_sha256,created_at,approved_at,approved_by FROM publish_approval_queue_legacy_owner""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_publish_queue_user ON publish_approval_queue(user_id,created_at DESC)")
        conn.execute("""CREATE TABLE IF NOT EXISTS sintu_library_assets (
            id TEXT PRIMARY KEY, owner_user_id INTEGER NOT NULL, file_path TEXT NOT NULL, filename TEXT NOT NULL,
            mime_type TEXT NOT NULL, sha256 TEXT NOT NULL, saved_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_library_owner_saved ON sintu_library_assets(owner_user_id,saved_at DESC)")

def _user(request: Request) -> dict:
    user = getattr(request.state, "user", None) or {}
    if not user or user.get("id") is None: raise HTTPException(status_code=401, detail="Sign-in required.")
    return user


def _owner(request: Request) -> dict:
    user = _user(request)
    if not user.get("is_owner") and str(user.get("role", "")).lower() != "owner":
        raise HTTPException(status_code=403, detail="Owner-only diagnostics.")
    return user


SOCIAL_SPECS = (
    ("youtube", "YouTube", "OAuth authorization is required; no account connection is claimed."),
    ("facebook", "Facebook", "A Facebook Page and approved account authorization are required."),
    ("instagram", "Instagram", "A Business/Creator account and approved account authorization are required."),
    ("tiktok", "TikTok", "Publishing is region-restricted in India; optional linking is not enabled here."),
)
INFRA_SPECS = (
    ("cloudflare_workers_ai","ai","Cloudflare Workers AI","needs_setup","Server-side image service readiness."),
    ("groq_free","ai","Groq Free","needs_setup","Server-side text service readiness."),
    ("gemini_free_vision","ai","Gemini Free Vision","needs_setup","Server-side review service readiness."),
    ("comfyui_gpu","render_gpu","Self-Hosted GPU PC / ComfyUI","needs_setup","Optional self-hosted rendering endpoint."),
    ("google_drive","storage","Google Drive Backup","needs_setup","Optional server-side OAuth backup."),
)


class SocialConnectorConfig(BaseModel):
    account_label: str = Field(min_length=1, max_length=160)


def _table_exists(conn, table: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone())


def _file_hash(path: Path) -> str:
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _mp4_info(value: str) -> tuple[Path, dict]:
    raw = Path(value).expanduser()
    output_root = (_data_dir() / "generated_videos").resolve()
    try:
        path = raw.resolve(strict=True)
        path.relative_to(output_root)
    except (OSError, ValueError):
        raise HTTPException(status_code=400, detail="Final MP4 must be an existing file inside the SINTU generated_videos directory.")
    if not path.is_file() or path.suffix.lower() != ".mp4" or path.stat().st_size < 1024:
        raise HTTPException(status_code=400, detail="A non-empty MP4 file is required.")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise HTTPException(status_code=503, detail="FFprobe is unavailable; media verification cannot be claimed.")
    result = subprocess.run([ffprobe, "-v", "error", "-show_entries",
        "format=duration:stream=codec_type,codec_name,width,height", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=20, check=False)
    if result.returncode:
        raise HTTPException(status_code=400, detail="FFprobe rejected this MP4: " + result.stderr[:300])
    try:
        info = json.loads(result.stdout)
        streams = info.get("streams", [])
        video = next(item for item in streams if item.get("codec_type") == "video")
        duration = float(info.get("format", {}).get("duration", 0))
    except (ValueError, StopIteration, TypeError):
        raise HTTPException(status_code=400, detail="MP4 is missing a valid video stream or duration.")
    if duration <= 0 or not video.get("width") or not video.get("height"):
        raise HTTPException(status_code=400, detail="MP4 verification did not find valid dimensions and duration.")
    return path, {"duration_seconds": duration, "width": video["width"], "height": video["height"],
                  "codec": video.get("codec_name", "unknown"), "ffprobe_verified": True}


def _connector_snapshot(conn, user: dict, include_infra: bool = False) -> list[dict]:
    user_id=int(user["id"]); rows={row["connector_id"]:dict(row) for row in conn.execute("SELECT * FROM connected_apps WHERE user_id=?",(user_id,))}
    result=[]
    for key,label,detail in SOCIAL_SPECS:
        saved=rows.get(key,{}); status=saved.get("status","needs_setup")
        if key=="tiktok": status="region_restricted"
        result.append({"connector_id":key,"category":"social","name":label,"status":status,"account_label":saved.get("account_label",""),"detail":detail,"last_checked_at":saved.get("last_checked_at"),"last_error":""})
    if include_infra:
        try:
            from .ai_brain import resolve_runtime_providers
            runtime=resolve_runtime_providers()
        except Exception: runtime={}
        configured={"cloudflare_workers_ai":bool((runtime.get("image") or {}).get("cloudflare_configured")),
            "groq_free":bool((runtime.get("text") or {}).get("groq_configured") and (runtime.get("text") or {}).get("groq_model_allowlisted")),
            "gemini_free_vision":bool((runtime.get("video") or {}).get("sampled_frame_review",{}).get("ready")),
            "comfyui_gpu":bool((runtime.get("image") or {}).get("comfyui_ready")),"google_drive":False}
        for key,category,label,fallback,detail in INFRA_SPECS:
            result.append({"connector_id":key,"category":category,"name":label,"status":"approval_required" if configured.get(key) else fallback,
                "account_label":"Server configuration detected" if configured.get(key) else "","detail":detail,"last_checked_at":None,"last_error":""})
    now=_now()
    for item in result:
        if item["category"]=="social":
            conn.execute("""INSERT INTO connected_apps(user_id,connector_id,category,status,account_label,scopes,config_public_json,last_checked_at,last_error,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,connector_id) DO UPDATE SET status=excluded.status,last_checked_at=excluded.last_checked_at,updated_at=excluded.updated_at""",
                (user_id,item["connector_id"],"social",item["status"],item["account_label"],"[]","{}",now,"",now))
    return result


class PublishPrepareInput(BaseModel):
    media_path: str = Field(min_length=1, max_length=1024)
    title: str = Field(min_length=1, max_length=100)
    topic: str = Field(default="", max_length=500)
    platforms: list[str] = Field(default_factory=lambda:["youtube","instagram","facebook"], max_length=4)


class PublishPrepareAssetInput(BaseModel):
    asset_id: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
    title: str = Field(min_length=1, max_length=100)
    topic: str = Field(default="", max_length=500)
    platforms: list[str] = Field(default_factory=lambda:["youtube","instagram","facebook"], max_length=4)


class PublishApproveInput(BaseModel):
    queue_id: str = Field(min_length=20, max_length=40)
    platform: str = Field(pattern=r"^(youtube|instagram|facebook|tiktok)$")
    account: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=100)
    caption: str = Field(min_length=1, max_length=5000)
    tags: list[str] = Field(default_factory=list, max_length=30)
    privacy: str = Field(default="private", pattern=r"^(private|unlisted|public)$")
    confirmation: str = Field(pattern=r"^I APPROVE THIS PUBLISH QUEUE$")


@router.get("/api/connectors")
def list_connectors(request: Request):
    user=_user(request); owner=bool(user.get("is_owner") or str(user.get("role","")).lower()=="owner"); ensure_schema()
    with _db() as conn: items=_connector_snapshot(conn,user,include_infra=owner)
    return {"connectors":items,"zero_cost_mode":os.getenv("SINTU_ZERO_COST_MODE","true").lower()=="true","paid_upgrades_allowed":False}


@router.post("/api/connectors/{connector_id}/configure")
def configure_social_connector(connector_id: str, payload: SocialConnectorConfig, request: Request):
    user=_user(request)
    if connector_id not in {x[0] for x in SOCIAL_SPECS}: raise HTTPException(status_code=404,detail="Unknown social account.")
    ensure_schema(); status="region_restricted" if connector_id=="tiktok" else "approval_required"; label=payload.account_label.strip()
    with _db() as conn:
        conn.execute("""INSERT INTO connected_apps(user_id,connector_id,category,status,account_label,scopes,config_public_json,last_checked_at,last_error,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id,connector_id) DO UPDATE SET status=excluded.status,account_label=excluded.account_label,updated_at=excluded.updated_at""",
            (int(user["id"]),connector_id,"social",status,label,"[]","{}",None,"",_now()))
    return {"connector_id":connector_id,"status":status,"account_label":label,"authorization_required":True,"connected":False,"note":"Account label saved for this signed-in user. Official OAuth authorization is required before a connection can be verified."}


@router.post("/api/connectors/{connector_id}/check")
def check_connector(connector_id: str, request: Request):
    user=_user(request); owner=bool(user.get("is_owner") or str(user.get("role","")).lower()=="owner")
    social={x[0] for x in SOCIAL_SPECS}; infra={x[0] for x in INFRA_SPECS}
    if connector_id not in social and (connector_id not in infra or not owner): raise HTTPException(status_code=404,detail="Unknown connector.")
    ensure_schema()
    with _db() as conn: item=next(x for x in _connector_snapshot(conn,user,include_infra=owner) if x["connector_id"]==connector_id)
    return {"connector":item,"verified":item["status"]=="connected","note":"No credential is exposed."}


@router.post("/api/connectors/{connector_id}/disconnect")
def disconnect_connector(connector_id: str, request: Request):
    user=_user(request); owner=bool(user.get("is_owner") or str(user.get("role","")).lower()=="owner")
    social={x[0] for x in SOCIAL_SPECS}; infra={x[0] for x in INFRA_SPECS}
    if connector_id not in social and (connector_id not in infra or not owner): raise HTTPException(status_code=404,detail="Unknown connector.")
    if connector_id in infra: raise HTTPException(status_code=400,detail="Infrastructure credentials are managed in Owner Diagnostics.")
    ensure_schema()
    with _db() as conn: conn.execute("DELETE FROM connected_apps WHERE user_id=? AND connector_id=?",(int(user["id"]),connector_id))
    return {"disconnected":True,"connector_id":connector_id,"note":"Only this signed-in user's saved account label was removed."}


@router.post("/api/publish/prepare")
def prepare_publish(payload: PublishPrepareInput, request: Request):
    user = _user(request)
    ensure_schema()
    platforms = sorted(set(payload.platforms))
    if not platforms or set(platforms)-{"youtube","instagram","facebook","tiktok"}:
        raise HTTPException(status_code=400, detail="Choose supported platforms.")
    path, media = _mp4_info(payload.media_path)
    queue_id = uuid.uuid4().hex
    title = payload.title.strip()
    pack = {"title":title,"topic":payload.topic,"platforms":platforms,"media":media,
        "youtube":{"title":title,"description":payload.topic,"tags":[],"chapters":[],"thumbnail":None},
        "instagram":{"reel_hook":title,"hashtags":[],"cover":None},
        "facebook":{"reel_hook":title,"hashtags":[],"cover":None},
        "tiktok":{"draft_only":True,"caption":title}}
    with _db() as conn:
        conn.execute("INSERT INTO publish_approval_queue(id,user_id,status,platforms_json,payload_json,media_path,media_sha256,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (queue_id,int(user["id"]),"awaiting_approval",json.dumps(platforms),json.dumps(pack,ensure_ascii=False),str(path),_file_hash(path),_now()))
    return {"queue_id":queue_id,"status":"awaiting_approval","pack":pack,
            "approval_required":True,"publish_performed":False}


@router.post("/api/publish/prepare-from-library")
def prepare_publish_from_library(payload: PublishPrepareAssetInput, request: Request):
    _user(request)
    path = _find_asset(payload.asset_id)
    if not path or path.suffix.lower() != ".mp4":
        raise HTTPException(status_code=404, detail="Verified MP4 asset not found in generated media.")
    return prepare_publish(PublishPrepareInput(media_path=str(path),title=payload.title,
        topic=payload.topic,platforms=payload.platforms),request)


@router.post("/api/publish/approve-and-queue")
def approve_publish(payload: PublishApproveInput, request: Request):
    user = _user(request)
    ensure_schema()
    with _db() as conn:
        row = conn.execute("SELECT * FROM publish_approval_queue WHERE id=? AND user_id=?",
                           (payload.queue_id,int(user["id"]))).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Publish approval draft not found.")
        if row["status"] != "awaiting_approval":
            raise HTTPException(status_code=409, detail="This draft is not awaiting approval.")
        path, media = _mp4_info(row["media_path"])
        if _file_hash(path) != row["media_sha256"]:
            raise HTTPException(status_code=409, detail="MP4 changed after preview; prepare a new publish pack.")
        platforms = json.loads(row["platforms_json"])
        if payload.platform not in platforms:
            raise HTTPException(status_code=400, detail="Selected platform is not in this publish pack.")
        approval = {"platform":payload.platform,"account":payload.account,"title":payload.title,
            "caption":payload.caption,"tags":payload.tags,"privacy":payload.privacy,
            "media_sha256":row["media_sha256"],"ffprobe":media}
        # This is an approval-queue record only. No network upload/publish is invoked.
        conn.execute("UPDATE publish_approval_queue SET status='queued',payload_json=?,approved_at=?,approved_by=? WHERE id=?",
            (json.dumps(approval,ensure_ascii=False),_now(),str(user.get("username","user"))[:80],payload.queue_id))
    return {"queue_id":payload.queue_id,"status":"queued","publish_performed":False,
            "note":"Explicit approval recorded. Upload/publish is still a separate action and is not performed by this endpoint."}


@router.get("/api/publish/queue")
def list_publish_queue(request: Request):
    user = _user(request)
    ensure_schema()
    with _db() as conn:
        rows = conn.execute("SELECT id,status,platforms_json,payload_json,media_path,media_sha256,created_at,approved_at FROM publish_approval_queue WHERE user_id=? ORDER BY created_at DESC LIMIT 100",
                            (int(user["id"]),)).fetchall()
    items = []
    for row in rows:
        status = row["status"]
        media_url = ""
        verified = False
        try:
            media_path, media_info = _mp4_info(row["media_path"])
            verified = _file_hash(media_path) == row["media_sha256"]
            if verified:
                media_url = "/api/media/download/" + row["media_sha256"]
            else:
                status = "blocked"
        except HTTPException:
            status = "blocked"
        items.append({"id":row["id"],"status":status,"platforms":json.loads(row["platforms_json"]),
            "payload":json.loads(row["payload_json"]),"media_name":Path(row["media_path"]).name,
            "media_url":media_url,"ffprobe_verified":verified,
            "created_at":row["created_at"],"approved_at":row["approved_at"]})
    return {"items":items}


class LibrarySaveInput(BaseModel):
    asset_id: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")


@router.post("/api/library/save")
def save_library_asset(payload: LibrarySaveInput, request: Request):
    user = _user(request)
    ensure_schema()
    roots = [(_data_dir() / name).resolve() for name in ("generated_videos","generated_images","generated_thumbnails","generated_documents")]
    match = None
    for root in roots:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            try:
                path.resolve().relative_to(root)
            except ValueError:
                continue
            try:
                if _file_hash(path) == payload.asset_id:
                    match = path.resolve()
                    break
            except OSError:
                continue
        if match:
            break
    if not match:
        raise HTTPException(status_code=404, detail="Verified media asset not found; nothing was saved.")
    if match.suffix.lower() == ".mp4":
        _mp4_info(str(match))
    mime = {".mp4":"video/mp4",".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",
            ".webp":"image/webp",".pdf":"application/pdf",".srt":"text/plain",".md":"text/markdown",
            ".txt":"text/plain"}.get(match.suffix.lower(),"application/octet-stream")
    with _db() as conn:
        conn.execute("INSERT OR REPLACE INTO sintu_library_assets(id,owner_user_id,file_path,filename,mime_type,sha256,saved_at) VALUES(?,?,?,?,?,?,?)",
            (payload.asset_id,int(user["id"]),str(match),match.name,mime,payload.asset_id,_now()))
    return {"saved":True,"asset_id":payload.asset_id,"filename":match.name,"mime_type":mime}


@router.get("/api/library/assets/{asset_id}/download")
def download_library_asset(asset_id: str, request: Request):
    user = _user(request)
    ensure_schema()
    with _db() as conn:
        row = conn.execute("SELECT * FROM sintu_library_assets WHERE id=? AND user_id=?",
                           (asset_id,int(user["id"]))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Saved Library asset not found.")
    path = Path(row["file_path"]).resolve()
    if not path.is_file() or _file_hash(path) != row["sha256"]:
        raise HTTPException(status_code=409, detail="Saved file is missing or changed.")
    return FileResponse(path, media_type=row["mime_type"],
                         filename=row["filename"], headers={"Cache-Control":"private, no-store"})


def _find_asset(asset_id: str) -> Path | None:
    if not re.fullmatch(r"[a-f0-9]{64}", asset_id or ""):
        return None
    for name in ("generated_videos","generated_images","generated_thumbnails","generated_documents"):
        root = (_data_dir() / name).resolve()
        if not root.exists():
            continue
        for candidate in root.rglob("*"):
            if candidate.is_file() and not candidate.is_symlink():
                try:
                    candidate.resolve().relative_to(root)
                    if _file_hash(candidate) == asset_id:
                        return candidate.resolve()
                except (OSError, ValueError):
                    continue
    return None


@router.get("/api/media/latest")
def latest_media(request: Request, kind: str = "video"):
    user = _user(request)
    if kind not in {"video","image","document"}:
        raise HTTPException(status_code=400, detail="Unsupported media kind.")
    roots = {"video":["generated_videos"],"image":["generated_images","generated_thumbnails"],
             "document":["generated_documents"]}[kind]
    files = []
    for name in roots:
        root = (_data_dir() / name).resolve()
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.is_symlink():
                continue
            if kind == "video" and path.suffix.lower() != ".mp4":
                continue
            try:
                path.resolve().relative_to(root)
                files.append(path.resolve())
            except ValueError:
                continue
    files.sort(key=lambda item:item.stat().st_mtime, reverse=True)
    attachments = []
    for path in files[:10]:
        asset_id = _file_hash(path)
        mime = {".mp4":"video/mp4",".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",
                ".webp":"image/webp",".pdf":"application/pdf",".srt":"text/plain",".md":"text/markdown",
                ".txt":"text/plain"}.get(path.suffix.lower(),"application/octet-stream")
        item = {"asset_id":asset_id,"name":path.name,"filename":path.name,"mime_type":mime,
                "url":"/api/media/download/"+asset_id,"size_bytes":path.stat().st_size}
        if mime == "video/mp4":
            try:
                _, verification = _mp4_info(str(path))
                item.update(verification)
            except HTTPException:
                item["ffprobe_verified"] = False
        elif path.suffix.lower() in {".srt",".md",".txt"}:
            try:
                item["preview_text"] = path.read_text(encoding="utf-8",errors="replace")[:12000]
            except OSError:
                item["preview_text"] = ""
        attachments.append(item)
    return {"attachments":attachments,"count":len(attachments)}


@router.get("/api/media/download/{asset_id}")
def download_media_asset(asset_id: str, request: Request):
    _user(request)
    path = _find_asset(asset_id)
    if not path:
        raise HTTPException(status_code=404, detail="Media asset not found.")
    mime = {".mp4":"video/mp4",".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",
            ".webp":"image/webp",".pdf":"application/pdf",".srt":"text/plain",".md":"text/markdown",
            ".txt":"text/plain"}.get(path.suffix.lower(),"application/octet-stream")
    return FileResponse(path,media_type=mime,filename=path.name,
                        headers={"Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"})
