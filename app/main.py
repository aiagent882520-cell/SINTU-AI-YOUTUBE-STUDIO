from pathlib import Path
import os
import base64
import hashlib
import hmac
import json
import time
import io
import csv
import gzip
import sqlite3
import re
import shutil
import tempfile
import threading
import zipfile
import secrets
import urllib.parse
import urllib.request
import urllib.error
import http.client
from datetime import datetime, timedelta, timezone
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv

# Load local configuration before importing modules that read environment at import time.
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_project_environment(env_path: Path | None = None) -> bool:
    """Load the project .env without overriding explicitly supplied process settings."""
    return load_dotenv(dotenv_path=env_path or PROJECT_ROOT / ".env", override=False)


_load_project_environment()

from fastapi import FastAPI, HTTPException, Header, Request, Query, BackgroundTasks
from fastapi.responses import FileResponse, StreamingResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agents import list_agents
from .production_catalog import production_catalog
from .studio_scope import agent_registry, production_plan, scope_summary
from . import studio_engine, durable_render_queue, render_process
from .production_media_worker import production_media_worker, MEDIA_PROJECT_PREFIX
from .policy import paid_upgrades_allowed, production_actions_allowed, external_publishing_allowed
from .blender_renderer import BLENDER_DIR, blender_status, render_scene, BlenderUnavailable, BlenderRenderFailed
from .agent_orchestrator import workflow_team, orchestration_summary
from .ai_brain import ProviderNotConfigured, ProviderRequestError, generate_text, provider_status, WORKFLOW_GUIDES
from .provider_registry import list_providers, provider_summary
from .production_factory_orchestrator import build_pipeline_plan
from . import principal_ai_council, principal_knowledge_graph
from . import access_control
from .video_renderer import render_storyboard, render_ai_clips, render_mixed_timeline, verify_publishable_mp4, create_video_frame_thumbnail, RendererUnavailable, RenderFailed, OUTPUT_DIR
from .format_rendering import all_format_render_profiles, format_render_profile
from .voice_generator import generate_voiceover, voice_status, VoiceUnavailable, VoiceGenerationFailed, AUDIO_DIR
from .image_generator import generate_image, image_status, ImageUnavailable, ImageGenerationFailed, IMAGE_DIR
from .music_generator import generate_music, music_status, MusicUnavailable, MusicGenerationFailed
from .video_generator import generate_video, video_status, VideoUnavailable, VideoGenerationFailed, AI_VIDEO_DIR
from .media_provenance import write_render_manifest, create_delivery_package
from .publishing_quality_gate import PublishingQualityError, require_publishable_provenance
from .production_runtime import create_run as create_production_run, get_run as get_production_run, list_runs as list_production_runs, execute_run as execute_production_run, attach_render_result, recover_interrupted_runs, request_cancel as cancel_production_run, list_run_events as list_production_run_events, transition_pipeline_stage, transition_owner_media_stage, complete_owner_evidence_stage, record_youtube_analytics_snapshot, list_youtube_analytics_snapshots, validate_publishable_render_binding
from .production_factory_worker import supervisor as production_factory_supervisor
from .earning_system import router as earning_router, sync_youtube_estimate
from .security import RequestRateLimiter, client_address_allowed, same_origin_request
from .backup_restore import verify_backup, BackupValidationError, snapshot_database
from .flow_auto_import import start_flow_auto_import, stop_flow_auto_import, flow_auto_import_status
from .termux_bridge import router as termux_bridge_router
from .youtube_upload import transfer_resumable_upload, sha256_file as youtube_sha256_file, validate_session_uri, validate_state_transition, UploadProtocolError, UPLOAD_STATES
from .offline_media import (OfflineMediaError, MAX_MEDIA_BYTES, import_media_file, list_offline_media, get_offline_media_path)
from .documentary_research import DOCUMENTARY_FORMAT_IDS, validate_documentary_evidence_for_production
from .documentary_routing import uses_procedural_2d
from .research_evidence_store import (save_research_evidence, get_research_evidence, save_research_review_attestation, get_research_review_attestation)
from .research_discovery import build_research_draft, discover_research_sources
from .resumable_media_upload import (ResumableUploadError, create_upload, get_upload, append_upload_chunk, complete_upload)
from .feature_readiness import build_readiness_report
from .media_asset_checkpoint import create_media_asset_checkpoint, verify_media_asset_checkpoint

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("SINTU_DATA_DIR", str(ROOT.parent))).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "sintu_studio.db"
STATIC = ROOT / "static"
MUSIC_DIR = DATA_DIR / "generated_music"
ALLOWED_MUSIC_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg"}

from contextlib import asynccontextmanager


@asynccontextmanager
async def app_lifespan(application: FastAPI):
    """Recover durable work and supervise workers for the application lifetime."""
    try:
        recover_interrupted_runs()
        durable_render_queue.recover_expired_leases()
        production_factory_supervisor.start()
        production_media_worker.configure(_execute_queued_production_media)
        production_media_worker.start()
        start_flow_auto_import(DATA_DIR, AI_VIDEO_DIR)
        yield
    finally:
        # Always release both workers, including when startup partially fails.
        try:
            production_factory_supervisor.stop()
            production_media_worker.stop()
        finally:
            stop_flow_auto_import()


app = FastAPI(
    title="SINTU AI YOUTUBE STUDIO",
    version="0.3.0",
    lifespan=app_lifespan,
)
app.mount("/static", StaticFiles(directory=STATIC), name="static")
app.include_router(earning_router)
app.include_router(termux_bridge_router)


# Application firewall: IP allowlist, API request throttling and browser CSRF checks.
_FIREWALL_LIMITER = RequestRateLimiter()


def _is_media_production_action(path: str) -> bool:
    fixed = {
        "/api/studio/blender/render", "/api/render", "/api/video/generate",
        "/api/music/generate", "/api/music/upload", "/api/images",
        "/api/voice", "/api/subtitles",
    }
    return (
        path in fixed
        or bool(re.fullmatch(r"/api/studio/render-queue/[^/]+/execute", path))
        or bool(re.fullmatch(r"/api/production/runs/[^/]+/(produce-media|render)", path))
    )


def _is_external_publishing_action(path: str) -> bool:
    fixed = {"/api/admin/youtube/public-approvals"}
    return (
        path in fixed
        or bool(re.fullmatch(r"/api/admin/youtube/publish/[^/]+", path))
        or bool(re.fullmatch(r"/api/admin/meta/(facebook|instagram)/publish/[^/]+", path))
        or bool(re.fullmatch(r"/api/admin/tiktok/publish/[^/]+", path))
    )


@app.middleware("http")
async def application_firewall(request: Request, call_next):
    path = request.url.path
    peer_ip = request.client.host if request.client else "unknown"
    if path != "/api/health":
        allowed_ips = os.getenv("SINTU_ALLOWED_IPS", "")
        if not client_address_allowed(peer_ip, allowed_ips):
            return JSONResponse(status_code=403, content={"detail": "Network firewall: client IP is not allowed."})
        if path.startswith("/api/") and path not in {"/api/auth/login"}:
            try:
                limit = max(1, min(10000, int(os.getenv("SINTU_RATE_LIMIT_PER_MINUTE", "300"))))
            except ValueError:
                limit = 300
            allowed, retry_after = _FIREWALL_LIMITER.check(peer_ip, limit, 60)
            if not allowed:
                return JSONResponse(
                    status_code=429,
                    content={"detail": "Request rate limit exceeded. Please retry shortly."},
                    headers={"Retry-After": str(retry_after)},
                )

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        origin = request.headers.get("origin")
        fetch_site = request.headers.get("sec-fetch-site", "").lower()
        if (origin and not same_origin_request(origin, request.headers.get("host", ""), request.url.scheme)) or fetch_site == "cross-site":
            return JSONResponse(status_code=403, content={"detail": "Cross-origin request blocked by security policy."})

    if request.method == "POST" and _is_media_production_action(path) and not production_actions_allowed():
        return JSONResponse(
            status_code=503,
            content={"detail": "Video/media production is paused. Enable SINTU_PRODUCTION_ENABLED only after all readiness gates pass."},
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"},
        )
    if request.method == "POST" and _is_external_publishing_action(path) and not external_publishing_allowed():
        return JSONResponse(
            status_code=503,
            content={"detail": "External publishing is disabled. Enable SINTU_EXTERNAL_PUBLISHING_ENABLED only after owner approval and all readiness gates pass."},
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"},
        )

    response = await call_next(request)
    # Defense-in-depth browser security headers. The app remains same-origin and
    # does not embed third-party scripts, frames, plugins or remote assets.
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


SESSION_COOKIE = "sintu_admin_session"
SESSION_TTL_SECONDS = 12 * 60 * 60
_LOGIN_LIMITER = RequestRateLimiter()


def _auth_required():
    return os.getenv("SINTU_AUTH_REQUIRED", "true").strip().lower() == "true"


def _session_secret():
    return os.getenv("SINTU_SESSION_SECRET", "")


def _session_cookie_secure(request: Request) -> bool:
    """Use secure cookies on HTTPS; allow local HTTP unless explicitly overridden."""
    configured = os.getenv("SINTU_COOKIE_SECURE")
    if configured is not None:
        return configured.strip().lower() == "true"
    return request.url.scheme == "https"


def _hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310000).hex()
    return "pbkdf2_sha256$310000$" + salt + "$" + digest


def _verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256" or int(rounds) < 100000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _totp_code(secret: str, timestamp: float | None = None) -> str:
    """Generate a 6-digit RFC 6238 TOTP code using the SHA-1 authenticator profile."""
    normalized = str(secret or "").replace(" ", "").strip().upper()
    if not normalized:
        raise ValueError("Owner OTP secret is not configured.")
    padding = "=" * ((8 - len(normalized) % 8) % 8)
    key = base64.b32decode(normalized + padding, casefold=True)
    counter = int((time.time() if timestamp is None else timestamp) // 30)
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = int.from_bytes(digest[offset:offset + 4], "big") & 0x7FFFFFFF
    return f"{binary % 1_000_000:06d}"


def _matching_owner_otp_counter(secret: str, code: str | None,
                                   timestamp: float | None = None) -> int | None:
    if not isinstance(code, str) or not re.fullmatch(r"\d{6}", code):
        return None
    now = time.time() if timestamp is None else timestamp
    current_counter = int(now // 30)
    try:
        for counter in range(max(0, current_counter - 1), current_counter + 2):
            if hmac.compare_digest(_totp_code(secret, counter * 30), code):
                return counter
    except (ValueError, TypeError):
        return None
    return None


def _verify_owner_otp(secret: str, code: str | None, timestamp: float | None = None) -> bool:
    return _matching_owner_otp_counter(secret, code, timestamp) is not None


def _consume_owner_otp_counter(owner_user_id: int, counter: int, secret: str) -> bool:
    """Atomically reject TOTP replay; a rotated secret gets a fresh counter namespace."""
    fingerprint = hashlib.sha256(secret.encode("utf-8")).hexdigest()
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS owner_otp_state (
                owner_user_id INTEGER PRIMARY KEY,
                last_counter INTEGER NOT NULL,
                secret_fingerprint TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            )
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(owner_otp_state)")}
        if "secret_fingerprint" not in columns:
            conn.execute("ALTER TABLE owner_otp_state ADD COLUMN secret_fingerprint TEXT NOT NULL DEFAULT ''")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT last_counter,secret_fingerprint FROM owner_otp_state WHERE owner_user_id=?",
            (owner_user_id,),
        ).fetchone()
        if row and row["secret_fingerprint"] == fingerprint and counter <= row["last_counter"]:
            return False
        conn.execute("""
            INSERT INTO owner_otp_state(owner_user_id,last_counter,secret_fingerprint,updated_at)
            VALUES(?,?,?,?)
            ON CONFLICT(owner_user_id) DO UPDATE SET
                last_counter=excluded.last_counter,
                secret_fingerprint=excluded.secret_fingerprint,
                updated_at=excluded.updated_at
        """, (owner_user_id, counter, fingerprint, datetime.now(timezone.utc).isoformat()))
    return True


def _ensure_bootstrap_admin():
    username = os.getenv("SINTU_OWNER_USERNAME", os.getenv("SINTU_ADMIN_USERNAME", "admin")).strip()
    password = os.getenv("SINTU_ADMIN_PASSWORD", "")
    secret = _session_secret()
    if not username or len(password) < 12 or len(secret) < 32 or password.startswith("CHANGE-THIS") or secret.startswith("CHANGE-THIS"):
        return
    with db() as conn:
        access_control.ensure_schema(conn)
        exists = conn.execute("SELECT id FROM admin_users WHERE username = ?", (username,)).fetchone()
        if not exists:
            conn.execute("INSERT INTO admin_users(username,password_hash,role,is_active,is_owner,created_at) VALUES(?,?,?,?,?,?)",
                         (username, _hash_password(password), "admin", 1, 1, datetime.now(timezone.utc).isoformat()))
        conn.execute("UPDATE admin_users SET is_owner=CASE WHEN username=? THEN 1 ELSE 0 END, role=CASE WHEN username=? THEN 'admin' ELSE role END, is_active=CASE WHEN username=? THEN 1 ELSE is_active END", (username, username, username))


def _session_user(token: str | None):
    if not token or not _session_secret():
        return None
    try:
        payload, signature = token.rsplit(".", 1)
        expected = hmac.new(_session_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(decoded.get("e", 0)) <= int(time.time()):
            return None
        with db() as conn:
            access_control.ensure_schema(conn)
            row = conn.execute("SELECT id,username,role,is_active,is_owner FROM admin_users WHERE id=?", (decoded.get("i"),)).fetchone()
            if not row or not row["is_active"] or row["username"] != decoded.get("u"):
                return None
            user = dict(row)
            user["features"] = access_control.list_user_features(conn, row["id"])
        return user
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def _session_token(user: dict, expires: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"i": user["id"], "u": user["username"], "e": expires}, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(_session_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + signature


def _valid_session(token: str | None) -> bool:
    return _session_user(token) is not None


def _write_audit(user, action: str, method: str, path: str, status: int, ip: str):
    try:
        actor = user or {}
        with db() as conn:
            conn.execute("INSERT INTO security_audit(actor_id,actor_username,actor_role,action,method,path,status_code,ip_address,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                         (actor.get("id"), actor.get("username", "anonymous"), actor.get("role", "guest"), action, method, path, status, ip[:64], datetime.now(timezone.utc).isoformat()))
    except sqlite3.Error:
        pass


@app.middleware("http")
async def admin_access_control(request, call_next):
    path = request.url.path
    user = _session_user(request.cookies.get(SESSION_COOKIE)) if _auth_required() else {"id": 0, "username": "local", "role": "admin", "is_active": 1, "is_owner": 1, "features": [item["key"] for item in access_control.FEATURES]}
    request.state.user = user
    if _auth_required():
        public_paths = {"/login", "/sw.js", "/api/auth/login", "/api/auth/logout", "/api/health"}
        # Bridge routes authenticate independently with dedicated bearer tokens;
        # do not require a browser admin-session cookie for trusted API clients.
        bridge_path = path.startswith("/api/termux-bridge/")
        if path not in public_paths and not path.startswith("/static/") and not bridge_path and not user:
            if path == "/":
                from fastapi.responses import RedirectResponse
                return RedirectResponse("/login", status_code=303)
            return JSONResponse(status_code=401, content={"detail": "Admin login required."})
        public_api_paths = {"/api/auth/login", "/api/auth/logout", "/api/auth/session", "/api/access/features", "/api/health"}
        if user and not user.get("is_owner") and path.startswith("/api/admin/"):
            feature = access_control.feature_for_path(path)
            with db() as conn:
                allowed = bool(feature and access_control.has_feature_access(conn, user["id"], feature))
            if not allowed:
                return JSONResponse(status_code=403, content={"detail": "Owner has not granted this feature to your account."})
        elif user and not user.get("is_owner") and path.startswith("/api/") and path not in public_api_paths and not path.startswith("/api/termux-bridge/"):
            feature = access_control.feature_for_path(path)
            with db() as conn:
                allowed = bool(feature and access_control.has_feature_access(conn, user["id"], feature))
            if not allowed:
                return JSONResponse(status_code=403, content={"detail": "Owner has not granted this feature to your account."})
        elif (user and not user.get("is_owner") and not path.startswith("/api/")
              and path not in {"/", "/login", "/sw.js"} and not path.startswith("/static/")):
            feature = access_control.feature_for_path(path)
            with db() as conn:
                allowed = bool(feature and access_control.has_feature_access(conn, user["id"], feature))
            if not allowed:
                return JSONResponse(status_code=403, content={"detail": "Owner has not granted this page's feature to your account."})
        if request.method not in {"GET", "HEAD", "OPTIONS"} and path != "/api/auth/logout" and user and user.get("role") == "viewer":
            return JSONResponse(status_code=403, content={"detail": "Viewer role is read-only."})
        if request.method in {"PUT", "PATCH", "DELETE"} and user and user.get("role") == "editor":
            return JSONResponse(status_code=403, content={"detail": "Editor role cannot perform destructive or administrative changes."})
    response = await call_next(request)
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and path != "/api/admin/audit":
        actor = getattr(request.state, "user", None)
        client_ip = request.client.host if request.client else "unknown"
        _write_audit(actor, "http_request", request.method, path, response.status_code, client_ip)
    return response


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
        "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
    )
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _record_publish_event(calendar_id: int, platform: str, status: str,
                          external_id: str | None = None, detail: str = "", post_url: str = ""):
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        latest = conn.execute("SELECT status,external_id FROM publishing_history WHERE calendar_id=? ORDER BY id DESC LIMIT 1",
                              (calendar_id,)).fetchone()
        if latest and latest["status"] == status and latest["external_id"] == external_id:
            return
        conn.execute("""INSERT INTO publishing_history(calendar_id,platform,status,external_id,detail,post_url,created_at)
            VALUES(?,?,?,?,?,?,?)""",
            (calendar_id, platform, status, external_id, str(detail or "")[:1000], str(post_url or "")[:2048], now))

def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prompt TEXT NOT NULL,
                workflow TEXT NOT NULL DEFAULT 'content',
                status TEXT NOT NULL DEFAULT 'Pending',
                created_at TEXT NOT NULL
            )
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(tasks)")}
        if "output" not in columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN output TEXT")
        conn.execute("""CREATE TABLE IF NOT EXISTS ai_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_user_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT 'New conversation',
            workflow TEXT NOT NULL DEFAULT 'content',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS ai_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant')),
            content TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'completed',
            created_at TEXT NOT NULL,
            FOREIGN KEY(conversation_id) REFERENCES ai_conversations(id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_conversations_owner_updated ON ai_conversations(owner_user_id,updated_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ai_messages_conversation_id ON ai_messages(conversation_id,id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS admin_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','editor','viewer')),
            is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
        )""")
        access_control.ensure_schema(conn)
        conn.execute("""CREATE TABLE IF NOT EXISTS security_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER, actor_username TEXT NOT NULL,
            actor_role TEXT NOT NULL, action TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL,
            status_code INTEGER NOT NULL, ip_address TEXT NOT NULL, created_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_security_audit_created ON security_audit(id DESC)")
        conn.execute("""CREATE TABLE IF NOT EXISTS app_settings (
            setting_key TEXT PRIMARY KEY, setting_value TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS content_calendar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, platform TEXT NOT NULL, prompt TEXT NOT NULL,
            scheduled_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Needs approval',
            created_at TEXT NOT NULL, approved_at TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_content_calendar_date ON content_calendar(scheduled_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_oauth_states (
            state TEXT PRIMARY KEY, admin_user_id INTEGER NOT NULL, session_hash TEXT NOT NULL, expires_at INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_connection (
            id INTEGER PRIMARY KEY CHECK(id=1), channel_id TEXT NOT NULL, channel_title TEXT NOT NULL,
            encrypted_tokens TEXT NOT NULL, token_expiry INTEGER NOT NULL, connected_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_token_refresh_lock (
            id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL, lease_until INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_uploads (
            calendar_id INTEGER PRIMARY KEY, video_id TEXT NOT NULL, channel_id TEXT NOT NULL,
            title TEXT NOT NULL, description_sha256 TEXT NOT NULL, privacy_status TEXT NOT NULL DEFAULT 'private',
            file_size INTEGER NOT NULL, file_sha256 TEXT NOT NULL, encrypted_session_uri TEXT,
            acknowledged_offset INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL,
            youtube_video_id TEXT, processing_status TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_youtube_uploads_status ON youtube_uploads(status,updated_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_youtube_uploads_channel_hash ON youtube_uploads(channel_id,file_sha256)")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_upload_locks (
            calendar_id INTEGER PRIMARY KEY, owner TEXT NOT NULL, lease_until INTEGER NOT NULL
        )""")
        upload_columns = {row["name"] for row in conn.execute("PRAGMA table_info(youtube_uploads)")}
        if "public_approval_hash" not in upload_columns:
            conn.execute("ALTER TABLE youtube_uploads ADD COLUMN public_approval_hash TEXT")
        if "production_run_id" not in upload_columns:
            conn.execute("ALTER TABLE youtube_uploads ADD COLUMN production_run_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_youtube_uploads_production_run ON youtube_uploads(production_run_id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_public_approvals (
            approval_hash TEXT PRIMARY KEY, calendar_id INTEGER NOT NULL, video_id TEXT NOT NULL,
            channel_id TEXT NOT NULL, title TEXT NOT NULL, file_sha256 TEXT NOT NULL,
            expires_at INTEGER NOT NULL, created_at TEXT NOT NULL, approved_by TEXT NOT NULL,
            consumed_at INTEGER, revoked_at INTEGER, applied_at INTEGER
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_youtube_public_approvals_expiry ON youtube_public_approvals(expires_at,revoked_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS meta_oauth_states (
            state TEXT PRIMARY KEY, admin_user_id INTEGER NOT NULL, session_hash TEXT NOT NULL, expires_at INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS meta_connection (
            id INTEGER PRIMARY KEY CHECK(id=1), page_id TEXT NOT NULL, page_name TEXT NOT NULL,
            instagram_user_id TEXT, instagram_username TEXT, encrypted_tokens TEXT NOT NULL, connected_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tiktok_oauth_states (
            state TEXT PRIMARY KEY, admin_user_id INTEGER NOT NULL, session_hash TEXT NOT NULL, expires_at INTEGER NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tiktok_connection (
            id INTEGER PRIMARY KEY CHECK(id=1), open_id TEXT NOT NULL, display_name TEXT NOT NULL,
            encrypted_tokens TEXT NOT NULL, token_expiry INTEGER NOT NULL, refresh_expiry INTEGER NOT NULL,
            scopes TEXT NOT NULL, connected_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS tiktok_posts (
            publish_id TEXT PRIMARY KEY, calendar_id INTEGER NOT NULL, status TEXT NOT NULL,
            status_detail TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS publishing_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, calendar_id INTEGER NOT NULL, platform TEXT NOT NULL,
            status TEXT NOT NULL, external_id TEXT, detail TEXT NOT NULL DEFAULT '', post_url TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_publishing_history_created ON publishing_history(id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_publishing_history_platform_status ON publishing_history(platform,status)")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_comment_reviews (
            comment_id TEXT PRIMARY KEY, video_id TEXT NOT NULL, review_status TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_youtube_comment_reviews_status ON youtube_comment_reviews(review_status,updated_at DESC)")
        conn.execute("""CREATE TABLE IF NOT EXISTS youtube_comment_review_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comment_id TEXT NOT NULL,
            video_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            previous_status TEXT NOT NULL DEFAULT '',
            new_status TEXT NOT NULL,
            note_changed INTEGER NOT NULL DEFAULT 0,
            changed_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_youtube_comment_review_history_comment ON youtube_comment_review_history(comment_id,changed_at DESC)")
        history_columns = {row["name"] for row in conn.execute("PRAGMA table_info(youtube_comment_review_history)").fetchall()}
        for column, definition in {
            "previous_assigned_to": "TEXT NOT NULL DEFAULT ''",
            "new_assigned_to": "TEXT NOT NULL DEFAULT ''",
            "previous_follow_up_at": "TEXT NOT NULL DEFAULT ''",
            "new_follow_up_at": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if column not in history_columns:
                conn.execute(f"ALTER TABLE youtube_comment_review_history ADD COLUMN {column} {definition}")
        review_columns = {row["name"] for row in conn.execute("PRAGMA table_info(youtube_comment_reviews)").fetchall()}
        for column, definition in {
            "author": "TEXT NOT NULL DEFAULT ''",
            "comment_text": "TEXT NOT NULL DEFAULT ''",
            "published_at": "TEXT NOT NULL DEFAULT ''",
            "likes": "INTEGER NOT NULL DEFAULT 0",
            "classification": "TEXT NOT NULL DEFAULT 'other'",
            "assigned_to": "TEXT NOT NULL DEFAULT ''",
            "follow_up_at": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if column not in review_columns:
                conn.execute(f"ALTER TABLE youtube_comment_reviews ADD COLUMN {column} {definition}")
    _ensure_bootstrap_admin()

init_db()

class TaskInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=10000)
    workflow: str = Field(default="content", max_length=80)

class ConversationCreateInput(BaseModel):
    title: str = Field(default="", max_length=160)
    workflow: str = Field(default="content", max_length=80)

class ConversationTitleInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)

class ConversationMessageInput(BaseModel):
    content: str = Field(min_length=1, max_length=12000)

class YouTubeCommentReviewInput(BaseModel):
    comment_id: str = Field(min_length=1, max_length=200)
    video_id: str = Field(min_length=11, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    review_status: str = Field(pattern=r"^(pending|reviewed|follow_up|resolved)$")
    notes: str = Field(default="", max_length=1000)
    author: str = Field(default="", max_length=200)
    text: str = Field(default="", max_length=5000)
    published_at: str = Field(default="", max_length=40)
    likes: int = Field(default=0, ge=0, le=100000000)
    classification: str = Field(default="other", pattern=r"^(possible_spam|positive|negative|question|other)$")
    assigned_to: str = Field(default="", max_length=120)
    follow_up_at: str = Field(default="", max_length=40)


class YouTubeCommentBulkReviewInput(BaseModel):
    comment_ids: list[str] = Field(min_length=1, max_length=100)
    review_status: str = Field(pattern=r"^(pending|reviewed|follow_up|resolved)$")


class YouTubeCommentAssignmentInput(BaseModel):
    comment_ids: list[str] = Field(min_length=1, max_length=100)
    assigned_to: str = Field(max_length=120)
    follow_up_at: str = Field(default="", max_length=40)


class CalendarItemInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    platform: str = Field(pattern=r"^(youtube|youtube_shorts|instagram|facebook|tiktok|website)$")
    prompt: str = Field(min_length=1, max_length=10000)
    scheduled_at: str = Field(min_length=20, max_length=40)

class YouTubePublicApprovalInput(BaseModel):
    calendar_id: int = Field(ge=1)
    video_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    title: str = Field(min_length=1, max_length=100)
    channel_id: str = Field(min_length=5, max_length=64)
    confirmation: str = Field(pattern=r"^I CONFIRM PUBLIC VISIBILITY$")


class YouTubePublicApprovalRevokeInput(BaseModel):
    approval_token: str = Field(min_length=32, max_length=128)


class TimelineItemInput(BaseModel):
    kind: str = Field(pattern=r"^(image|video)$")
    asset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    duration: int | None = Field(default=None, ge=2, le=12)
    trim_start: float = Field(default=0, ge=0, le=600)
    trim_end: float | None = Field(default=None, gt=0, le=600)
    audio_volume: float = Field(default=0.25, ge=0, le=2)
    transition: str = Field(default="cut", pattern=r"^(cut|fade)$")


class RenderInput(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    scenes: list[str] = Field(min_length=1, max_length=25)
    format_id: str | None = Field(default=None, max_length=80)
    seconds_per_scene: int = Field(default=4, ge=2, le=12)
    image_ids: list[str] = Field(default_factory=list, max_length=25)
    auto_generate_images: bool = False
    video_ids: list[str] = Field(default_factory=list, max_length=25)
    timeline: list[str] = Field(default_factory=list, max_length=25)
    timeline_items: list[TimelineItemInput] = Field(default_factory=list, max_length=25)
    audio_id: str | None = Field(default=None, max_length=32)
    subtitles: list[str] = Field(default_factory=list, max_length=25)
    music_id: str | None = Field(default=None, max_length=32)
    music_volume: float = Field(default=0.18, ge=0, le=1)
    sound_effects_enabled: bool = True
    sound_effects_volume: float = Field(default=0.18, ge=0, le=1)
    transition: str = Field(default="fade", max_length=10)
    motion: str = Field(default="slow-zoom-in", max_length=20)
    resolution: str | None = Field(default=None, max_length=12)
    fps: int = Field(default=30, ge=24, le=60)
    quality: str = Field(default="high", max_length=12)

class MusicUploadInput(BaseModel):
    filename: str = Field(min_length=1, max_length=120)
    data_base64: str = Field(min_length=1, max_length=21_000_000)

class MusicGenerateInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    duration_seconds: int = Field(default=30, ge=5, le=360)

class AIVideoInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=3000)
    aspect_ratio: str = Field(default="9:16", max_length=5)
    resolution: str = Field(default="720p", max_length=5)
    style: str = Field(default="cinematic", max_length=20)
    reference_image_id: str | None = Field(default=None, max_length=32)
    duration_seconds: int = Field(default=8, ge=3, le=10)

class ImageInput(BaseModel):
    prompt: str = Field(min_length=1, max_length=3000)
    kind: str = Field(default="scene", max_length=20)
    aspect: str = Field(default="portrait", max_length=20)
    reference_image_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")

class VoiceInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str = Field(default="alloy", max_length=20)

class SubtitleInput(BaseModel):
    scenes: list[str] = Field(min_length=1, max_length=100)
    seconds_per_scene: int = Field(default=4, ge=1, le=60)

@app.get("/login", include_in_schema=False)
def login_page():
    return FileResponse(STATIC / "login.html")


class AdminLoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)
    otp_code: str | None = Field(default=None, pattern=r"^\d{6}$")


class AdminUserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=256)
    role: str = Field(default="viewer", pattern=r"^(admin|editor|viewer)$")


class AdminUserUpdate(BaseModel):
    role: str | None = Field(default=None, pattern=r"^(admin|editor|viewer)$")
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=12, max_length=256)


class AdminUserFeaturesInput(BaseModel):
    features: list[str] = Field(default_factory=list, max_length=12)


@app.post("/api/auth/login")
def admin_login(payload: AdminLoginInput, request: Request):
    if (len(os.getenv("SINTU_ADMIN_PASSWORD", "")) < 12
            or len(_session_secret()) < 32
            or os.getenv("SINTU_ADMIN_PASSWORD", "").startswith("CHANGE-THIS")
            or _session_secret().startswith("CHANGE-THIS")):
        raise HTTPException(status_code=503, detail="Admin credentials and a 32+ character session secret must be configured by the host administrator.")
    _ensure_bootstrap_admin()
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    allowed, retry_after = _LOGIN_LIMITER.check(client_ip, 10, 900)
    if not allowed:
        raise HTTPException(status_code=429, detail=f"Too many login attempts. {retry_after} seconds baad try karein.")
    with db() as conn:
        user = conn.execute("SELECT id,username,password_hash,role,is_active,is_owner FROM admin_users WHERE username=?", (payload.username,)).fetchone()
    if not user or not user["is_active"] or not _verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Username ya password galat hai.")
    if user["is_owner"] and os.getenv("SINTU_OWNER_OTP_REQUIRED", "true").strip().lower() == "true":
        otp_secret = os.getenv("SINTU_OWNER_TOTP_SECRET", "").strip()
        if not otp_secret:
            raise HTTPException(status_code=503, detail="Owner mobile OTP is not enrolled. Run scripts/setup_owner_otp.py on the SINTU host.")
        otp_counter = _matching_owner_otp_counter(otp_secret, payload.otp_code)
        if otp_counter is None or not _consume_owner_otp_counter(user["id"], otp_counter, otp_secret):
            raise HTTPException(status_code=401, detail="Owner mobile OTP galat, expire, ya pehle use ho chuka hai.")
    _LOGIN_LIMITER.reset(client_ip)
    actor = dict(user)
    request.state.user = actor
    response = JSONResponse({"authenticated": True, "username": actor["username"], "role": actor["role"], "expires_in": SESSION_TTL_SECONDS})
    response.set_cookie(SESSION_COOKIE, _session_token(actor, int(now + SESSION_TTL_SECONDS)),
                        max_age=SESSION_TTL_SECONDS, httponly=True, secure=_session_cookie_secure(request),
                        samesite="lax", path="/")
    return response


@app.post("/api/auth/logout")
def admin_logout(request: Request):
    response = JSONResponse({"authenticated": False})
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True,
                           secure=_session_cookie_secure(request), samesite="strict")
    return response


@app.get("/api/auth/session")
def admin_session(request: Request):
    user = _session_user(request.cookies.get(SESSION_COOKIE))
    return {
        "authenticated": bool(user),
        "username": user["username"] if user else None,
        "role": user["role"] if user else None,
        "is_owner": bool(user and user.get("is_owner")),
        "features": user.get("features", []) if user else [],
    }


@app.get("/api/access/features")
def access_features(request: Request):
    user = getattr(request.state, "user", None) or {}
    return {
        "is_owner": bool(user.get("is_owner")),
        "role": user.get("role"),
        "features": list(access_control.FEATURES),
        "granted_features": user.get("features", []),
    }


@app.get("/api/admin/features")
def admin_feature_catalog(request: Request):
    _require_principal_ai_owner(request)
    return {"features": list(access_control.FEATURES)}


@app.put("/api/admin/users/{user_id}/features")
def admin_update_user_features(user_id: int, payload: AdminUserFeaturesInput, request: Request):
    owner = _require_principal_ai_owner(request)
    if len(payload.features) != len(set(payload.features)):
        raise HTTPException(status_code=400, detail="Duplicate feature keys are not allowed.")
    unknown = sorted(set(payload.features) - access_control.FEATURE_KEYS)
    if unknown:
        raise HTTPException(status_code=400, detail="Unknown feature key: " + ", ".join(unknown))
    with db() as conn:
        access_control.ensure_schema(conn)
        target = conn.execute("SELECT id,is_owner FROM admin_users WHERE id=?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")
        if target["is_owner"]:
            raise HTTPException(status_code=400, detail="Owner permissions are always full and cannot be edited.")
        conn.execute("DELETE FROM user_feature_permissions WHERE user_id=?", (user_id,))
        now = datetime.now(timezone.utc).isoformat()
        conn.executemany(
            "INSERT INTO user_feature_permissions(user_id,feature_key,granted_by,created_at) VALUES(?,?,?,?)",
            [(user_id, key, owner, now) for key in payload.features],
        )
    actor = getattr(request.state, "user", {}) or {}
    _write_audit(actor, "feature_permissions_updated", "PUT", request.url.path, 200,
                 request.client.host if request.client else "unknown")
    return {"user_id": user_id, "features": sorted(payload.features)}


@app.get("/api/admin/users")
def admin_list_users():
    with db() as conn:
        access_control.ensure_schema(conn)
        rows = conn.execute("SELECT id,username,role,is_active,is_owner,created_at FROM admin_users ORDER BY id").fetchall()
        users = []
        for row in rows:
            item = dict(row)
            item["features"] = access_control.list_user_features(conn, row["id"])
            users.append(item)
    return {"users": users}


@app.post("/api/admin/users")
def admin_create_user(payload: AdminUserCreate):
    now = datetime.now(timezone.utc).isoformat()
    try:
        with db() as conn:
            cur = conn.execute("INSERT INTO admin_users(username,password_hash,role,is_active,created_at) VALUES(?,?,?,?,?)",
                               (payload.username, _hash_password(payload.password), payload.role, 1, now))
            user_id = cur.lastrowid
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="Username already exists.")
    return {"id": user_id, "username": payload.username, "role": payload.role, "is_active": True}


@app.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, payload: AdminUserUpdate, request: Request):
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=400, detail="At least one user field is required.")
    actor = getattr(request.state, "user", {}) or {}
    with db() as conn:
        target = conn.execute("SELECT id,username,role,is_active,is_owner FROM admin_users WHERE id=?", (user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="User not found.")
        if target["is_owner"]:
            raise HTTPException(status_code=403, detail="The Owner account cannot be changed through team management.")
        if actor.get("id") == user_id and (changes.get("is_active") is False or changes.get("role", target["role"]) != "admin"):
            raise HTTPException(status_code=400, detail="You cannot disable or demote your own active admin account.")
        next_role = changes.get("role", target["role"])
        next_active = changes.get("is_active", bool(target["is_active"]))
        if target["role"] == "admin" and target["is_active"] and (next_role != "admin" or not next_active):
            count = conn.execute("SELECT COUNT(*) AS n FROM admin_users WHERE role='admin' AND is_active=1").fetchone()["n"]
            if count <= 1:
                raise HTTPException(status_code=400, detail="At least one active admin account must remain.")
        updates, values = [], []
        if "role" in changes: updates.append("role=?"); values.append(changes["role"])
        if "is_active" in changes: updates.append("is_active=?"); values.append(1 if changes["is_active"] else 0)
        if changes.get("password"): updates.append("password_hash=?"); values.append(_hash_password(changes["password"]))
        values.append(user_id)
        conn.execute("UPDATE admin_users SET " + ", ".join(updates) + " WHERE id=?", values)
        row = conn.execute("SELECT id,username,role,is_active,created_at FROM admin_users WHERE id=?", (user_id,)).fetchone()
    return dict(row)


def _get_app_setting(key: str, default: str = "") -> str:
    with db() as conn:
        row = conn.execute("SELECT setting_value FROM app_settings WHERE setting_key=?", (key,)).fetchone()
    return row["setting_value"] if row else default


def _set_app_setting(key: str, value: str):
    with db() as conn:
        conn.execute("""INSERT INTO app_settings(setting_key,setting_value,updated_at)
            VALUES(?,?,?) ON CONFLICT(setting_key) DO UPDATE SET
            setting_value=excluded.setting_value, updated_at=excluded.updated_at""",
            (key, value, datetime.now(timezone.utc).isoformat()))


class ProviderSettingsInput(BaseModel):
    selected_provider: str = Field(pattern=r"^(auto|local|openai|gemini|deepseek|claude)$")


class PrincipalKnowledgeNodeInput(BaseModel):
    principal_id: str = Field(pattern=r"^(chatgpt|gemini|claude|deepseek)$")
    scope: str = Field(pattern=r"^(private|shared)$")
    title: str = Field(min_length=1, max_length=180)
    content: str = Field(min_length=1, max_length=12000)
    category: str = Field(default="general", max_length=80)
    source_refs: list[str] = Field(default_factory=list, max_length=30)


class PrincipalKnowledgeVerificationInput(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=2000)


class PrincipalKnowledgeEdgeInput(BaseModel):
    from_node_id: str = Field(min_length=1, max_length=100)
    to_node_id: str = Field(min_length=1, max_length=100)
    relation: str = Field(min_length=1, max_length=80)


class PrincipalAICouncilDecisionInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    decision_type: str = Field(pattern=r"^(major|security|architecture|production_release|paid_action|public_publish|external_data_sharing|code_integration)$")
    context: str = Field(min_length=1, max_length=12000)


class PrincipalAIOwnerApprovalInput(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=4000)


@app.get("/api/admin/provider-settings")
def admin_provider_settings():
    selected = _get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "local").lower())
    status = provider_status(selected)
    return {
        "selected_provider": status["selected"],
        "providers": {
            key: {"configured": value["configured"], "model": value["model"]}
            for key, value in status.items() if key in {"local", "openai", "gemini", "deepseek", "claude"}
        },
        "secret_policy": "API keys are read only from server environment variables and are never accepted or returned by this dashboard."
    }


@app.patch("/api/admin/provider-settings")
def update_admin_provider_settings(payload: ProviderSettingsInput):
    status = provider_status(payload.selected_provider)
    if payload.selected_provider in {"openai", "gemini", "deepseek", "claude"} and not paid_upgrades_allowed():
        raise HTTPException(status_code=403, detail="Paid upgrade locked until SINTU earns revenue and the user explicitly approves it.")
    if payload.selected_provider in {"openai", "gemini", "deepseek", "claude"} and not status[payload.selected_provider]["configured"]:
        raise HTTPException(status_code=400, detail=f"{payload.selected_provider} API key server par configured nahi hai.")
    _set_app_setting("selected_provider", payload.selected_provider)
    return admin_provider_settings()




def _require_principal_ai_owner(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    username = str(user.get("username") or "")
    if not user.get("is_owner"):
        raise HTTPException(status_code=403, detail="Owner account required.")
    return username or "local"


@app.get("/api/admin/principal-ai/council/status")
def principal_ai_council_status(request: Request):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_ai_council.ensure_schema(conn)
        audit = principal_ai_council.verify_audit_chain(conn, owner)
    return {**principal_ai_council.council_status(), "audit_chain": audit}


@app.post("/api/admin/principal-ai/council/decisions", status_code=201)
def principal_ai_council_create_decision(payload: PrincipalAICouncilDecisionInput, request: Request):
    owner = _require_principal_ai_owner(request)
    try:
        with db() as conn:
            return principal_ai_council.run_council_decision(
                conn, owner, payload.title, payload.context, payload.decision_type
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.get("/api/admin/principal-ai/council/decisions")
def principal_ai_council_list_decisions(request: Request, limit: int = Query(default=50, ge=1, le=100)):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        return {"decisions": principal_ai_council.list_decisions(conn, owner, limit)}


@app.get("/api/admin/principal-ai/council/decisions/{decision_id}")
def principal_ai_council_get_decision(decision_id: str, request: Request):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        decision = principal_ai_council.get_decision(conn, owner, decision_id)
    if not decision:
        raise HTTPException(status_code=404, detail="Council decision not found.")
    return {"decision": decision}


@app.post("/api/admin/principal-ai/council/decisions/{decision_id}/owner-approval")
def principal_ai_council_owner_approval(decision_id: str, payload: PrincipalAIOwnerApprovalInput, request: Request):
    owner = _require_principal_ai_owner(request)
    try:
        with db() as conn:
            decision = principal_ai_council.owner_approve_decision(
                conn, owner, owner, decision_id, payload.approved, payload.note
            )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not decision:
        raise HTTPException(status_code=404, detail="Council decision not found.")
    return {"decision": decision}


@app.get("/api/admin/principal-ai/knowledge")
def principal_knowledge_list(request: Request, scope: str | None = None,
                             principal_id: str | None = None, status: str | None = None,
                             limit: int = Query(default=100, ge=1, le=200)):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_knowledge_graph.ensure_schema(conn)
        try:
            return {"nodes": principal_knowledge_graph.list_nodes(
                conn, owner, scope=scope, principal_id=principal_id, status=status, limit=limit
            )}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None


@app.post("/api/admin/principal-ai/knowledge", status_code=201)
def principal_knowledge_create(payload: PrincipalKnowledgeNodeInput, request: Request):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_knowledge_graph.ensure_schema(conn)
        try:
            node = principal_knowledge_graph.create_node(
                conn, owner, payload.principal_id, payload.scope, payload.title,
                payload.content, payload.category, payload.source_refs
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"node": node}


@app.post("/api/admin/principal-ai/knowledge/{node_id}/verification")
def principal_knowledge_verify(node_id: str, payload: PrincipalKnowledgeVerificationInput,
                                request: Request):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_knowledge_graph.ensure_schema(conn)
        try:
            node = principal_knowledge_graph.verify_node(
                conn, owner, owner, node_id, payload.approved, payload.note
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    if not node:
        raise HTTPException(status_code=404, detail="Knowledge node not found.")
    return {"node": node}


@app.post("/api/admin/principal-ai/knowledge/edges", status_code=201)
def principal_knowledge_link(payload: PrincipalKnowledgeEdgeInput, request: Request):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_knowledge_graph.ensure_schema(conn)
        try:
            edge = principal_knowledge_graph.link_nodes(
                conn, owner, payload.from_node_id, payload.to_node_id, payload.relation
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"edge": edge}


@app.get("/api/admin/principal-ai/knowledge/audit")
def principal_knowledge_audit(request: Request, limit: int = Query(default=100, ge=1, le=500)):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_knowledge_graph.ensure_schema(conn)
        return {
            "events": principal_knowledge_graph.list_audit_events(conn, owner, limit),
            "integrity": principal_knowledge_graph.verify_audit_chain(conn, owner),
        }


@app.get("/api/admin/principal-ai/knowledge/edges")
def principal_knowledge_edges(request: Request, node_id: str | None = None):
    owner = _require_principal_ai_owner(request)
    with db() as conn:
        principal_knowledge_graph.ensure_schema(conn)
        return {"edges": principal_knowledge_graph.list_edges(conn, owner, node_id)}


@app.get("/api/admin/integrations")
def admin_integrations():
    providers = admin_provider_settings()
    paid_allowed = paid_upgrades_allowed()
    paid_media = os.getenv("ENABLE_PAID_MEDIA_GENERATION", "false").lower() == "true" and paid_allowed
    media_token = bool(os.getenv("MEDIA_GENERATION_TOKEN"))
    ffmpeg = bool(shutil.which("ffmpeg"))
    selected = providers["selected_provider"]
    selected_config = providers["providers"].get(selected, {}).get("configured", False)
    if selected == "local":
        text_status = "ready" if selected_config else "needs_local_model"
    elif selected in {"openai", "gemini", "deepseek", "claude"}:
        text_status = "paid_upgrade_locked" if not paid_allowed else ("ready" if selected_config else "needs_server_key")
    else:
        text_status = "unsupported_provider"

    image = image_status()
    video = video_status()
    voice = voice_status()
    music = music_status()
    blender = blender_status()
    image_state = (
        "ready_local_ai" if image.get("ai_available")
        else "licensed_photo_source_only" if "Wikimedia" in str(image.get("local_engine") or "")
        else "needs_local_workflow"
    )
    image_fallback_state = (
        "procedural_fallback_only" if image.get("local_available") and not image.get("ai_available")
        else None
    )
    video_state = (
        "ready_local_text_and_image_to_video" if video["local_available"] and video.get("local_image_to_video_available")
        else "ready_local_image_to_video_only" if video.get("local_image_to_video_available")
        else "ready_local_text_to_video_only" if video["local_available"]
        else "paid_available" if video["available"] else "needs_local_workflow"
    )
    voice_state = "ready_local" if voice["local_available"] else ("paid_available" if voice["available"] else "needs_piper_model")
    youtube_cfg = _youtube_config()
    meta_cfg = _meta_config()
    tiktok_cfg = _tiktok_config()
    youtube_connected = bool(_youtube_connection())
    meta_connected = bool(_meta_connection())
    tiktok_connected = bool(_tiktok_connection())

    def platform_state(connected, configured):
        return "connected" if connected else ("needs_credentials" if not configured else "not_connected")

    return {
        "text_ai": {
            "status": text_status,
            "selected": selected,
            "providers": providers["providers"],
            "paid_upgrades_allowed": paid_allowed,
            "note": "Free local Ollama is the default. Paid providers never auto-fallback and remain locked until revenue plus explicit approval."
        },
        "video_rendering": {"status": "ready" if ffmpeg else "needs_ffmpeg", "engine": "FFmpeg", "ffmpeg_available": ffmpeg},
        "image_generation": {
            "status": image_state,
            "fallback_status": image_fallback_state,
            "local_available": image["local_available"],
            "ai_available": image.get("ai_available", False),
            "reference_conditioned_character_consistency_available": image.get("image_consistency_available", False),
            "local_diagnostics": image.get("local_diagnostics"),
            "character_consistency_diagnostics": image.get("image_consistency_diagnostics"),
            "provider": image.get("provider"),
        },
        "video_generation": {
            "status": video_state,
            "local_available": video["local_available"],
            "local_text_to_video_available": video["local_available"],
            "local_image_to_video_available": video.get("local_image_to_video_available", False),
            "local_diagnostics": video.get("local_diagnostics"),
            "local_image_to_video_diagnostics": video.get("local_image_to_video_diagnostics"),
            "provider": video.get("provider"),
        },
        "voiceover": {"status": voice_state, "local_available": voice["local_available"], "provider": voice.get("provider"), "local_engine": voice.get("local_engine")},
        "music_generation": {"status": "ready_local" if music["local_available"] else "unavailable", "local_available": music["local_available"], "provider": music.get("provider"), "max_duration_seconds": music.get("max_duration_seconds")},
        "three_d_rendering": {"status": "ready" if blender["available"] else "needs_blender", "engine": blender.get("engine"), "executable_available": blender["available"]},
        "paid_media_generation": {"status": "enabled" if paid_media and media_token else "disabled", "provider_keys_present": {"openai": bool(os.getenv("OPENAI_API_KEY")), "gemini": bool(os.getenv("GEMINI_API_KEY")), "stability": bool(os.getenv("STABILITY_API_KEY"))}},
        "youtube_publishing": {"status": platform_state(youtube_connected, all(youtube_cfg.values())), "note": "Google OAuth channel connection and manual approved MP4 upload endpoints are available; server credentials required."},
        "social_publishing": {"status": platform_state(meta_connected, all(meta_cfg[key] for key in ("app_id", "app_secret", "redirect_uri", "encryption_key"))), "note": "Meta OAuth: Facebook Page video upload and Instagram Reels (public HTTPS video URL) are available; server app credentials and Meta permissions required."},
        "tiktok_publishing": {"status": platform_state(tiktok_connected, all(tiktok_cfg.values())), "note": "TikTok Content Posting API approval and video.publish scope required. Unaudited apps can only post privately."},
        "analytics": {"status": "ready" if youtube_connected else "needs_youtube_connection", "endpoint": "/api/admin/youtube/analytics", "note": "Official YouTube Analytics API integration is implemented. Connect the channel and grant analytics scopes; estimated revenue additionally requires YPP eligibility and monetary permission."},
        "runtime_truth": {
            "registered_roles": scope_summary()["specialist_count"] + scope_summary()["independent_checker_count"] + scope_summary().get("reviewer_count", 0),
            "independent_autonomous_agents_running": 0,
            "orchestration_mode": orchestration_summary()["execution_mode"],
            "roles_routed": orchestration_summary()["roles_routed"],
            "note": "Registered specialist/checker roles are orchestrated workflows, not 61 continuously running autonomous agents."
        },
        "other_text_providers": {"status": "deepseek_configured" if providers["providers"]["deepseek"]["configured"] else "needs_server_key", "providers": ["GLM", "Doubao", "Kimi"], "deepseek": providers["providers"]["deepseek"], "claude": providers["providers"]["claude"]}
    }

@app.get("/api/admin/audit")
def admin_audit(limit: int = 50):
    limit = max(1, min(limit, 200))
    with db() as conn:
        rows = conn.execute("SELECT id,actor_username,actor_role,action,method,path,status_code,ip_address,created_at FROM security_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return {"events": [dict(row) for row in rows]}


BACKUP_DIR = DATA_DIR / "backups"
_BACKUP_MEDIA_DIRS = ("generated_images", "generated_ai_videos", "generated_audio",
                      "generated_music", "generated_videos", "production_thumbnails",
                      "production_manifests", "production_packages")
_BACKUP_MAX_BYTES = 2 * 1024 * 1024 * 1024
_BACKUP_MAX_FILES = 10000
_BACKUP_ID_PATTERN = re.compile(r"^[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}$")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _create_admin_backup() -> dict:
    if not DB_PATH.is_file():
        raise HTTPException(status_code=503, detail="Studio database is not available for backup.")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    try:
        BACKUP_DIR.chmod(0o700)
    except OSError:
        pass
    backup_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(4)
    temporary_archive = BACKUP_DIR / ("." + backup_id + ".zip.tmp")
    archive_path = BACKUP_DIR / ("sintu-backup-" + backup_id + ".zip")
    temporary_databases = []
    entries = []
    total_bytes = 0
    try:
        database_sources = [(DB_PATH, "sintu_studio.db")]
        earnings_path = DATA_DIR / "sintu_earnings.sqlite3"
        if earnings_path.is_file() and not earnings_path.is_symlink():
            database_sources.append((earnings_path, "sintu_earnings.sqlite3"))
        runtime_path = DATA_DIR / "production_runtime.sqlite3"
        if runtime_path.is_file() and not runtime_path.is_symlink():
            database_sources.append((runtime_path, "production_runtime.sqlite3"))
        candidates = []
        database_members = []
        for source_path, filename in database_sources:
            snapshot = BACKUP_DIR / ("." + backup_id + "-" + filename + ".snapshot")
            temporary_databases.append(snapshot)
            try:
                snapshot_database(source_path, snapshot)
            except (OSError, sqlite3.Error, BackupValidationError) as exc:
                raise HTTPException(status_code=500, detail="Database snapshot failed safely: " + str(exc)[:180]) from None
            archive_name = "database/" + filename
            candidates.append((snapshot, archive_name))
            database_members.append(filename)
        for directory_name in _BACKUP_MEDIA_DIRS:
            media_root = DATA_DIR / directory_name
            if not media_root.is_dir() or media_root.is_symlink():
                continue
            for candidate in media_root.rglob("*"):
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                try:
                    relative = candidate.resolve().relative_to(DATA_DIR.resolve())
                except ValueError:
                    continue
                candidates.append((candidate, "media/" + relative.as_posix()))
        with zipfile.ZipFile(temporary_archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for source_path, archive_name in candidates:
                size = source_path.stat().st_size
                total_bytes += size
                if len(entries) >= _BACKUP_MAX_FILES or total_bytes > _BACKUP_MAX_BYTES:
                    raise HTTPException(status_code=413, detail="Backup exceeds the 10,000-file or 2 GiB safety limit.")
                archive.write(source_path, archive_name)
                entries.append({"path": archive_name, "size_bytes": size, "sha256": _sha256_file(source_path)})
            manifest = {
                "format": "sintu-studio-backup-v1",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "database_integrity": "ok",
                "database_members": database_members,
                "included_media_directories": list(_BACKUP_MEDIA_DIRS),
                "file_count": len(entries),
                "total_uncompressed_bytes": total_bytes,
                "files": entries,
                "secrets_and_environment_files_included": False,
            }
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        os.replace(temporary_archive, archive_path)
        verification = verify_backup(archive_path)
        archive_hash = verification["archive_sha256"]
        completed = sorted(
            (p for p in BACKUP_DIR.glob("sintu-backup-*.zip") if p.is_file() and not p.is_symlink()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale in completed[5:]:
            try:
                stale.unlink()
            except OSError:
                pass
        return {
            "backup_id": backup_id,
            "filename": archive_path.name,
            "size_bytes": archive_path.stat().st_size,
            "sha256": archive_hash,
            "file_count": len(entries),
            "database_members": database_members,
            "verification": verification,
            "database_integrity": "ok",
            "secrets_and_environment_files_included": False,
            "download_url": "/api/admin/backups/" + backup_id,
        }
    except HTTPException:
        raise
    except (OSError, sqlite3.Error, zipfile.BadZipFile, BackupValidationError) as exc:
        archive_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail="Backup failed safely: " + str(exc)[:240]) from None
    finally:
        for temporary in [*temporary_databases, temporary_archive]:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


@app.post("/api/admin/backups")
def create_admin_backup():
    return _create_admin_backup()


@app.get("/api/admin/backups")
def list_admin_backups():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    backups = []
    for path in sorted(BACKUP_DIR.glob("sintu-backup-*.zip"), key=lambda item: item.stat().st_mtime, reverse=True):
        if path.is_symlink() or not path.is_file():
            continue
        backup_id = path.name[len("sintu-backup-"):-len(".zip")]
        if not _BACKUP_ID_PATTERN.fullmatch(backup_id):
            continue
        backups.append({
            "backup_id": backup_id,
            "filename": path.name,
            "size_bytes": path.stat().st_size,
            "created_at": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
            "download_url": "/api/admin/backups/" + backup_id,
        })
    return {"backups": backups, "total": len(backups), "retention_limit": 5}




@app.get("/api/admin/backups/health")
def admin_backup_health():
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    archives = []
    total_bytes = 0
    for path in BACKUP_DIR.glob("sintu-backup-*.zip"):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            size = path.stat().st_size
            total_bytes += size
            archives.append((path, size, path.stat().st_mtime))
        except OSError:
            continue
    archives.sort(key=lambda item: item[2], reverse=True)
    latest = archives[0] if archives else None
    age_seconds = max(0, int(now.timestamp() - latest[2])) if latest else None
    freshness = "missing" if not latest else ("stale" if age_seconds > 7 * 86400 else "recent")
    return {
        "status": "attention" if freshness in {"missing", "stale"} else "inventory_available",
        "freshness": freshness,
        "archive_count": len(archives),
        "retention_limit": 5,
        "total_archive_bytes": total_bytes,
        "latest_backup": {
            "filename": latest[0].name,
            "size_bytes": latest[1],
            "created_at": datetime.fromtimestamp(latest[2], timezone.utc).isoformat(),
            "age_seconds": age_seconds,
            "integrity": "not_checked",
        } if latest else None,
        "integrity_note": "Inventory and age are checked here; use Verify to validate ZIP members, SHA-256 and every SQLite database.",
    }


@app.post("/api/admin/backups/{backup_id}/verify")
def verify_admin_backup(backup_id: str):
    if not _BACKUP_ID_PATTERN.fullmatch(backup_id):
        raise HTTPException(status_code=400, detail="Invalid backup identifier.")
    path = BACKUP_DIR / ("sintu-backup-" + backup_id + ".zip")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="Backup not found.")
    try:
        result = verify_backup(path)
    except BackupValidationError as exc:
        raise HTTPException(status_code=422, detail="Backup verification failed: " + str(exc)) from None
    return {"backup_id": backup_id, **result}


@app.get("/api/admin/backups/{backup_id}")
def download_admin_backup(backup_id: str):
    if not _BACKUP_ID_PATTERN.fullmatch(backup_id):
        raise HTTPException(status_code=400, detail="Invalid backup identifier.")
    path = BACKUP_DIR / ("sintu-backup-" + backup_id + ".zip")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="Backup not found.")
    return FileResponse(path, media_type="application/zip", filename=path.name)


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")

@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(
        STATIC / "sw.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )

@app.get("/api/health")
def health():
    return {"status": "ok", "app": "SINTU AI YOUTUBE STUDIO", "version": app.version}

@app.get("/api/admin/feature-readiness")
def admin_feature_readiness(request: Request):
    """Owner-only source inventory; never reports source presence as runtime completion."""
    user = getattr(request.state, "user", None) or {}
    if not user.get("is_owner"):
        raise HTTPException(status_code=403, detail="Owner access required.")
    report = build_readiness_report(PROJECT_ROOT)
    # Do not expose absolute server filesystem paths through the API.
    report.pop("repository_root", None)
    report["generated_at"] = datetime.now(timezone.utc).isoformat()
    return report

@app.get("/api/workflows")
def workflows():
    return {"total": len(WORKFLOW_GUIDES), "workflows": [
        {"id": key, "name": key.replace("-", " ").title(), "description": value.splitlines()[0]}
        for key, value in WORKFLOW_GUIDES.items()
    ]}



class ProductionProjectInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brief: str = Field(min_length=1, max_length=12000)
    format_id: str = Field(min_length=1, max_length=80)
    language: str = Field(default="Hindi", min_length=1, max_length=40)
    duration_seconds: int = Field(default=60, ge=5, le=7200)


class ProductionProjectGenerateInput(BaseModel):
    workflow: str = Field(default="content", min_length=1, max_length=80)


def _ensure_production_projects_table():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS production_projects (
                id TEXT PRIMARY KEY,
                owner_username TEXT NOT NULL,
                name TEXT NOT NULL,
                brief TEXT NOT NULL,
                format_id TEXT NOT NULL,
                language TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'Draft',
                version INTEGER NOT NULL DEFAULT 1,
                last_task_id INTEGER,
                last_task_status TEXT,
                last_task_updated_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_production_projects_owner_updated ON production_projects(owner_username, updated_at DESC)")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(production_projects)").fetchall()}
        for column, declaration in (("last_task_id", "INTEGER"), ("last_task_status", "TEXT"), ("last_task_updated_at", "TEXT")):
            if column not in columns:
                conn.execute(f"ALTER TABLE production_projects ADD COLUMN {column} {declaration}")


def _validate_production_project_payload(payload: ProductionProjectInput):
    if not payload.name.strip() or not payload.brief.strip() or not payload.language.strip():
        raise HTTPException(status_code=400, detail="Project name, brief and language cannot be blank.")


def _production_project_owner(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return str(user.get("username") or "local")[:120]


def _production_project_dict(row):
    return dict(row) if row else None


@app.get("/api/projects")
def list_production_projects(request: Request, limit: int = Query(default=100, ge=1, le=200)):
    _ensure_production_projects_table()
    owner = _production_project_owner(request)
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM production_projects WHERE owner_username=? ORDER BY updated_at DESC LIMIT ?",
            (owner, limit)
        ).fetchall()
    return {"projects": [_production_project_dict(row) for row in rows], "total": len(rows), "storage": "server"}


@app.post("/api/projects", status_code=201)
def create_production_project(payload: ProductionProjectInput, request: Request):
    _validate_production_project_payload(payload)
    _ensure_production_projects_table()
    valid_formats = {item["id"] for item in production_catalog()["formats"]}
    if payload.format_id not in valid_formats:
        raise HTTPException(status_code=400, detail="Unknown production format.")
    now = datetime.now(timezone.utc).isoformat()
    project_id = secrets.token_hex(16)
    owner = _production_project_owner(request)
    with db() as conn:
        conn.execute("""
            INSERT INTO production_projects
            (id,owner_username,name,brief,format_id,language,duration_seconds,status,version,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,'Draft',1,?,?)
        """, (project_id, owner, payload.name.strip(), payload.brief.strip(),
              payload.format_id, payload.language.strip(), payload.duration_seconds, now, now))
        row = conn.execute("SELECT * FROM production_projects WHERE id=?", (project_id,)).fetchone()
    return {"project": _production_project_dict(row), "storage": "server"}


@app.get("/api/projects/{project_id}")
def get_production_project(project_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM production_projects WHERE id=? AND owner_username=?",
            (project_id, _production_project_owner(request))
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"project": _production_project_dict(row)}


@app.put("/api/projects/{project_id}")
def update_production_project(project_id: str, payload: ProductionProjectInput, request: Request):
    _validate_production_project_payload(payload)
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    valid_formats = {item["id"] for item in production_catalog()["formats"]}
    if payload.format_id not in valid_formats:
        raise HTTPException(status_code=400, detail="Unknown production format.")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cursor = conn.execute("""
            UPDATE production_projects
            SET name=?,brief=?,format_id=?,language=?,duration_seconds=?,version=version+1,updated_at=?
            WHERE id=? AND owner_username=?
        """, (payload.name.strip(), payload.brief.strip(), payload.format_id,
              payload.language.strip(), payload.duration_seconds, now,
              project_id, _production_project_owner(request)))
        if cursor.rowcount != 1:
            raise HTTPException(status_code=404, detail="Project not found.")
        row = conn.execute("SELECT * FROM production_projects WHERE id=?", (project_id,)).fetchone()
    return {"project": _production_project_dict(row), "storage": "server"}


@app.delete("/api/projects/{project_id}")
def delete_production_project(project_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    with db() as conn:
        cursor = conn.execute(
            "DELETE FROM production_projects WHERE id=? AND owner_username=?",
            (project_id, _production_project_owner(request))
        )
    if cursor.rowcount != 1:
        raise HTTPException(status_code=404, detail="Project not found.")
    return {"deleted": True, "id": project_id}



@app.post("/api/projects/{project_id}/generate")
def generate_production_project(project_id: str, payload: ProductionProjectGenerateInput, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    owner = _production_project_owner(request)
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM production_projects WHERE id=? AND owner_username=?",
            (project_id, owner)
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found.")
    project = _production_project_dict(row)
    if payload.workflow not in WORKFLOW_GUIDES:
        raise HTTPException(status_code=400, detail="Unknown AI workflow.")
    format_info = next((item for item in production_catalog()["formats"] if item["id"] == project["format_id"]), None)
    prompt = (
        project["brief"] + "\n\nProduction format: " + (format_info["name"] if format_info else project["format_id"]) +
        "\nLanguage: " + project["language"] +
        "\nTarget duration: " + str(project["duration_seconds"]) +
        " seconds. Return a complete production package with scene-by-scene Hindi narration, clean visuals, sound cues, CTA, and publishing metadata.\n"\
        "MANDATORY visual policy: generated scene images/clips must remain clean and text-free (no baked-in words, signs, logos or watermarks). If the user requests subtitles or lyric captions, prepare them as a separate timed text track; the final renderer may burn that track over the footage. Lyrics must be supplied by the user, original, public-domain or otherwise rights-cleared. The renderer adds the SINTU AI YOUTUBE STUDIO brand watermark separately."
    )
    if len(prompt) > 10000:
        raise HTTPException(status_code=400, detail="Brief bahut lamba hai. AI generation ke liye ise 9,000 characters se chhota karein.")
    try:
        task = generate(TaskInput(prompt=prompt, workflow=payload.workflow))
    except HTTPException as exc:
        if exc.status_code in (502, 503):
            failed_at = datetime.now(timezone.utc).isoformat()
            with db() as conn:
                conn.execute("UPDATE production_projects SET last_task_status=?,last_task_updated_at=? WHERE id=? AND owner_username=?", ("Blocked" if exc.status_code == 503 else "Failed", failed_at, project_id, owner))
        raise
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute(
            "UPDATE production_projects SET last_task_id=?,last_task_status=?,last_task_updated_at=?,updated_at=?,version=version+1 WHERE id=? AND owner_username=?",
            (task["id"], task["status"], now, now, project_id, owner)
        )
        updated = conn.execute("SELECT * FROM production_projects WHERE id=?", (project_id,)).fetchone()
    return {"project": _production_project_dict(updated), "task": task}



@app.get("/api/projects/{project_id}/task-output")
def get_production_project_task_output(project_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    with db() as conn:
        project = conn.execute(
            "SELECT last_task_id FROM production_projects WHERE id=? AND owner_username=?",
            (project_id, _production_project_owner(request))
        ).fetchone()
        if not project:
            raise HTTPException(status_code=404, detail="Project not found.")
        if not project["last_task_id"]:
            raise HTTPException(status_code=404, detail="This project has no generated task yet.")
        task = conn.execute(
            "SELECT id,prompt,workflow,status,output,created_at FROM tasks WHERE id=?",
            (project["last_task_id"],)
        ).fetchone()
    if not task:
        raise HTTPException(status_code=404, detail="Generated task output not found.")
    return {"task": dict(task)}


@app.get("/api/projects/{project_id}/export")
def export_production_project(project_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM production_projects WHERE id=? AND owner_username=?",
            (project_id, _production_project_owner(request))
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found.")
    project = _production_project_dict(row)
    project["format"] = next((item for item in production_catalog()["formats"] if item["id"] == project["format_id"]), None)
    project["pipeline"] = production_catalog()["pipeline"]
    content = json.dumps({"project": project, "notice": "Project brief and production plan only; external AI generation and video rendering require configured providers/engines."}, ensure_ascii=False, indent=2)
    return StreamingResponse(io.BytesIO(content.encode("utf-8")), media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="sintu-project-{project_id}.json"'})


@app.get("/api/production-catalog")
def production_catalog_api():
    """Return API-independent production formats, presets and pipeline stages."""
    return production_catalog()

@app.get("/api/studio/agents")
def studio_agent_registry():
    return agent_registry()


@app.get("/api/studio/production-plan/{format_id}")
def studio_production_plan(format_id: str):
    try:
        return production_plan(format_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown video format.")




class BlenderRenderInput(BaseModel):
    project_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
    title: str = Field(min_length=1, max_length=100)
    objects: list[dict] = Field(min_length=1, max_length=20)
    duration_seconds: int = Field(default=8, ge=1, le=30)
    resolution: str = Field(default="1280x720", max_length=12)
    fps: int = Field(default=24, ge=24, le=60)

class StudioRunInput(BaseModel):
    project_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
    format_id: str = Field(min_length=1, max_length=80)
class StudioWorkerOutputInput(BaseModel):
    output: str = Field(min_length=1, max_length=50000)
class StudioCheckerInput(BaseModel):
    decision: str = Field(pattern=r"^(PASS|FAIL|pass|fail)$")
    evidence: str = Field(min_length=1, max_length=12000)
    issues: str = Field(default="", max_length=12000)
class StudioApprovalInput(BaseModel):
    approved: bool
    note: str = Field(default="", max_length=4000)
class StudioAssetInput(BaseModel):
    project_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
    kind: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=160)
    uri: str = Field(default="", max_length=2048)
    metadata: dict = Field(default_factory=dict)
class StudioMemoryInput(BaseModel):
    project_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
    key: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=12000)
class StudioVersionInput(BaseModel):
    project_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
class StudioRenderInput(BaseModel):
    project_id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")
    payload: dict = Field(default_factory=dict)
class StudioRenderUpdateInput(BaseModel):
    status: str = Field(pattern=r"^(running|completed|failed)$")
    result: dict | None = None

def _studio_owner(request: Request) -> str:
    return _production_project_owner(request)

def _studio_project_or_404(project_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    _ensure_production_projects_table()
    with db() as conn:
        row = conn.execute("SELECT * FROM production_projects WHERE id=? AND owner_username=?",
                           (project_id, _studio_owner(request))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found.")
    return dict(row)

@app.get("/api/studio/blender/status")
def studio_blender_status():
    return blender_status()

@app.post("/api/studio/blender/render", status_code=201)
def studio_blender_render(payload: BlenderRenderInput, request: Request):
    project = _studio_project_or_404(payload.project_id, request)
    try:
        result = render_scene(payload.title, payload.objects, payload.duration_seconds, payload.resolution, payload.fps)
    except BlenderUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except BlenderRenderFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    studio_engine.add_asset(_studio_owner(request), payload.project_id, "render", payload.title,
                            result["url"], {"engine":"Blender","render_id":result["render_id"],"resolution":result["resolution"]})
    return {"render":result,"project_id":project["id"]}

@app.get("/api/blender-renders/{render_id}")
def get_blender_render(render_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", render_id):
        raise HTTPException(status_code=400, detail="Invalid Blender render ID.")
    path = BLENDER_DIR / render_id / (render_id + ".mp4")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Blender render not found.")
    return FileResponse(path, media_type="video/mp4", filename="sintu-3d-" + render_id + ".mp4")

@app.get("/api/studio/summary")
def studio_summary():
    return {"scope": scope_summary(), "orchestration": orchestration_summary(),
            "execution": "Persistent worker/checker queue is available; actual model calls require local Ollama.",
            "free_policy": "No paid API, subscription or GPU can be enabled before revenue and explicit user approval."}

@app.post("/api/admin/agent-catalog/validate", status_code=202)
def validate_all_agent_roles(payload: dict, background_tasks: BackgroundTasks, request: Request):
    """Run every registered agent role through a separate worker and checker model call."""
    topic = payload.get("topic")
    if not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > 5000:
        raise HTTPException(status_code=422, detail="topic must contain 1 to 5000 characters.")
    owner = _studio_owner(request)
    try:
        run = create_production_run("__agent_catalog__", topic.strip(), owner)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    background_tasks.add_task(execute_production_run, run["id"], owner)
    return {
        "run": run,
        "started": True,
        "registered_agent_roles": 61,
        "expected_worker_checker_pairs": 61,
        "note": "All 61 roles run sequentially with independent checker calls and five final reviewers. Local Ollama must be reachable; a failed gate pauses the run. This validation does not publish or spend money.",
    }


@app.get("/api/admin/agent-system/status")
def agent_system_status(request: Request):
    """Truthful operational view: registered roles are not reported as live processes."""
    owner = _studio_owner(request)
    runs = list_production_runs(owner, 20)
    providers = provider_status(_get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "auto").lower()))
    local_provider = providers.get("local", {})
    counts = {"queued": 0, "running": 0, "reviewing": 0, "paused": 0,
              "blocked": 0, "failed": 0, "completed": 0}
    for run in runs:
        status = str(run.get("status", "")).lower()
        if status in counts:
            counts[status] += 1
    registry = agent_registry()
    return {
        "agent_catalog_total": len(list_agents()),
        "agent_catalog_execution_mode": "on_demand_local_model_gateway",
        "independent_background_agents_running": 0,
        "specialist_role_instances": registry["specialist_total"],
        "independent_checker_role_instances": registry["checker_total"],
        "checker_pairs": registry["checker_pairs"],
        "local_model_configured": bool(local_provider.get("configured")),
        "local_model_status": local_provider,
        "recent_runs_limit": 20,
        "recent_run_counts": counts,
        "recent_runs": [{
            "id": run["id"], "format_id": run["format_id"], "topic": run["topic"],
            "status": run["status"], "current_role": run.get("current_role"),
            "error": run.get("error"), "created_at": run["created_at"],
            "updated_at": run["updated_at"],
            "steps_completed": sum(1 for step in run["steps"] if step["status"] == "completed"),
            "checker_passes": sum(1 for step in run["steps"] if step["step_type"] == "checker" and step["status"] == "pass"),
            "checker_failures": sum(1 for step in run["steps"] if step["step_type"] == "checker" and step["status"] == "fail"),
        } for run in runs],
        "automatic_self_healing": False,
        "note": "This endpoint reports persisted run evidence. Catalog roles are invoked on demand; no continuous background agent fleet is claimed."
    }


@app.get("/api/admin/agent-catalog/runs/{run_id}")
def get_agent_catalog_validation(run_id: str, request: Request):
    run = get_production_run(run_id, _studio_owner(request))
    if not run or run.get("format_id") != "__agent_catalog__":
        raise HTTPException(status_code=404, detail="Agent catalog validation run not found.")
    return {"run": run}


@app.post("/api/studio/runs", status_code=201)
def studio_create_run(payload: StudioRunInput, request: Request):
    project = _studio_project_or_404(payload.project_id, request)
    if project["format_id"] != payload.format_id:
        raise HTTPException(status_code=400, detail="Run format must match the saved project format.")
    try:
        run = studio_engine.create_run(_studio_owner(request), payload.project_id, payload.format_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"run": run}

@app.get("/api/studio/runs")
def studio_list_runs(request: Request):
    return {"runs": studio_engine.list_runs(_studio_owner(request))}

@app.get("/api/studio/runs/{run_id}")
def studio_get_run(run_id: str, request: Request):
    run = studio_engine.get_run(_studio_owner(request), run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    return {"run": run}

@app.post("/api/studio/runs/{run_id}/tasks/{task_id}/submit")
def studio_submit_worker(run_id: str, task_id: str, payload: StudioWorkerOutputInput, request: Request):
    try:
        result = studio_engine.submit_worker_output(_studio_owner(request), run_id, task_id, payload.output)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Run or task not found.")
    return {"run": result}

@app.post("/api/studio/runs/{run_id}/tasks/{task_id}/check")
def studio_submit_checker(run_id: str, task_id: str, payload: StudioCheckerInput, request: Request):
    try:
        result = studio_engine.submit_checker_result(_studio_owner(request), run_id, task_id,
                                                     payload.decision, payload.evidence, payload.issues)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Run or task not found.")
    return {"run": result}

@app.post("/api/studio/runs/{run_id}/tasks/{task_id}/revise")
def studio_revise_worker(run_id: str, task_id: str, payload: StudioWorkerOutputInput, request: Request):
    try:
        result = studio_engine.revise_worker_output(_studio_owner(request), run_id, task_id, payload.output)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Run or task not found.")
    return {"run": result}

def _execute_studio_task_pair(owner: str, run_id: str):
    run = studio_engine.get_run(owner, run_id)
    if not run:
        return {"error":"Production run not found."}
    task = next((item for item in run["tasks"] if item["id"] == run["current_task_id"]), None)
    if not task or task["status"] not in {"pending","needs_revision","waiting_checker"}:
        return {"error":"No worker/checker task is ready."}
    _ensure_production_projects_table()
    with db() as conn:
        project_row = conn.execute("SELECT * FROM production_projects WHERE id=? AND owner_username=?",
                                   (run["project_id"], owner)).fetchone()
    if not project_row:
        return {"error":"Project not found for this production run."}
    project = dict(project_row)
    worker = None
    try:
        if task["status"] == "waiting_checker":
            worker = {"output":task["worker_output"],"model":"existing submitted worker output"}
        else:
            worker_prompt = (
                "Act as the specialist role: " + task["specialist"] + ".\nProject: " + project["name"] +
                "\nFormat: " + run["format_id"] + "\nLanguage: " + project["language"] +
                "\nDuration seconds: " + str(project["duration_seconds"]) + "\nProject brief:\n" + project["brief"] +
                "\n\nCreate only your department deliverable. Be specific and practical. Do not claim external tools, live research, media generation or publishing unless actually done.\n"
                "Previous independent checker revision instructions:\n" + (task.get("checker_issues") or "")
            )
            worker = generate_text(worker_prompt, "content", "local")
            studio_engine.submit_worker_output(owner, run_id, task["id"], worker["output"])
        checker_prompt = (
            "You are the independent checker role " + task["checker"] + ". You did not create this work. "
            "Strictly review the output of " + task["specialist"] + " against the project brief. "
            "Return ONLY valid JSON: decision (PASS or FAIL), evidence (specific checks performed), "
            "issues (empty for PASS; actionable corrections for FAIL). PASS only when requirements are met.\n\n"
            "Project brief:\n" + project["brief"] + "\n\nWorker output:\n" + str(worker["output"])[:30000]
        )
        checker = generate_text(checker_prompt, "content", "local")
    except (ProviderNotConfigured, ProviderRequestError, ValueError) as exc:
        studio_engine.set_run_status(owner, run_id, "paused", str(exc))
        return {"error":str(exc),"run":studio_engine.get_run(owner,run_id)}
    parsed = None
    match = re.search(r"\{[\s\S]*\}", checker["output"])
    if match:
        try:
            parsed = json.loads(match.group(0))
        except json.JSONDecodeError:
            parsed = None
    if not isinstance(parsed, dict) or str(parsed.get("decision","")).upper() not in {"PASS","FAIL"} or not str(parsed.get("evidence","")).strip():
        decision, evidence, issues = "FAIL", checker["output"][:10000] or "No structured checker evidence returned.", "Checker response was not valid strict JSON. Review manually and resubmit checker result."
    else:
        decision = str(parsed["decision"]).upper()
        evidence = str(parsed["evidence"])[:12000]
        issues = str(parsed.get("issues",""))[:12000]
        if decision == "FAIL" and not issues:
            issues = "Checker reported FAIL but omitted revision instructions."
    result = studio_engine.submit_checker_result(owner, run_id, task["id"], decision, evidence, issues)
    return {"run":result,
            "worker":{"role":task["specialist"],"model":worker.get("model","local"),"output":worker["output"]},
            "checker":{"role":task["checker"],"model":checker["model"],"decision":decision,"evidence":evidence,"issues":issues}}

def _run_studio_background(owner: str, run_id: str):
    while True:
        run = studio_engine.get_run(owner, run_id)
        if not run or run["status"] in {"awaiting_human_approval","completed","approval_rejected"}:
            return
        result = _execute_studio_task_pair(owner, run_id)
        if result.get("error"):
            return
        if result.get("checker",{}).get("decision") == "FAIL":
            return

@app.post("/api/studio/runs/{run_id}/execute-next")
def studio_execute_next(run_id: str, request: Request):
    result = _execute_studio_task_pair(_studio_owner(request), run_id)
    if result.get("error"):
        raise HTTPException(status_code=503, detail=result["error"])
    result["note"] = "Worker and checker used separate local-model requests. Human judgment remains necessary for factual, legal and copyright decisions."
    return result

@app.post("/api/studio/runs/{run_id}/execute-all")
def studio_execute_all(run_id: str, background_tasks: BackgroundTasks, request: Request):
    owner = _studio_owner(request)
    run = studio_engine.get_run(owner, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    try:
        run = studio_engine.start_run(owner, run_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if run["status"] == "awaiting_human_approval":
        return {"run":run,"started":False,"note":"All checker gates already passed; final human approval is pending."}
    background_tasks.add_task(_run_studio_background, owner, run_id)
    return {"run":run,"started":True,"note":"All specialist/checker pairs will run sequentially through the free local model. The run pauses on provider errors or the first checker FAIL."}

@app.post("/api/studio/runs/{run_id}/approve")
def studio_approve_run(run_id: str, payload: StudioApprovalInput, request: Request):
    try:
        result = studio_engine.approve_run(_studio_owner(request), run_id, payload.approved, payload.note)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Production run not found.")
    return {"run": result, "publishing_started": False, "note": "Human approval records workflow completion; it does not publish publicly."}

@app.post("/api/offline-media/uploads", status_code=201)
def offline_media_upload_create(filename: str = Query(..., min_length=1, max_length=180), size_bytes: int = Query(..., ge=1, le=MAX_MEDIA_BYTES), sha256: str = Query(..., min_length=64, max_length=64)):
    try:
        return create_upload(data_dir=DATA_DIR, filename=filename, size_bytes=size_bytes, sha256=sha256)
    except ResumableUploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None

@app.get("/api/offline-media/uploads/{upload_id}")
def offline_media_upload_status(upload_id: str):
    try:
        return get_upload(data_dir=DATA_DIR, upload_id=upload_id)
    except ResumableUploadError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None

@app.put("/api/offline-media/uploads/{upload_id}/chunks")
async def offline_media_upload_chunk(upload_id: str, request: Request, offset: int = Query(..., ge=0), chunk_sha256: str = Header(..., alias="X-Chunk-SHA256")):
    body = bytearray()
    async for piece in request.stream():
        body.extend(piece)
        if len(body) > 4 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Chunk exceeds the 4 MiB limit.")
    try:
        return append_upload_chunk(data_dir=DATA_DIR, upload_id=upload_id, offset=offset, chunk=bytes(body), chunk_sha256=chunk_sha256)
    except ResumableUploadError as exc:
        status = 409 if "Offset conflict" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from None

@app.post("/api/offline-media/uploads/{upload_id}/complete", status_code=201)
def offline_media_upload_complete(upload_id: str, request: Request):
    try:
        return complete_upload(data_dir=DATA_DIR, upload_id=upload_id, content_type=request.headers.get("content-type", "application/octet-stream"))
    except ResumableUploadError as exc:
        status = 409 if "incomplete" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from None

@app.post("/api/offline-media/import", status_code=201)
async def offline_media_import(request: Request, filename: str = Query(..., min_length=1, max_length=180)):
    root = DATA_DIR / "offline_media"
    incoming = root / ".incoming"
    if root.is_symlink() or incoming.is_symlink():
        raise HTTPException(status_code=409, detail="Offline media storage path is unsafe.")
    incoming.mkdir(parents=True, exist_ok=True)
    if not incoming.resolve().is_relative_to(root.resolve()):
        raise HTTPException(status_code=409, detail="Offline media storage escaped SINTU_DATA_DIR.")
    fd, temporary_name = tempfile.mkstemp(prefix=".upload-", suffix=".part", dir=incoming)
    temporary_path = Path(temporary_name)
    size = 0
    try:
        with os.fdopen(fd, "wb") as output:
            async for chunk in request.stream():
                if not chunk:
                    continue
                size += len(chunk)
                if size > MAX_MEDIA_BYTES:
                    raise HTTPException(status_code=413, detail="Offline media upload exceeds 256 MiB.")
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
        if size <= 0:
            raise HTTPException(status_code=400, detail="Offline media upload is empty.")
        try:
            record = import_media_file(
                data_dir=DATA_DIR, source_path=temporary_path, filename=filename,
                content_type=request.headers.get("content-type", "application/octet-stream"),
            )
        except OfflineMediaError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        return {"media": record, "duplicate": record["duplicate"]}
    finally:
        temporary_path.unlink(missing_ok=True)


@app.get("/api/offline-media")
def offline_media_list():
    try:
        return {"media": list_offline_media(data_dir=DATA_DIR)}
    except OfflineMediaError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


@app.get("/api/offline-media/{sha256}/file")
def offline_media_download(sha256: str):
    try:
        path, record = get_offline_media_path(data_dir=DATA_DIR, sha256=sha256)
    except OfflineMediaError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return FileResponse(path, media_type="application/octet-stream", filename=record["original_name"])


@app.get("/api/studio/assets")
def studio_list_assets(project_id: str, request: Request):
    _studio_project_or_404(project_id, request)
    return {"assets": studio_engine.list_assets(_studio_owner(request), project_id)}

@app.post("/api/studio/assets", status_code=201)
def studio_add_asset(payload: StudioAssetInput, request: Request):
    _studio_project_or_404(payload.project_id, request)
    if len(json.dumps(payload.metadata, ensure_ascii=False)) > 12000:
        raise HTTPException(status_code=400, detail="Asset metadata is too large.")
    return {"asset": studio_engine.add_asset(_studio_owner(request), payload.project_id, payload.kind,
                                               payload.name, payload.uri, payload.metadata)}

@app.delete("/api/studio/assets/{asset_id}")
def studio_delete_asset(asset_id: str, request: Request):
    if not studio_engine.delete_asset(_studio_owner(request), asset_id):
        raise HTTPException(status_code=404, detail="Asset not found.")
    return {"deleted": True}

@app.get("/api/studio/memory/{project_id}")
def studio_get_memory(project_id: str, request: Request):
    _studio_project_or_404(project_id, request)
    return {"memory": studio_engine.list_memory(_studio_owner(request), project_id)}

@app.put("/api/studio/memory")
def studio_set_memory(payload: StudioMemoryInput, request: Request):
    _studio_project_or_404(payload.project_id, request)
    return {"memory": studio_engine.set_memory(_studio_owner(request), payload.project_id, payload.key, payload.value)}

@app.delete("/api/studio/memory/{project_id}/{key}")
def studio_delete_memory(project_id: str, key: str, request: Request):
    _studio_project_or_404(project_id, request)
    if not studio_engine.delete_memory(_studio_owner(request), project_id, key):
        raise HTTPException(status_code=404, detail="Memory item not found.")
    return {"deleted": True}

@app.get("/api/studio/versions/{project_id}")
def studio_get_versions(project_id: str, request: Request):
    _studio_project_or_404(project_id, request)
    return {"versions": studio_engine.list_versions(_studio_owner(request), project_id)}

@app.post("/api/studio/versions", status_code=201)
def studio_create_version(payload: StudioVersionInput, request: Request):
    project = _studio_project_or_404(payload.project_id, request)
    snapshot = {"project": project, "memory": studio_engine.list_memory(_studio_owner(request), payload.project_id),
                "assets": studio_engine.list_assets(_studio_owner(request), payload.project_id)}
    return {"version": studio_engine.create_version(_studio_owner(request), payload.project_id, snapshot)}

@app.post("/api/studio/render-queue/{item_id}/execute")
def studio_execute_render_queue(item_id: str, request: Request):
    owner = _studio_owner(request)
    worker_id = "api-" + str(os.getpid()) + "-" + secrets.token_hex(8)
    item = durable_render_queue.claim_item(owner, item_id, worker_id, lease_seconds=1800)
    if not item:
        existing = durable_render_queue.get_item(owner, item_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Render queue item not found.")
        raise HTTPException(status_code=409, detail="Render item is not queued or is currently leased by another worker.")

    lease_token = item["lease_token"]
    stop_heartbeat = threading.Event()

    def renew_lease():
        while not stop_heartbeat.wait(1):
            if durable_render_queue.cancellation_requested(item_id, lease_token):
                render_process.cancel_render_process(item_id)
                if not durable_render_queue.heartbeat(item_id, lease_token, lease_seconds=1800):
                    stop_heartbeat.set()
                    return
                continue
            if not durable_render_queue.heartbeat(item_id, lease_token, lease_seconds=1800):
                stop_heartbeat.set()
                return

    heartbeat_thread = threading.Thread(target=renew_lease, name="sintu-render-lease", daemon=True)
    heartbeat_thread.start()
    try:
        render_payload = RenderInput(**item["payload"])
        with render_process.render_job(item_id):
            result = render_video(render_payload)
        if not durable_render_queue.complete(item_id, lease_token, result):
            raise HTTPException(status_code=409, detail="Render lease expired or was reclaimed; stale worker output was not published.")
        completed = durable_render_queue.get_item(owner, item_id)
        return {"item": completed, "render": result}
    except render_process.RenderProcessCancelled:
        durable_render_queue.finalize_cancelled(item_id, lease_token)
        return {"item": durable_render_queue.get_item(owner, item_id), "cancelled": True}
    except HTTPException as exc:
        durable_render_queue.fail(item_id, lease_token, str(exc.detail), retry_base_seconds=15)
        raise
    except (ValueError, TypeError) as exc:
        durable_render_queue.fail(item_id, lease_token, str(exc), retry_base_seconds=15)
        raise HTTPException(status_code=400, detail="Render queue payload invalid: " + str(exc))
    except Exception as exc:
        durable_render_queue.fail(item_id, lease_token, type(exc).__name__, retry_base_seconds=15)
        raise HTTPException(status_code=500, detail="Render queue item failed (" + type(exc).__name__ + ").") from None
    finally:
        stop_heartbeat.set()
        heartbeat_thread.join(timeout=2)

@app.get("/api/studio/render-queue")
def studio_get_render_queue(request: Request, project_id: str | None = None):
    if project_id:
        _studio_project_or_404(project_id, request)
    return {"queue": studio_engine.list_render_queue(_studio_owner(request), project_id)}

@app.post("/api/studio/render-queue", status_code=201)
def studio_enqueue_render(
    payload: StudioRenderInput,
    request: Request,
):
    _studio_project_or_404(payload.project_id, request)
    if len(json.dumps(payload.payload, ensure_ascii=False)) > 20000:
        raise HTTPException(status_code=400, detail="Render payload is too large.")
    idempotency_key = getattr(request, "headers", {}).get("Idempotency-Key")
    try:
        item = durable_render_queue.enqueue(
            _studio_owner(request), payload.project_id, payload.payload,
            idempotency_key=idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"item": item}

@app.patch("/api/studio/render-queue/{item_id}")
def studio_update_render_queue(item_id: str, payload: StudioRenderUpdateInput, request: Request):
    # Job state is worker-owned. Allowing browser clients to PATCH "completed"
    # would bypass the lease token and publish unverified render results.
    raise HTTPException(status_code=409, detail="Render status is worker-managed; use the execute endpoint or cancel an unclaimed job.")

@app.delete("/api/studio/render-queue/{item_id}")
def studio_cancel_render_queue(item_id: str, request: Request):
    owner = _studio_owner(request)
    item = durable_render_queue.request_cancel(owner, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Render queue item not found.")
    if item["status"] == "cancelled":
        return {"item": item, "cancelled": True}
    if item["status"] == "running" and item.get("cancel_requested"):
        # The lease-owning worker polls this durable intent and terminates only
        # the FFmpeg child registered for this exact queue item.
        render_process.cancel_render_process(item_id)
        return {"item": item, "cancellation_requested": True}
    raise HTTPException(status_code=409, detail="Render item is not in a cancellable state.")


@app.get("/api/agents")
def agents():
    return {"total": len(list_agents()), "agents": list_agents(), "orchestration": orchestration_summary()}

@app.get("/api/capabilities")
def capabilities():
    providers = provider_status(_get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "auto").lower()))
    return {
        "product": "SINTU AI YOUTUBE STUDIO",
        "workflows": list(WORKFLOW_GUIDES.keys()),
        "agent_catalog": len(list_agents()),
        "orchestration": orchestration_summary(),
        "providers": {
            "local": providers["local"]["configured"],
            "openai": providers["openai"]["configured"],
            "gemini": providers["gemini"]["configured"],
            "deepseek": providers["deepseek"]["configured"],
            "claude": providers["claude"]["configured"],
        },
        "studio_scope": scope_summary(),
        "blender_3d": blender_status(),
        "paid_upgrades_allowed": paid_upgrades_allowed(),
        "storyboard_renderer": {"available": bool(shutil.which("ffmpeg")), "output": "MP4 with scene images, narration, music, mandatory SINTU watermark and no text overlays"},
        "voiceover": voice_status(),
        "image_generation": image_status(),
        "ai_music_generation": music_status(),
        "ai_video_generation": video_status(),
        "requires_external_integration": [
            "advanced_video_rendering", "youtube_oauth", "social_oauth",
            "channel_analytics", "managed_database"
        ],
        "safety": {
            "public_actions_require_approval": True,
            "secrets_returned_by_api": False,
            "cybersecurity_scope": "authorized defensive labs only"
        }
    }

@app.get("/api/workflows/{workflow_id}/team")
def workflow_team_detail(workflow_id: str):
    if workflow_id not in WORKFLOW_GUIDES:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"workflow": workflow_id, "team": workflow_team(workflow_id),
            "execution_mode": orchestration_summary()["execution_mode"]}

@app.get("/api/providers")
def providers():
    return provider_status(_get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "auto").lower()))

@app.post("/api/tasks")
def create_task(payload: TaskInput):
    prompt = payload.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty")
    if payload.workflow not in WORKFLOW_GUIDES:
        raise HTTPException(status_code=400, detail="Unknown workflow. Choose an available workflow.")
    created = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO tasks(prompt, workflow, status, created_at) VALUES (?, ?, ?, ?)",
            (prompt, payload.workflow, "Pending", created),
        )
        task_id = cur.lastrowid
    return {"id": task_id, "status": "Pending", "message": "Task saved. AI generation has not been run."}

@app.post("/api/generate")
def generate(payload: TaskInput):
    prompt = payload.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty")
    if payload.workflow not in WORKFLOW_GUIDES:
        raise HTTPException(status_code=400, detail="Unknown workflow. Choose an available workflow.")
    created = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO tasks(prompt, workflow, status, created_at) VALUES (?, ?, ?, ?)",
            (prompt, payload.workflow, "Generating", created),
        )
        task_id = cur.lastrowid
    try:
        selected_provider = _get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "auto").lower())
        if selected_provider == os.getenv("AI_PROVIDER", "auto").lower():
            result = generate_text(prompt, payload.workflow)
        else:
            result = generate_text(prompt, payload.workflow, selected_provider)
    except ProviderNotConfigured as exc:
        with db() as conn:
            conn.execute("UPDATE tasks SET status = ? WHERE id = ?", ("Blocked", task_id))
        raise HTTPException(status_code=503, detail=str(exc))
    except ProviderRequestError as exc:
        with db() as conn:
            conn.execute("UPDATE tasks SET status = ? WHERE id = ?", ("Failed", task_id))
        raise HTTPException(status_code=502, detail=str(exc))
    with db() as conn:
        conn.execute(
            "UPDATE tasks SET status = ?, output = ? WHERE id = ?",
            ("Completed", result["output"], task_id),
        )
    return {"id": task_id, "status": "Completed", "provider": result["provider"],
            "model": result["model"], "output": result["output"]}


def _youtube_config():
    return {
        "client_id": os.getenv("YOUTUBE_CLIENT_ID", "").strip(),
        "client_secret": os.getenv("YOUTUBE_CLIENT_SECRET", "").strip(),
        "redirect_uri": os.getenv("YOUTUBE_REDIRECT_URI", "").strip(),
        "encryption_key": os.getenv("YOUTUBE_TOKEN_ENCRYPTION_KEY", "").strip(),
    }


def _youtube_cipher():
    key = _youtube_config()["encryption_key"]
    if not key:
        raise HTTPException(status_code=503, detail="YOUTUBE_TOKEN_ENCRYPTION_KEY server secret configure karein.")
    try:
        return Fernet(key.encode())
    except (ValueError, TypeError):
        raise HTTPException(status_code=503, detail="YouTube token encryption key invalid hai.") from None


def _youtube_request(url, data=None, headers=None, method=None):
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        body = exc.read(2000)
        if url == "https://oauth2.googleapis.com/token":
            try:
                oauth_error = json.loads(body.decode("utf-8")).get("error")
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                oauth_error = None
            if oauth_error == "invalid_grant":
                raise HTTPException(
                    status_code=401,
                    detail="YouTube refresh authorization was rejected; reconnect the channel.",
                ) from None
            raise HTTPException(
                status_code=502,
                detail="Google OAuth token request failed (HTTP " + str(exc.code) + ").",
            ) from None
        raise HTTPException(status_code=502, detail="Google API request failed (" + str(exc.code) + ").") from None
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(status_code=502, detail="Google API se connection nahi ho paya.") from None



def _youtube_connection():
    with db() as conn:
        row = conn.execute("SELECT channel_id,channel_title,token_expiry,connected_at FROM youtube_connection WHERE id=1").fetchone()
    return dict(row) if row else None


YOUTUBE_UPLOAD_LOCK_LEASE_SECONDS = 300


def _claim_youtube_upload_lock(calendar_id: int) -> str:
    owner = secrets.token_urlsafe(24)
    now = int(time.time())
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT owner,lease_until FROM youtube_upload_locks WHERE calendar_id=?",
            (calendar_id,),
        ).fetchone()
        if current and int(current["lease_until"]) > now:
            raise HTTPException(status_code=409, detail="A YouTube upload worker is already active for this calendar item.")
        if current:
            changed = conn.execute(
                """UPDATE youtube_upload_locks SET owner=?,lease_until=?
                   WHERE calendar_id=? AND lease_until<=?""",
                (owner, now + YOUTUBE_UPLOAD_LOCK_LEASE_SECONDS, calendar_id, now),
            ).rowcount
            if changed != 1:
                raise HTTPException(status_code=409, detail="YouTube upload worker lease changed; retry safely.")
        else:
            conn.execute(
                "INSERT INTO youtube_upload_locks(calendar_id,owner,lease_until) VALUES(?,?,?)",
                (calendar_id, owner, now + YOUTUBE_UPLOAD_LOCK_LEASE_SECONDS),
            )
    return owner


def _renew_youtube_upload_lock(calendar_id: int, owner: str) -> None:
    now = int(time.time())
    with db() as conn:
        changed = conn.execute(
            """UPDATE youtube_upload_locks SET lease_until=?
               WHERE calendar_id=? AND owner=? AND lease_until>?""",
            (now + YOUTUBE_UPLOAD_LOCK_LEASE_SECONDS, calendar_id, owner, now),
        ).rowcount
    if changed != 1:
        raise HTTPException(status_code=409, detail="YouTube upload worker lease expired or was replaced; retry safely.")


def _release_youtube_upload_lock(calendar_id: int, owner: str) -> None:
    try:
        with db() as conn:
            conn.execute(
                "DELETE FROM youtube_upload_locks WHERE calendar_id=? AND owner=?",
                (calendar_id, owner),
            )
    except sqlite3.Error:
        # A dead worker's lease is reclaimed after its bounded expiry.
        pass


def _youtube_upload_transition(
    calendar_id: int,
    next_state: str,
    *,
    offset: int | None = None,
    encrypted_uri: str | None = None,
    youtube_id: str | None = None,
    processing: str | None = None,
) -> None:
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT status FROM youtube_uploads WHERE calendar_id=?",
            (calendar_id,),
        ).fetchone()
        if not current:
            raise HTTPException(status_code=409, detail="Persistent upload job disappeared.")
        previous = current["status"]
        try:
            validate_state_transition(previous, next_state)
        except UploadProtocolError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        fields = ["status=?", "updated_at=?"]
        values = [next_state, datetime.now(timezone.utc).isoformat()]
        if offset is not None:
            fields.append("acknowledged_offset=?")
            values.append(offset)
        if encrypted_uri is not None:
            fields.append("encrypted_session_uri=?")
            values.append(encrypted_uri)
        if youtube_id is not None:
            fields.append("youtube_video_id=?")
            values.append(youtube_id)
        if processing is not None:
            fields.append("processing_status=?")
            values.append(processing)
        values.extend([calendar_id, previous])
        changed = conn.execute(
            "UPDATE youtube_uploads SET " + ",".join(fields) + " WHERE calendar_id=? AND status=?",
            values,
        ).rowcount
        if changed != 1:
            raise HTTPException(status_code=409, detail="Upload state changed concurrently; stale update rejected.")


def _youtube_access_token(
    force_refresh: bool = False, *, stale_access_token: str | None = None
):
    config = _youtube_config()
    if not config["client_id"] or not config["client_secret"]:
        raise HTTPException(status_code=503, detail="YouTube OAuth client ID/secret server environment mein configure nahi hain.")

    lock_owner = secrets.token_urlsafe(24)
    lock_lease_seconds = 60
    wait_deadline = time.monotonic() + 55
    refresh_snapshot = None
    tokens = None

    # The lease is claimed in a short BEGIN IMMEDIATE transaction. It works
    # across threads and separate worker processes sharing the same SQLite DB.
    while True:
        acquired = False
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT encrypted_tokens,token_expiry FROM youtube_connection WHERE id=1"
            ).fetchone()
            if not row:
                raise HTTPException(status_code=409, detail="Pehle YouTube channel connect karein.")
            try:
                current_tokens = json.loads(
                    _youtube_cipher().decrypt(row["encrypted_tokens"].encode()).decode()
                )
            except (InvalidToken, ValueError, json.JSONDecodeError, TypeError):
                raise HTTPException(
                    status_code=503,
                    detail="Stored YouTube credentials decrypt nahi ho rahe; reconnect karein.",
                ) from None
            if not isinstance(current_tokens, dict):
                raise HTTPException(status_code=503, detail="Stored YouTube credentials invalid hain; reconnect karein.")
            current_access_token = current_tokens.get("access_token")
            if not isinstance(current_access_token, str) or not current_access_token:
                raise HTTPException(status_code=503, detail="Stored YouTube access token missing hai; reconnect karein.")

            if force_refresh:
                if stale_access_token and current_access_token != stale_access_token:
                    return current_access_token
                refresh_required = True
            else:
                refresh_required = int(row["token_expiry"]) <= int(time.time()) + 90

            if not refresh_required:
                return current_access_token

            now = int(time.time())
            lock = conn.execute(
                "SELECT owner,lease_until FROM youtube_token_refresh_lock WHERE id=1"
            ).fetchone()
            if lock is None:
                conn.execute(
                    "INSERT INTO youtube_token_refresh_lock(id,owner,lease_until) VALUES(1,?,?)",
                    (lock_owner, now + lock_lease_seconds),
                )
                acquired = True
            elif int(lock["lease_until"]) <= now:
                acquired = conn.execute(
                    """UPDATE youtube_token_refresh_lock SET owner=?,lease_until=?
                       WHERE id=1 AND lease_until<=?""",
                    (lock_owner, now + lock_lease_seconds, now),
                ).rowcount == 1

            if acquired:
                refresh_snapshot = row["encrypted_tokens"]
                tokens = current_tokens

        if acquired:
            break
        if time.monotonic() >= wait_deadline:
            raise HTTPException(
                status_code=503,
                detail="YouTube token refresh is still in progress; retry shortly.",
            )
        time.sleep(0.1)

    try:
        refresh_token = tokens.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise HTTPException(status_code=401, detail="YouTube session expire ho gayi; channel reconnect karein.")
        payload = urllib.parse.urlencode({
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }).encode()
        _, _, body = _youtube_request(
            "https://oauth2.googleapis.com/token",
            payload,
            {"Content-Type": "application/x-www-form-urlencoded"},
        )
        try:
            refreshed = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HTTPException(status_code=502, detail="Google OAuth refresh response invalid hai.") from None
        if not isinstance(refreshed, dict):
            raise HTTPException(status_code=502, detail="Google OAuth refresh response invalid hai.")
        new_access_token = refreshed.get("access_token")
        expires_in = refreshed.get("expires_in", 3600)
        if (not isinstance(new_access_token, str) or not new_access_token
                or isinstance(expires_in, bool) or not isinstance(expires_in, (int, float))
                or expires_in <= 0):
            raise HTTPException(status_code=502, detail="Google OAuth refresh response incomplete hai.")

        updated_tokens = dict(tokens)
        updated_tokens.update(refreshed)
        # Google may omit refresh_token on rotation; never erase the long-lived token.
        updated_tokens["refresh_token"] = refreshed.get("refresh_token") or refresh_token
        encrypted = _youtube_cipher().encrypt(json.dumps(updated_tokens).encode()).decode()
        expiry = int(time.time()) + int(expires_in)

        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            lock = conn.execute(
                "SELECT owner FROM youtube_token_refresh_lock WHERE id=1"
            ).fetchone()
            if not lock or lock["owner"] != lock_owner:
                raise HTTPException(status_code=503, detail="YouTube token refresh lease was lost; retry safely.")
            current = conn.execute(
                "SELECT encrypted_tokens FROM youtube_connection WHERE id=1"
            ).fetchone()
            if not current:
                raise HTTPException(status_code=409, detail="YouTube channel connection was removed during refresh.")
            if current["encrypted_tokens"] != refresh_snapshot:
                try:
                    latest = json.loads(
                        _youtube_cipher().decrypt(current["encrypted_tokens"].encode()).decode()
                    )
                except (InvalidToken, ValueError, json.JSONDecodeError, TypeError):
                    raise HTTPException(status_code=503, detail="YouTube credentials changed during refresh; reconnect.") from None
                latest_access = latest.get("access_token") if isinstance(latest, dict) else None
                if not isinstance(latest_access, str) or not latest_access:
                    raise HTTPException(status_code=503, detail="YouTube credentials changed during refresh; reconnect.")
                return latest_access
            updated = conn.execute(
                """UPDATE youtube_connection SET encrypted_tokens=?,token_expiry=?
                   WHERE id=1 AND encrypted_tokens=?""",
                (encrypted, expiry, refresh_snapshot),
            )
            if updated.rowcount != 1:
                raise HTTPException(status_code=503, detail="YouTube credentials changed during refresh; retry safely.")
        return new_access_token
    finally:
        # Do not mask the original OAuth/DB error if lock cleanup itself fails.
        try:
            with db() as conn:
                conn.execute(
                    "DELETE FROM youtube_token_refresh_lock WHERE id=1 AND owner=?",
                    (lock_owner,),
                )
        except sqlite3.Error:
            pass


@app.get("/api/admin/youtube/status")
def youtube_admin_status():
    config = _youtube_config()
    connection = _youtube_connection()
    return {
        "oauth_configured": bool(config["client_id"] and config["client_secret"] and config["redirect_uri"]),
        "encryption_configured": bool(config["encryption_key"]),
        "connected": bool(connection),
        "channel": {"id": connection["channel_id"], "title": connection["channel_title"]} if connection else None,
        "connected_at": connection["connected_at"] if connection else None,
        "upload_enabled": bool(connection),
        "note": "OAuth credentials aur token encryption key server secrets mein configure karein. Upload ke liye approved calendar item aur rendered MP4 required hai."
    }



@app.post("/api/admin/youtube/oauth/start")
def youtube_oauth_start(request: Request):
    config = _youtube_config()
    if not config["client_id"] or not config["client_secret"] or not config["redirect_uri"]:
        raise HTTPException(status_code=503, detail="YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET aur YOUTUBE_REDIRECT_URI configure karein.")
    _youtube_cipher()
    actor = getattr(request.state, "user", {}) or {}
    state = secrets.token_urlsafe(32)
    expiry = int(time.time()) + 600
    with db() as conn:
        conn.execute("DELETE FROM youtube_oauth_states WHERE expires_at < ?", (int(time.time()),))
        conn.execute("INSERT INTO youtube_oauth_states(state,admin_user_id,session_hash,expires_at) VALUES(?,?,?,?)",
                     (state, actor["id"], hashlib.sha256((request.cookies.get(SESSION_COOKIE) or "local-dev-session").encode()).hexdigest(), expiry))
    params = urllib.parse.urlencode({
        "client_id": config["client_id"], "redirect_uri": config["redirect_uri"],
        "response_type": "code", "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly https://www.googleapis.com/auth/yt-analytics-monetary.readonly",
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "state": state
    })
    return {"authorization_url": "https://accounts.google.com/o/oauth2/v2/auth?" + params,
            "expires_in": 600, "message": "Google consent ke baad isi admin session mein callback complete hoga."}


@app.get("/api/admin/youtube/oauth/callback")
def youtube_oauth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    from fastapi.responses import RedirectResponse
    if error:
        return RedirectResponse("/?youtube_oauth=denied", status_code=303)
    actor = getattr(request.state, "user", {}) or {}
    with db() as conn:
        saved = conn.execute("SELECT admin_user_id,session_hash,expires_at FROM youtube_oauth_states WHERE state=?", (state,)).fetchone()
        conn.execute("DELETE FROM youtube_oauth_states WHERE state=?", (state,))
    session_hash = hashlib.sha256((request.cookies.get(SESSION_COOKIE) or "local-dev-session").encode()).hexdigest()
    if not state or not saved or saved["admin_user_id"] != actor.get("id") or saved["session_hash"] != session_hash or saved["expires_at"] < int(time.time()):
        raise HTTPException(status_code=400, detail="OAuth state invalid/expired. Dobara Connect karein.")
    if not code:
        raise HTTPException(status_code=400, detail="Google authorization code missing.")
    config = _youtube_config()
    payload = urllib.parse.urlencode({
        "code": code, "client_id": config["client_id"], "client_secret": config["client_secret"],
        "redirect_uri": config["redirect_uri"], "grant_type": "authorization_code"
    }).encode()
    _, _, token_body = _youtube_request("https://oauth2.googleapis.com/token", payload,
                                        {"Content-Type": "application/x-www-form-urlencoded"})
    tokens = json.loads(token_body.decode())
    access_token = tokens.get("access_token")
    if not access_token:
        raise HTTPException(status_code=502, detail="Google ne access token return nahi kiya.")
    _, _, channel_body = _youtube_request(
        "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true",
        headers={"Authorization": "Bearer " + access_token})
    channels = json.loads(channel_body.decode()).get("items", [])
    if not channels:
        raise HTTPException(status_code=404, detail="Is Google account par YouTube channel nahi mila.")
    channel = channels[0]
    with db() as conn:
        old = conn.execute("SELECT encrypted_tokens FROM youtube_connection WHERE id=1").fetchone()
    if not tokens.get("refresh_token") and old:
        try:
            previous = json.loads(_youtube_cipher().decrypt(old["encrypted_tokens"].encode()).decode())
            tokens["refresh_token"] = previous.get("refresh_token")
        except (InvalidToken, ValueError, json.JSONDecodeError):
            pass
    expiry = int(time.time()) + int(tokens.get("expires_in", 3600))
    encrypted = _youtube_cipher().encrypt(json.dumps(tokens).encode()).decode()
    with db() as conn:
        conn.execute("""INSERT INTO youtube_connection(id,channel_id,channel_title,encrypted_tokens,token_expiry,connected_at)
            VALUES(1,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET channel_id=excluded.channel_id,
            channel_title=excluded.channel_title,encrypted_tokens=excluded.encrypted_tokens,
            token_expiry=excluded.token_expiry,connected_at=excluded.connected_at""",
            (channel["id"], channel.get("snippet", {}).get("title", "YouTube Channel"), encrypted, expiry,
             datetime.now(timezone.utc).isoformat()))
    return RedirectResponse("/?youtube_oauth=connected", status_code=303)


@app.post("/api/admin/youtube/disconnect")
def youtube_disconnect():
    with db() as conn:
        conn.execute("DELETE FROM youtube_connection WHERE id=1")
    return {"connected": False, "message": "YouTube channel disconnected; encrypted tokens deleted."}


def _youtube_resumable_http_request(method: str, url: str, data: bytes, headers: dict):
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.headers, response.read(1024 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read(1024 * 1024 + 1)
    except (urllib.error.URLError, TimeoutError, OSError):
        raise ConnectionError("YouTube resumable upload connection interrupted.") from None


def _youtube_verify_uploaded_video(youtube_video_id: str, access_token: str) -> dict:
    url = "https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode({
        "part": "status,processingDetails,snippet", "id": youtube_video_id
    })
    _, _, body = _youtube_request(url, headers={"Authorization": "Bearer " + access_token})
    try:
        items = json.loads(body.decode("utf-8")).get("items", [])
    except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
        raise HTTPException(status_code=502, detail="YouTube verification response invalid hai.") from None
    if not items or items[0].get("id") != youtube_video_id:
        raise HTTPException(status_code=502, detail="YouTube video ID upload ke baad verify nahi hua.")
    status = items[0].get("status", {})
    if status.get("uploadStatus") in {"failed", "rejected", "deleted"}:
        raise HTTPException(status_code=502, detail="YouTube ne uploaded video reject/fail kar diya.")
    processing = items[0].get("processingDetails", {}).get("processingStatus", "unknown")
    if processing in {"failed", "terminated"}:
        raise HTTPException(status_code=502, detail="YouTube video processing failed or was terminated.")
    return {
        "upload_status": status.get("uploadStatus", "unknown"),
        "processing_status": processing,
        "privacy_status": status.get("privacyStatus", "unknown"),
        "channel_id": items[0].get("snippet", {}).get("channelId", ""),
    }


def _public_approval_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _consume_public_approval(conn, approval_hash: str, calendar_id: int, video_id: str,
                             channel_id: str, title: str, file_hash: str) -> None:
    now = int(time.time())
    row = conn.execute("SELECT * FROM youtube_public_approvals WHERE approval_hash=?",
                       (approval_hash,)).fetchone()
    if (not row or row["calendar_id"] != calendar_id or row["video_id"] != video_id
            or row["channel_id"] != channel_id or row["title"] != title
            or row["file_sha256"] != file_hash or row["expires_at"] <= now
            or row["revoked_at"] is not None or row["consumed_at"] is not None):
        raise HTTPException(status_code=403, detail="Separate owner public approval missing, expired, revoked, used, or bound to different content.")
    updated = conn.execute(
        "UPDATE youtube_public_approvals SET consumed_at=? WHERE approval_hash=? "
        "AND consumed_at IS NULL AND revoked_at IS NULL AND expires_at>?",
        (now, approval_hash, now),
    )
    if updated.rowcount != 1:
        raise HTTPException(status_code=403, detail="Public approval was already consumed or revoked.")


def _ensure_public_approval_active(approval_hash: str, calendar_id: int, video_id: str,
                                  channel_id: str, title: str, file_hash: str) -> None:
    with db() as conn:
        row = conn.execute("SELECT * FROM youtube_public_approvals WHERE approval_hash=?",
                           (approval_hash,)).fetchone()
    now = int(time.time())
    if (not row or row["calendar_id"] != calendar_id or row["video_id"] != video_id
            or row["channel_id"] != channel_id or row["title"] != title
            or row["file_sha256"] != file_hash or row["consumed_at"] is None
            or row["revoked_at"] is not None or row["expires_at"] <= now):
        raise HTTPException(status_code=403, detail="Public approval expired or revoked; public visibility action paused.")


def _youtube_apply_public_approval(approval_hash: str, calendar_id: int, video_id: str,
                                   channel_id: str, title: str, file_hash: str,
                                   youtube_video_id: str, access_token: str) -> None:
    # Serialize revoke vs. visibility update: revoke waits for this short API
    # transaction, so it cannot race past the approval check.
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM youtube_public_approvals WHERE approval_hash=?",
                           (approval_hash,)).fetchone()
        now = int(time.time())
        if (not row or row["calendar_id"] != calendar_id or row["video_id"] != video_id
                or row["channel_id"] != channel_id or row["title"] != title
                or row["file_sha256"] != file_hash or row["consumed_at"] is None
                or row["revoked_at"] is not None or row["expires_at"] <= now):
            raise HTTPException(status_code=403, detail="Public approval expired or revoked before visibility update.")
        payload = json.dumps({"id": youtube_video_id, "status": {"privacyStatus": "public"}}).encode()
        _, _, body = _youtube_request(
            "https://www.googleapis.com/youtube/v3/videos?part=status",
            payload, {"Authorization": "Bearer " + access_token,
                      "Content-Type": "application/json; charset=UTF-8"}, "PUT")
        try:
            result = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise HTTPException(status_code=502, detail="YouTube visibility update response invalid hai.") from None
        result_status = result.get("status", {})
        if result.get("id") != youtube_video_id or result_status.get("privacyStatus") != "public":
            raise HTTPException(status_code=502, detail="YouTube public visibility update could not be verified.")
        conn.execute("UPDATE youtube_public_approvals SET applied_at=? WHERE approval_hash=?",
                     (now, approval_hash))


@app.post("/api/admin/youtube/public-approvals")
def youtube_public_approval_create(payload: YouTubePublicApprovalInput, request: Request):
    actor = getattr(request.state, "user", {}) or {}
    if actor.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only the authenticated owner/admin can approve public visibility.")
    if payload.confirmation != "I CONFIRM PUBLIC VISIBILITY":
        raise HTTPException(status_code=403, detail="Exact public visibility confirmation is required.")
    if not payload.title.strip():
        raise HTTPException(status_code=422, detail="Public approval title cannot be blank.")
    with db() as conn:
        item = conn.execute("SELECT id,status,platform FROM content_calendar WHERE id=?",
                            (payload.calendar_id,)).fetchone()
    if not item or item["status"] != "Approved" or item["platform"] not in {"youtube", "youtube_shorts"}:
        raise HTTPException(status_code=409, detail="An approved YouTube calendar item is required.")
    connection = _youtube_connection()
    if not connection or connection["channel_id"] != payload.channel_id:
        raise HTTPException(status_code=409, detail="Approval channel does not match the currently connected YouTube channel.")
    path = OUTPUT_DIR / (payload.video_id + ".mp4")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="Rendered MP4 missing or unsafe.")
    size = path.stat().st_size
    if size <= 0 or size > 512 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Rendered MP4 must be between 1 byte and 512 MiB.")
    try:
        verify_publishable_mp4(path)
        require_publishable_provenance(data_dir=DATA_DIR, output_path=path)
        file_hash = youtube_sha256_file(path)
    except PublishingQualityError:
        raise HTTPException(status_code=409, detail="Public approval blocked: matching PASS provenance and quality status are required.") from None
    except RendererUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except RenderFailed:
        raise HTTPException(status_code=409, detail="Final MP4 quality verification failed; public approval blocked.") from None
    token = secrets.token_urlsafe(32)
    approval_hash = _public_approval_digest(token)
    now = int(time.time())
    expires = now + 600
    with db() as conn:
        conn.execute("""INSERT INTO youtube_public_approvals(approval_hash,calendar_id,video_id,channel_id,
            title,file_sha256,expires_at,created_at,approved_by)
            VALUES(?,?,?,?,?,?,?,?,?)""",
            (approval_hash, payload.calendar_id, payload.video_id, payload.channel_id,
             payload.title.strip(), file_hash, expires, datetime.now(timezone.utc).isoformat(),
             str(actor.get("username", "admin"))[:120]))
    _record_publish_event(payload.calendar_id, "youtube", "PublicApprovalIssued", None,
                          "Owner explicitly approved public visibility for exact video/channel/title; expires in 10 minutes.")
    return {
        "approval_token": token,
        "expires_at": datetime.fromtimestamp(expires, timezone.utc).isoformat(),
        "expires_in_seconds": 600,
        "calendar_id": payload.calendar_id,
        "video_id": payload.video_id,
        "title": payload.title.strip(),
        "channel_id": payload.channel_id,
        "privacy_status": "public",
        "note": "One-time owner approval. Keep the token private; it is returned only once and is never logged or stored in plaintext.",
    }


@app.post("/api/admin/youtube/public-approvals/revoke")
def youtube_public_approval_revoke(payload: YouTubePublicApprovalRevokeInput, request: Request):
    actor = getattr(request.state, "user", {}) or {}
    if actor.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Only the authenticated owner/admin can revoke public approval.")
    digest = _public_approval_digest(payload.approval_token)
    now = int(time.time())
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT calendar_id,applied_at FROM youtube_public_approvals WHERE approval_hash=?",
                           (digest,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Public approval token not found.")
        conn.execute("UPDATE youtube_public_approvals SET revoked_at=? WHERE approval_hash=? AND revoked_at IS NULL",
                     (now, digest))
    _record_publish_event(row["calendar_id"], "youtube", "PublicApprovalRevoked", None,
                          "Owner revoked the one-time public approval.")
    return {"revoked": True, "public_visibility_already_applied": row["applied_at"] is not None,
            "note": "Revocation blocks any pending or resumed public visibility action. An already-applied public video is not automatically changed."}


@app.get("/api/admin/youtube/uploads")
def youtube_upload_history(
    limit: int = Query(default=50, ge=1, le=200),
    status: str | None = Query(default=None, max_length=20),
):
    """Return safe resumable-upload history without session URIs or content hashes."""
    if status is not None and status not in UPLOAD_STATES:
        raise HTTPException(status_code=400, detail="Invalid YouTube upload status filter.")
    query = """SELECT calendar_id,video_id,production_run_id,title,privacy_status,file_size,
        acknowledged_offset,status,youtube_video_id,processing_status,created_at,updated_at
        FROM youtube_uploads"""
    parameters = []
    if status is not None:
        query += " WHERE status=?"
        parameters.append(status)
    query += " ORDER BY updated_at DESC,calendar_id DESC LIMIT ?"
    parameters.append(limit)
    with db() as conn:
        rows = conn.execute(query, parameters).fetchall()
    uploads = []
    for row in rows:
        item = dict(row)
        size = item["file_size"]
        offset = item["acknowledged_offset"]
        item["progress_percent"] = (
            round(min(100.0, max(0, offset) / size * 100), 2) if size else 0.0
        )
        uploads.append(item)
    return {"uploads": uploads, "count": len(uploads), "limit": limit, "status_filter": status}


@app.get("/api/admin/youtube/uploads/{calendar_id}")
def youtube_upload_status(calendar_id: int):
    with db() as conn:
        row = conn.execute("""SELECT calendar_id,video_id,production_run_id,channel_id,title,privacy_status,file_size,
            acknowledged_offset,status,youtube_video_id,processing_status,created_at,updated_at
            FROM youtube_uploads WHERE calendar_id=?""", (calendar_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="YouTube upload job not found.")
    result = dict(row)
    size = result["file_size"]
    result["progress_percent"] = round(min(100.0, result["acknowledged_offset"] / size * 100), 2) if size else 0.0
    return result


@app.post("/api/admin/youtube/publish/{calendar_id}")
def youtube_publish(request: Request, calendar_id: int, video_id: str = Query(..., min_length=32, max_length=32),
                    title: str = Query(..., min_length=1, max_length=100),
                    description: str = Query(default="", max_length=5000),
                    privacy_status: str = Query(default="private", pattern=r"^(private|unlisted|public)$"),
                    public_approval_token: str | None = Header(default=None, alias="X-SINTU-Public-Approval"),
                    production_run_id: str | None = Query(default=None, min_length=32, max_length=32,
                                                           pattern=r"^[a-f0-9]{32}$")):
    if production_run_id:
        run_owner = _production_project_owner(request)
        production_run = get_production_run(production_run_id, run_owner)
        if not production_run:
            raise HTTPException(status_code=404, detail="Production run not found for the current Owner.")
        if not validate_publishable_render_binding(production_run, video_id):
            raise HTTPException(status_code=409, detail="Production run must own this exact verified, packaged render before it can be linked to a YouTube upload.")
    owner = _claim_youtube_upload_lock(calendar_id)
    try:
        result = _youtube_publish_impl(
            calendar_id, video_id, title, description, privacy_status,
            public_approval_token, owner, production_run_id,
        )
        if production_run_id and isinstance(result, dict):
            result["production_run_id"] = production_run_id
            if result.get("status") == "Published" and result.get("youtube_video_id"):
                try:
                    publishing_run = complete_owner_evidence_stage(
                        production_run_id, run_owner, "publishing",
                        json.dumps({
                            "source": "verified YouTube resumable upload",
                            "calendar_id": calendar_id,
                            "youtube_video_id": result["youtube_video_id"],
                            "privacy_status": result.get("privacy_status"),
                            "verified": True,
                        }, ensure_ascii=False, sort_keys=True),
                    )
                    stage_rows = (publishing_run or {}).get("pipeline_stages", [])
                    publishing_row = next((item for item in stage_rows if item.get("stage_id") == "publishing"), None)
                    result["pipeline_publishing_stage"] = (
                        "completed" if publishing_row and publishing_row.get("status") == "completed"
                        else "pending_evidence_reconciliation"
                    )
                except (ValueError, PermissionError, LookupError) as exc:
                    result["pipeline_publishing_stage"] = "pending_evidence_reconciliation"
                    result["pipeline_stage_warning"] = str(exc)
        return result
    finally:
        _release_youtube_upload_lock(calendar_id, owner)


def _youtube_publish_impl(
    calendar_id: int,
    video_id: str,
    title: str,
    description: str,
    privacy_status: str,
    public_approval_token: str | None,
    upload_lock_owner: str,
    production_run_id: str | None = None,
):
    if not re.fullmatch(r"[a-f0-9]{32}", video_id):
        raise HTTPException(status_code=400, detail="Invalid rendered video ID.")
    with db() as conn:
        item = conn.execute("SELECT id,title,status,platform FROM content_calendar WHERE id=?", (calendar_id,)).fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="Calendar item not found.")
    if item["platform"] not in {"youtube", "youtube_shorts"}:
        raise HTTPException(status_code=409, detail="YouTube calendar item approved hona chahiye.")
    if item["status"] == "Published":
        with db() as conn:
            completed_job = conn.execute(
                "SELECT status FROM youtube_uploads WHERE calendar_id=?", (calendar_id,)
            ).fetchone()
        if not completed_job or completed_job["status"] != "COMPLETED":
            raise HTTPException(status_code=409, detail="Published calendar item has no verified resumable-upload record; duplicate upload blocked.")
    elif item["status"] != "Approved":
        raise HTTPException(status_code=409, detail="YouTube calendar item approved hona chahiye.")
    if privacy_status == "public" and not public_approval_token:
        with db() as conn:
            resumable_public_job = conn.execute(
                "SELECT public_approval_hash FROM youtube_uploads WHERE calendar_id=?",
                (calendar_id,),
            ).fetchone()
        if not resumable_public_job or not resumable_public_job["public_approval_hash"]:
            raise HTTPException(status_code=403, detail="Public YouTube publishing is disabled unless a separate explicit owner approval is provided.")
    path = OUTPUT_DIR / (video_id + ".mp4")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404, detail="Rendered MP4 file nahi mili ya unsafe path hai.")
    size = path.stat().st_size
    if size <= 0 or size > 512 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="MP4 size 1 byte se 512 MB ke beech honi chahiye.")
    try:
        verify_publishable_mp4(path)
        require_publishable_provenance(data_dir=DATA_DIR, output_path=path)
        file_hash = youtube_sha256_file(path)
    except PublishingQualityError:
        raise HTTPException(status_code=409, detail="Publishing blocked: matching PASS provenance and quality status are required.") from None
    except RendererUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except RenderFailed:
        raise HTTPException(status_code=409, detail="Final MP4 quality verification failed. Video ko dobara render karein; upload blocked.") from None
    except OSError:
        raise HTTPException(status_code=409, detail="Rendered MP4 could not be fingerprinted safely.") from None

    title = title.strip()
    supplied_approval_hash = _public_approval_digest(public_approval_token) if public_approval_token else None
    connection = _youtube_connection()
    if not connection:
        raise HTTPException(status_code=409, detail="Pehle YouTube channel connect karein.")
    channel_id = connection["channel_id"]
    description_hash = hashlib.sha256(description.encode("utf-8")).hexdigest()
    now_iso = datetime.now(timezone.utc).isoformat()
    approval_hash = None

    with db() as conn:
        # Serialize duplicate check + upload-row insert across concurrent API requests.
        conn.execute("BEGIN IMMEDIATE")
        saved_row = conn.execute("SELECT * FROM youtube_uploads WHERE calendar_id=?", (calendar_id,)).fetchone()
        if saved_row:
            saved = dict(saved_row)
            if production_run_id is not None and saved.get("production_run_id") != production_run_id:
                raise HTTPException(status_code=409, detail="Existing upload job is already bound to a different production run.")
            if (saved["video_id"] != video_id or saved["channel_id"] != channel_id
                    or saved["title"] != title or saved["description_sha256"] != description_hash
                    or saved["privacy_status"] != privacy_status or saved["file_size"] != size
                    or saved["file_sha256"] != file_hash):
                raise HTTPException(status_code=409, detail="Existing upload job is bound to different content/channel/metadata; duplicate upload blocked.")
            if privacy_status == "public":
                existing_hash = saved.get("public_approval_hash")
                if saved["status"] == "COMPLETED" and saved["youtube_video_id"]:
                    youtube_id = saved["youtube_video_id"]
                    return {"calendar_id": calendar_id, "youtube_video_id": youtube_id, "status": "Published",
                            "url": "https://www.youtube.com/watch?v=" + youtube_id,
                            "privacy_status": privacy_status, "resumed": True, "duplicate_prevented": True}
                if supplied_approval_hash and supplied_approval_hash != existing_hash:
                    # A fresh approval may replace an expired/revoked approval
                    # for the same exact content, but can never alter the binding.
                    _consume_public_approval(conn, supplied_approval_hash, calendar_id,
                                             video_id, channel_id, title, file_hash)
                    conn.execute("UPDATE youtube_uploads SET public_approval_hash=? WHERE calendar_id=?",
                                 (supplied_approval_hash, calendar_id))
                    existing_hash = supplied_approval_hash
                if not existing_hash:
                    raise HTTPException(status_code=403, detail="Public YouTube publishing is disabled unless a separate explicit owner approval is provided.")
                approval_hash = existing_hash
                approval = conn.execute("SELECT consumed_at,revoked_at,expires_at FROM youtube_public_approvals WHERE approval_hash=?",
                                        (approval_hash,)).fetchone()
                if (not approval or approval["consumed_at"] is None or approval["revoked_at"] is not None
                        or approval["expires_at"] <= int(time.time())):
                    raise HTTPException(status_code=403, detail="Public approval expired or revoked; issue a new owner approval to resume.")
            if saved["status"] == "COMPLETED" and saved["youtube_video_id"]:
                youtube_id = saved["youtube_video_id"]
                return {"calendar_id": calendar_id, "youtube_video_id": youtube_id, "status": "Published",
                        "url": "https://www.youtube.com/watch?v=" + youtube_id,
                        "privacy_status": privacy_status, "resumed": True, "duplicate_prevented": True}
            if saved["status"] == "CANCELLED":
                raise HTTPException(status_code=409, detail="Upload job was cancelled.")
        else:
            duplicate = conn.execute(
                "SELECT calendar_id,status,youtube_video_id FROM youtube_uploads "
                "WHERE channel_id=? AND file_sha256=? AND calendar_id<>? AND status<>'CANCELLED' LIMIT 1",
                (channel_id, file_hash, calendar_id),
            ).fetchone()
            if duplicate:
                raise HTTPException(
                    status_code=409,
                    detail="This exact MP4 fingerprint already has a YouTube upload job on this channel; duplicate upload blocked.",
                )
            if privacy_status == "public":
                if not supplied_approval_hash:
                    raise HTTPException(status_code=403, detail="A separate explicit owner public approval is required.")
                _consume_public_approval(conn, supplied_approval_hash, calendar_id,
                                         video_id, channel_id, title, file_hash)
                approval_hash = supplied_approval_hash
            conn.execute("""INSERT INTO youtube_uploads(calendar_id,video_id,channel_id,title,description_sha256,
                privacy_status,file_size,file_sha256,status,created_at,updated_at,public_approval_hash,production_run_id)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (calendar_id, video_id, channel_id, title, description_hash, privacy_status,
                 size, file_hash, "QUEUED", now_iso, now_iso, approval_hash, production_run_id))
            saved = dict(conn.execute("SELECT * FROM youtube_uploads WHERE calendar_id=?", (calendar_id,)).fetchone())

    if privacy_status == "public":
        approval_hash = approval_hash or saved.get("public_approval_hash")
        _ensure_public_approval_active(approval_hash, calendar_id, video_id, channel_id, title, file_hash)

    def set_state(next_state: str, offset: int | None = None, encrypted_uri: str | None = None,
                  youtube_id: str | None = None, processing: str | None = None):
        _renew_youtube_upload_lock(calendar_id, upload_lock_owner)
        _youtube_upload_transition(
            calendar_id, next_state, offset=offset, encrypted_uri=encrypted_uri,
            youtube_id=youtube_id, processing=processing,
        )

    def verify_and_apply_visibility(youtube_id: str, access_token: str) -> dict:
        verified = _youtube_verify_uploaded_video(youtube_id, access_token)
        if verified["channel_id"] != channel_id:
            raise HTTPException(status_code=409, detail="Uploaded YouTube video channel could not be verified as the connected channel.")
        if privacy_status == "public" and verified["privacy_status"] != "public":
            _ensure_public_approval_active(approval_hash, calendar_id, video_id, channel_id, title, file_hash)
            _youtube_apply_public_approval(approval_hash, calendar_id, video_id, channel_id,
                                           title, file_hash, youtube_id, access_token)
            verified = _youtube_verify_uploaded_video(youtube_id, access_token)
            if verified["privacy_status"] != "public":
                raise HTTPException(status_code=502, detail="YouTube public visibility could not be verified.")
        elif privacy_status != "public" and verified["privacy_status"] not in {privacy_status, "unknown"}:
            raise HTTPException(status_code=502, detail="YouTube privacy status does not match the requested visibility.")
        return verified

    access_token = _youtube_access_token()
    encrypted_uri = saved.get("encrypted_session_uri")
    if saved.get("youtube_video_id") and saved["status"] == "VERIFYING":
        verified = verify_and_apply_visibility(saved["youtube_video_id"], access_token)
        youtube_id = saved["youtube_video_id"]
        set_state("COMPLETED", size, youtube_id=youtube_id, processing=verified["processing_status"])
        with db() as conn:
            conn.execute("UPDATE content_calendar SET status='Published' WHERE id=?", (calendar_id,))
        post_url = "https://www.youtube.com/watch?v=" + youtube_id
        _record_publish_event(calendar_id, item["platform"], "Published", youtube_id,
                              "Upload verified after process recovery", post_url)
        return {"calendar_id": calendar_id, "youtube_video_id": youtube_id, "status": "Published",
                "url": post_url, "privacy_status": privacy_status, "resumed": True,
                "processing_status": verified["processing_status"]}

    if saved["status"] == "EXPIRED":
        set_state("INITIALIZING", 0)
        saved["status"] = "INITIALIZING"
        encrypted_uri = None
    elif not encrypted_uri:
        if saved["status"] in {"QUEUED", "ERROR"}:
            set_state("INITIALIZING", 0)
        elif saved["status"] != "INITIALIZING":
            raise HTTPException(status_code=409, detail="Upload state cannot safely create a new session.")
    elif saved["status"] in {"UPLOADING", "PAUSED", "ERROR"}:
        set_state("RESUMING")
    elif saved["status"] not in {"INITIALIZING", "RESUMING"}:
        raise HTTPException(status_code=409, detail="Upload state is not resumable.")

    if not encrypted_uri:
        upload_privacy = "private" if privacy_status == "public" else privacy_status
        metadata = json.dumps({"snippet": {"title": title, "description": description, "categoryId": "22"},
                               "status": {"privacyStatus": upload_privacy}}).encode()
        try:
            _, headers, _ = _youtube_request(
                "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                metadata, {"Authorization": "Bearer " + access_token,
                           "Content-Type": "application/json; charset=UTF-8",
                           "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)}, "POST")
            session_uri = validate_session_uri(headers.get("Location", ""))
            encrypted_uri = _youtube_cipher().encrypt(session_uri.encode()).decode()
            set_state("UPLOADING", 0, encrypted_uri=encrypted_uri)
        except (HTTPException, UploadProtocolError):
            set_state("ERROR")
            raise

    try:
        session_uri = _youtube_cipher().decrypt(encrypted_uri.encode()).decode()
        validate_session_uri(session_uri)
    except (InvalidToken, ValueError, UploadProtocolError):
        set_state("ERROR")
        raise HTTPException(status_code=503, detail="Stored YouTube upload session cannot be decrypted safely; session reset required.") from None

    def locked_resumable_request(method, url, data, headers):
        _renew_youtube_upload_lock(calendar_id, upload_lock_owner)
        return _youtube_resumable_http_request(method, url, data, headers)

    def persist_progress(offset: int, state: str):
        if privacy_status == "public":
            try:
                _ensure_public_approval_active(approval_hash, calendar_id, video_id, channel_id, title, file_hash)
            except HTTPException:
                set_state("PAUSED", offset)
                raise
        set_state(state, offset)

    try:
        try:
            uploaded = transfer_resumable_upload(
                path, session_uri, access_token, request=locked_resumable_request,
                on_progress=persist_progress, probe_first=bool(saved.get("encrypted_session_uri")))
        except UploadProtocolError as exc:
            if exc.status == 401:
                access_token = _youtube_access_token(force_refresh=True, stale_access_token=access_token)
                set_state("RESUMING")
                uploaded = transfer_resumable_upload(
                    path, session_uri, access_token, request=locked_resumable_request,
                    on_progress=persist_progress, probe_first=True)
            else:
                set_state(exc.state)
                raise HTTPException(status_code=503 if exc.state == "PAUSED" else 409, detail=str(exc)) from None
    except UploadProtocolError as exc:
        set_state(exc.state)
        raise HTTPException(status_code=503 if exc.state == "PAUSED" else 409, detail=str(exc)) from None

    youtube_id = uploaded.get("id")
    if not youtube_id:
        set_state("ERROR")
        raise HTTPException(status_code=502, detail="YouTube ne video ID return nahi ki.")
    set_state("VERIFYING", size, youtube_id=youtube_id)
    verified = verify_and_apply_visibility(youtube_id, access_token)
    set_state("COMPLETED", size, youtube_id=youtube_id, processing=verified["processing_status"])
    with db() as conn:
        conn.execute("UPDATE content_calendar SET status='Published' WHERE id=?", (calendar_id,))
    post_url = "https://www.youtube.com/watch?v=" + youtube_id
    detail = ("YouTube upload completed; separate owner approval applied and public visibility verified"
              if privacy_status == "public" else "YouTube resumable upload completed and video ID verified")
    _record_publish_event(calendar_id, item["platform"], "Published", youtube_id, detail, post_url)
    return {"calendar_id": calendar_id, "youtube_video_id": youtube_id, "status": "Published",
            "url": post_url, "privacy_status": privacy_status,
            "resumed": bool(saved.get("encrypted_session_uri")),
            "processing_status": verified["processing_status"]}


@app.post("/api/admin/youtube/uploads/{calendar_id}/cancel")
def youtube_upload_cancel(calendar_id: int):
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status FROM youtube_uploads WHERE calendar_id=?", (calendar_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="YouTube upload job not found.")
        current = row["status"]
        if current in {"VERIFYING", "COMPLETED", "CANCELLED"}:
            raise HTTPException(status_code=409, detail="Upload is already verifying/completed or cancelled; it cannot be safely cancelled.")
        try:
            validate_state_transition(current, "CANCELLED")
        except UploadProtocolError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        changed = conn.execute(
            "UPDATE youtube_uploads SET status='CANCELLED',updated_at=? WHERE calendar_id=? AND status=?",
            (datetime.now(timezone.utc).isoformat(), calendar_id, current),
        ).rowcount
        if changed != 1:
            raise HTTPException(status_code=409, detail="Upload state changed concurrently; cancellation was not applied.")
    _record_publish_event(calendar_id, "youtube", "Cancelled", None,
                          "Local resumable upload cancelled; Google session may expire server-side.")
    return {"calendar_id": calendar_id, "status": "CANCELLED",
            "note": "Local resume is disabled. Google may retain the abandoned session until it expires."}


def _meta_config():
    return {"app_id": os.getenv("META_APP_ID", "").strip(),
            "app_secret": os.getenv("META_APP_SECRET", "").strip(),
            "redirect_uri": os.getenv("META_REDIRECT_URI", "").strip(),
            "version": os.getenv("META_GRAPH_API_VERSION", "v26.0").strip(), "encryption_key": os.getenv("YOUTUBE_TOKEN_ENCRYPTION_KEY", "").strip()}


def _meta_graph_request(path, data=None, access_token=None, method="POST"):
    config = _meta_config()
    if not path.startswith("/") or ".." in path:
        raise HTTPException(status_code=400, detail="Invalid Meta Graph API path.")
    params = dict(data or {})
    if access_token:
        params["access_token"] = access_token
    url = "https://graph.facebook.com/" + config["version"] + path
    payload = urllib.parse.urlencode(params).encode() if params else None
    if method == "GET" and payload:
        url += "?" + payload.decode()
        payload = None
    request = urllib.request.Request(url, data=payload,
        headers={"Content-Type": "application/x-www-form-urlencoded"}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read(2500).decode("utf-8", errors="replace")
        raise HTTPException(status_code=502, detail="Meta Graph API error ("+str(exc.code)+"): "+detail[:600]) from None
    except (urllib.error.URLError, TimeoutError):
        raise HTTPException(status_code=502, detail="Meta Graph API connection failed.") from None
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=502, detail="Meta API response invalid.") from None


def _meta_connection():
    with db() as conn:
        row = conn.execute("SELECT page_id,page_name,instagram_user_id,instagram_username,connected_at FROM meta_connection WHERE id=1").fetchone()
    return dict(row) if row else None


def _meta_tokens():
    config = _meta_config()
    if not config["app_id"] or not config["app_secret"]:
        raise HTTPException(status_code=503, detail="META_APP_ID aur META_APP_SECRET configure karein.")
    with db() as conn:
        row = conn.execute("SELECT encrypted_tokens FROM meta_connection WHERE id=1").fetchone()
    if not row:
        raise HTTPException(status_code=409, detail="Pehle Facebook Page connect karein.")
    try:
        return json.loads(_youtube_cipher().decrypt(row["encrypted_tokens"].encode()).decode())
    except (InvalidToken, ValueError, json.JSONDecodeError):
        raise HTTPException(status_code=503, detail="Meta credentials decrypt nahi ho rahe; reconnect karein.") from None


@app.get("/api/admin/meta/status")
def meta_admin_status():
    config, connection = _meta_config(), _meta_connection()
    return {"oauth_configured": bool(config["app_id"] and config["app_secret"] and config["redirect_uri"]),
            "encryption_configured": bool(config["encryption_key"]),
            "connected": bool(connection),
            "page": {"id": connection["page_id"], "name": connection["page_name"]} if connection else None,
            "instagram": {"id": connection["instagram_user_id"], "username": connection["instagram_username"]} if connection and connection["instagram_user_id"] else None,
            "note": "Facebook Page upload local MP4 se hota hai. Instagram Reels ke liye Professional account aur public HTTPS video URL required hai."}


@app.post("/api/admin/meta/oauth/start")
def meta_oauth_start(request: Request):
    config = _meta_config()
    if not config["app_id"] or not config["app_secret"] or not config["redirect_uri"]:
        raise HTTPException(status_code=503, detail="META_APP_ID, META_APP_SECRET aur META_REDIRECT_URI configure karein.")
    _youtube_cipher()
    actor = getattr(request.state, "user", {}) or {}
    state, expiry = secrets.token_urlsafe(32), int(time.time()) + 600
    session_hash = hashlib.sha256((request.cookies.get(SESSION_COOKIE) or "local-dev-session").encode()).hexdigest()
    with db() as conn:
        conn.execute("DELETE FROM meta_oauth_states WHERE expires_at < ?", (int(time.time()),))
        conn.execute("INSERT INTO meta_oauth_states(state,admin_user_id,session_hash,expires_at) VALUES(?,?,?,?)",
                     (state, actor["id"], session_hash, expiry))
    params = urllib.parse.urlencode({"client_id": config["app_id"], "redirect_uri": config["redirect_uri"],
        "response_type": "code", "scope": "pages_show_list,pages_read_engagement,pages_manage_posts,instagram_basic,instagram_content_publish", "state": state})
    return {"authorization_url": "https://www.facebook.com/"+config["version"]+"/dialog/oauth?"+params, "expires_in": 600}


@app.get("/api/admin/meta/oauth/callback")
def meta_oauth_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    from fastapi.responses import RedirectResponse
    if error:
        return RedirectResponse("/?meta_oauth=denied", status_code=303)
    actor = getattr(request.state, "user", {}) or {}
    with db() as conn:
        saved = conn.execute("SELECT admin_user_id,session_hash,expires_at FROM meta_oauth_states WHERE state=?", (state,)).fetchone()
        conn.execute("DELETE FROM meta_oauth_states WHERE state=?", (state,))
    session_hash = hashlib.sha256((request.cookies.get(SESSION_COOKIE) or "local-dev-session").encode()).hexdigest()
    if not state or not saved or saved["admin_user_id"] != actor.get("id") or saved["session_hash"] != session_hash or saved["expires_at"] < int(time.time()):
        raise HTTPException(status_code=400, detail="Meta OAuth state invalid/expired. Dobara connect karein.")
    if not code:
        raise HTTPException(status_code=400, detail="Meta authorization code missing.")
    cfg = _meta_config()
    short = _meta_graph_request("/oauth/access_token", {"client_id":cfg["app_id"],"client_secret":cfg["app_secret"],"redirect_uri":cfg["redirect_uri"],"code":code}, method="GET")
    if not short.get("access_token"):
        raise HTTPException(status_code=502, detail="Meta access token missing.")
    long = _meta_graph_request("/oauth/access_token", {"grant_type":"fb_exchange_token","client_id":cfg["app_id"],"client_secret":cfg["app_secret"],"fb_exchange_token":short["access_token"]}, method="GET")
    user_token = long.get("access_token", short["access_token"])
    pages = _meta_graph_request("/me/accounts", {"fields":"id,name,access_token,instagram_business_account{id,username}","limit":100}, user_token, method="GET").get("data",[])
    page = next((p for p in pages if p.get("access_token")), None)
    if not page:
        raise HTTPException(status_code=404, detail="Manageable Facebook Page/access token nahi mila. Page roles aur permissions check karein.")
    ig = page.get("instagram_business_account") or {}
    encrypted = _youtube_cipher().encrypt(json.dumps({"page_access_token":page["access_token"],"user_access_token":user_token}).encode()).decode()
    with db() as conn:
        conn.execute("""INSERT INTO meta_connection(id,page_id,page_name,instagram_user_id,instagram_username,encrypted_tokens,connected_at)
            VALUES(1,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET page_id=excluded.page_id,page_name=excluded.page_name,
            instagram_user_id=excluded.instagram_user_id,instagram_username=excluded.instagram_username,
            encrypted_tokens=excluded.encrypted_tokens,connected_at=excluded.connected_at""",
            (page["id"],page.get("name","Facebook Page"),ig.get("id"),ig.get("username"),encrypted,datetime.now(timezone.utc).isoformat()))
    return RedirectResponse("/?meta_oauth=connected", status_code=303)


@app.post("/api/admin/meta/disconnect")
def meta_disconnect():
    with db() as conn:
        conn.execute("DELETE FROM meta_connection WHERE id=1")
    return {"connected":False,"message":"Meta Page disconnected; encrypted tokens deleted."}


@app.post("/api/admin/meta/facebook/publish/{calendar_id}")
def meta_facebook_publish(calendar_id:int, video_id:str=Query(...,min_length=32,max_length=32),
                          title:str=Query(...,min_length=1,max_length=255), description:str=Query(default="",max_length=5000)):
    if not re.fullmatch(r"[a-f0-9]{32}",video_id):
        raise HTTPException(status_code=400,detail="Invalid rendered video ID.")
    with db() as conn:
        item=conn.execute("SELECT id,status,platform FROM content_calendar WHERE id=?",(calendar_id,)).fetchone()
    if not item or item["status"]!="Approved" or item["platform"]!="facebook":
        raise HTTPException(status_code=409,detail="Facebook calendar item approved hona chahiye.")
    path=OUTPUT_DIR/(video_id+".mp4")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404,detail="Rendered MP4 missing hai ya unsafe path hai.")
    if path.stat().st_size<=0 or path.stat().st_size>512*1024*1024:
        raise HTTPException(status_code=413,detail="MP4 size 1 byte se 512 MB ke beech honi chahiye.")
    try:
        verify_publishable_mp4(path)
        require_publishable_provenance(data_dir=DATA_DIR, output_path=path)
    except PublishingQualityError:
        raise HTTPException(status_code=409,detail="Publishing blocked: matching PASS provenance and quality status are required.") from None
    except RendererUnavailable as exc:
        raise HTTPException(status_code=503,detail=str(exc)) from None
    except RenderFailed:
        raise HTTPException(status_code=409,detail="Final MP4 quality verification failed. Video ko dobara render karein; upload blocked.") from None
    connection=_meta_connection()
    if not connection: raise HTTPException(status_code=409,detail="Meta Facebook Page connect nahi hai.")
    tokens=_meta_tokens()
    boundary="----SINTU"+secrets.token_hex(16)
    body=bytearray()
    for key,value in {"title":title.strip(),"description":description,"access_token":tokens["page_access_token"]}.items():
        body.extend(("--"+boundary+"\r\\n").encode())
        body.extend(('Content-Disposition: form-data; name="'+key+'"\\r\\n\\r\\n'+str(value)+"\\r\\n").encode())
    body.extend(("--"+boundary+"\\r\\n").encode())
    body.extend(('Content-Disposition: form-data; name="source"; filename="sintu.mp4"\\r\\nContent-Type: video/mp4\\r\\n\\r\\n').encode())
    body.extend(path.read_bytes()); body.extend(("\\r\\n--"+boundary+"--\\r\\n").encode())
    url="https://graph.facebook.com/"+_meta_config()["version"]+"/"+connection["page_id"]+"/videos"
    req=urllib.request.Request(url,data=bytes(body),headers={"Content-Type":"multipart/form-data; boundary="+boundary},method="POST")
    try:
        with urllib.request.urlopen(req,timeout=180) as response: uploaded=json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail=exc.read(2500).decode("utf-8",errors="replace")
        raise HTTPException(status_code=502,detail="Facebook upload failed ("+str(exc.code)+"): "+detail[:600]) from None
    except (urllib.error.URLError,TimeoutError):
        raise HTTPException(status_code=502,detail="Facebook upload connection failed.") from None
    post_id=uploaded.get("id")
    if not post_id: raise HTTPException(status_code=502,detail="Facebook video ID missing in API response.")
    post_url = "https://www.facebook.com/"+post_id
    with db() as conn: conn.execute("UPDATE content_calendar SET status='Published' WHERE id=?",(calendar_id,))
    _record_publish_event(calendar_id, "facebook", "Published", post_id, "Facebook Page video published", post_url)
    return {"calendar_id":calendar_id,"facebook_video_id":post_id,"status":"Published","url":post_url}


@app.post("/api/admin/meta/instagram/publish/{calendar_id}")
def meta_instagram_publish(calendar_id:int,video_url:str=Query(...,min_length=12,max_length=2048),caption:str=Query(default="",max_length=2200)):
    parsed=urllib.parse.urlparse(video_url)
    if parsed.scheme!="https" or not parsed.hostname or parsed.username or parsed.password or parsed.hostname.lower() in {"localhost","127.0.0.1","::1"} or parsed.hostname.lower().endswith(".local"):
        raise HTTPException(status_code=400,detail="Valid public HTTPS MP4 URL required; localhost/private URLs not supported.")
    with db() as conn:
        item=conn.execute("SELECT id,status,platform FROM content_calendar WHERE id=?",(calendar_id,)).fetchone()
    if not item or item["status"]!="Approved" or item["platform"]!="instagram":
        raise HTTPException(status_code=409,detail="Instagram calendar item approved hona chahiye.")
    raise HTTPException(status_code=409, detail="Instagram remote-URL publishing is blocked until the source can be matched to a SINTU PASS provenance and quality record.")
    connection=_meta_connection()
    if not connection or not connection["instagram_user_id"]:
        raise HTTPException(status_code=409,detail="Linked Instagram Professional (Business/Creator) account nahi mila.")
    token=_meta_tokens()["page_access_token"]
    ig=connection["instagram_user_id"]
    container=_meta_graph_request("/"+ig+"/media",{"media_type":"REELS","video_url":video_url,"caption":caption,"share_to_feed":"true"},token)
    creation_id=container.get("id")
    if not creation_id: raise HTTPException(status_code=502,detail="Instagram media container create nahi hua.")
    deadline=time.time()+150; status={}
    while time.time()<deadline:
        status=_meta_graph_request("/"+creation_id,{"fields":"status_code,status"},token,method="GET")
        if status.get("status_code")=="FINISHED": break
        if status.get("status_code") in {"ERROR","EXPIRED"}:
            raise HTTPException(status_code=502,detail="Instagram processing failed: "+str(status.get("status",status.get("status_code"))))
        time.sleep(3)
    if status.get("status_code")!="FINISHED":
        raise HTTPException(status_code=504,detail="Instagram processing pending; container ID: "+creation_id)
    published=_meta_graph_request("/"+ig+"/media_publish",{"creation_id":creation_id},token)
    media_id=published.get("id")
    if not media_id: raise HTTPException(status_code=502,detail="Instagram media ID missing.")
    with db() as conn: conn.execute("UPDATE content_calendar SET status='Published' WHERE id=?",(calendar_id,))
    _record_publish_event(calendar_id, "instagram", "Published", media_id, "Instagram Reel published")
    return {"calendar_id":calendar_id,"instagram_media_id":media_id,"status":"Published","message":"Instagram Reel published."}



def _tiktok_config():
    return {"client_key":os.getenv("TIKTOK_CLIENT_KEY","").strip(),
            "client_secret":os.getenv("TIKTOK_CLIENT_SECRET","").strip(),
            "redirect_uri":os.getenv("TIKTOK_REDIRECT_URI","").strip(),
            "encryption_key":os.getenv("YOUTUBE_TOKEN_ENCRYPTION_KEY","").strip()}


def _tiktok_request(url, payload=None, headers=None, method="POST", timeout=60):
    if not url.startswith("https://open.tiktokapis.com/") and not url.startswith("https://open-upload.tiktokapis.com/") and not url.startswith("https://www.tiktok.com/"):
        raise HTTPException(status_code=400,detail="TikTok API URL rejected.")
    request=urllib.request.Request(url,data=payload,headers=headers or {},method=method)
    try:
        with urllib.request.urlopen(request,timeout=timeout) as response:
            raw=response.read()
            return response.status,dict(response.headers.items()),json.loads(raw.decode()) if raw else {}
    except urllib.error.HTTPError as exc:
        detail=exc.read(3000).decode("utf-8",errors="replace")
        raise HTTPException(status_code=502,detail="TikTok API error ("+str(exc.code)+"): "+detail[:700]) from None
    except (urllib.error.URLError,TimeoutError):
        raise HTTPException(status_code=502,detail="TikTok API connection failed.") from None
    except (ValueError,UnicodeDecodeError):
        raise HTTPException(status_code=502,detail="TikTok API response invalid.") from None


def _tiktok_connection():
    with db() as conn:
        row=conn.execute("SELECT open_id,display_name,token_expiry,refresh_expiry,scopes,connected_at FROM tiktok_connection WHERE id=1").fetchone()
    return dict(row) if row else None


def _tiktok_tokens():
    config=_tiktok_config()
    if not config["client_key"] or not config["client_secret"]:
        raise HTTPException(status_code=503,detail="TIKTOK_CLIENT_KEY aur TIKTOK_CLIENT_SECRET configure karein.")
    with db() as conn:
        row=conn.execute("SELECT encrypted_tokens,token_expiry,refresh_expiry FROM tiktok_connection WHERE id=1").fetchone()
    if not row: raise HTTPException(status_code=409,detail="Pehle TikTok account connect karein.")
    try: tokens=json.loads(_youtube_cipher().decrypt(row["encrypted_tokens"].encode()).decode())
    except (InvalidToken,ValueError,json.JSONDecodeError):
        raise HTTPException(status_code=503,detail="TikTok credentials decrypt nahi ho rahe; reconnect karein.") from None
    if int(row["token_expiry"])<=int(time.time())+120:
        if int(row["refresh_expiry"])<=int(time.time()) or not tokens.get("refresh_token"):
            raise HTTPException(status_code=401,detail="TikTok refresh token expire ho gaya; account reconnect karein.")
        payload=urllib.parse.urlencode({"client_key":config["client_key"],"client_secret":config["client_secret"],
            "grant_type":"refresh_token","refresh_token":tokens["refresh_token"]}).encode()
        _,_,refreshed=_tiktok_request("https://open.tiktokapis.com/v2/oauth/token/",payload,
            {"Content-Type":"application/x-www-form-urlencoded"})
        if refreshed.get("error") not in (None,"","ok") or not refreshed.get("access_token"):
            raise HTTPException(status_code=401,detail="TikTok token refresh failed; reconnect karein.")
        tokens.update(refreshed)
        expiry=int(time.time())+int(refreshed.get("expires_in",86400))
        refresh_expiry=int(time.time())+int(refreshed.get("refresh_expires_in",0))
        encrypted=_youtube_cipher().encrypt(json.dumps(tokens).encode()).decode()
        with db() as conn:
            conn.execute("UPDATE tiktok_connection SET encrypted_tokens=?,token_expiry=?,refresh_expiry=?,scopes=? WHERE id=1",
                (encrypted,expiry,refresh_expiry,str(tokens.get("scope",""))))
    return tokens


def _tiktok_creator_info(tokens):
    _,_,body=_tiktok_request("https://open.tiktokapis.com/v2/post/publish/creator_info/query/",
        json.dumps({}).encode(),{"Authorization":"Bearer "+tokens["access_token"],"Content-Type":"application/json; charset=UTF-8"})
    if body.get("error",{}).get("code")!="ok":
        raise HTTPException(status_code=502,detail="TikTok creator info failed: "+str(body.get("error",{}).get("message","unknown error")))
    return body.get("data",{})


@app.get("/api/admin/tiktok/status")
def tiktok_admin_status():
    cfg=_tiktok_config(); connection=_tiktok_connection()
    return {"oauth_configured":bool(cfg["client_key"] and cfg["client_secret"] and cfg["redirect_uri"]),
        "encryption_configured":bool(cfg["encryption_key"]),"connected":bool(connection),
        "creator":{"open_id":connection["open_id"],"display_name":connection["display_name"]} if connection else None,
        "scopes":connection["scopes"].split(",") if connection and connection["scopes"] else [],
        "note":"TikTok Content Posting API approval and video.publish scope required. Unaudited apps can only post privately."}


@app.post("/api/admin/tiktok/oauth/start")
def tiktok_oauth_start(request:Request):
    cfg=_tiktok_config()
    if not cfg["client_key"] or not cfg["client_secret"] or not cfg["redirect_uri"]:
        raise HTTPException(status_code=503,detail="TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET aur TIKTOK_REDIRECT_URI configure karein.")
    parsed=urllib.parse.urlparse(cfg["redirect_uri"])
    if parsed.scheme!="https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise HTTPException(status_code=503,detail="TikTok web redirect URI registered HTTPS static URL hona chahiye.")
    _youtube_cipher()
    actor=getattr(request.state,"user",{}) or {}
    state=secrets.token_urlsafe(32); expiry=int(time.time())+600
    session_hash=hashlib.sha256((request.cookies.get(SESSION_COOKIE) or "local-dev-session").encode()).hexdigest()
    with db() as conn:
        conn.execute("DELETE FROM tiktok_oauth_states WHERE expires_at < ?",(int(time.time()),))
        conn.execute("INSERT INTO tiktok_oauth_states(state,admin_user_id,session_hash,expires_at) VALUES(?,?,?,?)",
            (state,actor["id"],session_hash,expiry))
    params=urllib.parse.urlencode({"client_key":cfg["client_key"],"response_type":"code",
        "scope":"user.info.basic,video.publish","redirect_uri":cfg["redirect_uri"],"state":state})
    return {"authorization_url":"https://www.tiktok.com/v2/auth/authorize/?"+params,"expires_in":600}


@app.get("/api/admin/tiktok/oauth/callback")
def tiktok_oauth_callback(request:Request,code:str="",state:str="",error:str=""):
    from fastapi.responses import RedirectResponse
    if error: return RedirectResponse("/?tiktok_oauth=denied",status_code=303)
    actor=getattr(request.state,"user",{}) or {}
    with db() as conn:
        saved=conn.execute("SELECT admin_user_id,session_hash,expires_at FROM tiktok_oauth_states WHERE state=?",(state,)).fetchone()
        conn.execute("DELETE FROM tiktok_oauth_states WHERE state=?",(state,))
    session_hash=hashlib.sha256((request.cookies.get(SESSION_COOKIE) or "local-dev-session").encode()).hexdigest()
    if not state or not saved or saved["admin_user_id"]!=actor.get("id") or saved["session_hash"]!=session_hash or saved["expires_at"]<int(time.time()):
        raise HTTPException(status_code=400,detail="TikTok OAuth state invalid/expired. Dobara connect karein.")
    if not code: raise HTTPException(status_code=400,detail="TikTok authorization code missing.")
    cfg=_tiktok_config()
    payload=urllib.parse.urlencode({"client_key":cfg["client_key"],"client_secret":cfg["client_secret"],
        "code":code,"grant_type":"authorization_code","redirect_uri":cfg["redirect_uri"]}).encode()
    _,_,tokens=_tiktok_request("https://open.tiktokapis.com/v2/oauth/token/",payload,
        {"Content-Type":"application/x-www-form-urlencoded"})
    if tokens.get("error") not in (None,"","ok") or not tokens.get("access_token") or not tokens.get("open_id"):
        raise HTTPException(status_code=502,detail="TikTok token exchange failed: "+str(tokens.get("error_description",tokens.get("error","missing token"))))
    access=tokens["access_token"]
    _,_,profile=_tiktok_request("https://open.tiktokapis.com/v2/user/info/?fields=open_id,display_name",
        headers={"Authorization":"Bearer "+access},method="GET")
    if profile.get("error",{}).get("code")!="ok":
        raise HTTPException(status_code=502,detail="TikTok profile fetch failed.")
    user=profile.get("data",{}).get("user",{})
    expiry=int(time.time())+int(tokens.get("expires_in",86400))
    refresh_expiry=int(time.time())+int(tokens.get("refresh_expires_in",0))
    encrypted=_youtube_cipher().encrypt(json.dumps(tokens).encode()).decode()
    with db() as conn:
        conn.execute("""INSERT INTO tiktok_connection(id,open_id,display_name,encrypted_tokens,token_expiry,refresh_expiry,scopes,connected_at)
            VALUES(1,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET open_id=excluded.open_id,display_name=excluded.display_name,
            encrypted_tokens=excluded.encrypted_tokens,token_expiry=excluded.token_expiry,refresh_expiry=excluded.refresh_expiry,
            scopes=excluded.scopes,connected_at=excluded.connected_at""",
            (tokens["open_id"],user.get("display_name","TikTok creator"),encrypted,expiry,refresh_expiry,
             str(tokens.get("scope","")),datetime.now(timezone.utc).isoformat()))
    return RedirectResponse("/?tiktok_oauth=connected",status_code=303)


@app.get("/api/admin/tiktok/creator")
def tiktok_creator():
    tokens=_tiktok_tokens(); creator=_tiktok_creator_info(tokens)
    return {"creator":creator}


@app.post("/api/admin/tiktok/disconnect")
def tiktok_disconnect():
    with db() as conn:
        conn.execute("DELETE FROM tiktok_connection WHERE id=1")
        conn.execute("DELETE FROM tiktok_posts")
    return {"connected":False,"message":"TikTok account disconnected; encrypted tokens deleted."}


@app.post("/api/admin/tiktok/publish/{calendar_id}")
def tiktok_publish(calendar_id:int,video_id:str=Query(...,min_length=32,max_length=32),
                   title:str=Query(default="",max_length=2200),privacy_level:str=Query(default="SELF_ONLY"),
                   is_aigc:bool=Query(default=False)):
    if not re.fullmatch(r"[a-f0-9]{32}",video_id): raise HTTPException(status_code=400,detail="Invalid rendered video ID.")
    with db() as conn:
        item=conn.execute("SELECT id,status,platform FROM content_calendar WHERE id=?",(calendar_id,)).fetchone()
    if not item or item["status"]!="Approved" or item["platform"]!="tiktok":
        raise HTTPException(status_code=409,detail="TikTok calendar item approved hona chahiye.")
    with db() as conn:
        pending=conn.execute("SELECT status FROM tiktok_posts WHERE calendar_id=? ORDER BY created_at DESC LIMIT 1",(calendar_id,)).fetchone()
    if pending and pending["status"] not in {"PUBLISH_COMPLETE","FAILED","PUBLISH_FAILED","SEND_TO_USER_INBOX","INBOX_DELIVERED"}:
        raise HTTPException(status_code=409,detail="TikTok par ek post abhi processing mein hai. Pehle status check karein; duplicate upload roka gaya.")
    path=OUTPUT_DIR/(video_id+".mp4")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(status_code=404,detail="Rendered MP4 missing hai ya unsafe path hai.")
    if path.stat().st_size<=0 or path.stat().st_size>512*1024*1024:
        raise HTTPException(status_code=413,detail="MP4 size 1 byte se 512 MB ke beech honi chahiye.")
    try:
        verify_publishable_mp4(path)
        require_publishable_provenance(data_dir=DATA_DIR, output_path=path)
    except PublishingQualityError:
        raise HTTPException(status_code=409,detail="Publishing blocked: matching PASS provenance and quality status are required.") from None
    except RendererUnavailable as exc:
        raise HTTPException(status_code=503,detail=str(exc)) from None
    except RenderFailed:
        raise HTTPException(status_code=409,detail="Final MP4 quality verification failed. Video ko dobara render karein; upload blocked.") from None
    tokens=_tiktok_tokens(); creator=_tiktok_creator_info(tokens)
    allowed=creator.get("privacy_level_options",[])
    if privacy_level not in allowed:
        raise HTTPException(status_code=400,detail="Privacy option TikTok creator info ke mutabik valid nahi. Available: "+", ".join(allowed))
    size=path.stat().st_size; chunk_size=10*1024*1024; chunks=(size+chunk_size-1)//chunk_size
    body={"post_info":{"title":title,"privacy_level":privacy_level,"disable_duet":bool(creator.get("duet_disabled",False)),
        "disable_comment":bool(creator.get("comment_disabled",False)),"disable_stitch":bool(creator.get("stitch_disabled",False)),
        "brand_content_toggle":False,"brand_organic_toggle":False,"is_aigc":bool(is_aigc)},
        "source_info":{"source":"FILE_UPLOAD","video_size":size,"chunk_size":chunk_size,"total_chunk_count":chunks}}
    _,_,result=_tiktok_request("https://open.tiktokapis.com/v2/post/publish/video/init/",
        json.dumps(body).encode(),{"Authorization":"Bearer "+tokens["access_token"],"Content-Type":"application/json; charset=UTF-8"})
    if result.get("error",{}).get("code")!="ok":
        raise HTTPException(status_code=502,detail="TikTok publish init failed: "+str(result.get("error",{}).get("message","unknown error")))
    data=result.get("data",{}); publish_id=data.get("publish_id"); upload_url=data.get("upload_url")
    parsed=urllib.parse.urlparse(upload_url or "")
    if not publish_id or parsed.scheme!="https" or parsed.hostname!="open-upload.tiktokapis.com":
        raise HTTPException(status_code=502,detail="TikTok upload endpoint invalid.")
    with path.open("rb") as video:
        for index in range(chunks):
            start=index*chunk_size; block=video.read(chunk_size); end=start+len(block)-1
            _,_,_= _tiktok_request(upload_url,block,{"Content-Type":"video/mp4","Content-Length":str(len(block)),
                "Content-Range":f"bytes {start}-{end}/{size}"},method="PUT",timeout=180)
    now=datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute("INSERT OR REPLACE INTO tiktok_posts(publish_id,calendar_id,status,status_detail,created_at,updated_at) VALUES(?,?,?,?,?,?)",
            (publish_id,calendar_id,"PROCESSING_UPLOAD","Video uploaded to TikTok; processing continues asynchronously.",now,now))
    _record_publish_event(calendar_id, "tiktok", "PROCESSING_UPLOAD", publish_id, "Video transferred; TikTok processing pending")
    return {"calendar_id":calendar_id,"publish_id":publish_id,"status":"PROCESSING_UPLOAD",
        "message":"Video TikTok par transfer ho gaya. TikTok processing status check karein; publish completion abhi pending hai."}


@app.post("/api/admin/tiktok/status/{calendar_id}")
def tiktok_publish_status(calendar_id:int):
    with db() as conn:
        row=conn.execute("SELECT publish_id,status,status_detail FROM tiktok_posts WHERE calendar_id=? ORDER BY created_at DESC LIMIT 1",(calendar_id,)).fetchone()
    if not row: raise HTTPException(status_code=404,detail="TikTok publish job not found.")
    tokens=_tiktok_tokens()
    _,_,result=_tiktok_request("https://open.tiktokapis.com/v2/post/publish/status/fetch/",
        json.dumps({"publish_id":row["publish_id"]}).encode(),{"Authorization":"Bearer "+tokens["access_token"],"Content-Type":"application/json; charset=UTF-8"})
    if result.get("error",{}).get("code")!="ok":
        raise HTTPException(status_code=502,detail="TikTok status fetch failed: "+str(result.get("error",{}).get("message","unknown error")))
    data=result.get("data",{}); status=data.get("status","UNKNOWN")
    detail=data.get("fail_reason") or data.get("publicaly_available_post_id") or ""
    now=datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute("UPDATE tiktok_posts SET status=?,status_detail=?,updated_at=? WHERE publish_id=?",
            (status,str(detail),now,row["publish_id"]))
        if status=="PUBLISH_COMPLETE":
            conn.execute("UPDATE content_calendar SET status='Published' WHERE id=?",(calendar_id,))
    _record_publish_event(calendar_id, "tiktok", status, row["publish_id"], str(detail or "TikTok processing status updated"))
    return {"calendar_id":calendar_id,"publish_id":row["publish_id"],"status":status,
        "detail":detail,"published":status=="PUBLISH_COMPLETE"}


@app.get("/api/admin/youtube/analytics")
def youtube_channel_analytics(
    start_date: str = Query(default="", max_length=10),
    end_date: str = Query(default="", max_length=10),
):
    """Return official YouTube Analytics API data for the connected channel."""
    today = datetime.now(timezone.utc).date()
    end = today - timedelta(days=1)
    start = end - timedelta(days=27)
    try:
        start_value = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else start
        end_value = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else end
    except ValueError:
        raise HTTPException(status_code=422, detail="Dates YYYY-MM-DD format mein honi chahiye.") from None
    if end_value < start_value:
        raise HTTPException(status_code=422, detail="End date, start date ke baad honi chahiye.")
    if (end_value - start_value).days > 364:
        raise HTTPException(status_code=422, detail="Ek request mein maximum 365 din ka range allowed hai.")
    access_token = _youtube_access_token()
    headers = {"Authorization": "Bearer " + access_token}
    base = {
        "ids": "channel==MINE",
        "startDate": start_value.isoformat(),
        "endDate": end_value.isoformat(),
        "metrics": "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost",
    }
    try:
        daily_url = "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode(
            {**base, "dimensions": "day", "sort": "day", "maxResults": "366"}
        )
        _, _, daily_body = _youtube_request(daily_url, headers=headers)
        daily_report = json.loads(daily_body.decode("utf-8"))
        video_url = "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode(
            {**base, "dimensions": "video", "sort": "-views", "maxResults": "10"}
        )
        _, _, video_body = _youtube_request(video_url, headers=headers)
        video_report = json.loads(video_body.decode("utf-8"))
    except HTTPException as exc:
        if exc.status_code == 502:
            raise HTTPException(status_code=424, detail="YouTube Analytics API data nahi de paaya. Google Cloud project mein YouTube Analytics API enable karein aur zarurat par YouTube account dobara connect karein.") from None
        raise
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=502, detail="YouTube Analytics response samajh nahi aaya.") from None

    def unpack(report):
        headers_list = [column.get("name", "") for column in report.get("columnHeaders", [])]
        return [dict(zip(headers_list, row)) for row in report.get("rows", [])]

    revenue = {"available": False, "currency": "INR", "note": "Revenue ke liye channel ka YouTube Partner Program mein hona aur monetary OAuth permission zaroori hai."}
    revenue_url = "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode({
        "ids": "channel==MINE", "startDate": start_value.isoformat(), "endDate": end_value.isoformat(),
        "metrics": "estimatedRevenue,estimatedAdRevenue,estimatedRedPartnerRevenue,grossRevenue,adImpressions,playbackBasedCpm",
        "currency": "INR"
    })
    try:
        _, _, revenue_body = _youtube_request(revenue_url, headers=headers)
        revenue_report = json.loads(revenue_body.decode("utf-8"))
        revenue_rows = unpack(revenue_report)
        revenue_values = revenue_rows[0] if revenue_rows else {}
        revenue = {
            "available": bool(revenue_rows), "currency": "INR",
            "estimated_revenue": float(revenue_values.get("estimatedRevenue", 0) or 0),
            "estimated_ad_revenue": float(revenue_values.get("estimatedAdRevenue", 0) or 0),
            "estimated_premium_revenue": float(revenue_values.get("estimatedRedPartnerRevenue", 0) or 0),
            "gross_ad_revenue": float(revenue_values.get("grossRevenue", 0) or 0),
            "ad_impressions": int(revenue_values.get("adImpressions", 0) or 0),
            "playback_based_cpm": float(revenue_values.get("playbackBasedCpm", 0) or 0),
            "note": "YouTube ke estimated revenue figures hain; final amount month-end adjustment se badal sakta hai."
        }
    except (HTTPException, ValueError, KeyError, TypeError):
        revenue["note"] = "Revenue abhi available nahi. Monetization eligibility, monetary OAuth permission aur Google API setup check karein."

    daily_rows = unpack(daily_report)
    video_rows = unpack(video_report)
    totals = {"views": 0, "estimatedMinutesWatched": 0.0, "averageViewDuration": 0.0,
              "subscribersGained": 0, "subscribersLost": 0}
    views_for_average = 0
    daily = []
    for row in daily_rows:
        views = int(row.get("views", 0) or 0)
        watched = float(row.get("estimatedMinutesWatched", 0) or 0)
        duration = float(row.get("averageViewDuration", 0) or 0)
        gained = int(row.get("subscribersGained", 0) or 0)
        lost = int(row.get("subscribersLost", 0) or 0)
        totals["views"] += views
        totals["estimatedMinutesWatched"] += watched
        totals["subscribersGained"] += gained
        totals["subscribersLost"] += lost
        views_for_average += views
        daily.append({"date": row.get("day"), "views": views, "watch_minutes": watched,
                      "average_view_duration_seconds": duration, "subscribers_gained": gained,
                      "subscribers_lost": lost})
    if views_for_average:
        totals["averageViewDuration"] = sum(
            float(row.get("averageViewDuration", 0) or 0) * int(row.get("views", 0) or 0)
            for row in daily_rows
        ) / views_for_average
    top_videos = []
    for row in video_rows:
        video_id = str(row.get("video", ""))
        if not video_id:
            continue
        top_videos.append({
            "video_id": video_id,
            "url": "https://www.youtube.com/watch?v=" + urllib.parse.quote(video_id, safe=""),
            "views": int(row.get("views", 0) or 0),
            "watch_minutes": float(row.get("estimatedMinutesWatched", 0) or 0),
            "average_view_duration_seconds": float(row.get("averageViewDuration", 0) or 0),
        })
    totals["estimatedMinutesWatched"] = round(totals["estimatedMinutesWatched"], 2)
    totals["averageViewDuration"] = round(totals["averageViewDuration"], 2)
    return {
        "source": "YouTube Analytics API",
        "channel": (_youtube_connection() or {}).get("channel_title"),
        "start_date": start_value.isoformat(),
        "end_date": end_value.isoformat(),
        "totals": totals,
        "daily": daily,
        "top_videos": top_videos,
        "revenue": revenue,
        "note": "YouTube ke official reported metrics. Recent dates par data delay ho sakta hai; thumbnail impressions aur CTR alag daily Reporting API report se aate hain.",
    }


class YoutubeRevenueSyncInput(BaseModel):
    start_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    end_date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


@app.post("/api/admin/youtube/analytics/sync-revenue")
def sync_youtube_analytics_revenue(payload: YoutubeRevenueSyncInput):
    """Fetch revenue from Google's API server-side and save it as estimated, never received."""
    analytics = youtube_channel_analytics(payload.start_date, payload.end_date)
    revenue = analytics.get("revenue") or {}
    if not revenue.get("available"):
        raise HTTPException(status_code=409, detail=revenue.get("note") or "YouTube estimated revenue is not available.")
    try:
        synced = sync_youtube_estimate(
            revenue.get("estimated_revenue", 0),
            revenue.get("currency", "INR"),
            analytics["start_date"],
            analytics["end_date"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return {
        "source": "YouTube Analytics API",
        "status": "estimated",
        "record": synced["record"],
        "created": synced["created"],
        "updated": synced["updated"],
        "preserved_manual_status": synced["preserved_manual_status"],
        "note": "Ledger mein estimate save hua hai; ise received payment nahi maana gaya.",
    }


@app.get("/api/admin/youtube/comments")
def youtube_channel_comments(limit: int = Query(default=50, ge=1, le=100), page_token: str = Query(default="", max_length=2048)):
    """Read recent channel comments and provide transparent heuristic triage; never moderates or replies."""
    connection = _youtube_connection()
    if not connection:
        raise HTTPException(status_code=409, detail="Pehle YouTube channel connect karein.")
    token = _youtube_access_token()
    params = {
        "part": "snippet", "allThreadsRelatedToChannelId": connection["channel_id"],
        "order": "time", "textFormat": "plainText", "maxResults": str(limit),
    }
    if page_token:
        params["pageToken"] = page_token
    url = "https://www.googleapis.com/youtube/v3/commentThreads?" + urllib.parse.urlencode(params)
    try:
        _, _, body = _youtube_request(url, headers={"Authorization": "Bearer " + token})
        payload = json.loads(body.decode("utf-8"))
    except HTTPException as exc:
        if exc.status_code == 502:
            raise HTTPException(status_code=424, detail="YouTube comments nahi mil paaye. YouTube Data API v3 enable karein aur channel permissions check karein.") from None
        raise
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=502, detail="YouTube comments response samajh nahi aaya.") from None

    spam_patterns = [
        r"\b(whatsapp|telegram)\b",
        r"\b(guaranteed|double|risk[- ]free)\s+(profit|returns?|income)\b",
        r"\b(crypto|forex|investment)\b.{0,50}\b(profit|guaranteed|double|signals)\b",
        r"\b(subscribers?\s*for\s*subscribers?|sub4sub|follow\s*for\s*follow)\b",
        r"https?://|www\.",
        r"\b(earn money fast|work from home|giveaway winner|claim your prize)\b",
    ]
    positive = {"good", "great", "awesome", "excellent", "love", "thanks", "thank", "helpful", "शानदार", "अच्छा", "धन्यवाद", "बढ़िया", "बहुत"}
    negative = {"bad", "worst", "fake", "hate", "useless", "boring", "गलत", "बकवास", "बेकार", "झूठ"}
    comments = []
    counts = {"total": 0, "possible_spam": 0, "positive": 0, "negative": 0, "questions": 0, "other": 0}
    for thread in payload.get("items", []):
        top = (thread.get("snippet") or {}).get("topLevelComment") or {}
        snippet = top.get("snippet") or {}
        text_value = str(snippet.get("textOriginal") or snippet.get("textDisplay") or "")[:5000]
        lowered = text_value.lower()
        words = set(re.findall(r"[a-zA-Z]+|[\u0900-\u097f]+", lowered))
        spam = any(re.search(pattern, lowered, re.I) for pattern in spam_patterns)
        sentiment = "positive" if words & positive else "negative" if words & negative else "question" if "?" in text_value or any(w in words for w in {"how", "what", "why", "when", "kaise", "kya", "क्यों", "कैसे", "क्या"}) else "other"
        if spam:
            counts["possible_spam"] += 1
            suggested_reply = "Is comment ko manually review karein; suspicious links/promotions par click na karein."
        elif sentiment == "question":
            counts["questions"] += 1
            suggested_reply = "Achha sawal hai! Hum is par detail mein jawab denge."
        elif sentiment == "positive":
            counts["positive"] += 1
            suggested_reply = "Bahut shukriya! Aapka support humein aur achha content banane ke liye motivate karta hai."
        elif sentiment == "negative":
            counts["negative"] += 1
            suggested_reply = "Feedback ke liye shukriya. Hum ise review karke sudhar karne ki koshish karenge."
        else:
            counts["other"] += 1
            suggested_reply = "Comment karne ke liye shukriya!"
        comments.append({
            "comment_id": top.get("id"), "video_id": snippet.get("videoId"),
            "author": snippet.get("authorDisplayName", "YouTube user"),
            "text": text_value, "published_at": snippet.get("publishedAt"),
            "likes": int(snippet.get("likeCount", 0) or 0),
            "classification": "possible_spam" if spam else sentiment,
            "suggested_reply": suggested_reply,
        })
    counts["total"] = len(comments)
    if comments:
        ids = [item["comment_id"] for item in comments if item.get("comment_id")]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            with db() as conn:
                saved = {row["comment_id"]: row for row in conn.execute(
                    f"SELECT comment_id,review_status,notes,updated_at FROM youtube_comment_reviews WHERE comment_id IN ({placeholders})",
                    ids,
                ).fetchall()}
            for item in comments:
                review = saved.get(item.get("comment_id"))
                item["review_status"] = review["review_status"] if review else "pending"
                item["review_notes"] = review["notes"] if review else ""
                item["review_updated_at"] = review["updated_at"] if review else None
    return {
        "source": "YouTube Data API v3", "channel": connection.get("channel_title"),
        "comments": comments, "counts": counts,
        "next_page_token": payload.get("nextPageToken", ""),
        "note": "Spam aur sentiment labels simple keyword heuristics hain, AI verdict nahi. Suggestions draft-only hain. Koi comment delete, hide, approve ya reply nahi kiya gaya.",
    }


@app.post("/api/admin/youtube/comments/review")
def save_youtube_comment_review(item: YouTubeCommentReviewInput):
    """Save an internal review decision only; does not modify anything on YouTube."""
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        previous = conn.execute(
            "SELECT review_status,notes,assigned_to,follow_up_at FROM youtube_comment_reviews WHERE comment_id=?",
            (item.comment_id,),
        ).fetchone()
        event_type = "created" if previous is None else "updated"
        previous_status = previous["review_status"] if previous else ""
        note_changed = previous is not None and previous["notes"] != item.notes.strip()
        conn.execute(
            """INSERT INTO youtube_comment_reviews(
                 comment_id,video_id,review_status,notes,updated_at,author,comment_text,published_at,likes,classification,assigned_to,follow_up_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(comment_id) DO UPDATE SET video_id=excluded.video_id,
                 review_status=excluded.review_status,notes=excluded.notes,updated_at=excluded.updated_at,
                 author=excluded.author,comment_text=excluded.comment_text,published_at=excluded.published_at,
                 likes=excluded.likes,classification=excluded.classification,
                 assigned_to=excluded.assigned_to,follow_up_at=excluded.follow_up_at""",
            (item.comment_id, item.video_id, item.review_status, item.notes.strip(), now,
             item.author.strip(), item.text, item.published_at, item.likes, item.classification,
             item.assigned_to.strip(), item.follow_up_at.strip()),
        )
        conn.execute(
            """INSERT INTO youtube_comment_review_history(
                 comment_id,video_id,event_type,previous_status,new_status,note_changed,changed_at,
                 previous_assigned_to,new_assigned_to,previous_follow_up_at,new_follow_up_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (item.comment_id,item.video_id,event_type,previous_status,item.review_status,int(note_changed),now,
             previous["assigned_to"] if previous else "",item.assigned_to.strip(),
             previous["follow_up_at"] if previous else "",item.follow_up_at.strip()),
        )
    return {"saved": True, "comment_id": item.comment_id, "review_status": item.review_status,
            "notes": item.notes.strip(), "updated_at": now, "author": item.author.strip(),
            "assigned_to": item.assigned_to.strip(), "follow_up_at": item.follow_up_at.strip(),
            "note": "Review SINTU mein save hua hai. YouTube comment par koi action nahi hua."}


@app.post("/api/admin/youtube/comments/reviews/bulk")
def bulk_update_youtube_comment_reviews(item: YouTubeCommentBulkReviewInput):
    """Apply an internal review status to selected saved comments; never modifies YouTube."""
    comment_ids = list(dict.fromkeys(value.strip() for value in item.comment_ids))
    if len(comment_ids) != len(item.comment_ids) or any(not value or len(value) > 200 for value in comment_ids):
        raise HTTPException(status_code=422, detail="Invalid or duplicate comment IDs")
    now = datetime.now(timezone.utc).isoformat()
    placeholders = ",".join("?" for _ in comment_ids)
    with db() as conn:
        rows = conn.execute(
            f"SELECT comment_id,video_id,review_status FROM youtube_comment_reviews WHERE comment_id IN ({placeholders})",
            comment_ids,
        ).fetchall()
        if len(rows) != len(comment_ids):
            raise HTTPException(status_code=404, detail="One or more saved comments were not found; no changes applied")
        for row in rows:
            conn.execute(
                "UPDATE youtube_comment_reviews SET review_status=?,updated_at=? WHERE comment_id=?",
                (item.review_status,now,row["comment_id"]),
            )
            conn.execute(
                """INSERT INTO youtube_comment_review_history(
                     comment_id,video_id,event_type,previous_status,new_status,note_changed,changed_at
                   ) VALUES(?,?,?,?,?,?,?)""",
                (row["comment_id"],row["video_id"],"bulk_updated",row["review_status"],item.review_status,0,now),
            )
    return {"updated":len(rows),"review_status":item.review_status,"updated_at":now,
            "note":"Bulk review SINTU ke internal records mein save hua. YouTube par koi action nahi hua."}


@app.post("/api/admin/youtube/comments/reviews/assign")
def assign_youtube_comment_reviews(item: YouTubeCommentAssignmentInput):
    """Assign internal owners and follow-up dates for saved reviews only."""
    ids = [value.strip() for value in item.comment_ids]
    if len(set(ids)) != len(ids) or any(not value or len(value) > 200 for value in ids):
        raise HTTPException(status_code=422, detail="Invalid or duplicate comment IDs")
    now = datetime.now(timezone.utc).isoformat()
    placeholders = ",".join("?" for _ in ids)
    with db() as conn:
        rows = conn.execute(
            f"SELECT comment_id,video_id,assigned_to,follow_up_at,review_status FROM youtube_comment_reviews WHERE comment_id IN ({placeholders})",
            ids,
        ).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(status_code=404, detail="One or more saved comments were not found; no changes applied")
        for row in rows:
            conn.execute(
                "UPDATE youtube_comment_reviews SET assigned_to=?,follow_up_at=?,updated_at=? WHERE comment_id=?",
                (item.assigned_to.strip(),item.follow_up_at.strip(),now,row["comment_id"]),
            )
            conn.execute(
                """INSERT INTO youtube_comment_review_history(
                     comment_id,video_id,event_type,previous_status,new_status,note_changed,changed_at,
                     previous_assigned_to,new_assigned_to,previous_follow_up_at,new_follow_up_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (row["comment_id"],row["video_id"],"assignment_updated",row["review_status"],row["review_status"],0,now,
                 row["assigned_to"],item.assigned_to.strip(),row["follow_up_at"],item.follow_up_at.strip()),
            )
    return {"updated":len(rows),"assigned_to":item.assigned_to.strip(),"follow_up_at":item.follow_up_at.strip(),
            "note":"Assignment SINTU ke internal records mein save hua. YouTube par koi action nahi hua."}


@app.get("/api/admin/youtube/comments/reviews")
def list_youtube_comment_reviews(
    review_status: str = Query(default="", pattern=r"^(|pending|reviewed|follow_up|resolved)$"),
    classification: str = Query(default="", pattern=r"^(|possible_spam|positive|negative|question|other)$"),
    search: str = Query(default="", max_length=200),
    sort: str = Query(default="newest", pattern=r"^(newest|likes|spam)$"),
    assigned_to: str = Query(default="", max_length=120),
    follow_up_filter: str = Query(default="", pattern=r"^(|overdue|today|upcoming|unscheduled)$"),
    as_of: str = Query(default="", max_length=10),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1000000),
):
    """Search, filter and page through saved internal review records."""
    clauses = []
    params = []
    if review_status:
        clauses.append("review_status=?")
        params.append(review_status)
    if classification:
        clauses.append("classification=?")
        params.append(classification)
    if assigned_to.strip():
        clauses.append("assigned_to=?")
        params.append(assigned_to.strip())
    if follow_up_filter:
        today = as_of or datetime.now(timezone.utc).date().isoformat()
        try:
            datetime.strptime(today, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=422, detail="as_of must use YYYY-MM-DD")
        if follow_up_filter == "overdue":
            clauses.append("follow_up_at<>'' AND follow_up_at<?")
            params.append(today)
        elif follow_up_filter == "today":
            clauses.append("follow_up_at=?")
            params.append(today)
        elif follow_up_filter == "upcoming":
            clauses.append("follow_up_at>?")
            params.append(today)
        else:
            clauses.append("follow_up_at=''")
    if search.strip():
        clauses.append("(author LIKE ? OR comment_text LIKE ? OR notes LIKE ? OR video_id LIKE ?)")
        term = f"%{search.strip()}%"
        params.extend([term, term, term, term])
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    ordering = {
        "newest": "updated_at DESC, comment_id ASC",
        "likes": "likes DESC, updated_at DESC",
        "spam": "CASE WHEN classification='possible_spam' THEN 0 ELSE 1 END, updated_at DESC",
    }[sort]
    with db() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM youtube_comment_reviews {where}", params).fetchone()[0]
        rows = conn.execute(
            f"""SELECT comment_id,video_id,review_status,notes,updated_at,author,
                       comment_text AS text,published_at,likes,classification,assigned_to,follow_up_at
                FROM youtube_comment_reviews {where}
                ORDER BY {ordering} LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        ).fetchall()
    return {"items": [dict(row) for row in rows], "total": total,
            "limit": limit, "offset": offset, "sort": sort,
            "note": "Yeh SINTU mein save kiye gaye internal review records hain; YouTube par koi moderation action nahi hota."}


@app.get("/api/admin/youtube/comments/reviews/follow-ups/due")
def youtube_comment_follow_up_due(
    as_of: str = Query(default="", max_length=10),
    limit: int = Query(default=50, ge=1, le=100),
):
    """Return actionable overdue and due-today internal community follow-ups."""
    today = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=422, detail="as_of must use YYYY-MM-DD")
    with db() as conn:
        rows = conn.execute(
            """SELECT comment_id,video_id,review_status,author,comment_text AS text,
                      classification,assigned_to,follow_up_at,updated_at,likes
               FROM youtube_comment_reviews
               WHERE follow_up_at<>'' AND follow_up_at<=? AND review_status<>'resolved'
               ORDER BY follow_up_at ASC,likes DESC,updated_at DESC LIMIT ?""",
            (today,limit)
        ).fetchall()
    items=[]
    for row in rows:
        item=dict(row)
        item["due_state"]="overdue" if item["follow_up_at"]<today else "due_today"
        items.append(item)
    return {"as_of":today,"items":items,"total":len(items),
            "note":"Yeh internal SINTU follow-up inbox hai; yeh push notification nahi bhejta aur YouTube par koi action nahi karta."}


@app.get("/api/admin/youtube/comments/reviews/follow-ups/summary")
def youtube_comment_follow_up_summary(as_of: str = Query(default="", max_length=10)):
    """Return due/overdue follow-up counts and internal assignee workload."""
    today = as_of or datetime.now(timezone.utc).date().isoformat()
    try:
        datetime.strptime(today, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(status_code=422, detail="as_of must use YYYY-MM-DD")
    with db() as conn:
        totals = conn.execute(
            """SELECT COUNT(*) AS total,
               SUM(CASE WHEN follow_up_at<>'' AND follow_up_at<? THEN 1 ELSE 0 END) AS overdue,
               SUM(CASE WHEN follow_up_at=? THEN 1 ELSE 0 END) AS due_today,
               SUM(CASE WHEN follow_up_at>? THEN 1 ELSE 0 END) AS upcoming,
               SUM(CASE WHEN follow_up_at='' THEN 1 ELSE 0 END) AS unscheduled,
               SUM(CASE WHEN review_status='resolved' THEN 1 ELSE 0 END) AS resolved
               FROM youtube_comment_reviews""", (today,today,today)
        ).fetchone()
        owners = conn.execute(
            """SELECT CASE WHEN assigned_to='' THEN 'Unassigned' ELSE assigned_to END AS owner,
               COUNT(*) AS total,
               SUM(CASE WHEN follow_up_at<>'' AND follow_up_at<? THEN 1 ELSE 0 END) AS overdue,
               SUM(CASE WHEN follow_up_at=? THEN 1 ELSE 0 END) AS due_today,
               SUM(CASE WHEN follow_up_at>? THEN 1 ELSE 0 END) AS upcoming,
               SUM(CASE WHEN follow_up_at<>'' THEN 1 ELSE 0 END) AS scheduled,
               SUM(CASE WHEN review_status='resolved' THEN 1 ELSE 0 END) AS resolved
               FROM youtube_comment_reviews GROUP BY assigned_to ORDER BY total DESC,owner ASC""",
            (today,today,today)
        ).fetchall()
    total_values={key:(value or 0) for key,value in dict(totals).items()}
    owner_values=[]
    for row in owners:
        item={key:(value or 0) for key,value in dict(row).items()}
        item["open"]=item["total"]-item["resolved"]
        item["resolution_rate"]=round(item["resolved"]*100/item["total"],1) if item["total"] else 0
        item["follow_up_coverage"]=round(item["scheduled"]*100/item["total"],1) if item["total"] else 0
        owner_values.append(item)
    total_values["open"]=total_values["total"]-total_values["resolved"]
    total_values["resolution_rate"]=round(total_values["resolved"]*100/total_values["total"],1) if total_values["total"] else 0
    return {"as_of":today,"totals":total_values,"owners":owner_values,
            "note":"Performance metrics SINTU ke saved internal review records par aadharit hain; yeh YouTube analytics ya individual employee evaluation nahi hain."}


@app.get("/api/admin/youtube/comments/reviews/follow-ups/export")
def export_youtube_comment_follow_up_workload(as_of: str = Query(default="", max_length=10)):
    """Export internal follow-up totals and owner workload as CSV."""
    summary = youtube_comment_follow_up_summary(as_of=as_of)
    totals = summary["totals"]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["report_type","as_of","owner","total","open","resolved","overdue","due_today",
                     "upcoming","unscheduled","resolution_rate_percent","follow_up_coverage_percent"])
    writer.writerow(["overall",summary["as_of"],"All owners",totals["total"],totals["open"],
                     totals["resolved"],totals["overdue"],totals["due_today"],totals["upcoming"],
                     totals["unscheduled"],totals["resolution_rate"],""])
    for owner in summary["owners"]:
        writer.writerow(["owner",summary["as_of"],owner["owner"],owner["total"],owner["open"],
                         owner["resolved"],owner["overdue"],owner["due_today"],owner["upcoming"],
                         owner["total"]-owner["scheduled"],owner["resolution_rate"],
                         owner["follow_up_coverage"]])
    content = "\ufeff" + output.getvalue()
    return StreamingResponse(
        iter([content]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sintu-community-follow-up-workload.csv"'},
    )


@app.get("/api/admin/youtube/comments/reviews/{comment_id}/history")
def get_youtube_comment_review_history(comment_id: str):
    """Return internal status-change history for one saved comment."""
    if not comment_id.strip():
        raise HTTPException(status_code=422, detail="comment_id is required")
    with db() as conn:
        exists = conn.execute(
            "SELECT 1 FROM youtube_comment_reviews WHERE comment_id=?", (comment_id,)
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Saved comment review not found")
        rows = conn.execute(
            """SELECT event_type,previous_status,new_status,note_changed,changed_at,
                      previous_assigned_to,new_assigned_to,previous_follow_up_at,new_follow_up_at
               FROM youtube_comment_review_history WHERE comment_id=?
               ORDER BY changed_at DESC,id DESC LIMIT 100""",
            (comment_id,),
        ).fetchall()
    return {"comment_id":comment_id,"items":[dict(row) for row in rows],
            "note":"History sirf SINTU ke internal review changes dikhata hai; YouTube par koi action nahi hota."}


@app.get("/api/admin/youtube/comments/reviews/export")
def export_youtube_comment_reviews(
    review_status: str = Query(default="", pattern=r"^(|pending|reviewed|follow_up|resolved)$"),
    classification: str = Query(default="", pattern=r"^(|possible_spam|positive|negative|question|other)$"),
    search: str = Query(default="", max_length=200),
    sort: str = Query(default="newest", pattern=r"^(newest|likes|spam)$"),
):
    """Export every saved review matching the queue filters as CSV."""
    clauses = []
    params = []
    if review_status:
        clauses.append("review_status=?")
        params.append(review_status)
    if classification:
        clauses.append("classification=?")
        params.append(classification)
    if search.strip():
        clauses.append("(author LIKE ? OR comment_text LIKE ? OR notes LIKE ? OR video_id LIKE ?)")
        term = f"%{search.strip()}%"
        params.extend([term, term, term, term])
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    ordering = {
        "newest": "updated_at DESC, comment_id ASC",
        "likes": "likes DESC, updated_at DESC",
        "spam": "CASE WHEN classification='possible_spam' THEN 0 ELSE 1 END, updated_at DESC",
    }[sort]
    with db() as conn:
        rows = conn.execute(
            f"""SELECT author,classification,review_status,notes,updated_at,comment_text,
                       published_at,likes,video_id,comment_id
                FROM youtube_comment_reviews {where} ORDER BY {ordering}""",
            params,
        ).fetchall()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["author","classification","review_status","review_notes","review_updated_at",
                     "comment_text","published_at","likes","video_id","comment_id"])
    writer.writerows([tuple(row) for row in rows])
    content = "\ufeff" + output.getvalue()
    return StreamingResponse(
        iter([content]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sintu-community-review-queue.csv"'},
    )


@app.get("/api/admin/youtube/retention")
def youtube_video_retention(
    video_id: str = Query(..., min_length=11, max_length=20, pattern=r"^[A-Za-z0-9_-]+$"),
    start_date: str = Query(default="", max_length=10),
    end_date: str = Query(default="", max_length=10),
):
    """Return official audience-retention curve for one YouTube video."""
    today = datetime.now(timezone.utc).date()
    default_end = today - timedelta(days=1)
    default_start = default_end - timedelta(days=27)
    try:
        start_value = datetime.strptime(start_date, "%Y-%m-%d").date() if start_date else default_start
        end_value = datetime.strptime(end_date, "%Y-%m-%d").date() if end_date else default_end
    except ValueError:
        raise HTTPException(status_code=422, detail="Dates YYYY-MM-DD format mein honi chahiye.") from None
    if end_value < start_value or (end_value - start_value).days > 364:
        raise HTTPException(status_code=422, detail="Date range valid hona chahiye aur maximum 365 din ka ho sakta hai.")
    token = _youtube_access_token()
    params = {
        "ids": "channel==MINE", "startDate": start_value.isoformat(), "endDate": end_value.isoformat(),
        "dimensions": "elapsedVideoTimeRatio",
        "metrics": "audienceWatchRatio,relativeRetentionPerformance,startedWatching,stoppedWatching",
        "filters": "video==" + video_id, "sort": "elapsedVideoTimeRatio", "maxResults": "200",
    }
    url = "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode(params)
    try:
        _, _, body = _youtube_request(url, headers={"Authorization": "Bearer " + token})
        report = json.loads(body.decode("utf-8"))
        columns = [column.get("name", "") for column in report.get("columnHeaders", [])]
        rows = [dict(zip(columns, row)) for row in report.get("rows", [])]
    except HTTPException as exc:
        if exc.status_code == 502:
            raise HTTPException(status_code=424, detail="Audience retention data nahi mili. YouTube Analytics API, video ownership aur account permission check karein.") from None
        raise
    except (ValueError, KeyError, TypeError):
        raise HTTPException(status_code=502, detail="YouTube audience-retention response samajh nahi aaya.") from None
    points = [{
        "elapsed_ratio": float(row.get("elapsedVideoTimeRatio", 0) or 0),
        "audience_watch_ratio": float(row.get("audienceWatchRatio", 0) or 0),
        "relative_retention_performance": float(row.get("relativeRetentionPerformance", 0) or 0),
        "started_watching": int(row.get("startedWatching", 0) or 0),
        "stopped_watching": int(row.get("stoppedWatching", 0) or 0),
    } for row in rows]
    return {
        "source": "YouTube Analytics API", "video_id": video_id,
        "video_url": "https://www.youtube.com/watch?v=" + urllib.parse.quote(video_id, safe=""),
        "start_date": start_value.isoformat(), "end_date": end_value.isoformat(),
        "available": bool(points), "points": points,
        "note": "AudienceWatchRatio segment ko total video views ke muqable mein dikhata hai; rewind se 1 se zyada ho sakta hai. Relative retention 0–1 par similar-length videos se comparison hai."
        if points else "Is video aur date range ke liye retention report abhi available nahi hai.",
    }


@app.post("/api/admin/youtube/reach/setup")
def youtube_reach_setup():
    """Create the official daily channel reach report job for thumbnail impressions and CTR."""
    token = _youtube_access_token()
    headers = {"Authorization": "Bearer " + token}
    base = "https://youtubereporting.googleapis.com/v1"
    try:
        _, _, jobs_body = _youtube_request(base + "/jobs?includeSystemManaged=true", headers=headers)
        jobs = json.loads(jobs_body.decode("utf-8")).get("jobs", [])
        existing = next((job for job in jobs if job.get("reportTypeId") == "channel_reach_basic_a1"), None)
        if existing:
            return {"configured": True, "job_id": existing.get("id"), "created": False,
                    "note": "Thumbnail reach report job pehle se active hai."}
        _, _, types_body = _youtube_request(base + "/reportTypes?includeSystemManaged=true", headers=headers)
        types = json.loads(types_body.decode("utf-8")).get("reportTypes", [])
        if not any(item.get("id") == "channel_reach_basic_a1" for item in types):
            raise HTTPException(status_code=424, detail="YouTube account ke liye channel_reach_basic_a1 report type abhi available nahi hai.")
        payload = json.dumps({"reportTypeId": "channel_reach_basic_a1",
                              "name": "SINTU AI Studio channel thumbnail reach"}).encode()
        _, _, created_body = _youtube_request(base + "/jobs", payload,
            {"Authorization": "Bearer " + token, "Content-Type": "application/json"}, method="POST")
        job = json.loads(created_body.decode("utf-8"))
        return {"configured": True, "job_id": job.get("id"), "created": True,
                "note": "Daily thumbnail impressions aur CTR reports enable ho gayi. Pehli report banne mein 24 ghante ya usse zyada lag sakte hain."}
    except HTTPException as exc:
        if exc.status_code == 502 and ("(409)" in str(exc.detail) or "(403)" in str(exc.detail)):
            raise HTTPException(status_code=409, detail="Reach report job create nahi hua; ho sakta hai job pehle se ho ya YouTube is report ko system-managed rakhta ho. Refresh karke status check karein.") from None
        raise
    except (ValueError, TypeError):
        raise HTTPException(status_code=502, detail="YouTube Reporting API ka response samajh nahi aaya.") from None


@app.get("/api/admin/youtube/reach")
def youtube_channel_reach():
    """Read official daily channel thumbnail impressions and click-through rates."""
    token = _youtube_access_token()
    headers = {"Authorization": "Bearer " + token}
    base = "https://youtubereporting.googleapis.com/v1"
    try:
        _, _, jobs_body = _youtube_request(base + "/jobs?includeSystemManaged=true", headers=headers)
        jobs = json.loads(jobs_body.decode("utf-8")).get("jobs", [])
        job = next((item for item in jobs if item.get("reportTypeId") == "channel_reach_basic_a1"), None)
        if not job:
            return {"configured": False, "available": False, "daily": [], "top_videos": [],
                    "note": "Thumbnail impressions/CTR ke daily reports enable karne ke liye Enable reports dabayein."}
        reports_url = base + "/jobs/" + urllib.parse.quote(str(job["id"]), safe="") + "/reports?pageSize=50"
        _, _, reports_body = _youtube_request(reports_url, headers=headers)
        reports = json.loads(reports_body.decode("utf-8")).get("reports", [])
        reports = sorted(reports, key=lambda item: item.get("startTime", ""))[-31:]
        daily_map = {}
        video_map = {}
        for report in reports:
            download_url = report.get("downloadUrl", "")
            parsed = urllib.parse.urlparse(download_url)
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https" or not (host == "storage.googleapis.com" or host.endswith(".googleapis.com") or host.endswith(".googleusercontent.com")):
                continue
            _, response_headers, csv_body = _youtube_request(download_url, headers=headers)
            encoding = response_headers.get("Content-Encoding", "") if hasattr(response_headers, "get") else ""
            if encoding.lower() == "gzip":
                csv_body = gzip.decompress(csv_body)
            reader = csv.DictReader(io.StringIO(csv_body.decode("utf-8-sig")))
            for row in reader:
                date_value = row.get("date") or report.get("startTime", "")[:10]
                impressions = int(float(row.get("video_thumbnail_impressions", 0) or 0))
                ctr = float(row.get("video_thumbnail_impressions_ctr", 0) or 0)
                video_id = str(row.get("video_id", ""))
                day = daily_map.setdefault(date_value, {"date": date_value, "impressions": 0, "_weighted_ctr": 0.0})
                day["impressions"] += impressions
                day["_weighted_ctr"] += ctr * impressions
                if video_id:
                    item = video_map.setdefault(video_id, {"video_id": video_id, "impressions": 0, "_weighted_ctr": 0.0})
                    item["impressions"] += impressions
                    item["_weighted_ctr"] += ctr * impressions
        daily = []
        for item in sorted(daily_map.values(), key=lambda x: x["date"]):
            weight = item.pop("_weighted_ctr")
            item["ctr"] = round((weight / item["impressions"]) if item["impressions"] else 0, 6)
            daily.append(item)
        videos = []
        for item in sorted(video_map.values(), key=lambda x: x["impressions"], reverse=True)[:10]:
            weight = item.pop("_weighted_ctr")
            item["ctr"] = round((weight / item["impressions"]) if item["impressions"] else 0, 6)
            item["url"] = "https://www.youtube.com/watch?v=" + urllib.parse.quote(item["video_id"], safe="")
            videos.append(item)
        total_impressions = sum(item["impressions"] for item in daily)
        total_ctr = (sum(item["ctr"] * item["impressions"] for item in daily) / total_impressions) if total_impressions else 0
        return {"configured": True, "available": bool(daily), "source": "YouTube Reporting API",
                "report_type": "channel_reach_basic_a1", "reports_checked": len(reports),
                "totals": {"thumbnail_impressions": total_impressions, "thumbnail_ctr": round(total_ctr, 6)},
                "daily": daily, "top_videos": videos,
                "note": "Official YouTube thumbnail reach data. Daily bulk reports may arrive with delay." if daily else "Report job active hai; pehli daily report abhi generate nahi hui."}
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, csv.Error, gzip.BadGzipFile):
        raise HTTPException(status_code=502, detail="YouTube reach report parse nahi ho paayi.") from None


@app.get("/api/admin/publishing/history")
def publishing_history(platform: str = Query(default="", max_length=30),
                       status: str = Query(default="", max_length=40),
                       limit: int = Query(default=100, ge=1, le=250)):
    allowed = {"youtube","youtube_shorts","facebook","instagram","tiktok","website"}
    if platform and platform not in allowed:
        raise HTTPException(status_code=422, detail="Unsupported publishing platform filter.")
    clauses=[]; params=[]
    if platform: clauses.append("h.platform=?"); params.append(platform)
    if status: clauses.append("h.status=?"); params.append(status)
    where=(" WHERE "+" AND ".join(clauses)) if clauses else ""
    with db() as conn:
        rows=conn.execute("""SELECT h.id,h.calendar_id,h.platform,h.status,h.external_id,h.detail,h.post_url,h.created_at,
            c.title FROM publishing_history h LEFT JOIN content_calendar c ON c.id=h.calendar_id
            """+where+" ORDER BY h.id DESC LIMIT ?",(*params,limit)).fetchall()
        counts=conn.execute("SELECT status,COUNT(*) AS total FROM publishing_history GROUP BY status").fetchall()
    totals={"events":sum(int(r["total"]) for r in counts),
        "published":sum(int(r["total"]) for r in counts if r["status"]=="Published"),
        "processing":sum(int(r["total"]) for r in counts if r["status"] in {"PROCESSING_UPLOAD","PROCESSING","PUBLISHING"}),
        "failed":sum(int(r["total"]) for r in counts if r["status"] in {"FAILED","PUBLISH_FAILED","ERROR"})}
    return {"items":[dict(r) for r in rows],"totals":totals,"filters":{"platform":platform,"status":status,"limit":limit},
        "note":"Actual platform responses aur processing states record hote hain; legacy events backfill nahi hue hain."}


@app.get("/api/admin/scheduler/queue")
def scheduler_queue(hours: int = Query(default=24, ge=1, le=168),
                    limit: int = Query(default=100, ge=1, le=250)):
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(hours=hours)
    with db() as conn:
        rows = conn.execute("""SELECT id,title,platform,prompt,scheduled_at,status,created_at,approved_at
            FROM content_calendar WHERE status NOT IN ('Cancelled','Published')
            ORDER BY scheduled_at ASC LIMIT ?""", (limit,)).fetchall()
    items=[]
    for row in rows:
        item=dict(row)
        try:
            scheduled=datetime.fromisoformat(item["scheduled_at"].replace("Z","+00:00"))
            if scheduled.tzinfo is None: scheduled=scheduled.replace(tzinfo=timezone.utc)
            scheduled=scheduled.astimezone(timezone.utc)
        except (ValueError,TypeError):
            item["queue_state"]="invalid_schedule";items.append(item);continue
        item["queue_state"]=("awaiting_approval" if item["status"]=="Needs approval" else
            "overdue_awaiting_manual_publish" if item["status"]=="Approved" and scheduled<=now else
            "approved_upcoming" if item["status"]=="Approved" and scheduled<=horizon else
            "scheduled_later" if item["status"]=="Approved" else "not_approved")
        item["scheduled_at_utc"]=scheduled.isoformat()
        items.append(item)
    return {"items":items,"summary":{
        "awaiting_approval":sum(x["queue_state"]=="awaiting_approval" for x in items),
        "due_for_manual_action":sum(x["queue_state"]=="overdue_awaiting_manual_publish" for x in items),
        "approved_next_window":sum(x["queue_state"]=="approved_upcoming" for x in items),
        "approved_later":sum(x["queue_state"]=="scheduled_later" for x in items)},
        "window_hours":hours,"checked_at":now.isoformat(),
        "notice":"Scheduler due items ko queue mein dikhata hai. Public publishing hamesha admin ke separate manual confirmation ke baad hoti hai."}


@app.get("/api/calendar")
def calendar_items():
    with db() as conn:
        rows = conn.execute(
            "SELECT id,title,platform,prompt,scheduled_at,status,created_at,approved_at FROM content_calendar ORDER BY scheduled_at ASC LIMIT 200"
        ).fetchall()
    return {"items": [dict(row) for row in rows],
            "publishing_mode": "manual_approval_only",
            "notice": "Calendar reminders and approvals only; automatic publishing is not connected."}


@app.post("/api/calendar")
def create_calendar_item(payload: CalendarItemInput):
    title, prompt = payload.title.strip(), payload.prompt.strip()
    if not title or not prompt:
        raise HTTPException(status_code=400, detail="Title and content prompt are required.")
    try:
        scheduled = datetime.fromisoformat(payload.scheduled_at.replace("Z", "+00:00"))
        if scheduled.tzinfo is None:
            raise ValueError("Timezone offset required")
        scheduled = scheduled.astimezone(timezone.utc)
    except ValueError:
        raise HTTPException(status_code=422, detail="scheduled_at must be an ISO-8601 datetime with timezone.")
    if scheduled <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Choose a future date and time.")
    created = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO content_calendar(title,platform,prompt,scheduled_at,status,created_at) VALUES(?,?,?,?,?,?)",
            (title, payload.platform, prompt, scheduled.isoformat(), "Needs approval", created)
        )
        item_id = cur.lastrowid
    return {"id": item_id, "status": "Needs approval", "scheduled_at": scheduled.isoformat(),
            "message": "Saved to calendar. Admin/editor approval is required; nothing will publish automatically."}


@app.post("/api/calendar/{item_id}/approve")
def approve_calendar_item(item_id: int):
    with db() as conn:
        row = conn.execute("SELECT id,status FROM content_calendar WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Calendar item not found.")
        if row["status"] != "Needs approval":
            raise HTTPException(status_code=409, detail="Only items awaiting approval can be approved.")
        approved = datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE content_calendar SET status='Approved',approved_at=? WHERE id=?", (approved,item_id))
    return {"id": item_id, "status": "Approved", "approved_at": approved,
            "message": "Approved in calendar. Publishing still requires a connected official platform integration and a separate publish action."}


@app.post("/api/calendar/{item_id}/cancel")
def cancel_calendar_item(item_id: int):
    with db() as conn:
        row = conn.execute("SELECT id,status FROM content_calendar WHERE id=?", (item_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Calendar item not found.")
        if row["status"] in {"Cancelled", "Published"}:
            raise HTTPException(status_code=409, detail="This calendar item cannot be cancelled.")
        conn.execute("UPDATE content_calendar SET status='Cancelled' WHERE id=?", (item_id,))
    return {"id": item_id, "status": "Cancelled"}


def _conversation_owner_id(request: Request) -> int:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Login required.")
    return int(user.get("id") or 0)


def _owned_conversation(conversation_id: int, owner_id: int):
    with db() as conn:
        row = conn.execute(
            "SELECT id,owner_user_id,title,workflow,created_at,updated_at FROM ai_conversations WHERE id=? AND owner_user_id=?",
            (conversation_id, owner_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return dict(row)


@app.get("/api/conversations")
def list_conversations(request: Request):
    owner_id = _conversation_owner_id(request)
    with db() as conn:
        rows = conn.execute(
            """SELECT c.id,c.title,c.workflow,c.created_at,c.updated_at,
                      (SELECT content FROM ai_messages m WHERE m.conversation_id=c.id ORDER BY m.id DESC LIMIT 1) AS last_message
               FROM ai_conversations c WHERE c.owner_user_id=? ORDER BY c.updated_at DESC LIMIT 100""",
            (owner_id,),
        ).fetchall()
    return {"conversations": [dict(row) for row in rows]}


@app.post("/api/conversations")
def create_conversation(payload: ConversationCreateInput, request: Request):
    if payload.workflow not in WORKFLOW_GUIDES:
        raise HTTPException(status_code=400, detail="Unknown workflow.")
    owner_id = _conversation_owner_id(request)
    now = datetime.now(timezone.utc).isoformat()
    title = payload.title.strip() or "New conversation"
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO ai_conversations(owner_user_id,title,workflow,created_at,updated_at) VALUES(?,?,?,?,?)",
            (owner_id, title, payload.workflow, now, now),
        )
    return {"id": cur.lastrowid, "title": title, "workflow": payload.workflow, "created_at": now, "updated_at": now}


@app.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: int, request: Request):
    owner_id = _conversation_owner_id(request)
    conversation = _owned_conversation(conversation_id, owner_id)
    with db() as conn:
        rows = conn.execute(
            "SELECT id,role,content,provider,model,status,created_at FROM ai_messages WHERE conversation_id=? ORDER BY id ASC",
            (conversation_id,),
        ).fetchall()
    return {"conversation": conversation, "messages": [dict(row) for row in rows]}


@app.patch("/api/conversations/{conversation_id}")
def rename_conversation(conversation_id: int, payload: ConversationTitleInput, request: Request):
    owner_id = _conversation_owner_id(request)
    _owned_conversation(conversation_id, owner_id)
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Conversation title cannot be empty.")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute(
            "UPDATE ai_conversations SET title=?,updated_at=? WHERE id=? AND owner_user_id=?",
            (title, now, conversation_id, owner_id),
        )
    return {"id": conversation_id, "title": title, "updated_at": now}


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, request: Request):
    owner_id = _conversation_owner_id(request)
    _owned_conversation(conversation_id, owner_id)
    with db() as conn:
        conn.execute("DELETE FROM ai_messages WHERE conversation_id=?", (conversation_id,))
        conn.execute("DELETE FROM ai_conversations WHERE id=? AND owner_user_id=?", (conversation_id, owner_id))
    return {"id": conversation_id, "deleted": True}


@app.post("/api/conversations/{conversation_id}/messages")
def send_conversation_message(conversation_id: int, payload: ConversationMessageInput, request: Request):
    owner_id = _conversation_owner_id(request)
    conversation = _owned_conversation(conversation_id, owner_id)
    user_text = payload.content.strip()
    if not user_text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        conn.execute(
            "INSERT INTO ai_messages(conversation_id,role,content,status,created_at) VALUES(?,?,?,?,?)",
            (conversation_id, "user", user_text, "received", now),
        )
        history = conn.execute(
            "SELECT role,content FROM ai_messages WHERE conversation_id=? ORDER BY id DESC LIMIT 10",
            (conversation_id,),
        ).fetchall()
        conn.execute(
            "UPDATE ai_conversations SET updated_at=? WHERE id=? AND owner_user_id=?",
            (now, conversation_id, owner_id),
        )
    history = list(reversed(history))
    context_lines = []
    for item in history:
        role = "यूज़र" if item["role"] == "user" else "SINTU"
        context_lines.append(f"{role}: {item['content'][-4000:]}")
    prompt = (
        "You are SINTU, a helpful Hindi/English AI assistant. Continue this conversation naturally. "
        "Use the conversation history only as context; do not claim tools, web research, file access, "
        "image understanding or media generation unless the relevant capability was actually used. "
        "If a request needs an unavailable engine or external research, state that limitation clearly.\n\n"
        "Conversation history (oldest first):\n" + "\n".join(context_lines)
    )
    try:
        selected_provider = _get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "auto").lower())
        if selected_provider == os.getenv("AI_PROVIDER", "auto").lower():
            result = generate_text(prompt, conversation["workflow"])
        else:
            result = generate_text(prompt, conversation["workflow"], selected_provider)
    except ProviderNotConfigured as exc:
        status, message = "blocked", str(exc)
        with db() as conn:
            conn.execute(
                "INSERT INTO ai_messages(conversation_id,role,content,status,created_at) VALUES(?,?,?,?,?)",
                (conversation_id, "assistant", message, status, datetime.now(timezone.utc).isoformat()),
            )
        raise HTTPException(status_code=503, detail=message)
    except ProviderRequestError as exc:
        status, message = "failed", str(exc)
        with db() as conn:
            conn.execute(
                "INSERT INTO ai_messages(conversation_id,role,content,status,created_at) VALUES(?,?,?,?,?)",
                (conversation_id, "assistant", message, status, datetime.now(timezone.utc).isoformat()),
            )
        raise HTTPException(status_code=502, detail=message)
    completed_at = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO ai_messages(conversation_id,role,content,provider,model,status,created_at) VALUES(?,?,?,?,?,?,?)",
            (conversation_id, "assistant", result["output"], result["provider"], result["model"], "completed", completed_at),
        )
        message_id = cur.lastrowid
        if conversation["title"] == "New conversation":
            title = user_text.replace("\n", " ").strip()[:72] or "New conversation"
            conn.execute(
                "UPDATE ai_conversations SET title=?,updated_at=? WHERE id=? AND owner_user_id=?",
                (title, completed_at, conversation_id, owner_id),
            )
        else:
            conn.execute(
                "UPDATE ai_conversations SET updated_at=? WHERE id=? AND owner_user_id=?",
                (completed_at, conversation_id, owner_id),
            )
    return {
        "conversation_id": conversation_id,
        "message": {"id": message_id, "role": "assistant", "content": result["output"],
                    "provider": result["provider"], "model": result["model"],
                    "status": "completed", "created_at": completed_at},
    }


@app.get("/api/tasks")
def tasks():
    with db() as conn:
        rows = conn.execute(
            "SELECT id, prompt, workflow, status, created_at, output FROM tasks ORDER BY id DESC LIMIT 100"
        ).fetchall()
    return {"tasks": [dict(row) for row in rows]}

@app.post("/api/tasks/{task_id}/retry")
def retry_task(task_id: int):
    with db() as conn:
        row = conn.execute("SELECT id, prompt, workflow, status FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Task not found")
        if row["status"] not in {"Failed", "Blocked"}:
            raise HTTPException(status_code=409, detail="Only Failed or Blocked tasks can be retried.")
        conn.execute("UPDATE tasks SET status='Generating', output=NULL WHERE id=?", (task_id,))
    try:
        selected_provider = _get_app_setting("selected_provider", os.getenv("AI_PROVIDER", "auto").lower())
        if selected_provider == os.getenv("AI_PROVIDER", "auto").lower():
            result = generate_text(row["prompt"], row["workflow"])
        else:
            result = generate_text(row["prompt"], row["workflow"], selected_provider)
    except ProviderNotConfigured as exc:
        with db() as conn:
            conn.execute("UPDATE tasks SET status='Blocked' WHERE id=?", (task_id,))
        raise HTTPException(status_code=503, detail=str(exc))
    except ProviderRequestError as exc:
        with db() as conn:
            conn.execute("UPDATE tasks SET status='Failed' WHERE id=?", (task_id,))
        raise HTTPException(status_code=502, detail=str(exc))
    with db() as conn:
        conn.execute("UPDATE tasks SET status='Completed', output=? WHERE id=?", (result["output"], task_id))
    return {"id": task_id, "status": "Completed", "provider": result["provider"],
            "model": result["model"], "output": result["output"]}


@app.get("/api/tasks/{task_id}")
def task_detail(task_id: int):
    with db() as conn:
        row = conn.execute(
            "SELECT id, prompt, workflow, status, created_at, output FROM tasks WHERE id = ?",
            (task_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return dict(row)

@app.get("/api/export/{task_id}")
def export_task(task_id: int, format: str = "txt"):
    item = task_detail(task_id)
    if not item.get("output"):
        raise HTTPException(status_code=409, detail="Is task ka generated output available nahi hai.")
    if format not in {"txt", "md", "json"}:
        raise HTTPException(status_code=400, detail="format must be txt, md, or json")
    if format == "json":
        return JSONResponse(content={
            "product": "SINTU AI YOUTUBE STUDIO",
            "task": {key: item[key] for key in ("id", "workflow", "status", "created_at", "prompt", "output")},
            "notice": "AI-generated production package; not a rendered or published video."
        }, headers={"Content-Disposition": f"attachment; filename=sintu-task-{task_id}.json"})
    if format == "md":
        content = (
            f"# SINTU AI YOUTUBE STUDIO — {item['workflow']}\n\n"
            f"- Task: #{item['id']}\n- Created: {item['created_at']}\n"
            f"- Status: {item['status']}\n\n## Prompt\n\n{item['prompt']}\n\n"
            f"## Production package\n\n{item['output']}\n\n"
            "> Note: AI-generated production package; not a rendered or published video.\n"
        )
        media_type, extension = "text/markdown; charset=utf-8", "md"
    else:
        content = (
            f"SINTU AI YOUTUBE STUDIO — {item['workflow']}\n"
            f"Task: #{item['id']}\nCreated: {item['created_at']}\n"
            f"Prompt: {item['prompt']}\n\n{'=' * 60}\n\n{item['output']}\n"
        )
        media_type, extension = "text/plain; charset=utf-8", "txt"
    return StreamingResponse(
        io.BytesIO(content.encode("utf-8")),
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename=sintu-task-{task_id}.{extension}"},
    )


@app.get("/api/render/capabilities")
def render_capabilities():
    return {
        "available": bool(shutil.which("ffmpeg")),
        "renderer": "FFmpeg + Pillow storyboard renderer",
        "supported_output": "MP4 / H.264; selectable 720x1280, 1080x1920, 1080x1080, 1280x720, 1920x1080; 24/30/60 FPS; standard/high/maximum CRF quality",
        "profiles": {"resolutions": ["720x1280", "1080x1920", "1080x1080", "1280x720", "1920x1080"], "fps": [24, 30, 60], "quality": ["standard", "high", "maximum"]},
        "limitations": ["background music is user-uploaded; music licensing remains user's responsibility", "per-scene slow zoom and directional pan camera motion; advanced character rigging, 2D compositing and 3D VFX require dedicated engines", "FFmpeg must be installed"],
    }


@app.get("/api/music/capabilities")
def ai_music_capabilities():
    return music_status()

@app.post("/api/music/generate")
def create_ai_music(payload: MusicGenerateInput, media_token: str = Header(default="", alias="X-Media-Token")):
    import hmac, os
    expected = os.getenv("MEDIA_GENERATION_TOKEN", "")
    paid_selected = os.getenv("MUSIC_PROVIDER", "local").strip().lower() == "stability" and music_status().get("paid_available", False)
    if paid_selected and (not expected or not hmac.compare_digest(media_token, expected)):
        raise HTTPException(status_code=403, detail="Valid media access token required for the optional paid music provider.")
    try:
        return generate_music(payload.prompt, payload.duration_seconds)
    except MusicUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except MusicGenerationFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@app.get("/api/music/{music_id}")
def get_ai_music(music_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", music_id):
        raise HTTPException(status_code=400, detail="Invalid music ID")
    path = MUSIC_DIR / f"{music_id}.mp3"
    media_type, filename = "audio/mpeg", f"sintu-music-{music_id}.mp3"
    if not path.is_file():
        path = MUSIC_DIR / f"{music_id}.wav"
        media_type, filename = "audio/wav", f"sintu-music-{music_id}.wav"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Music not found")
    return FileResponse(path, media_type=media_type, filename=filename)

@app.post("/api/music/upload")
def upload_music(payload: MusicUploadInput, media_token: str = Header(default="", alias="X-Media-Token")):
    import hmac, os
    expected = os.getenv("MEDIA_GENERATION_TOKEN", "")
    if not expected or not hmac.compare_digest(media_token, expected):
        raise HTTPException(status_code=403, detail="Valid media access token required.")
    suffix = Path(payload.filename).suffix.lower()
    if suffix not in ALLOWED_MUSIC_EXTENSIONS:
        raise HTTPException(status_code=400, detail="MP3, WAV, M4A, AAC ya OGG audio file upload karein.")
    try:
        raw = base64.b64decode(payload.data_base64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid audio upload data.") from None
    if not raw or len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Audio file 15 MB se chhoti honi chahiye.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise HTTPException(status_code=503, detail="Server par FFmpeg available nahi hai.")
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    import uuid
    music_id = uuid.uuid4().hex
    path = MUSIC_DIR / f"{music_id}{suffix}"
    path.write_bytes(raw)
    try:
        checked = shutil.which("ffprobe")
        if checked:
            import subprocess
            probe = subprocess.run([checked, "-v", "error", "-show_entries", "format=duration",
                                    "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                                   capture_output=True, text=True, timeout=15, check=False)
            if probe.returncode != 0 or not probe.stdout.strip():
                raise ValueError("Audio file decode nahi ho saki.")
        else:
            import subprocess
            probe = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-t", "0.2",
                                    "-f", "null", "-"], capture_output=True, text=True, timeout=20, check=False)
            if probe.returncode != 0:
                raise ValueError("Audio file decode nahi ho saki.")
    except Exception:
        path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="Valid audio file upload karein.") from None
    return {"music_id": music_id, "filename": path.name, "format": suffix[1:].upper(),
            "size_bytes": len(raw), "notice": "Use only music you own or are licensed to use."}


@app.post("/api/render")
def render_video(payload: RenderInput):
    title = payload.title.strip()
    scenes = [scene.strip() for scene in payload.scenes]
    if payload.timeline and payload.timeline_items:
        raise HTTPException(status_code=400, detail="Legacy timeline aur structured timeline_items ek saath nahi bhejein.")
    timeline_entries = list(payload.timeline)
    for entry in payload.timeline_items:
        if entry.kind == "image":
            if entry.duration is None:
                raise HTTPException(status_code=400, detail="Structured image timeline item ke liye duration required hai.")
            timeline_entries.append(f"image:{entry.asset_id}:{entry.duration}:{entry.transition}")
        else:
            if entry.duration is not None:
                raise HTTPException(status_code=400, detail="Video timeline item duration ke bajay trim_start/trim_end use karein.")
            if entry.trim_end is not None and entry.trim_end <= entry.trim_start:
                raise HTTPException(status_code=400, detail="Video trim_end, trim_start se bada hona chahiye.")
            end_value = "" if entry.trim_end is None else str(entry.trim_end)
            timeline_entries.append(
                f"video:{entry.asset_id}:{entry.trim_start}:{end_value}:{entry.audio_volume}:{entry.transition}"
            )
    resolution = payload.resolution or "720x1280"
    if payload.format_id:
        try:
            render_profile = format_render_profile(payload.format_id)
        except KeyError:
            raise HTTPException(status_code=400, detail="Unknown video format.") from None
        if not render_profile["generic_export_available"]:
            raise HTTPException(status_code=501, detail=render_profile["limitations"][0])
        resolution = payload.resolution or render_profile["default_resolution"]
    if not title or any(not scene or len(scene) > 500 for scene in scenes):
        raise HTTPException(status_code=400, detail="Title and all scenes must contain valid text (max 500 characters per scene).")
    if payload.image_ids and len(payload.image_ids) != len(scenes):
        raise HTTPException(status_code=400, detail="Har scene ke liye exactly ek image ID dein.")
    if payload.video_ids and len(payload.video_ids) != len(scenes):
        raise HTTPException(status_code=400, detail="Har scene ke liye exactly ek AI video ID dein.")
    if payload.video_ids and payload.image_ids:
        raise HTTPException(status_code=400, detail="AI video clips aur still-image storyboard ko ek render mein mix karna abhi supported nahi hai.")
    if payload.auto_generate_images and (payload.image_ids or payload.video_ids or timeline_entries):
        raise HTTPException(status_code=400, detail="Automatic scene images ko explicit image/video IDs ya mixed timeline ke saath combine nahi kar sakte.")
    if timeline_entries and (payload.image_ids or payload.video_ids):
        raise HTTPException(status_code=400, detail="Mixed timeline use karte waqt alag image_ids/video_ids fields khaali rakhein.")
    if timeline_entries and len(timeline_entries) != len(scenes):
        raise HTTPException(status_code=400, detail="Har timeline item ke liye ek scene description dein.")
    image_paths = []
    for image_id in payload.image_ids:
        if not re.fullmatch(r"[a-f0-9]{32}", image_id):
            raise HTTPException(status_code=400, detail="Invalid scene image ID.")
        path = IMAGE_DIR / f"{image_id}.jpg"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="Scene image not found.")
        image_paths.append(path)
    generated_scene_images = []
    if payload.auto_generate_images:
        aspect = "portrait" if resolution in {"720x1280", "1080x1920"} else ("square" if resolution == "1080x1080" else "landscape")
        try:
            for index, scene in enumerate(scenes, start=1):
                generated = generate_image(
                    "Cinematic, detailed, text-free visual for scene " + str(index) + ": " + scene,
                    kind="scene", aspect=aspect,
                )
                generated_scene_images.append(generated)
                image_paths.append(IMAGE_DIR / (generated["image_id"] + ".jpg"))
        except ImageUnavailable as exc:
            raise HTTPException(status_code=503, detail="Scene image generation unavailable: " + str(exc)) from None
        except (ImageGenerationFailed, ValueError) as exc:
            raise HTTPException(status_code=502, detail="Scene image generation failed: " + str(exc)) from None
    video_paths = []
    for video_id in payload.video_ids:
        if not re.fullmatch(r"[a-f0-9]{32}", video_id):
            raise HTTPException(status_code=400, detail="Invalid AI video ID.")
        path = AI_VIDEO_DIR / f"{video_id}.mp4"
        if not path.is_file():
            raise HTTPException(status_code=404, detail="AI video clip not found.")
        video_paths.append(path)
    audio_path = None
    if payload.transition not in {"cut", "fade"}:
        raise HTTPException(status_code=400, detail="Transition cut ya fade hona chahiye.")
    if payload.motion not in {"none", "slow-zoom-in", "slow-zoom-out"}:
        raise HTTPException(status_code=400, detail="Unsupported motion preset.")
    if resolution not in {"720x1280", "1080x1920", "1080x1080", "1280x720", "1920x1080"}:
        raise HTTPException(status_code=400, detail="Unsupported output resolution profile.")
    if payload.fps not in {24, 30, 60}:
        raise HTTPException(status_code=400, detail="FPS 24, 30 ya 60 hona chahiye.")
    if payload.quality not in {"standard", "high", "maximum"}:
        raise HTTPException(status_code=400, detail="Quality standard, high ya maximum honi chahiye.")
    music_path = None
    if payload.music_id:
        if not re.fullmatch(r"[a-f0-9]{32}", payload.music_id):
            raise HTTPException(status_code=400, detail="Invalid background music ID.")
        matches = list(MUSIC_DIR.glob(payload.music_id + ".*"))
        if not matches or matches[0].suffix.lower() not in ALLOWED_MUSIC_EXTENSIONS:
            raise HTTPException(status_code=404, detail="Background music not found.")
        music_path = matches[0]
    audio_path = None
    if payload.audio_id:
        if not re.fullmatch(r"[a-f0-9]{32}", payload.audio_id):
            raise HTTPException(status_code=400, detail="Invalid voiceover audio ID.")
        audio_path = AUDIO_DIR / f"{payload.audio_id}.mp3"
        if not audio_path.is_file():
            audio_path = AUDIO_DIR / f"{payload.audio_id}.wav"
        if not audio_path.is_file():
            raise HTTPException(status_code=404, detail="Voiceover audio not found.")
    try:
        if timeline_entries:
            timeline_items = []
            scene_transitions = []
            for entry in timeline_entries:
                video_with_volume = re.fullmatch(r"video:([a-f0-9]{32}):([^:]+):([^:]*):([^:]+):(cut|fade)", entry.strip())
                video_trim = re.fullmatch(r"video:([a-f0-9]{32}):([^:]+):([^:]*):(cut|fade)", entry.strip())
                video_legacy = re.fullmatch(r"video:([a-f0-9]{32}):0:(cut|fade)", entry.strip())
                image_match = re.fullmatch(r"image:([a-f0-9]{32}):(\d{1,2}):(cut|fade)", entry.strip())
                if video_with_volume:
                    asset_id, first_value, second_value, volume_text, transition_mode = video_with_volume.groups()
                    kind = "video"
                elif video_legacy:
                    asset_id, transition_mode = video_legacy.groups()
                    first_value, second_value, volume_text = "0", "", "0.25"
                    kind = "video"
                elif video_trim:
                    asset_id, first_value, second_value, transition_mode = video_trim.groups()
                    volume_text = "0.25"
                    kind = "video"
                elif image_match:
                    asset_id, first_value, transition_mode = image_match.groups()
                    second_value = "0"
                    volume_text = "0"
                    kind = "image"
                else:
                    raise HTTPException(status_code=400, detail="Timeline format image:ID:duration:transition ya video:ID:start:end:volume:transition hona chahiye.")
                if kind == "image":
                    try: duration = int(first_value)
                    except ValueError: raise HTTPException(status_code=400, detail="Image duration integer honi chahiye.") from None
                    if not 2 <= duration <= 12:
                        raise HTTPException(status_code=400, detail="Image scene duration 2 se 12 seconds honi chahiye.")
                    item = {"kind": kind, "path": IMAGE_DIR / f"{asset_id}.jpg", "duration": duration}
                else:
                    try:
                        trim_start = float(first_value or 0)
                        trim_end = float(second_value) if second_value else None
                        audio_volume = float(volume_text)
                    except ValueError:
                        raise HTTPException(status_code=400, detail="Video trim time aur audio volume valid number hone chahiye.") from None
                    if trim_start < 0 or (trim_end is not None and trim_end <= trim_start):
                        raise HTTPException(status_code=400, detail="Video trim end, start se bada hona chahiye.")
                    if not 0 <= audio_volume <= 2:
                        raise HTTPException(status_code=400, detail="Clip audio volume 0 se 200 percent ke beech hona chahiye.")
                    item = {"kind": kind, "path": AI_VIDEO_DIR / f"{asset_id}.mp4", "duration": 0,
                            "trim_start": trim_start, "trim_end": trim_end,
                            "audio_volume": audio_volume}
                if not item["path"].is_file():
                    raise HTTPException(status_code=404, detail=f"Timeline {kind} asset not found.")
                timeline_items.append(item)
                scene_transitions.append(transition_mode or payload.transition)
            return render_mixed_timeline(timeline_items, title, scenes,
                                         seconds_per_scene=payload.seconds_per_scene,
                                         audio_path=audio_path, music_path=music_path,
                                         music_volume=payload.music_volume,
                                         subtitles=payload.subtitles, transition=payload.transition, transitions=scene_transitions,
                                         sound_effects_enabled=payload.sound_effects_enabled,
                                         sound_effects_volume=payload.sound_effects_volume,
                                         resolution=resolution, fps=payload.fps, quality=payload.quality)
        if payload.format_id in {"2d-cartoon", "story-animation"} and not image_paths and not video_paths and not timeline_entries and not payload.auto_generate_images:
            from .animation_2d import render_2d_animation_clips
            try:
                with tempfile.TemporaryDirectory(prefix="sintu-2d-animation-") as animation_temp:
                    animation_clips = render_2d_animation_clips(
                        scenes, payload.seconds_per_scene, Path(animation_temp),
                        resolution=resolution, fps=payload.fps,
                    )
                    rendered = render_ai_clips(
                        animation_clips, audio_path=audio_path, music_path=music_path,
                        music_volume=payload.music_volume, subtitles=payload.subtitles,
                        transition=payload.transition, scene_descriptions=scenes,
                        sound_effects_enabled=payload.sound_effects_enabled,
                        sound_effects_volume=payload.sound_effects_volume,
                        resolution=resolution, fps=payload.fps, quality=payload.quality,
                    )
                rendered["animation_mode"] = "2D character animation"
                rendered["animation_provider"] = "SINTU Procedural 2D Animation (local)"
                rendered["camera_movement"] = "animated cinematic pan and zoom"
                return {"status": "completed", "render": rendered, "published": False}
            except (RuntimeError, ValueError) as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from None

        if video_paths:
            return render_ai_clips(video_paths, audio_path=audio_path, music_path=music_path,
                                   music_volume=payload.music_volume, subtitles=payload.subtitles,
                                   scene_descriptions=scenes, sound_effects_enabled=payload.sound_effects_enabled,
                                   sound_effects_volume=payload.sound_effects_volume,
                                   transition=payload.transition, resolution=resolution,
                                   fps=payload.fps, quality=payload.quality)
        rendered = render_storyboard(title, scenes, payload.seconds_per_scene,
                                      image_paths=image_paths, audio_path=audio_path,
                                      subtitles=payload.subtitles, music_path=music_path,
                                      music_volume=payload.music_volume, transition=payload.transition, motion=payload.motion,
                                      sound_effects_enabled=payload.sound_effects_enabled,
                                      sound_effects_volume=payload.sound_effects_volume,
                                      resolution=resolution, fps=payload.fps, quality=payload.quality)
        if generated_scene_images:
            rendered["scene_images"] = [
                {"image_id": item["image_id"], "provider": item["provider"], "url": item["url"]}
                for item in generated_scene_images
            ]
            rendered["scene_images_generated"] = len(generated_scene_images)
        return rendered
    except RendererUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except RenderFailed as exc:
        raise HTTPException(status_code=502, detail=f"Video render failed: {exc}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/rendering/formats")
def rendering_format_capabilities():
    """Return truthful export capabilities for each catalogued video format."""
    return all_format_render_profiles()


@app.get("/api/rendering/formats/{format_id}")
def rendering_format_profile(format_id: str):
    try:
        return format_render_profile(format_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown video format.") from None


@app.get("/api/video/capabilities")
def ai_video_capabilities():
    return video_status()


@app.post("/api/video/generate")
def create_ai_video(payload: AIVideoInput, media_token: str = Header(default="", alias="X-Media-Token")):
    import hmac, os
    # Local ComfyUI is the preferred free path; only an actually enabled paid provider needs this token.
    media_status = video_status()
    if not media_status.get("local_available") and media_status.get("paid_available"):
        expected = os.getenv("MEDIA_GENERATION_TOKEN", "")
        if not expected or not hmac.compare_digest(media_token, expected):
            raise HTTPException(status_code=403, detail="Valid media access token required for the optional paid video provider.")
    if payload.aspect_ratio not in {"9:16", "16:9"}:
        raise HTTPException(status_code=400, detail="Aspect ratio 9:16 ya 16:9 hona chahiye.")
    if payload.resolution not in {"360p", "720p", "1080p", "4k"}:
        raise HTTPException(status_code=400, detail="Unsupported video resolution.")
    if payload.duration_seconds < 3 or payload.duration_seconds > 10:
        raise HTTPException(status_code=400, detail="Clip duration 3 se 10 seconds ke beech honi chahiye.")
    if payload.style not in {"cinematic", "2d-animation", "3d-animation", "documentary", "anime", "motion-graphics"}:
        raise HTTPException(status_code=400, detail="Unsupported video style.")
    try:
        return generate_video(payload.prompt, payload.aspect_ratio, payload.resolution,
                              payload.style, payload.reference_image_id, payload.duration_seconds)
    except VideoUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except VideoGenerationFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _reject_symlinked_media(path: Path, label: str) -> None:
    """Never serve a media path redirected outside its managed storage directory."""
    if path.is_symlink():
        raise HTTPException(status_code=404, detail=f"{label} not found")




@app.get("/api/flow/auto-import/status")
def google_flow_auto_import_status():
    """Report whether Android Downloads auto-import is running."""
    return flow_auto_import_status()


@app.post("/api/flow/import")
async def import_google_flow_clip(request: Request, filename: str = Query(default="flow-clip.mp4")):
    """Import one downloaded Google Flow MP4 into the managed AI-video library."""
    safe_name = Path(filename).name
    if Path(safe_name).suffix.lower() != ".mp4" or safe_name in {"", ".", ".."}:
        raise HTTPException(status_code=400, detail="Google Flow se .mp4 video file select karein.")
    max_bytes = 512 * 1024 * 1024
    declared = request.headers.get("content-length")
    if declared:
        try:
            if int(declared) <= 0:
                raise HTTPException(status_code=400, detail="Empty MP4 upload.")
            if int(declared) > max_bytes:
                raise HTTPException(status_code=413, detail="MP4 file 512 MB se chhoti honi chahiye.")
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid upload size.") from None
    import uuid
    AI_VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    video_id = uuid.uuid4().hex
    temporary = AI_VIDEO_DIR / (video_id + ".upload")
    final_path = AI_VIDEO_DIR / (video_id + ".mp4")
    total = 0
    try:
        with temporary.open("xb") as output:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=413, detail="MP4 file 512 MB se chhoti honi chahiye.")
                output.write(chunk)
        if total <= 0:
            raise HTTPException(status_code=400, detail="Empty MP4 upload.")
        metadata = verify_publishable_mp4(temporary)
        temporary.replace(final_path)
    except HTTPException:
        raise
    except RendererUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except RenderFailed as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except OSError:
        raise HTTPException(status_code=500, detail="MP4 ko SINTU storage mein save nahi kar saka.") from None
    finally:
        temporary.unlink(missing_ok=True)
    return {"video_id": video_id, "filename": safe_name, "url": "/api/ai-videos/" + video_id,
            "imported": True, **metadata}


@app.get("/api/ai-videos/{video_id}")
def get_ai_video(video_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", video_id):
        raise HTTPException(status_code=400, detail="Invalid AI video ID")
    path = AI_VIDEO_DIR / f"{video_id}.mp4"
    _reject_symlinked_media(path, "AI video")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="AI video not found")
    return FileResponse(path, media_type="video/mp4", filename=f"sintu-ai-{video_id}.mp4")


@app.get("/api/videos/{video_id}")
def get_video(video_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", video_id):
        raise HTTPException(status_code=400, detail="Invalid video ID")
    path = OUTPUT_DIR / f"{video_id}.mp4"
    _reject_symlinked_media(path, "Video")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Video not found")
    return FileResponse(path, media_type="video/mp4", filename=f"sintu-{video_id}.mp4")


@app.get("/api/images/capabilities")
def image_capabilities():
    status = image_status()
    status["production_enabled"] = production_actions_allowed()
    return status


@app.post("/api/images")
def create_image(payload: ImageInput, media_token: str = Header(default="", alias="X-Media-Token")):
    if not production_actions_allowed():
        raise HTTPException(status_code=503, detail="Production is paused by the SINTU safety gate.")
    import hmac, os
    status = image_status()
    if (not status.get("local_available")
            and status.get("enabled_by_admin")
            and status.get("provider_configured")):
        expected = os.getenv("MEDIA_GENERATION_TOKEN", "")
        if not expected or not hmac.compare_digest(media_token, expected):
            raise HTTPException(status_code=403, detail="Valid media access token required for the optional paid image provider.")
    try:
        return generate_image(
            payload.prompt, payload.kind, payload.aspect,
            reference_image_id=payload.reference_image_id,
        )
    except ImageUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except ImageGenerationFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/images/{image_id}")
def get_image(image_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", image_id):
        raise HTTPException(status_code=400, detail="Invalid image ID")
    path = IMAGE_DIR / f"{image_id}.jpg"
    _reject_symlinked_media(path, "Image")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Image not found")
    return FileResponse(path, media_type="image/jpeg", filename=f"sintu-image-{image_id}.jpg")


@app.get("/api/voice/capabilities")
def voice_capabilities():
    return voice_status()


@app.post("/api/voice")
def create_voiceover(payload: VoiceInput, media_token: str = Header(default="", alias="X-Media-Token")):
    import hmac, os
    status = voice_status()
    if (not status.get("local_available")
            and status.get("enabled_by_admin")
            and status.get("provider_configured")):
        expected = os.getenv("MEDIA_GENERATION_TOKEN", "")
        if not expected or not hmac.compare_digest(media_token, expected):
            raise HTTPException(status_code=403, detail="Valid media access token required for the optional paid voice provider.")
    try:
        return generate_voiceover(payload.text, payload.voice)
    except VoiceUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except VoiceGenerationFailed as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/audio/{audio_id}")
def get_audio(audio_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", audio_id):
        raise HTTPException(status_code=400, detail="Invalid audio ID")
    path = AUDIO_DIR / f"{audio_id}.mp3"
    _reject_symlinked_media(path, "Audio")
    media_type, filename = "audio/mpeg", f"sintu-voice-{audio_id}.mp3"
    if not path.is_file():
        path = AUDIO_DIR / f"{audio_id}.wav"
        _reject_symlinked_media(path, "Audio")
        media_type, filename = "audio/wav", f"sintu-voice-{audio_id}.wav"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Audio not found")
    return FileResponse(path, media_type=media_type, filename=filename)


def _srt_time(seconds: int) -> str:
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},000"


@app.post("/api/subtitles")
def create_subtitles(payload: SubtitleInput):
    scenes = [scene.strip() for scene in payload.scenes]
    if any(not scene or len(scene) > 1000 for scene in scenes):
        raise HTTPException(status_code=400, detail="Each subtitle scene must contain 1 to 1000 characters.")
    chunks = []
    for index, scene in enumerate(scenes):
        start = index * payload.seconds_per_scene
        end = start + payload.seconds_per_scene
        chunks.append(f"{index + 1}\n{_srt_time(start)} --> {_srt_time(end)}\n{scene}")
    content = "\n\n".join(chunks) + "\n"
    return StreamingResponse(
        io.BytesIO(content.encode("utf-8")),
        media_type="application/x-subrip; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sintu-subtitles.srt"'},
    )


@app.get("/api/production-factory/health")
def production_factory_health(request: Request):
    """Probe configured model/media engines and return a secret-free Owner dashboard snapshot."""
    _production_project_owner(request)
    brain = provider_status()
    image = image_status()
    voice = voice_status()
    music = music_status()
    video = video_status()

    local = brain.get("local") or {}
    remote = {
        key: {"configured": bool((brain.get(key) or {}).get("configured")),
              "model": (brain.get(key) or {}).get("model")}
        for key in ("openai", "gemini", "deepseek", "claude")
    }
    engines = {
        "image": {
            "available": bool(image.get("available")),
            "local_available": bool(image.get("local_available")),
            "engine": image.get("local_engine"),
            "comfyui_available": bool(image.get("comfyui_available")),
            "workflow_configured": bool(image.get("local_workflow_configured")),
        },
        "voice": {
            "available": bool(voice.get("available")),
            "local_available": bool(voice.get("local_available")),
            "engine": voice.get("local_engine"),
            "model_configured": bool(voice.get("local_model_configured")),
        },
        "music": {
            "available": bool(music.get("available")),
            "local_available": bool(music.get("local_available")),
            "engine": music.get("local_engine"),
        },
        "video": {
            "available": bool(video.get("available")),
            "local_available": bool(video.get("local_available")),
            "engine": video.get("local_engine"),
            "workflow_configured": bool(video.get("local_workflow_configured")),
        },
    }
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "master_brain": {
            "selected": brain.get("selected"),
            "local": {
                "configured": bool(local.get("configured")),
                "service_running": bool(local.get("service_running")),
                "model_available": bool(local.get("model_available")),
                "backend": local.get("backend"),
                "model": local.get("model"),
            },
            "optional_remote_providers": remote,
            "paid_upgrades_allowed": bool(brain.get("paid_upgrades_allowed")),
        },
        "engines": engines,
        "background_worker": production_factory_supervisor.status(),
        "media_worker": production_media_worker.status(),
        "policy": {"free_first": True, "paid_auto_activation": False, "publishing_enabled": False},
        "notice": "Configured means credentials/settings exist; it does not prove a successful external API call. Local engine checks reflect the current host only.",
    }


@app.get("/api/production-factory/providers")
def production_factory_providers():
    """Return sanitized capability/provider catalogue; never exposes secrets."""
    return {"summary": provider_summary(), "providers": list_providers()}


class ProductionFactoryPlanInput(BaseModel):
    topic: str = Field(min_length=1, max_length=5000)
    format_id: str = Field(min_length=1, max_length=80)


@app.post("/api/production-factory/plan")
def production_factory_plan(payload: ProductionFactoryPlanInput):
    """Build a free-first end-to-end plan without starting workers or external actions."""
    valid_formats = {item["id"] for item in production_catalog()["formats"]}
    if payload.format_id not in valid_formats:
        raise HTTPException(status_code=400, detail="Unknown production format.")
    try:
        return build_pipeline_plan(payload.topic, payload.format_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


@app.get("/api/status")
def status():
    with db() as conn:
        count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        completed = conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'Completed'").fetchone()[0]
    providers = provider_status()
    configured = providers["local"]["configured"]
    return {
        "agents_total": len(list_agents()),
        "agents_implemented": 0,
        "specialist_roles": scope_summary()["specialist_count"],
        "independent_checker_roles": scope_summary()["independent_checker_count"],
        "video_formats": scope_summary()["video_format_count"],
        "studio_modules": scope_summary()["studio_module_count"],
        "paid_upgrades_allowed": paid_upgrades_allowed(),
        "roles_routed": orchestration_summary()["roles_routed"],
        "orchestration_mode": orchestration_summary()["execution_mode"],
        "workflows_available": len(WORKFLOW_GUIDES),
        "tasks_saved": count,
        "tasks_completed": completed,
        "ai_provider_configured": configured,
        "video_generation": "Not configured",
        "publishing": "Not configured",
    }


class ProductionRunInput(BaseModel):
    format_id: str = Field(min_length=1, max_length=80)
    topic: str = Field(min_length=1, max_length=5000)
    research_evidence: dict | None = None


@app.post("/api/production/runs")
def start_production_run(payload: ProductionRunInput, background_tasks: BackgroundTasks, request: Request):
    owner = _production_project_owner(request)
    evidence_validation = None
    if payload.format_id in DOCUMENTARY_FORMAT_IDS:
        if not isinstance(payload.research_evidence, dict):
            raise HTTPException(
                status_code=422,
                detail="Documentary production requires a source-linked research_evidence package before any agent run starts.",
            )
        if str(payload.research_evidence.get("topic", "")).strip().casefold() != payload.topic.strip().casefold():
            raise HTTPException(status_code=422, detail="Research evidence topic must exactly match the production topic.")
        evidence_validation = validate_documentary_evidence_for_production(payload.research_evidence)
        if not evidence_validation["valid"]:
            raise HTTPException(status_code=422, detail={
                "message": "Documentary research evidence failed the structural production gate.",
                "validation": evidence_validation,
            })
        try:
            review_attestation = get_research_review_attestation(DB_PATH, evidence_validation["sha256"])
        except (OSError, ValueError, sqlite3.Error):
            raise HTTPException(status_code=503, detail="Owner research review attestation could not be verified; production was not started.") from None
        if not review_attestation:
            raise HTTPException(
                status_code=403,
                detail="Documentary production requires a persisted principal-Owner review attestation for this exact research package.",
            )
    try:
        run = create_production_run(payload.format_id, payload.topic, owner)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if evidence_validation is not None:
        try:
            save_research_evidence(DB_PATH, run["id"], owner, payload.research_evidence, evidence_validation)
        except (OSError, ValueError, sqlite3.Error):
            # Do not schedule the worker if its evidence ledger was not durably persisted.
            raise HTTPException(status_code=503, detail="Research evidence could not be persisted; production worker was not started.") from None
    background_tasks.add_task(execute_production_run, run["id"], owner)
    return {
        "run_id": run["id"], "status": run["status"],
        "detail": "Format-specific builder/checker production run queued.",
        "research_evidence": ({
            "status": "STRUCTURAL_TRACEABILITY_VALIDATED",
            "source_count": evidence_validation["source_count"],
            "claim_count": evidence_validation["claim_count"],
            "human_fact_check_required": True,
            "acceptance_boundary": evidence_validation["acceptance_boundary"],
        } if evidence_validation is not None else None),
    }


@app.post("/api/production-factory/runs")
def start_production_factory_run(
    payload: ProductionRunInput,
    background_tasks: BackgroundTasks,
    request: Request,
):
    """Start the existing persistent specialist/checker pipeline through the factory API."""
    plan = build_pipeline_plan(payload.topic, payload.format_id)
    started = start_production_run(payload, background_tasks, request)
    return {
        **started,
        "factory": {
            "pipeline_version": plan["pipeline_version"],
            "execution_started": True,
            "publishing_enabled": False,
            "free_first": True,
            "paid_auto_activation": False,
            "stages": plan["stages"],
            "next_gate": "Owner review before any external publishing action",
        },
    }


@app.post("/api/production/runs/{run_id}/cancel")
def cancel_production_run_endpoint(run_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    run = cancel_production_run(run_id, owner)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    return {
        "run_id": run_id,
        "status": run["status"],
        "cancel_requested": bool(run.get("cancel_requested")),
        "partial_outputs_preserved": True,
        "detail": (
            "Cancellation is complete." if run["status"] == "cancelled"
            else "Cancellation is pending the active model call reaching a safe checkpoint."
            if run["status"] == "cancelling"
            else "Run is already terminal; no outputs were changed."
        ),
    }


@app.get("/api/production/runs/{run_id}/events")
def production_run_events(run_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    events = list_production_run_events(run_id, owner)
    if events is None:
        raise HTTPException(status_code=404, detail="Production run not found.")
    return {"run_id": run_id, "events": events}


@app.get("/api/production/runs/{run_id}/youtube-analytics")
def production_run_youtube_analytics_history(run_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    snapshots = list_youtube_analytics_snapshots(run_id, owner)
    if snapshots is None:
        raise HTTPException(status_code=404, detail="Production run not found.")
    return {"run_id": run_id, "snapshots": snapshots, "count": len(snapshots)}


@app.post("/api/production/runs/{run_id}/youtube-analytics/sync")
def sync_production_run_youtube_analytics(
    run_id: str,
    request: Request,
    start_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    end_date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    run = get_production_run(run_id, owner)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    if run.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Production run must be completed before analytics sync.")
    try:
        start_value = datetime.strptime(start_date, "%Y-%m-%d").date()
        end_value = datetime.strptime(end_date, "%Y-%m-%d").date()
    except ValueError:
        raise HTTPException(status_code=422, detail="Analytics dates must use YYYY-MM-DD.") from None
    if end_value < start_value or (end_value - start_value).days > 364:
        raise HTTPException(status_code=422, detail="Analytics range must be ordered and no longer than 365 days.")
    with db() as conn:
        upload = conn.execute(
            """SELECT video_id,channel_id,status,youtube_video_id FROM youtube_uploads
               WHERE production_run_id=? ORDER BY updated_at DESC LIMIT 1""",
            (run_id,),
        ).fetchone()
    if not upload or upload["status"] != "COMPLETED" or not upload["youtube_video_id"]:
        raise HTTPException(status_code=409, detail="A completed YouTube upload linked to this production run is required.")
    connection = _youtube_connection()
    if not connection or upload["channel_id"] != connection.get("channel_id"):
        raise HTTPException(status_code=409, detail="Reconnect the same YouTube channel that owns this production upload before syncing analytics.")
    if not validate_publishable_render_binding(run, upload["video_id"]):
        raise HTTPException(status_code=409, detail="The linked upload does not match this run's verified render and package.")
    video_id = str(upload["youtube_video_id"])
    headers = {"Authorization": "Bearer " + _youtube_access_token()}
    params = {
        "ids": "channel==MINE", "startDate": start_value.isoformat(),
        "endDate": end_value.isoformat(),
        "metrics": "views,estimatedMinutesWatched,averageViewDuration,subscribersGained,subscribersLost",
        "filters": "video==" + video_id,
    }
    url = "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode(params)
    try:
        _, _, body = _youtube_request(url, headers=headers)
        report = json.loads(body.decode("utf-8"))
        names = [column.get("name", "") for column in report.get("columnHeaders", [])]
        rows = report.get("rows") or []
        if not rows:
            raise HTTPException(status_code=409, detail="YouTube Analytics has no reported data for this video and date range yet.")
        metrics = dict(zip(names, rows[0]))
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise HTTPException(status_code=502, detail="YouTube per-video Analytics response was invalid.") from None
    # Revenue is optional: non-monetized channels or missing monetary scope must not block view metrics.
    revenue_params = {
        "ids": "channel==MINE", "startDate": start_value.isoformat(),
        "endDate": end_value.isoformat(),
        "metrics": "estimatedRevenue,estimatedAdRevenue,estimatedRedPartnerRevenue,grossRevenue,adImpressions,playbackBasedCpm",
        "filters": "video==" + video_id, "currency": "INR",
    }
    revenue_url = "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode(revenue_params)
    try:
        _, _, revenue_body = _youtube_request(revenue_url, headers=headers)
        revenue_report = json.loads(revenue_body.decode("utf-8"))
        revenue_names = [column.get("name", "") for column in revenue_report.get("columnHeaders", [])]
        revenue_rows = revenue_report.get("rows") or []
        if revenue_rows:
            metrics.update(dict(zip(revenue_names, revenue_rows[0])))
    except (HTTPException, ValueError, KeyError, TypeError, UnicodeDecodeError):
        pass
    try:
        snapshot = record_youtube_analytics_snapshot(
            run_id, owner, video_id, start_value.isoformat(), end_value.isoformat(), metrics,
        )
        analytics_evidence = json.dumps({
            "source": "YouTube Analytics API",
            "youtube_video_id": video_id,
            "date_range": [start_value.isoformat(), end_value.isoformat()],
            "metrics": snapshot["metrics"],
            "captured_at": snapshot["captured_at"],
        }, ensure_ascii=False, sort_keys=True)
        analytics_run = complete_owner_evidence_stage(run_id, owner, "analytics_earnings", analytics_evidence)
    except LookupError:
        raise HTTPException(status_code=404, detail="Production run not found.") from None
    except PermissionError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    # Create a minimal evidence-based retrospective only after two non-overlapping
    # reporting windows exist for this exact published video. A single snapshot is
    # a baseline, not a trend and must not be mislabeled as a learning result.
    learning_report = None
    snapshots = list_youtube_analytics_snapshots(run_id, owner) or []
    same_video = [item for item in snapshots if item.get("youtube_video_id") == video_id]
    same_video.sort(key=lambda item: (item.get("end_date", ""), item.get("start_date", "")), reverse=True)
    current_window = next((item for item in same_video
                           if item.get("start_date") == start_value.isoformat()
                           and item.get("end_date") == end_value.isoformat()), None)
    prior_window = next((item for item in same_video
                         if item is not current_window and item.get("end_date", "") < start_value.isoformat()), None)
    if current_window and prior_window:
        current_metrics = current_window.get("metrics") or {}
        prior_metrics = prior_window.get("metrics") or {}
        comparisons = {}
        for metric in ("views", "estimatedMinutesWatched", "subscribersGained", "subscribersLost", "estimatedRevenue"):
            if metric in current_metrics and metric in prior_metrics:
                before = float(prior_metrics[metric])
                after = float(current_metrics[metric])
                comparisons[metric] = {
                    "previous": before, "current": after, "absolute_change": after - before,
                    "percent_change": ((after - before) / before * 100.0) if before else None,
                }
        learning_report = {
            "type": "two-window descriptive retrospective",
            "source": "YouTube Analytics API",
            "youtube_video_id": video_id,
            "previous_period": [prior_window["start_date"], prior_window["end_date"]],
            "current_period": [current_window["start_date"], current_window["end_date"]],
            "comparisons": comparisons,
            "limitations": [
                "Descriptive comparison only; it does not prove causation.",
                "No optimization is applied automatically from two reporting windows.",
                "Revenue is omitted unless YouTube returns it in both windows.",
            ],
        }
        try:
            complete_owner_evidence_stage(
                run_id, owner, "learning", json.dumps(learning_report, ensure_ascii=False, sort_keys=True),
            )
        except (ValueError, PermissionError):
            learning_report["pipeline_stage_status"] = "awaiting_prior_pipeline_gates"
    return {
        "run_id": run_id, "youtube_video_id": video_id, "snapshot": snapshot,
        "source": "YouTube Analytics API",
        "pipeline_analytics_stage": (
            "completed" if any(
                item.get("stage_id") == "analytics_earnings" and item.get("status") == "completed"
                for item in (analytics_run or {}).get("pipeline_stages", [])
            ) else "pending_evidence_reconciliation"
        ),
        "learning_report": learning_report,
        "note": "Official analytics evidence is stored. A descriptive learning checkpoint is completed only when two non-overlapping windows exist for this video.",
    }


class ResearchDiscoveryInput(BaseModel):
    topic: str = Field(min_length=1, max_length=1000)
    language: str = Field(default="en", min_length=2, max_length=3)
    max_results_per_provider: int = Field(default=5, ge=1, le=5)


@app.post("/api/production/research/discover")
def discover_production_research(payload: ResearchDiscoveryInput, request: Request):
    """Find bounded public research candidates; never mark them fact-checked."""
    _production_project_owner(request)
    try:
        result = discover_research_sources(
            payload.topic,
            language=payload.language,
            max_results_per_provider=payload.max_results_per_provider,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    if not result["sources"]:
        raise HTTPException(status_code=503, detail={
            "message": "No research candidates were returned; documentary production remains blocked.",
            "provider_results": result["provider_results"],
            "provider_errors": result["provider_errors"],
            "acceptance_boundary": result["acceptance_boundary"],
        })
    return result


class ResearchDraftInput(BaseModel):
    topic: str = Field(min_length=1, max_length=1000)
    claims: list[str] = Field(min_length=1, max_length=100)
    language: str = Field(default="en", min_length=2, max_length=3)
    max_results_per_provider: int = Field(default=5, ge=1, le=5)


@app.post("/api/production/research/draft")
def create_production_research_draft(payload: ResearchDraftInput, request: Request):
    """Return an editable source/claim ledger; claims stay unverified."""
    _production_project_owner(request)
    try:
        discovery = discover_research_sources(
            payload.topic,
            language=payload.language,
            max_results_per_provider=payload.max_results_per_provider,
        )
        if not discovery["sources"]:
            raise HTTPException(status_code=503, detail={
                "message": "No research candidates were returned; documentary production remains blocked.",
                "provider_results": discovery["provider_results"],
                "provider_errors": discovery["provider_errors"],
            })
        return build_research_draft(discovery, payload.claims)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


class ResearchReviewInput(BaseModel):
    package: dict
    reviewer_attestation: bool = False
    reviewer_notes: str = Field(min_length=20, max_length=4000)


@app.post("/api/production/research/review")
def review_production_research(payload: ResearchReviewInput, request: Request):
    """Run the documentary evidence gate after an explicit human review attestation."""
    owner = _require_principal_ai_owner(request)
    if payload.reviewer_attestation is not True:
        raise HTTPException(
            status_code=403,
            detail="A human reviewer must inspect the source material and explicitly attest before this review gate can pass.",
        )
    if not payload.reviewer_notes.strip():
        raise HTTPException(status_code=422, detail="Reviewer notes are required.")
    validation = validate_documentary_evidence_for_production(payload.package)
    attestation = None
    if validation["valid"]:
        try:
            attestation = save_research_review_attestation(
                DB_PATH, payload.package, owner, payload.reviewer_notes, validation
            )
        except (OSError, ValueError, sqlite3.Error):
            raise HTTPException(status_code=503, detail="Owner research review attestation could not be persisted.") from None
    return {
        "reviewer": owner,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "reviewer_notes": payload.reviewer_notes.strip(),
        "validation": validation,
        "production_gate_passed": validation["valid"] is True,
        "attestation_persisted": bool(attestation),
        "attestation": attestation,
        "gate_type": "STRUCTURAL_TRACEABILITY_WITH_HUMAN_ATTESTATION",
        "acceptance_boundary": (
            "Human attestation and structural traceability only. This endpoint does not "
            "independently authenticate publishers, prove source independence, or determine "
            "whether a cited source actually supports its claim. A reviewer must inspect the "
            "original source material before attesting."
        ),
        "next_action": (
            "Submit this exact package as research_evidence to the production run endpoint."
            if validation["valid"] else
            "Resolve every validation error and review the original sources before retrying."
        ),
    }


@app.get("/api/production/runs/{run_id}/research-evidence")
def production_run_research_evidence(run_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    if not get_production_run(run_id, owner):
        raise HTTPException(status_code=404, detail="Production run not found.")
    try:
        record = get_research_evidence(DB_PATH, run_id, owner)
    except ValueError:
        raise HTTPException(status_code=409, detail="Stored research evidence failed its integrity check.") from None
    if not record:
        raise HTTPException(status_code=404, detail="Research evidence package not found.")
    return record


class ProductionRenderInput(RenderInput):
    format_id: str = Field(min_length=1, max_length=80)


class ProductionMediaInput(BaseModel):
    # Empty means use the approved AI Video Generator / storyboard deliverable.
    scene_prompts: list[str] = Field(default_factory=list, max_length=25)
    # Optional owner-authored camera direction for each scene; blank entries use the cinematic default.
    camera_directions: list[str] = Field(default_factory=list, max_length=25)
    camera_direction: str | None = Field(default=None, max_length=300)
    # Optional outgoing transition for each scene: cut or fade.
    scene_transitions: list[str] = Field(default_factory=list, max_length=25)
    narration: str | None = Field(default=None, max_length=4000)
    voice: str = Field(default="male", pattern=r"^(male|female)$")
    subtitles: list[str] = Field(default_factory=list, max_length=25)
    burn_subtitles: bool = True
    sound_effects_enabled: bool = True
    sound_effects_volume: float = Field(default=0.18, ge=0, le=1)
    seconds_per_scene: int = Field(default=4, ge=2, le=12)
    resolution: str | None = Field(default=None, max_length=12)
    fps: int = Field(default=30, ge=24, le=60)
    quality: str = Field(default="high", max_length=12)


def _subtitle_lines_from_narration(narration: str, scene_count: int) -> list[str]:
    """Split approved Hindi narration into ordered, scene-aligned subtitle lines."""
    import re
    sentences = [part.strip() for part in re.split(r"(?<=[।!?])\s+|\n+", narration) if part.strip()]
    if not sentences:
        sentences = [narration.strip()] if narration.strip() else []
    buckets = [[] for _ in range(scene_count)]
    total = max(1, sum(len(sentence) for sentence in sentences))
    cursor = 0
    for sentence in sentences:
        midpoint = cursor + len(sentence) / 2
        index = min(scene_count - 1, int(midpoint / total * scene_count))
        buckets[index].append(sentence)
        cursor += len(sentence)
    result = [" ".join(bucket).strip() for bucket in buckets]
    if any(len(line) > 1000 for line in result):
        raise ValueError("Auto subtitles bahut lambe hain. Narration ko chhote scenes mein baantein ya custom subtitle lines dein.")
    return result


def _character_continuity_text(deliverables: dict) -> str:
    """Return the approved character-bible text without inventing character traits."""
    if not isinstance(deliverables, dict):
        return ""
    preferred = ("character bible", "character identity", "character continuity", "visual bible")
    candidates = [
        (str(key).lower(), value.strip())
        for key, value in deliverables.items()
        if isinstance(value, str) and value.strip()
        and any(marker in str(key).lower() for marker in preferred)
    ]
    if not candidates:
        return ""
    candidates.sort(key=lambda item: next(
        (index for index, marker in enumerate(preferred) if marker in item[0]),
        len(preferred),
    ))
    # Bound prompt expansion; the complete source deliverable remains untouched.
    return candidates[0][1][:1100]


_CAMERA_MOVEMENTS = (
    "wide establishing shot with a slow controlled dolly-in",
    "medium shot with smooth lateral tracking",
    "close-up with a gentle cinematic push-in",
    "over-the-shoulder composition with a subtle arc move",
    "low-angle tracking shot with restrained forward movement",
    "high-angle reveal with a slow crane-down movement",
    "profile composition with a smooth side-to-side track",
    "wide environmental shot with a slow stable pan",
)


def _build_continuity_scene_prompts(
    scene_prompts: list[str], character_bible: str,
    camera_directions: list[str] | None = None,
    global_camera_direction: str | None = None,
) -> list[str]:
    """Apply one shared character identity anchor and per-scene camera grammar."""
    result = []
    for index, prompt in enumerate(scene_prompts):
        source = prompt.strip()
        # Respect an explicitly authored camera instruction; otherwise use a
        # restrained, deterministic shot progression rather than random motion.
        has_camera = bool(re.search(
            r"\b(camera|shot|dolly|tracking|pan(?:ning)?|tilt|crane|orbit|push[- ]?in|pull[- ]?out)\b",
            source, re.I,
        ))
        requested_camera = (
            camera_directions[index].strip()
            if isinstance(camera_directions, list) and index < len(camera_directions)
            and isinstance(camera_directions[index], str) else ""
        )
        camera = (
            requested_camera or (global_camera_direction.strip() if isinstance(global_camera_direction, str) else "")
            or ("" if has_camera else _CAMERA_MOVEMENTS[index % len(_CAMERA_MOVEMENTS)])
        )
        identity = (
            "CHARACTER CONTINUITY LOCK: " + character_bible.replace("\n", " ").strip()
            if character_bible else
            "CHARACTER CONTINUITY: Keep any recurring subject's appearance, age presentation, face, hair, clothing, accessories and proportions identical to the established scene reference. Do not redesign recurring characters."
        )
        additions = [identity]
        if camera:
            additions.append("CINEMATIC CAMERA DIRECTION: " + camera + ". Keep movement smooth, motivated and physically coherent.")
        suffix = " ".join(additions)
        budget = max(1, 2990 - len(suffix))
        result.append(source[:budget].rstrip() + " " + suffix)
    return result

def _scene_prompts_from_deliverables(deliverables: dict) -> list[str]:
    """Extract clean, numbered visual prompts from an approved storyboard deliverable."""
    if not isinstance(deliverables, dict):
        return []
    preferred = ("ai video generator", "storyboard", "scene planner",
                 "filmmaking director", "visual")
    candidates = sorted(
        ((str(key).lower(), value) for key, value in deliverables.items()
         if isinstance(value, str) and value.strip()),
        key=lambda item: next((i for i, marker in enumerate(preferred)
                               if marker in item[0]), len(preferred)),
    )
    for _key, value in candidates:
        lines = value.replace("```", "").splitlines()
        active = False
        prompts = []
        for raw in lines:
            line = raw.strip().strip("`")
            if not line:
                continue
            if re.match(r"^(?:#{1,6}\s*)?(?:scene\s+prompts|visual\s+prompts|storyboard\s+prompts)\s*:?", line, re.I):
                active = True
                continue
            match = re.match(r"^(?:[-*•]\s*)?(?:(?:scene|shot|prompt)\s*)?\d{1,2}[.)}:：\-–]\s*(.+)$", line, re.I)
            if active and match:
                prompt = match.group(1).strip()
                if len(prompt) >= 12:
                    prompts.append(prompt[:3000])
                    if len(prompts) == 25:
                        return prompts
            elif active and prompts and re.match(r"^(?:notes?|camera|style|aspect|duration)\s*:", line, re.I):
                continue
            elif active and prompts and len(line) >= 20:
                prompts[-1] = (prompts[-1] + " " + line)[:3000]
            elif not active and match:
                prompt = match.group(1).strip()
                if len(prompt) >= 12:
                    prompts.append(prompt[:3000])
                    if len(prompts) == 25:
                        return prompts
        if prompts:
            return prompts
    return []


def _approve_owner_review_for_media(run_id: str, owner: str, run: dict) -> None:
    """Record the authenticated Owner's explicit approval before a local render action."""
    owner_review = next(
        (stage for stage in run.get("pipeline_stages", []) if stage.get("stage_id") == "owner_review"),
        None,
    )
    if not owner_review or owner_review.get("status") in {"blocked", "paused", "running", "skipped"}:
        raise HTTPException(status_code=409, detail="Owner Review is blocked or unavailable; resolve its blockers before media generation.")
    if owner_review.get("status") == "pending":
        try:
            transition_pipeline_stage(
                run_id, "owner_review", "awaiting_owner", owner_username=owner,
                issues=["Authenticated Owner initiated a local media action."],
            )
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
        owner_review["status"] = "awaiting_owner"
    if owner_review.get("status") == "awaiting_owner":
        try:
            transition_pipeline_stage(
                run_id, "owner_review", "completed", owner_username=owner,
                evidence="Authenticated Owner explicitly initiated local media generation.",
                owner_approved=True,
            )
        except (ValueError, PermissionError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from None
    elif owner_review.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Owner Review must be explicitly approved before media generation.")


def _documentary_scene_count_error(format_id: str, scene_prompts: list[str]) -> str | None:
    """Keep documentary production aligned with the 15-scene acceptance specification."""
    if format_id in DOCUMENTARY_FORMAT_IDS and len(scene_prompts) != 15:
        return f"Documentary production requires exactly 15 distinct scene prompts; received {len(scene_prompts)}."
    if format_id in DOCUMENTARY_FORMAT_IDS:
        normalized = [prompt.strip().casefold() for prompt in scene_prompts]
        if len(set(normalized)) != 15:
            return "Documentary production requires 15 unique scene prompts; duplicate prompts were detected."
    return None


def _cinematic_image_requirement_error(image_health: dict) -> str | None:
    """Require real local generative-AI scene images; procedural art is not cinematic AI."""
    if image_health.get("ai_available") is True:
        return None
    diagnostics = image_health.get("local_diagnostics") or {}
    reason = diagnostics.get("reason") or "Configure and validate the local ComfyUI image workflow."
    return (
        "AI cinematic production requires real local ComfyUI generative-AI images for every scene; "
        "procedural illustrations are not accepted as AI images. " + str(reason)
    )


def _documentary_image_requirement_error(image_health: dict) -> str | None:
    """Reject procedural and stock fallbacks for documentary scene artwork."""
    if image_health.get("ai_available"):
        return None
    diagnostics = image_health.get("local_diagnostics") or {}
    reason = diagnostics.get("reason") or "Configure the local ComfyUI SDXL workflow."
    return (
        "Documentary production requires real local ComfyUI AI images for every scene; "
        "procedural artwork is not accepted as AI. " + str(reason)
    )


def _cinematic_video_requirement_error(video_health: dict) -> str | None:
    """Require real local image-to-video inference instead of silently exporting a still-image slideshow."""
    if video_health.get("local_image_to_video_available") is True:
        return None
    diagnostics = video_health.get("local_image_to_video_diagnostics") or {}
    reason = diagnostics.get("reason") or "Configure and validate a local ComfyUI image-to-video workflow."
    return (
        "AI cinematic video production requires real local image-to-video motion for every scene; "
        "still-image camera pans and slideshow output are not accepted as AI video. " + str(reason)
    )


def _documentary_video_requirement_error(video_health: dict) -> str | None:
    """Require real local image-to-video inference for documentary motion; never downgrade to a slideshow."""
    error = _cinematic_video_requirement_error(video_health)
    if error is None:
        return None
    diagnostics = video_health.get("local_image_to_video_diagnostics") or {}
    reason = diagnostics.get("reason") or "Configure and validate a local ComfyUI image-to-video workflow."
    return (
        "Documentary production requires real local AI image-to-video motion for every scene; "
        "still-image camera pans and procedural slideshow output are not accepted. " + str(reason)
    )

def _media_render_mode(
    scene_count: int,
    video_clip_count: int,
    *,
    procedural_animation: bool,
) -> str:
    """Prefer complete AI image-to-video clips over procedural animation backplates."""
    if (
        isinstance(scene_count, int) and not isinstance(scene_count, bool) and scene_count > 0
        and isinstance(video_clip_count, int) and not isinstance(video_clip_count, bool)
        and video_clip_count == scene_count
    ):
        return "local_ai_image_to_video"
    if procedural_animation:
        return "scene_aware_procedural_2d_animation"
    return "still_image_camera_motion"


def _media_generation_disclosure(
    scene_image_providers: list[str],
    video_clip_providers: list[str],
    scene_count: int,
    *,
    procedural_animation: bool = False,
) -> dict:
    """Describe actual per-scene providers; never infer AI cinematic output from an MP4."""
    image_ai_complete = (
        isinstance(scene_count, int) and not isinstance(scene_count, bool) and scene_count > 0
        and len(scene_image_providers) == scene_count
        and all(provider == "ComfyUI (local AI)" for provider in scene_image_providers)
    )
    image_to_video_complete = (
        isinstance(scene_count, int) and not isinstance(scene_count, bool) and scene_count > 0
        and len(video_clip_providers) == scene_count
        and all(provider == "ComfyUI (local)" for provider in video_clip_providers)
    )
    return {
        "scene_image_mode": (
            "local_comfyui_generative_ai" if image_ai_complete
            else "procedural_or_retrieved_or_mixed" if scene_image_providers
            else "not_generated"
        ),
        "motion_generation_mode": (
            "local_comfyui_image_to_video" if image_to_video_complete
            else "scene_aware_procedural_2d_animation" if procedural_animation
            else "ffmpeg_still_image_camera_motion"
        ),
        "ai_cinematic_video_claim_allowed": bool(image_ai_complete and image_to_video_complete),
    }


def _required_ai_media_acceptance_error(
    scene_count: int,
    scene_image_providers: list[str],
    video_clip_providers: list[str],
) -> str | None:
    """Require one genuine local-AI image and I2V clip for every required scene."""
    if not isinstance(scene_count, int) or isinstance(scene_count, bool) or scene_count <= 0:
        return "AI cinematic acceptance requires a positive scene count."
    if len(scene_image_providers) != scene_count:
        return f"AI cinematic acceptance requires {scene_count}/{scene_count} scene images."
    if any(provider != "ComfyUI (local AI)" for provider in scene_image_providers):
        return "Every cinematic scene image must come from local ComfyUI generative AI."
    if len(video_clip_providers) != scene_count:
        return f"AI image-to-video acceptance requires {scene_count}/{scene_count} motion clips."
    if any(provider != "ComfyUI (local)" for provider in video_clip_providers):
        return "Every scene motion clip must come from the local ComfyUI image-to-video engine."
    return None


def _required_image_to_video_duration_error(format_id: str, seconds_per_scene: int) -> str | None:
    """Reject scene durations unsupported by mandatory local AI motion engines."""
    requires_ai_motion = format_id in DOCUMENTARY_FORMAT_IDS or not uses_procedural_2d(format_id)
    if not requires_ai_motion:
        return None
    if (not isinstance(seconds_per_scene, int) or isinstance(seconds_per_scene, bool)
            or not 3 <= seconds_per_scene <= 10):
        return (
            "This production format requires local image-to-video motion; "
            "each scene must be 3–10 seconds. Choose a supported duration instead of "
            "silently falling back to still-image camera motion."
        )
    return None


def _documentary_voice_requirement_error(
    format_id: str, voice_health: dict, speaker: str = "male",
) -> str | None:
    """Require the exact selected local speaker; documentary narration must use Piper."""
    if speaker not in {"male", "female"}:
        return "Choose a supported Hindi narration speaker: male (Pratham) or female (Priyamvada)."
    voices = voice_health.get("local_voices") if isinstance(voice_health, dict) else None
    selected = voices.get(speaker) if isinstance(voices, dict) else None
    if not isinstance(selected, dict) or selected.get("available") is not True:
        name = "Priyamvada" if speaker == "female" else "Pratham"
        return (
            f"The selected Hindi speaker {name} is not installed or ready. "
            "Install that exact local Piper voice model; SINTU will not silently switch speakers."
        )
    if format_id in DOCUMENTARY_FORMAT_IDS and selected.get("engine") != "Piper TTS":
        return (
            "Documentary narration requires the selected natural Hindi Piper neural voice. "
            "eSpeak NG is only a synthetic fallback and is blocked for documentary production. "
            "Run scripts/setup_hindi_voice.sh, then restart SINTU."
        )
    return None


@app.post("/api/production/runs/{run_id}/produce-media")
def produce_approved_run_media(
    run_id: str,
    request: Request,
    payload: ProductionMediaInput = ProductionMediaInput(),
):
    """Queue Owner-approved local media production; rendering runs outside the HTTP request."""
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    run = get_production_run(run_id, owner)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    if run.get("status") != "completed" or not isinstance(run.get("result"), dict):
        raise HTTPException(status_code=409, detail="Production package must pass all builder/checker/reviewer gates first.")
    if any(stage.get("stage_id") == "package" and stage.get("status") == "completed"
           for stage in run.get("pipeline_stages", []) if isinstance(stage, dict)):
        raise HTTPException(status_code=409, detail="This production run already has a completed delivery package. Start a new run for a new media build.")
    try:
        payload_data = payload.model_dump()
    except AttributeError:
        payload_data = payload.dict()
    try:
        job = durable_render_queue.enqueue(
            owner,
            MEDIA_PROJECT_PREFIX + run_id,
            {"run_id": run_id, "media_input": payload_data},
            max_attempts=2,
            idempotency_key="production-media:" + run_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {
        "run_id": run_id,
        "queue_id": job["id"],
        "queue_status": job["status"],
        "status_url": f"/api/production/media-jobs/{job['id']}",
        "cancel_url": f"/api/production/media-jobs/{job['id']}/cancel",
        "detail": "Media job durably queued. The local worker will execute it after Owner approval and revalidate all evidence gates.",
        "published": False,
    }


@app.get("/api/production/media-jobs/{job_id}")
def production_media_job_status(job_id: str, request: Request):
    owner = _production_project_owner(request)
    job = durable_render_queue.get_item(owner, job_id)
    if not job or not str(job.get("project_id", "")).startswith(MEDIA_PROJECT_PREFIX):
        raise HTTPException(status_code=404, detail="Production media job not found.")
    return {
        "queue_id": job["id"],
        "run_id": (job.get("payload") or {}).get("run_id"),
        "status": job["status"],
        "attempts": job["attempts"],
        "max_attempts": job["max_attempts"],
        "last_error": job.get("last_error"),
        "progress": job.get("progress") or {},
        "progress_history": (job.get("progress") or {}).get("history", []),
        "result": job.get("result"),
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }


@app.get("/api/production/media-jobs")
def list_production_media_jobs(request: Request, limit: int = 50):
    """Owner-scoped queue feed for the mobile production dashboard."""
    owner = _production_project_owner(request)
    try:
        jobs = durable_render_queue.list_items(
            owner, project_id_prefix=MEDIA_PROJECT_PREFIX, limit=max(1, min(int(limit), 100))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {
        "worker": production_media_worker.status(),
        "jobs": [
            {
                "queue_id": job["id"],
                "run_id": (job.get("payload") or {}).get("run_id"),
                "status": job["status"],
                "attempts": job["attempts"],
                "max_attempts": job["max_attempts"],
                "last_error": job.get("last_error"),
                "progress": job.get("progress") or {},
                "progress_history": (job.get("progress") or {}).get("history", []),
                "current_phase": (job.get("progress") or {}).get("phase"),
                "current_detail": (job.get("progress") or {}).get("detail"),
                "created_at": job["created_at"],
                "updated_at": job["updated_at"],
                "cancel_requested": bool(job.get("cancel_requested")),
            }
            for job in jobs
        ],
    }


@app.post("/api/production/media-jobs/{job_id}/cancel")
def cancel_production_media_job(job_id: str, request: Request):
    owner = _production_project_owner(request)
    existing = durable_render_queue.get_item(owner, job_id)
    if not existing or not str(existing.get("project_id", "")).startswith(MEDIA_PROJECT_PREFIX):
        raise HTTPException(status_code=404, detail="Production media job not found.")
    job = durable_render_queue.request_cancel(owner, job_id)
    if not job:
        raise HTTPException(status_code=409, detail="Production media job changed before cancellation could be recorded.")
    return {"queue_id": job_id, "status": job["status"],
            "cancel_requested": bool(job.get("cancel_requested")),
            "detail": "Cancellation recorded; an active local render will unwind before its lease is released."}


def _produce_approved_run_media(
    run_id: str,
    owner: str,
    payload: ProductionMediaInput,
    progress_state: dict | None = None,
    progress_callback=None,
):
    """Execute a queued local media job after revalidating Owner/evidence gates."""
    progress_state = progress_state if isinstance(progress_state, dict) else {}

    last_render_percent = {"value": -1}

    def report_render_progress(percent: int) -> None:
        percent = max(0, min(100, int(percent)))
        if percent > last_render_percent["value"]:
            last_render_percent["value"] = percent
            report_progress(
                "render", f"FFmpeg render {percent}% complete.", render_percent=percent,
            )

    def report_progress(phase: str, detail: str, **extra) -> None:
        if progress_callback:
            progress_callback({
                "phase": phase,
                "detail": detail[:400],
                "updated_at": datetime.now(timezone.utc).isoformat(),
                **extra,
            })

    run = get_production_run(run_id, owner)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    if run.get("status") != "completed" or not isinstance(run.get("result"), dict):
        raise HTTPException(status_code=409, detail="Production package must pass all builder/checker/reviewer gates first.")
    stage_statuses = {
        stage.get("stage_id"): stage.get("status")
        for stage in run.get("pipeline_stages", [])
        if isinstance(stage, dict)
    }
    if stage_statuses.get("package") == "completed":
        raise HTTPException(status_code=409, detail="This production run already has a completed delivery package. Start a new run for a new media build.")
    # The AI Owner Agent recommendation cannot approve the human Owner gate.
    research_record = None
    if run.get("format_id") in DOCUMENTARY_FORMAT_IDS:
        try:
            research_record = get_research_evidence(DB_PATH, run_id, owner)
        except ValueError:
            raise HTTPException(status_code=409, detail="Documentary render is blocked: persisted research evidence integrity check failed.") from None
        if not research_record:
            raise HTTPException(status_code=409, detail="Documentary render is blocked: persisted source-linked research evidence is missing.")
        evidence_validation = validate_documentary_evidence_for_production(research_record["package"])
        if not evidence_validation["valid"] or evidence_validation["sha256"] != research_record["sha256"]:
            raise HTTPException(status_code=409, detail="Documentary render is blocked: research evidence failed integrity or structural validation.")
    try:
        profile = format_render_profile(run["format_id"])
    except KeyError:
        raise HTTPException(status_code=400, detail="Production format no longer exists.") from None
    if not profile["generic_export_available"]:
        raise HTTPException(status_code=501, detail=profile["limitations"][0])
    try:
        _approve_owner_review_for_media(run_id, owner, run)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    use_procedural_2d = uses_procedural_2d(run["format_id"])
    deliverables = run["result"].get("deliverables") or {}
    character_bible = _character_continuity_text(deliverables)
    scene_prompts = [item.strip() for item in payload.scene_prompts]
    if not scene_prompts:
        scene_prompts = _scene_prompts_from_deliverables(deliverables)
    if not scene_prompts:
        raise HTTPException(
            status_code=400,
            detail="Approved run mein scene prompts nahi mile. AI Video Generator ko numbered SCENE PROMPTS dene dein ya prompts manually add karein.",
        )
    scene_count_error = _documentary_scene_count_error(run.get("format_id", ""), scene_prompts)
    if scene_count_error:
        raise HTTPException(status_code=400, detail=scene_count_error)
    if any(not item or len(item) > 3000 for item in scene_prompts):
        raise HTTPException(status_code=400, detail="Each scene prompt must contain 1 to 3000 characters.")
    if payload.camera_direction is not None and len(payload.camera_direction) > 300:
        raise HTTPException(status_code=400, detail="Global camera direction must not exceed 300 characters.")
    if payload.camera_directions:
        if len(payload.camera_directions) != len(scene_prompts):
            raise HTTPException(status_code=400, detail="Camera directions must be empty or contain exactly one entry per scene.")
        if any(not isinstance(item, str) or len(item) > 300 for item in payload.camera_directions):
            raise HTTPException(status_code=400, detail="Each camera direction must be text no longer than 300 characters.")
    if payload.scene_transitions and (
        len(payload.scene_transitions) != len(scene_prompts)
        or any(value not in {"cut", "fade"} for value in payload.scene_transitions)
    ):
        raise HTTPException(status_code=400, detail="Scene transitions must contain exactly one cut/fade value per scene.")
    visual_scene_prompts = _build_continuity_scene_prompts(
        scene_prompts, character_bible, payload.camera_directions,
        payload.camera_direction,
    )
    visual_prompt_hashes = [
        hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        for prompt in visual_scene_prompts
    ]
    narration = (payload.narration or "").strip()
    if not narration:
        narration = next((value for key, value in deliverables.items()
                          if "script" in key.lower() and isinstance(value, str) and value.strip()), "")
    if not narration:
        raise HTTPException(status_code=400, detail="Hindi narration is required; add narration or a Script Writer deliverable.")
    if len(narration) > 4000:
        raise HTTPException(status_code=400, detail="Hindi narration must not exceed 4000 characters.")
    resolution = payload.resolution or profile["default_resolution"]
    if resolution not in {"720x1280", "1080x1920", "1080x1080", "1280x720", "1920x1080"}:
        raise HTTPException(status_code=400, detail="Unsupported output resolution profile.")
    if payload.fps not in {24, 30, 60} or payload.quality not in {"standard", "high", "maximum"}:
        raise HTTPException(status_code=400, detail="Unsupported FPS or render quality.")
    is_documentary = run.get("format_id") in DOCUMENTARY_FORMAT_IDS
    motion_duration_error = _required_image_to_video_duration_error(
        run.get("format_id", ""), payload.seconds_per_scene,
    )
    if motion_duration_error:
        raise HTTPException(status_code=400, detail=motion_duration_error)
    image_health = image_status()
    image_error = (
        _documentary_image_requirement_error(image_health)
        if is_documentary else
        _cinematic_image_requirement_error(image_health)
        if not use_procedural_2d else None
    )
    if image_error:
        raise HTTPException(status_code=503, detail=image_error)
    video_capability = video_status()
    video_error = (
        _documentary_video_requirement_error(video_capability)
        if is_documentary else
        _cinematic_video_requirement_error(video_capability)
        if not use_procedural_2d else None
    )
    if video_error:
        raise HTTPException(status_code=503, detail=video_error)
    voice_error = _documentary_voice_requirement_error(
        run.get("format_id", ""), voice_status(), payload.voice,
    )
    if voice_error:
        raise HTTPException(status_code=503, detail=voice_error)
    try:
        transition_owner_media_stage(
            run_id, "generation", "running", owner_username=owner,
        )
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    created_images, created_image_providers, created_image_checkpoints = [], [], []
    created_video_clips, created_video_providers, created_video_checkpoints = [], [], []
    reused_scene_images = reused_video_clips = 0
    cached_scene_images = progress_state.get("scene_images")
    if not isinstance(cached_scene_images, list):
        cached_scene_images = []
    cached_scene_video_clips = progress_state.get("scene_video_clips")
    if not isinstance(cached_scene_video_clips, list):
        cached_scene_video_clips = []
    audio_id = music_id = None
    render_output_path = render_manifest_file = delivery_package_file = thumbnail_path = None
    documentary_qa_file = None
    documentary_qa_report = None
    scene_continuity_report_file = None
    scene_continuity_report = None
    clip_boundary_report_file = None
    clip_boundary_report = None
    final_acceptance_report_file = None
    final_acceptance_report = None
    package_verified = False
    render_verified = False
    audio_checkpointed = False
    music_checkpointed = False
    try:
        if is_documentary or not use_procedural_2d:
            report_progress("generation", "Scene image generation started.", scene_total=len(scene_prompts), scene_completed=0)
            reference_conditioning = bool(
                image_health.get("comfyui_available")
                and image_health.get("image_consistency_available")
            )
            report_progress(
                "generation",
                "Character identity conditioning: " + ("reference-image workflow enabled." if reference_conditioning else "shared character-bible prompt only; reference-image workflow not configured."),
                character_consistency_mode="reference_image" if reference_conditioning else "prompt_anchor_only",
                camera_direction_mode=(
                    "owner_defined_per_scene" if payload.camera_directions
                    else "owner_defined_global" if payload.camera_direction
                    else "scene_instruction_or_deterministic_sequence"
                ),
            )
            for scene_number, prompt in enumerate(visual_scene_prompts, start=1):
                character_reference_id = created_images[0] if reference_conditioning and created_images else None
                image_prompt_hash = hashlib.sha256(
                    (prompt + "\nreference_image_id=" + str(character_reference_id or "")).encode("utf-8")
                ).hexdigest()
                cached = cached_scene_images[scene_number - 1] if scene_number <= len(cached_scene_images) else None
                cached_id = cached.get("image_id") if isinstance(cached, dict) else None
                cached_provider = cached.get("provider") if isinstance(cached, dict) else None
                cached_image_local = cached.get("local") if isinstance(cached, dict) else None
                cached_image_kind = cached.get("kind") if isinstance(cached, dict) else None
                cached_image_format = cached.get("format") if isinstance(cached, dict) else None
                cached_prompt_hash = cached.get("prompt_sha256") if isinstance(cached, dict) else None
                cached_reference_id = cached.get("reference_image_id") if isinstance(cached, dict) else None
                cached_image_sha = cached.get("sha256") if isinstance(cached, dict) else None
                cached_image_size = cached.get("size_bytes") if isinstance(cached, dict) else None
                cached_image_path = IMAGE_DIR / f"{cached_id}.jpg" if isinstance(cached_id, str) and re.fullmatch(r"[a-f0-9]{32}", cached_id) else None
                cached_image_valid = False
                if (cached_image_path is not None and cached_image_path.is_file() and not cached_image_path.is_symlink()
                        and cached_prompt_hash == image_prompt_hash
                        and cached_reference_id == character_reference_id
                        and cached_image_local is True
                        and cached_image_kind == "scene"
                        and cached_image_format == "JPEG"
                        and isinstance(cached_image_sha, str) and re.fullmatch(r"[a-f0-9]{64}", cached_image_sha)
                        and isinstance(cached_image_size, int) and not isinstance(cached_image_size, bool)
                        and isinstance(cached_provider, str) and cached_provider.strip()):
                    try:
                        cached_image_valid = (
                            cached_image_path.stat().st_size == cached_image_size
                            and _sha256_file(cached_image_path) == cached_image_sha
                        )
                    except OSError:
                        cached_image_valid = False
                if cached_image_valid:
                    image_id, provider = cached_id, cached_provider.strip()
                    reused_scene_images += 1
                else:
                    width, height = (int(value) for value in resolution.split("x"))
                    aspect = "portrait" if height > width else ("square" if height == width else "landscape")
                    image_result = generate_image(
                        prompt, "scene", aspect, reference_image_id=character_reference_id,
                        _status=image_health, require_ai=(is_documentary or not use_procedural_2d),
                    )
                    image_id = image_result["image_id"]
                    provider = str(image_result.get("provider", "")).strip()
                    image_metadata = image_result.get("metadata") if isinstance(image_result.get("metadata"), dict) else {}
                    if (image_result.get("local") is not True
                            or image_metadata.get("provider") != provider
                            or image_metadata.get("kind") != "scene"
                            or image_metadata.get("format") != "JPEG"
                            or not isinstance(image_metadata.get("width"), int)
                            or not isinstance(image_metadata.get("height"), int)
                            or image_metadata.get("width", 0) < 256
                            or image_metadata.get("height", 0) < 256):
                        raise RenderFailed(
                            f"Scene {scene_number} image lacks verified local AI scene metadata."
                        )
                    cached_image_path = IMAGE_DIR / f"{image_id}.jpg"
                    if cached_image_path.is_symlink() or not cached_image_path.is_file():
                        raise RenderFailed("Image generator did not persist a safe scene image.")
                    cached_image_sha = _sha256_file(cached_image_path)
                    cached_image_size = cached_image_path.stat().st_size
                if cached_image_valid:
                    cached_image_sha = cached.get("sha256")
                    cached_image_size = cached.get("size_bytes")
                if (is_documentary or not use_procedural_2d) and provider != "ComfyUI (local AI)":
                    raise RenderFailed(
                        f"Scene {scene_number} was not generated by local ComfyUI AI; "
                        "procedural or stock fallback cannot satisfy the AI-cinematic image gate."
                    )
                created_images.append(image_id)
                created_image_providers.append(provider)
                created_image_checkpoints.append({
                    "image_id": image_id, "provider": provider,
                    "local": True, "kind": "scene", "format": "JPEG",
                    "prompt_sha256": image_prompt_hash,
                    "reference_image_id": character_reference_id,
                    "sha256": cached_image_sha, "size_bytes": cached_image_size,
                })
                report_progress(
                    "generation", f"Scene {scene_number}/{len(scene_prompts)} image ready.",
                    scene_total=len(scene_prompts), scene_completed=scene_number,
                    scene_images_reused=reused_scene_images,
                    scene_images=list(created_image_checkpoints),
                )
        else:
            report_progress(
                "generation", "Preparing the selected scene-aware procedural 2D animation.",
                scene_total=len(scene_prompts), scene_completed=len(scene_prompts),
            )
        generation_evidence = (
            f"Generated {len(created_images)} scene images; providers={json.dumps(created_image_providers, ensure_ascii=False)}; "
            f"character_consistency={'reference_image_conditioned' if image_health.get('image_consistency_available') else 'prompt_anchor_only'}."
            if created_images else
            "Scene prompt set accepted for the selected procedural 2D format; native clip synthesis is performed by the animation renderer."
        )
        transition_owner_media_stage(
            run_id, "generation", "completed", owner_username=owner,
            evidence=generation_evidence,
        )
        report_progress("audio", "Preparing Hindi narration and background music.")
        transition_owner_media_stage(run_id, "audio", "running", owner_username=owner)
        cached_audio = progress_state.get("audio_asset")
        voice_result = None
        verified_audio = verify_media_asset_checkpoint(
            AUDIO_DIR, cached_audio, id_field="audio_id",
            allowed_extensions={".wav", ".mp3"},
        )
        if verified_audio is not None:
            candidate_audio_checkpoint, candidate_audio_path = verified_audio
            if (candidate_audio_checkpoint.get("metadata", {}).get("voice_choice") == payload.voice):
                audio_checkpoint, _audio_path = candidate_audio_checkpoint, candidate_audio_path
                voice_result = {
                    "audio_id": audio_checkpoint["audio_id"],
                    "filename": audio_checkpoint["filename"],
                    "provider": audio_checkpoint["provider"],
                }
                audio_checkpointed = True
        if voice_result is not None:
            report_progress(
                "audio", "Hindi narration checkpoint hash, size and selected speaker verified; reusing existing voice asset.",
                asset_type="voice", asset_completed=1, asset_total=1, asset_reused=True,
                audio_asset=audio_checkpoint,
            )
        if voice_result is None:
            report_progress(
                "audio", "Generating Hindi narration with the configured local voice engine.",
                asset_type="voice", asset_completed=0, asset_total=1, asset_reused=False,
            )
            voice_result = generate_voiceover(narration, payload.voice)
            try:
                audio_checkpoint, _audio_path = create_media_asset_checkpoint(
                    AUDIO_DIR,
                    {
                        **voice_result,
                        "provider": str(
                            voice_result.get("provider")
                            or ("Local TTS" if voice_result.get("local") else "configured voice provider")
                        ),
                        "metadata": {"voice_choice": payload.voice},
                    },
                    id_field="audio_id",
                    allowed_extensions={".wav", ".mp3"},
                )
            except ValueError as exc:
                raise RenderFailed(f"Voice generator returned an unsafe or unverifiable audio asset: {exc}") from exc
            audio_id = audio_checkpoint["audio_id"]
            report_progress(
                "audio", "Hindi narration generated; file hash and size checkpointed.",
                asset_type="voice", asset_completed=1, asset_total=1, asset_reused=False,
                audio_asset=audio_checkpoint,
            )
            audio_checkpointed = True
        audio_id = voice_result["audio_id"]
        cached_music = progress_state.get("music_asset")
        music_result = None
        music_matches = []
        verified_music = verify_media_asset_checkpoint(
            MUSIC_DIR, cached_music, id_field="music_id",
            allowed_extensions={".wav", ".mp3"},
        )
        if verified_music is not None:
            music_checkpoint, cached_music_path = verified_music
            music_id = music_checkpoint["music_id"]
            music_matches = [cached_music_path]
            music_result = {
                "music_id": music_id,
                "provider": music_checkpoint["provider"],
            }
            music_checkpointed = True
            report_progress(
                "audio", "Background music checkpoint hash and size verified; reusing existing music asset.",
                asset_type="music", asset_completed=1, asset_total=1, asset_reused=True,
                music_asset=music_checkpoint,
            )
        if music_result is None:
            report_progress(
                "audio", "Generating original instrumental background music.",
                asset_type="music", asset_completed=0, asset_total=1, asset_reused=False,
            )
            music_result = generate_music(
                "Original instrumental background score; no vocals; cinematic documentary ambience",
                max(5, min(360, len(scene_prompts) * payload.seconds_per_scene)),
            )
            music_id = music_result.get("music_id") if isinstance(music_result, dict) else None
            music_matches = list(MUSIC_DIR.glob(music_id + ".*")) if isinstance(music_id, str) and re.fullmatch(r"[a-f0-9]{32}", music_id) else []
            if len(music_matches) != 1:
                raise RenderFailed("Music generator returned an unsafe, missing or ambiguous music asset.")
            try:
                music_checkpoint, music_path = create_media_asset_checkpoint(
                    MUSIC_DIR,
                    {
                        "music_id": music_id,
                        "filename": music_matches[0].name,
                        "provider": str(music_result.get("provider") or "local"),
                    },
                    id_field="music_id",
                    allowed_extensions={".wav", ".mp3"},
                )
            except ValueError as exc:
                raise RenderFailed(f"Music generator returned an unsafe or unverifiable asset: {exc}") from exc
            music_matches = [music_path]
            report_progress(
                "audio", "Background music generated; file hash and size checkpointed.",
                asset_type="music", asset_completed=1, asset_total=1, asset_reused=False,
                music_asset=music_checkpoint,
            )
            music_checkpointed = True
        image_paths = [IMAGE_DIR / f"{image_id}.jpg" for image_id in created_images]
        if image_paths:
            from .documentary_qa import audit_scene_image_sequence
            report_progress(
                "quality", "Running multi-scene image continuity and duplicate QA.",
                scene_total=len(image_paths), scene_completed=0,
            )
            try:
                scene_continuity_report = audit_scene_image_sequence(image_paths)
            except Exception as exc:
                raise RenderFailed(f"Scene continuity QA failed: {exc}") from exc
            report_dir = DATA_DIR / "production_manifests"
            report_dir.mkdir(parents=True, exist_ok=True)
            scene_continuity_report_file = report_dir / f"{run_id}-scene-continuity.json"
            if (report_dir.is_symlink()
                    or not report_dir.resolve().is_relative_to(DATA_DIR.resolve())
                    or scene_continuity_report_file.is_symlink()):
                raise RenderFailed("Scene continuity QA report path is unsafe.")
            temporary_report = report_dir / ("." + run_id + "-scene-continuity-" + secrets.token_hex(6) + ".tmp")
            try:
                temporary_report.write_text(
                    json.dumps(scene_continuity_report, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                os.replace(temporary_report, scene_continuity_report_file)
            finally:
                temporary_report.unlink(missing_ok=True)
            report_progress(
                "quality",
                "Scene continuity QA " + ("passed." if scene_continuity_report.get("passed") else "failed."),
                scene_total=len(image_paths), scene_completed=len(image_paths),
                scene_continuity_mode="heuristic_visual_sequence_audit",
                scene_continuity_warnings=scene_continuity_report.get("warnings", {}),
            )
            if scene_continuity_report.get("passed") is not True:
                raise RenderFailed("Scene continuity QA found exact duplicate scene images.")
        audio_path = AUDIO_DIR / voice_result["filename"]
        if (not use_procedural_2d and not all(path.is_file() for path in image_paths)) or not audio_path.is_file() or not music_matches:
            raise RenderFailed("A generated media asset is missing; final render was stopped.")
        transition_owner_media_stage(
            run_id, "audio", "completed", owner_username=owner,
            evidence=f"Verified narration file and original music file; voice={voice_result.get('provider', 'local')}; speaker={payload.voice}; music={music_result.get('provider', 'local')}.",
        )
        report_progress("editing", "Preparing image-conditioned motion and ordered scene edit timeline.", scene_total=len(scene_prompts), scene_completed=len(scene_prompts))
        transition_owner_media_stage(run_id, "editing", "running", owner_username=owner)
        # Generate real image-conditioned motion clips only when a separately
        # validated local ComfyUI I2V workflow is configured. Never label a still
        # image/zoom render as an AI-generated video clip.
        if (created_images and len(created_images) == len(scene_prompts)
                and 3 <= payload.seconds_per_scene <= 10
                and video_capability.get("local_image_to_video_available")):
            report_progress(
                "editing", "Local image-to-video clip generation started.",
                video_scene_total=len(scene_prompts), video_scene_completed=0,
                video_clip_mode="ComfyUI image-to-video",
                scene_transition_mode="owner_defined_per_scene" if payload.scene_transitions else "default_fade",
            )
            clip_resolution = "1080p" if resolution in {"1080x1920", "1920x1080"} else "720p"
            clip_aspect = "9:16" if resolution in {"720x1280", "1080x1920"} else "16:9"
            for scene_number, (prompt, image_id) in enumerate(zip(visual_scene_prompts, created_images), start=1):
                cached_clip = cached_scene_video_clips[scene_number - 1] if scene_number <= len(cached_scene_video_clips) else None
                cached_video_id = cached_clip.get("video_id") if isinstance(cached_clip, dict) else None
                cached_video_provider = cached_clip.get("provider") if isinstance(cached_clip, dict) else None
                cached_video_model = cached_clip.get("model") if isinstance(cached_clip, dict) else None
                cached_video_task = cached_clip.get("task") if isinstance(cached_clip, dict) else None
                cached_video_local = cached_clip.get("local") if isinstance(cached_clip, dict) else None
                cached_video_reference_used = cached_clip.get("reference_image_used") if isinstance(cached_clip, dict) else None
                cached_video_sha = cached_clip.get("sha256") if isinstance(cached_clip, dict) else None
                cached_video_size = cached_clip.get("size_bytes") if isinstance(cached_clip, dict) else None
                clip_prompt_hash = hashlib.sha256(
                    (prompt + "\nreference_image_id=" + image_id).encode("utf-8")
                ).hexdigest()
                cached_video_prompt_hash = cached_clip.get("prompt_sha256") if isinstance(cached_clip, dict) else None
                cached_video_reference_id = cached_clip.get("reference_image_id") if isinstance(cached_clip, dict) else None
                clip_path = AI_VIDEO_DIR / f"{cached_video_id}.mp4" if isinstance(cached_video_id, str) and re.fullmatch(r"[a-f0-9]{32}", cached_video_id) else None
                cached_video_valid = False
                if (clip_path is not None and clip_path.is_file() and not clip_path.is_symlink()
                        and clip_path.resolve().is_relative_to(AI_VIDEO_DIR.resolve())
                        and cached_video_provider == "ComfyUI (local)"
                        and isinstance(cached_video_model, str) and bool(cached_video_model.strip())
                        and cached_video_task == "image_to_video"
                        and cached_video_local is True
                        and cached_video_reference_used is True
                        and cached_video_prompt_hash == clip_prompt_hash
                        and cached_video_reference_id == image_id
                        and isinstance(cached_video_sha, str) and re.fullmatch(r"[a-f0-9]{64}", cached_video_sha)
                        and isinstance(cached_video_size, int) and not isinstance(cached_video_size, bool)):
                    try:
                        cached_video_valid = (
                            clip_path.stat().st_size == cached_video_size
                            and _sha256_file(clip_path) == cached_video_sha
                        )
                    except OSError:
                        cached_video_valid = False
                if cached_video_valid:
                    video_id = cached_video_id
                    video_provider = cached_video_provider
                    reused_video_clips += 1
                else:
                    clip_result = None
                    last_clip_error = None
                    for clip_attempt in range(1, 3):
                        report_progress(
                            "editing",
                            f"Scene {scene_number}/{len(scene_prompts)} AI clip attempt {clip_attempt}/2.",
                            video_scene_total=len(scene_prompts),
                            video_scene_completed=scene_number - 1,
                            video_clip_attempt=clip_attempt,
                            video_clip_retries=clip_attempt - 1,
                        )
                        try:
                            clip_result = generate_video(
                                prompt, aspect_ratio=clip_aspect, resolution=clip_resolution,
                                style="documentary" if is_documentary else "cinematic",
                                reference_image_id=image_id,
                                duration_seconds=payload.seconds_per_scene,
                                _status=video_capability, require_local=True,
                            )
                            last_clip_error = None
                            break
                        except Exception as exc:
                            last_clip_error = exc
                            report_progress(
                                "editing",
                                f"Scene {scene_number} AI clip attempt {clip_attempt}/2 failed: {str(exc)[:220]}",
                                video_scene_total=len(scene_prompts),
                                video_scene_completed=scene_number - 1,
                                video_clip_attempt=clip_attempt,
                                video_clip_retrying=clip_attempt < 2,
                            )
                    if last_clip_error is not None or not isinstance(clip_result, dict):
                        raise RenderFailed(
                            f"Scene {scene_number} AI image-to-video failed after 2 attempts: "
                            + str(last_clip_error or "No valid clip result.")
                        )
                    video_id = clip_result.get("video_id")
                    video_provider = str(clip_result.get("provider") or "").strip()
                    video_model = str(clip_result.get("model") or "").strip()
                    if (not isinstance(video_id, str) or not re.fullmatch(r"[a-f0-9]{32}", video_id)
                            or video_provider != "ComfyUI (local)"
                            or clip_result.get("local") is not True
                            or clip_result.get("task") != "image_to_video"
                            or clip_result.get("reference_image_used") is not True
                            or not video_model):
                        raise RenderFailed(
                            "Image-to-video engine must return a verified local I2V task, model identity, "
                            "and reference-image usage."
                        )
                    clip_path = AI_VIDEO_DIR / f"{video_id}.mp4"
                    if (clip_path.is_symlink() or not clip_path.is_file()
                            or not clip_path.resolve().is_relative_to(AI_VIDEO_DIR.resolve())):
                        raise RenderFailed("Image-to-video engine did not persist a safe MP4 clip.")
                    cached_video_sha = _sha256_file(clip_path)
                    cached_video_size = clip_path.stat().st_size
                created_video_clips.append(video_id)
                created_video_providers.append(video_provider)
                created_video_checkpoints.append({
                    "video_id": video_id, "provider": video_provider,
                    "model": (cached_video_model if cached_video_valid else video_model),
                    "task": "image_to_video", "local": True,
                    "reference_image_used": True,
                    "prompt_sha256": clip_prompt_hash,
                    "reference_image_id": image_id,
                    "sha256": cached_video_sha, "size_bytes": cached_video_size,
                })
                report_progress(
                    "editing", f"Scene {scene_number}/{len(scene_prompts)} AI motion clip ready.",
                    video_scene_total=len(scene_prompts), video_scene_completed=scene_number,
                    video_clips_reused=reused_video_clips,
                    scene_video_clips=list(created_video_checkpoints),
                )
        elif created_images:
            reason = (video_capability.get("local_image_to_video_diagnostics") or {}).get("reason")
            if not 3 <= payload.seconds_per_scene <= 10:
                reason = "Per-scene duration must be 3–10 seconds for the current AI video generator."
            report_progress(
                "editing",
                "AI image-to-video unavailable; retaining still-image storyboard mode. " + str(reason or "Configure a local ComfyUI I2V workflow."),
                video_scene_total=len(scene_prompts), video_scene_completed=0,
                video_clip_mode="unavailable; still-image mode only",
            )
        if is_documentary or not use_procedural_2d:
            ai_media_error = _required_ai_media_acceptance_error(
                len(scene_prompts), created_image_providers, created_video_providers,
            )
            if ai_media_error:
                raise RenderFailed(ai_media_error)
        transition_owner_media_stage(
            run_id, "editing", "completed", owner_username=owner,
            evidence=(
                f"Prepared ordered {len(scene_prompts)}-scene edit timeline; {payload.seconds_per_scene}s per scene; "
                f"image-conditioned AI motion clips={len(created_video_clips)}; "
                f"motion providers={json.dumps(created_video_providers, ensure_ascii=False)}; "
                "final mux follows in render stage."
            ),
        )
        report_progress("localization", "Preparing Hindi subtitle cues.")
        transition_owner_media_stage(run_id, "localization", "running", owner_username=owner)
        if payload.subtitles and len(payload.subtitles) != len(scene_prompts):
            raise HTTPException(status_code=400, detail="Custom subtitle lines ki sankhya scene prompts ke barabar honi chahiye.")
        caption_lines = (
            [line.strip() for line in payload.subtitles]
            if payload.subtitles
            else _subtitle_lines_from_narration(narration, len(scene_prompts))
        )
        subtitle_lines = caption_lines if payload.burn_subtitles else []
        transition_owner_media_stage(
            run_id, "localization", "completed", owner_username=owner,
            evidence=f"Prepared {len(caption_lines)} scene-aligned Hindi caption cues; burned_in={bool(subtitle_lines)}.",
        )
        report_progress("branding", "Applying SINTU watermark and branding policy.")
        transition_owner_media_stage(run_id, "branding", "running", owner_username=owner)
        transition_owner_media_stage(
            run_id, "branding", "completed", owner_username=owner,
            evidence="SINTU AI YOUTUBE STUDIO watermark and clean-frame branding policy configured for the final renderer; final file verification occurs in render QA.",
        )
        report_progress("render", "Final video render and quality verification started.")
        transition_owner_media_stage(run_id, "render", "running", owner_username=owner)
        # A prior attempt may have completed and verified the MP4 but failed while
        # building its ZIP. Re-open every provenance file and verify hashes before
        # deciding to reuse it; never trust queue JSON alone.
        cached_render = progress_state.get("verified_render")
        cached_render_valid = False
        if isinstance(cached_render, dict):
            try:
                cached_manifest_rel = cached_render.get("manifest_path")
                if (not isinstance(cached_manifest_rel, str)
                        or cached_manifest_rel != f"production_manifests/{run_id}-{Path(str(cached_render.get('filename') or '')).stem}.json"
                        or Path(cached_manifest_rel).is_absolute()
                        or ".." in Path(cached_manifest_rel).parts):
                    raise ValueError("Invalid cached provenance manifest reference.")
                manifest_path = DATA_DIR / cached_manifest_rel
                if manifest_path.is_symlink() or not manifest_path.is_file() or not manifest_path.resolve().is_relative_to(DATA_DIR.resolve()):
                    raise ValueError("Cached provenance manifest is unavailable.")
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                if (manifest.get("run_id") != run_id or manifest.get("format_id") != run.get("format_id")
                        or manifest.get("quality_check", {}).get("verified") is not True):
                    raise ValueError("Cached render manifest does not match this approved run.")
                records = [manifest.get("output")] + list(manifest.get("inputs") or [])
                for record in records:
                    relative = record.get("path") if isinstance(record, dict) else None
                    if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
                        raise ValueError("Cached render manifest contains an unsafe path.")
                    candidate = DATA_DIR / relative
                    if (candidate.is_symlink() or not candidate.is_file()
                            or not candidate.resolve().is_relative_to(DATA_DIR.resolve())
                            or candidate.stat().st_size != record.get("size_bytes")
                            or _sha256_file(candidate) != record.get("sha256")):
                        raise ValueError("A cached render or provenance input failed integrity verification.")
                filename = Path(manifest["output"]["path"]).name
                if (filename != cached_render.get("filename")
                        or not re.fullmatch(r"[a-f0-9]{32}\.mp4", filename)
                        or manifest["output"].get("sha256") != cached_render.get("sha256")
                        or manifest["output"].get("size_bytes") != cached_render.get("size_bytes")):
                    raise ValueError("Cached render filename or checkpoint digest does not match its manifest.")
                render_output_path = DATA_DIR / manifest["output"]["path"]
                render_manifest_file = manifest_path
                thumbnail_relative = f"production_thumbnails/{run_id}.jpg"
                thumbnail_path = DATA_DIR / thumbnail_relative
                if thumbnail_path.is_symlink() or not thumbnail_path.is_file():
                    raise ValueError("Cached render thumbnail is missing.")
                thumbnail_result = {
                    "path": thumbnail_path, "relative_path": thumbnail_relative,
                    "width": 1280, "height": 720, "source": "verified MP4 representative frame (local FFmpeg)",
                }
                quality_report = manifest["quality_check"]["report"]
                if not isinstance(quality_report, dict) or quality_report.get("verified") is not True:
                    raise ValueError("Cached quality report is incomplete.")
                manifest = dict(manifest)
                manifest["manifest_path"] = cached_manifest_rel
                rendered = {
                    "video_id": Path(filename).stem, "filename": filename,
                    "url": f"/api/videos/{Path(filename).stem}",
                    "scenes": len(scene_prompts),
                    "duration_seconds": len(scene_prompts) * payload.seconds_per_scene,
                    "resolution": manifest.get("settings", {}).get("resolution", resolution),
                    "fps": manifest.get("settings", {}).get("fps", payload.fps),
                    "quality": manifest.get("settings", {}).get("quality", payload.quality),
                    "video_codec": quality_report.get("video_codec", "H.264 / libx264"),
                    "pixel_format": quality_report.get("pixel_format"),
                    "color_range": quality_report.get("color_range"),
                    "quality_report": quality_report,
                    "motion_audit": quality_report.get("motion_audit"),
                    "format": "MP4 / H.264",
                    "brand_watermark": "SINTU AI YOUTUBE STUDIO",
                    "note": "Reused after SHA-256 verification of the existing render and provenance inputs.",
                }
                animation_report = manifest.get("settings", {}).get("animation_report")
                documentary_qa_report = quality_report.get("documentary_qa")
                documentary_qa_file = None
                cached_render_valid = True
            except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
                cached_render_valid = False
                report_progress("render", "Saved render checkpoint failed integrity validation; a fresh render is required.")
        if not cached_render_valid:
            animation_report = None
            media_render_mode = _media_render_mode(
                len(scene_prompts), len(created_video_clips),
                procedural_animation=use_procedural_2d,
            )
            if media_render_mode == "scene_aware_procedural_2d_animation":
                from .documentary_animation import render_documentary_animation_clips
                with tempfile.TemporaryDirectory(prefix="sintu-approved-documentary-2d-") as animation_temp:
                    animation_clips, animation_report = render_documentary_animation_clips(
                        visual_scene_prompts, payload.seconds_per_scene, Path(animation_temp),
                        resolution=resolution, fps=payload.fps,
                        scene_images=image_paths,
                        scene_image_providers=created_image_providers,
                    )
                    rendered = render_ai_clips(
                        animation_clips, audio_path=audio_path, music_path=music_matches[0],
                        music_volume=0.16, subtitles=subtitle_lines, transition="fade",
                        scene_descriptions=visual_scene_prompts,
                        sound_effects_enabled=payload.sound_effects_enabled,
                        sound_effects_volume=payload.sound_effects_volume,
                        resolution=resolution, fps=payload.fps, quality=payload.quality,
                        progress_callback=report_render_progress,
                    )
                rendered["animation_mode"] = "scene-aware 2D documentary animation"
                rendered["animation_provider"] = animation_report["engine"]
                rendered["animation_report"] = animation_report
            elif media_render_mode == "local_ai_image_to_video":
                clip_paths = [AI_VIDEO_DIR / f"{video_id}.mp4" for video_id in created_video_clips]
                if not all(path.is_file() and not path.is_symlink() for path in clip_paths):
                    raise RenderFailed("One or more checkpointed AI motion clips are missing or unsafe.")
                rendered = render_ai_clips(
                    clip_paths, audio_path=audio_path, music_path=music_matches[0],
                    music_volume=0.16, subtitles=subtitle_lines, transition="fade",
                    transitions=payload.scene_transitions or ["fade"] * len(clip_paths),
                    scene_descriptions=visual_scene_prompts,
                    sound_effects_enabled=payload.sound_effects_enabled,
                    sound_effects_volume=payload.sound_effects_volume,
                    resolution=resolution, fps=payload.fps, quality=payload.quality,
                    progress_callback=report_render_progress,
                )
                from .documentary_qa import audit_ai_clip_boundaries
                try:
                    clip_boundary_report = audit_ai_clip_boundaries(
                        clip_paths,
                        payload.scene_transitions or ["fade"] * len(clip_paths),
                        expected_fps=payload.fps,
                    )
                except Exception as exc:
                    raise RenderFailed(f"AI clip boundary QA failed: {exc}") from exc
                if clip_boundary_report.get("passed") is not True:
                    raise RenderFailed("AI clip boundary QA found invalid frame metadata or scene resolution mismatch.")
                from .documentary_qa import audit_rendered_transition_boundaries
                try:
                    final_boundary_report = audit_rendered_transition_boundaries(
                        OUTPUT_DIR / rendered["filename"],
                        [item["duration_seconds"] for item in clip_boundary_report["clips"]],
                        payload.scene_transitions or ["fade"] * len(clip_paths),
                        expected_fps=payload.fps,
                    )
                except Exception as exc:
                    raise RenderFailed(f"Final MP4 transition-boundary QA failed: {exc}") from exc
                if final_boundary_report.get("passed") is not True:
                    raise RenderFailed("Final MP4 transition-boundary QA did not verify every scene join.")
                clip_boundary_report["final_render_boundaries"] = final_boundary_report
                report_dir = DATA_DIR / "production_manifests"
                report_dir.mkdir(parents=True, exist_ok=True)
                clip_boundary_report_file = report_dir / f"{run_id}-clip-boundaries.json"
                if (report_dir.is_symlink()
                        or not report_dir.resolve().is_relative_to(DATA_DIR.resolve())
                        or clip_boundary_report_file.is_symlink()):
                    raise RenderFailed("AI clip boundary QA report path is unsafe.")
                temporary_report = report_dir / ("." + run_id + "-clip-boundaries-" + secrets.token_hex(6) + ".tmp")
                try:
                    temporary_report.write_text(
                        json.dumps(clip_boundary_report, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    os.replace(temporary_report, clip_boundary_report_file)
                finally:
                    temporary_report.unlink(missing_ok=True)
                report_progress(
                    "quality", "AI clip opening/closing frames and final MP4 scene-join frames decoded; timeline alignment verified.",
                    scene_continuity_mode="decoded_clip_boundary_audit",
                    scene_continuity_warnings={"boundaries": len(final_boundary_report.get("scene_boundaries", []))},
                    clip_boundary_count=len(final_boundary_report.get("scene_boundaries", [])),
                    clip_boundary_passed=bool(clip_boundary_report.get("passed")),
                    clip_boundary_smoothness="not_measured",
                )
                rendered["clip_boundary_qa"] = clip_boundary_report
                rendered["animation_mode"] = "AI image-to-video scene clips"
                rendered["animation_provider"] = "ComfyUI (local)"
                rendered["scene_video_clips"] = [
                    {"video_id": video_id, "provider": provider}
                    for video_id, provider in zip(created_video_clips, created_video_providers)
                ]
            else:
                rendered = render_storyboard(
                    run.get("topic", "SINTU AI Studio Production"), visual_scene_prompts,
                    payload.seconds_per_scene, image_paths=image_paths, audio_path=audio_path,
                    music_path=music_matches[0], music_volume=0.16, subtitles=subtitle_lines,
                    transition="fade", motion="slow-zoom-in", resolution=resolution,
                    sound_effects_enabled=payload.sound_effects_enabled,
                    sound_effects_volume=payload.sound_effects_volume,
                    fps=payload.fps, quality=payload.quality,
                    progress_callback=report_render_progress,
                )
                rendered["animation_mode"] = "still-image storyboard with camera motion; no AI video clips"
                rendered["animation_provider"] = "FFmpeg camera motion";

            render_output_path = OUTPUT_DIR / rendered["filename"]
            quality_report = rendered.get("quality_report") if isinstance(rendered, dict) else None
            if not isinstance(quality_report, dict) or quality_report.get("verified") is not True:
                raise RenderFailed("Renderer did not return a verified quality report; provenance PASS withheld.")
            if scene_continuity_report is not None:
                rendered["scene_continuity_qa"] = scene_continuity_report
                quality_report["scene_continuity_qa"] = scene_continuity_report
            if clip_boundary_report is not None:
                rendered["clip_boundary_qa"] = clip_boundary_report
                quality_report["clip_boundary_qa"] = clip_boundary_report
            from .documentary_qa import audit_final_av_synchronization, audit_subtitle_timeline
            try:
                av_sync_report = audit_final_av_synchronization(render_output_path)
            except Exception as exc:
                raise RenderFailed(f"Final MP4 audio-video synchronization QA failed: {exc}") from exc
            if av_sync_report.get("passed") is not True:
                raise RenderFailed("Final MP4 audio/video stream timing is outside the accepted synchronization limits.")
            subtitle_timeline_report = None
            if subtitle_lines:
                subtitle_durations = (
                    [float(item["duration_seconds"]) for item in clip_boundary_report["clips"]]
                    if clip_boundary_report is not None
                    else [float(payload.seconds_per_scene)] * len(scene_prompts)
                )
                try:
                    subtitle_timeline_report = audit_subtitle_timeline(
                        subtitle_lines, subtitle_durations,
                    )
                except Exception as exc:
                    raise RenderFailed(f"Hindi subtitle timeline QA failed: {exc}") from exc
                if subtitle_timeline_report.get("passed") is not True:
                    raise RenderFailed("Hindi subtitle cue timing did not match the scene timeline.")
            final_acceptance_report = {
                "schema_version": 1,
                "run_id": run_id,
                "verified": True,
                "verified_checks": ["audio_video_stream_sync", "full_audio_decode", "subtitle_scene_timing"],
                "not_measured": ["phoneme_level_lip_sync", "final_mp4_subtitle_ocr_visibility", "cinematic_smoothness"],
                "audio_video_sync": av_sync_report,
                "subtitle_timeline": subtitle_timeline_report,
                "subtitle_burn_requested": bool(subtitle_lines),
                "subtitle_visual_pixel_qa": (
                    documentary_qa_report.get("subtitle_pixel_audit")
                    if isinstance(documentary_qa_report, dict) else None
                ),
                "scene_continuity_qa": scene_continuity_report,
                "clip_boundary_qa": clip_boundary_report,
                "limitations": [
                    "A/V stream timestamps and durations do not prove phoneme-level lip sync.",
                    "Subtitle timeline reconstruction does not prove OCR visibility in the final MP4.",
                    "Cinematic smoothness and semantic character identity require separate visual/human review.",
                ],
            }
            report_dir = DATA_DIR / "production_manifests"
            report_dir.mkdir(parents=True, exist_ok=True)
            final_acceptance_report_file = report_dir / f"{run_id}-final-acceptance.json"
            if (report_dir.is_symlink()
                    or not report_dir.resolve().is_relative_to(DATA_DIR.resolve())
                    or final_acceptance_report_file.is_symlink()):
                raise RenderFailed("Final acceptance report path is unsafe.")
            temporary_acceptance = report_dir / ("." + run_id + "-acceptance-" + secrets.token_hex(6) + ".tmp")
            try:
                temporary_acceptance.write_text(
                    json.dumps(final_acceptance_report, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                os.replace(temporary_acceptance, final_acceptance_report_file)
            finally:
                temporary_acceptance.unlink(missing_ok=True)
            rendered["final_acceptance_qa"] = final_acceptance_report
            quality_report["final_acceptance_qa"] = final_acceptance_report
            report_progress(
                "quality", "Final MP4 A/V synchronization and subtitle scene-timing evidence verified.",
                av_sync_passed=True,
                av_start_offset_seconds=av_sync_report["absolute_start_offset_seconds"],
                av_duration_delta_seconds=av_sync_report["absolute_stream_duration_delta_seconds"],
                subtitle_cue_count=(subtitle_timeline_report or {}).get("cue_count", 0),
                subtitle_hindi_ratio=(subtitle_timeline_report or {}).get("total_devanagari_letter_ratio"),
            )
            if use_procedural_2d and subtitle_lines:
                # Independently re-open the final MP4 and inspect actual burned Hindi
                # glyph pixels; renderer metadata or character counts are not enough.
                from .documentary_qa import audit_documentary_mp4
                width, height = (int(value) for value in resolution.split("x"))
                try:
                    documentary_qa_report = audit_documentary_mp4(
                        render_output_path,
                        subtitle_lines,
                        [payload.seconds_per_scene] * len(scene_prompts),
                        width,
                        height,
                    )
                except Exception as exc:
                    raise RenderFailed(f"Independent documentary MP4/subtitle QA failed: {exc}") from exc
                if documentary_qa_report.get("passed") is not True:
                    raise RenderFailed("Independent documentary MP4/subtitle pixel QA did not pass.")
                documentary_qa_file = Path(documentary_qa_report["report_path"])
                rendered["documentary_qa"] = documentary_qa_report
                quality_report["documentary_qa"] = documentary_qa_report
            if isinstance(final_acceptance_report, dict) and documentary_qa_report:
                final_acceptance_report["subtitle_visual_pixel_qa"] = documentary_qa_report.get("subtitle_pixel_audit")
                final_acceptance_report["documentary_mp4_qa"] = {
                    "passed": documentary_qa_report.get("passed"),
                    "audio_quality": documentary_qa_report.get("audio_quality"),
                    "visual_scene_audit": documentary_qa_report.get("visual_scene_audit"),
                }
                temporary_acceptance = final_acceptance_report_file.with_name(
                    "." + final_acceptance_report_file.stem + "-" + secrets.token_hex(6) + ".tmp"
                )
                try:
                    temporary_acceptance.write_text(
                        json.dumps(final_acceptance_report, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
                    os.replace(temporary_acceptance, final_acceptance_report_file)
                finally:
                    temporary_acceptance.unlink(missing_ok=True)
                rendered["final_acceptance_qa"] = final_acceptance_report
                quality_report["final_acceptance_qa"] = final_acceptance_report
            thumbnail_result = create_video_frame_thumbnail(render_output_path, run_id)
            thumbnail_path = thumbnail_result["path"]
            generation_disclosure = _media_generation_disclosure(
                created_image_providers, created_video_providers, len(scene_prompts),
                procedural_animation=bool(animation_report),
            )
            try:
                manifest = write_render_manifest(
                    data_dir=DATA_DIR,
                    run_id=run_id,
                    format_id=run["format_id"],
                    topic=run.get("topic", ""),
                    output_path=render_output_path,
                    asset_paths=[*image_paths, *([AI_VIDEO_DIR / f"{video_id}.mp4" for video_id in created_video_clips]), audio_path, music_matches[0], thumbnail_path,
                                 *([Path(documentary_qa_report["report_path"])] if documentary_qa_report else []),
                                 *([scene_continuity_report_file] if scene_continuity_report_file else []),
                                 *([clip_boundary_report_file] if clip_boundary_report_file else []),
                                 *([final_acceptance_report_file] if final_acceptance_report_file else [])],
                    settings={
                        "resolution": resolution,
                        "fps": payload.fps,
                        "quality": payload.quality,
                        "seconds_per_scene": payload.seconds_per_scene,
                        "scene_count": len(scene_prompts),
                        "subtitles_burned_in": bool(subtitle_lines),
                        "animation_report": animation_report if use_procedural_2d else None,
                        "scene_video_clip_ids": list(created_video_clips),
                        "scene_video_providers": list(created_video_providers),
                        "scene_transitions_requested": payload.scene_transitions or (["fade"] * len(created_video_clips)),
                        "scene_transitions_applied": bool(created_video_clips),
                        "scene_transitions_note": (
                            "Applied by AI clip renderer." if created_video_clips
                            else "Not applied in still-image storyboard mode; per-scene transitions require AI video clips."
                        ),
                        "scene_continuity_qa": scene_continuity_report,
                        "clip_boundary_qa": clip_boundary_report,
                        "final_acceptance_qa": final_acceptance_report,
                        "ai_video_clip_mode": "image-to-video" if created_video_clips else "unavailable_or_not_selected",
                        "generation_disclosure": generation_disclosure,
                        "character_consistency_mode": (
                            "reference_image_conditioned" if image_health.get("image_consistency_available")
                            else "shared_character_bible_prompt_only"
                        ),
                        "character_bible_sha256": hashlib.sha256(character_bible.encode("utf-8")).hexdigest() if character_bible else None,
                        "visual_prompt_sha256": list(visual_prompt_hashes),
                        "camera_direction_mode": (
                            "owner_defined_per_scene" if payload.camera_directions
                            else "owner_defined_global" if payload.camera_direction
                            else "explicit_scene_instruction_or_deterministic_cinematic_sequence"
                        ),
                        "research_evidence_sha256": research_record["sha256"] if research_record else None,
                        "research_evidence_status": "STRUCTURAL_TRACEABILITY_VALIDATED_NOT_FACT_VERIFIED" if research_record else None,
                    },
                    engines={
                        "image": created_image_providers[0] if created_image_providers else "SINTU Scene-aware 2D Animation",
                        "image_providers_by_scene": list(created_image_providers),
                        "animation": animation_report["engine"] if animation_report else (
                            "ComfyUI (local image-to-video)" if created_video_clips else "FFmpeg still-image camera motion"
                        ),
                        "video_clip_providers": list(created_video_providers),
                        "voice": str(voice_result.get("provider") or "local"),
                        "music": str(music_result.get("provider") or "local"),
                        "renderer": "FFmpeg",
                        "thumbnail": "FFmpeg verified MP4 representative frame",
                    },
                    quality_report=quality_report,
                )
            except Exception as exc:
                (OUTPUT_DIR / rendered["filename"]).unlink(missing_ok=True)
                raise RenderFailed("Could not persist the render provenance manifest; the MP4 result is withheld.") from exc
            render_manifest_file = DATA_DIR / manifest["manifest_path"]

        else:
            report_progress(
                "render", "Reusing SHA-256-verified MP4; skipping image/voice/music regeneration and FFmpeg render.",
                render_reused=True,
            )
            render_verified = True
        # Once the MP4 and its provenance manifest are verified, a later ZIP/package
        # failure must not delete this expensive, independently verified render.
        render_verified = True
        report_progress(
            "render", "MP4 and provenance verified; preserving render checkpoint.",
            verified_render={
                "filename": rendered["filename"],
                "manifest_path": manifest["manifest_path"],
                "sha256": manifest["output"]["sha256"],
                "size_bytes": manifest["output"]["size_bytes"],
            },
        )
        delivery_package = create_delivery_package(
            data_dir=DATA_DIR,
            run_id=run_id,
            render_manifest_path=manifest["manifest_path"],
            captions=caption_lines,
            seconds_per_caption=payload.seconds_per_scene,
            metadata={
                "run_id": run_id,
                "format_id": run["format_id"],
                "topic": run.get("topic", ""),
                "language": "hi",
                "resolution": resolution,
                "fps": payload.fps,
                "quality": payload.quality,
                "seconds_per_scene": payload.seconds_per_scene,
                "scene_count": len(scene_prompts),
                "captions_burned_in": bool(subtitle_lines),
                "image_engine": created_image_providers[0] if created_image_providers else "SINTU Scene-aware 2D Animation",
                "image_providers_by_scene": list(created_image_providers),
                "voice_engine": str(voice_result.get("provider") or "local"),
                "music_engine": str(music_result.get("provider") or "local"),
                "renderer": "FFmpeg",
                "thumbnail": {
                    "path": thumbnail_result["relative_path"],
                    "width": thumbnail_result["width"],
                    "height": thumbnail_result["height"],
                    "source": thumbnail_result["source"],
                },
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            deliverables={
                **deliverables,
                "_local_media_generation": {
                    "scene_prompts": scene_prompts,
                    "hindi_narration": narration,
                    "caption_lines": caption_lines,
                    "seconds_per_scene": payload.seconds_per_scene,
                },
            },
            research_evidence=research_record.get("package") if research_record else None,
        )
        delivery_package_file = DATA_DIR / delivery_package["path"]
        package_verified = True
        package_summary = {
            key: delivery_package[key] for key in (
                "verified", "path", "filename", "size_bytes", "sha256",
                "file_count", "captions_included", "thumbnail_included",
                "translations_included", "editable_project_included",
                "rights_certificates_included", "translation_languages", "platform_metadata_status",
                "platform_metadata_missing_fields",
            )
        }
        rendered["provenance_manifest"] = manifest["manifest_path"]
        rendered["thumbnail"] = {
            "path": thumbnail_result["relative_path"],
            "width": thumbnail_result["width"],
            "height": thumbnail_result["height"],
            "source": thumbnail_result["source"],
        }
        rendered["delivery_package"] = package_summary
        transition_owner_media_stage(
            run_id, "render", "completed", owner_username=owner,
            evidence=f"Verified MP4 {rendered.get('video_id', '')}; provenance manifest {manifest['manifest_path']}; quality report PASS.",
        )
        report_progress("package", "Building verified delivery ZIP.")
        transition_owner_media_stage(
            run_id, "package", "running", owner_username=owner,
        )
        transition_owner_media_stage(
            run_id, "package", "completed", owner_username=owner,
            evidence=f"Verified delivery ZIP {delivery_package['filename']}; SHA-256 {delivery_package['sha256']}; {delivery_package['file_count']} files.",
        )
        updated = attach_render_result(run_id, rendered, owner)
        return {
            "run_id": run_id, "status": updated["status"],
            "generated_images": created_images, "voiceover": voice_result,
            "background_music": music_result, "subtitles": caption_lines,
            "captions_burned_in": bool(subtitle_lines),
            "delivery_package": package_summary,
            "delivery_package_url": f"/api/production/runs/{run_id}/package",
            "render": rendered, "video_rendered": True, "published": False,
            "research_evidence": ({
                "sha256": research_record["sha256"],
                "status": "STRUCTURAL_TRACEABILITY_VALIDATED_NOT_FACT_VERIFIED",
                "human_fact_check_required": True,
            } if research_record else None),
            "detail": "Local MP4 and SHA-256-verified production delivery ZIP generated. YouTube publishing still requires separate human approval.",
        }
    except (ImageUnavailable, VoiceUnavailable, MusicUnavailable, VideoUnavailable, RendererUnavailable, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except (ImageGenerationFailed, VoiceGenerationFailed, MusicGenerationFailed, VideoGenerationFailed, RenderFailed) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    except OSError:
        raise HTTPException(status_code=503, detail="Local production delivery storage is unavailable; render/package checkpoint was paused.") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    finally:
        # Failed attempts must not leave a collection of orphaned partial assets.
        import sys
        if sys.exc_info()[0] is not None:
            for stage_id in ("package", "render", "branding", "editing", "localization", "audio", "generation"):
                try:
                    current_run = get_production_run(run_id, owner)
                    current_stage = next(
                        (stage for stage in (current_run or {}).get("pipeline_stages", [])
                         if stage.get("stage_id") == stage_id),
                        None,
                    )
                    if current_stage and current_stage.get("status") == "running":
                        transition_owner_media_stage(
                            run_id, stage_id, "paused", owner_username=owner,
                            issues=["Local media operation exited before its stage was verified."],
                        )
                except Exception:
                    pass
            if not package_verified:
                # Keep verified MP4/provenance/thumbnail/QA outputs after package-stage
                # failure. Only unverified partial render artifacts are disposable.
                disposable = (
                    (delivery_package_file,)
                    if render_verified else
                    (render_output_path, render_manifest_file, delivery_package_file, thumbnail_path, documentary_qa_file)
                )
                for artifact in disposable:
                    try:
                        if (artifact is not None and not artifact.is_symlink() and artifact.is_file()
                                and artifact.resolve().is_relative_to(DATA_DIR.resolve())):
                            artifact.unlink()
                    except OSError:
                        pass
                # Keep checkpointed scene images so a durable retry can reuse them.
                if not progress_callback or not created_images:
                    for image_id in created_images:
                        (IMAGE_DIR / f"{image_id}.jpg").unlink(missing_ok=True)
                if audio_id and not audio_checkpointed:
                    for suffix in (".wav", ".mp3"):
                        (AUDIO_DIR / f"{audio_id}{suffix}").unlink(missing_ok=True)
                if music_id and not music_checkpointed:
                    for path in MUSIC_DIR.glob(music_id + ".*"):
                        if not path.is_symlink():
                            path.unlink(missing_ok=True)


def _execute_queued_production_media(
    run_id: str, owner: str, media_input: dict,
    progress_state: dict | None = None, progress_callback=None,
    queue_job_id: str | None = None,
) -> dict:
    """Typed adapter used only by the durable local media worker."""
    payload = ProductionMediaInput(**media_input)
    if not queue_job_id:
        raise RuntimeError("Durable queue job ID is required for render process fencing.")
    with render_process.render_job(queue_job_id):
        return _produce_approved_run_media(
            run_id, owner, payload, progress_state=progress_state,
            progress_callback=progress_callback,
        )


@app.get("/api/production/runs/{run_id}/package")
def download_production_delivery_package(run_id: str, request: Request):
    """Download only the authenticated Owner's verified local production ZIP."""
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    run = get_production_run(run_id, owner)
    if not run or not isinstance(run.get("result"), dict):
        raise HTTPException(status_code=404, detail="Production run not found.")
    render = run["result"].get("render")
    package = render.get("delivery_package") if isinstance(render, dict) else None
    expected_relative = f"production_packages/{run_id}-delivery.zip"
    if not isinstance(package, dict) or package.get("verified") is not True or package.get("path") != expected_relative:
        raise HTTPException(status_code=404, detail="Verified production delivery package not found.")
    candidate = DATA_DIR / expected_relative
    if candidate.is_symlink() or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Production delivery package is unavailable.")
    resolved = candidate.resolve()
    if not resolved.is_relative_to(DATA_DIR.resolve()):
        raise HTTPException(status_code=404, detail="Production delivery package path is invalid.")
    try:
        if resolved.stat().st_size != package.get("size_bytes") or _sha256_file(resolved) != package.get("sha256"):
            raise HTTPException(status_code=409, detail="Production delivery package integrity check failed.")
    except OSError:
        raise HTTPException(status_code=404, detail="Production delivery package is unavailable.") from None
    return FileResponse(
        resolved, media_type="application/zip",
        filename=f"SINTU-{run_id}-delivery.zip",
    )


@app.post("/api/production/runs/{run_id}/render")
def render_approved_production_run(run_id: str, payload: ProductionRenderInput, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    owner = _production_project_owner(request)
    run = get_production_run(run_id, owner)
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    if run["status"] != "completed":
        raise HTTPException(status_code=409, detail="Production run must pass all builder/checker and final reviewer gates before rendering.")
    render_stage = next(
        (stage for stage in run.get("pipeline_stages", []) if stage.get("stage_id") == "render"),
        None,
    )
    if not render_stage or render_stage.get("status") in {"completed", "running", "blocked", "skipped"}:
        raise HTTPException(status_code=409, detail="Render stage is unavailable or already completed.")
    if run["format_id"] != payload.format_id:
        raise HTTPException(status_code=400, detail="Render format must match the approved production run format.")
    if not payload.image_ids and not payload.video_ids and not payload.timeline and not payload.timeline_items:
        raise HTTPException(status_code=400, detail="Final production render requires supplied scene images, AI video clips or a mixed media timeline; scene descriptions alone are not visuals.")
    try:
        _approve_owner_review_for_media(run_id, owner, run)
        transition_owner_media_stage(run_id, "render", "running", owner_username=owner)
    except (ValueError, PermissionError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    try:
        rendered = render_video(payload)
    except Exception as exc:
        transition_owner_media_stage(
            run_id, "render", "paused", owner_username=owner,
            issues=[f"Renderer exited before producing a verified artifact: {type(exc).__name__}"],
        )
        raise
    render_data = rendered.get("render", rendered) if isinstance(rendered, dict) else rendered
    asset_paths = []
    for image_id in payload.image_ids:
        asset_paths.append(IMAGE_DIR / f"{image_id}.jpg")
    for video_id in payload.video_ids:
        asset_paths.append(AI_VIDEO_DIR / f"{video_id}.mp4")
    for item in payload.timeline_items:
        asset_paths.append(
            (IMAGE_DIR / f"{item.asset_id}.jpg") if item.kind == "image"
            else (AI_VIDEO_DIR / f"{item.asset_id}.mp4")
        )
    for entry in payload.timeline:
        image_match = re.fullmatch(r"image:([a-f0-9]{32}):\\d{1,2}:(?:cut|fade)", entry.strip())
        video_match = re.fullmatch(r"video:([a-f0-9]{32}):.*", entry.strip())
        if image_match:
            asset_paths.append(IMAGE_DIR / f"{image_match.group(1)}.jpg")
        elif video_match:
            asset_paths.append(AI_VIDEO_DIR / f"{video_match.group(1)}.mp4")
    for item in (rendered.get("scene_images") or []):
        image_id = item.get("image_id") if isinstance(item, dict) else None
        if isinstance(image_id, str) and re.fullmatch(r"[a-f0-9]{32}", image_id):
            asset_paths.append(IMAGE_DIR / f"{image_id}.jpg")
    if payload.audio_id:
        audio_mp3 = AUDIO_DIR / f"{payload.audio_id}.mp3"
        asset_paths.append(audio_mp3 if audio_mp3.is_file() else AUDIO_DIR / f"{payload.audio_id}.wav")
    if payload.music_id:
        music_matches = list(MUSIC_DIR.glob(payload.music_id + ".*"))
        if music_matches:
            asset_paths.append(music_matches[0])
    try:
        quality_report = render_data.get("quality_report") if isinstance(render_data, dict) else None
        if not isinstance(quality_report, dict) or quality_report.get("verified") is not True:
            raise RenderFailed("Renderer did not return a verified quality report; provenance PASS withheld.")
        manifest = write_render_manifest(
            data_dir=DATA_DIR,
            run_id=run_id,
            format_id=run["format_id"],
            topic=run.get("topic", ""),
            output_path=OUTPUT_DIR / render_data["filename"],
            asset_paths=asset_paths,
            settings={
                "resolution": payload.resolution or "format-default",
                "fps": payload.fps,
                "quality": payload.quality,
                "seconds_per_scene": payload.seconds_per_scene,
                "scene_count": len(payload.scenes),
                "transition": payload.transition,
                "motion": payload.motion,
                "auto_generate_images": payload.auto_generate_images,
            },
            engines={"renderer": "FFmpeg", "image": "ComfyUI/local-or-procedural-if-requested",
                     "video": "supplied-local-clips-or-procedural-2D-if-requested"},
            quality_report=quality_report,
        )
    except Exception as exc:
        filename = render_data.get("filename") if isinstance(render_data, dict) else None
        if isinstance(filename, str) and filename and Path(filename).name == filename:
            (OUTPUT_DIR / filename).unlink(missing_ok=True)
        transition_owner_media_stage(
            run_id, "render", "paused", owner_username=owner,
            issues=["Render provenance could not be persisted."],
        )
        raise HTTPException(status_code=502, detail="Render provenance could not be saved; MP4 result is withheld.") from exc
    render_data["provenance_manifest"] = manifest["manifest_path"]
    try:
        updated = attach_render_result(run_id, rendered, owner)
    except ValueError as exc:
        transition_owner_media_stage(
            run_id, "render", "paused", owner_username=owner,
            issues=["Verified render could not be attached to its production run."],
        )
        raise HTTPException(status_code=409, detail=str(exc)) from None
    transition_owner_media_stage(
        run_id, "render", "completed", owner_username=owner,
        evidence=f"Verified render attached with provenance manifest {manifest['manifest_path']}.",
    )
    transition_owner_media_stage(run_id, "package", "running", owner_username=owner)
    transition_owner_media_stage(
        run_id, "package", "completed", owner_username=owner,
        evidence=f"Owner-scoped render package attached with provenance manifest {manifest['manifest_path']}.",
    )
    updated = get_production_run(run_id, owner)
    return {"run_id": run_id, "status": updated["status"], "render": rendered,
            "published": False, "detail": "Final MP4 rendered, provenance recorded and attached. YouTube publishing still requires separate approval."}


@app.get("/api/production-factory/runs")
def production_factory_runs(request: Request, limit: int = 20):
    """Owner-scoped production dashboard summary; never returns full script or artifact payloads."""
    if limit < 1 or limit > 100:
        raise HTTPException(status_code=400, detail="Limit must be between 1 and 100.")
    owner = _production_project_owner(request)
    runs = list_production_runs(owner, limit=limit)
    counts = {"queued": 0, "running": 0, "reviewing": 0, "paused": 0,
              "blocked": 0, "failed": 0, "completed": 0, "cancelling": 0, "cancelled": 0}
    summaries = []
    for run in runs:
        status = str(run.get("status") or "unknown")
        if status in counts:
            counts[status] += 1
        result_payload = run.get("result") if isinstance(run.get("result"), dict) else {}
        render_payload = result_payload.get("render") if isinstance(result_payload.get("render"), dict) else {}
        rendered_video_id = render_payload.get("video_id")
        safe_video_url = (
            f"/api/videos/{rendered_video_id}"
            if isinstance(rendered_video_id, str) and re.fullmatch(r"[a-f0-9]{32}", rendered_video_id)
            else None
        )
        stage_rows = run.get("pipeline_stages") or []
        stage_status_counts = {}
        for stage in stage_rows:
            stage_status = str(stage.get("status") or "unknown")
            stage_status_counts[stage_status] = stage_status_counts.get(stage_status, 0) + 1
        summaries.append({
            "run_id": run.get("id"),
            "status": status,
            "has_render": bool(result_payload.get("video_rendered") and safe_video_url),
            "video_url": safe_video_url,
            "format_id": run.get("format_id"),
            "topic": run.get("topic"),
            "current_role": run.get("current_role"),
            "created_at": run.get("created_at"),
            "updated_at": run.get("updated_at"),
            "attempt_count": run.get("attempt_count", 0),
            "cancel_requested": bool(run.get("cancel_requested")),
            "has_result": isinstance(run.get("result"), dict),
            "step_count": len(run.get("steps") or []),
            "pipeline_stage_count": len(stage_rows),
            "pipeline_stage_status": stage_status_counts,
            "pipeline_stage_execution_implemented": False,
            "pipeline_stage_role_dispatch_integrated": bool(run.get("pipeline_stage_role_dispatch_integrated", True)),
        })
    return {
        "runs": summaries,
        "summary": {
            "returned": len(summaries),
            "by_status": counts,
            "active": counts["queued"] + counts["running"] + counts["reviewing"] + counts["cancelling"],
            "needs_attention": counts["paused"] + counts["blocked"] + counts["failed"],
        },
        "publishing_enabled": False,
        "paid_auto_activation": False,
    }


@app.get("/api/production/runs/{run_id}")
def production_run_status(run_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise HTTPException(status_code=400, detail="Invalid production run ID.")
    run = get_production_run(run_id, _production_project_owner(request))
    if not run:
        raise HTTPException(status_code=404, detail="Production run not found.")
    return run
