"""Phase 3: role dashboards, self-registration and owner safety controls.

Uses the existing SINTU SQLite database and authentication middleware. No paid
service, external OTP provider, or network database is introduced.
"""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .security import RequestRateLimiter
from . import access_control

router = APIRouter(prefix="/api/phase3", tags=["Phase 3 Roles and Security"])
_REGISTRATION_LIMITER = RequestRateLimiter()
ROOT = Path(__file__).resolve().parent.parent


def database_path() -> Path:
    root = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / "sintu_studio.db"


def connect() -> sqlite3.Connection:
    path = database_path()
    if path.is_symlink():
        raise RuntimeError("SINTU SQLite database path must not be a symbolic link.")
    conn = sqlite3.connect(path, timeout=15)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    return conn


def ensure_schema() -> None:
    with connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS phase3_request_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_username TEXT NOT NULL,
                actor_role TEXT NOT NULL,
                method TEXT NOT NULL,
                route_group TEXT NOT NULL,
                status_code INTEGER NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_phase3_requests_created ON phase3_request_events(id DESC)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS phase3_owner_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS security_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER, actor_username TEXT NOT NULL,
                actor_role TEXT NOT NULL, action TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL,
                status_code INTEGER NOT NULL, ip_address TEXT NOT NULL, created_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_security_audit_created ON security_audit(id DESC)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS phase3_registration_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_emergency_stopped() -> bool:
    ensure_schema()
    with connect() as conn:
        row = conn.execute(
            "SELECT setting_value FROM phase3_owner_settings WHERE setting_key='emergency_stop'"
        ).fetchone()
    return bool(row and row["setting_value"] == "true")


def set_emergency_stop(enabled: bool, actor: str) -> None:
    ensure_schema()
    with connect() as conn:
        conn.execute("""
            INSERT INTO phase3_owner_settings(setting_key,setting_value,updated_at)
            VALUES('emergency_stop',?,?)
            ON CONFLICT(setting_key) DO UPDATE SET
                setting_value=excluded.setting_value, updated_at=excluded.updated_at
        """, ("true" if enabled else "false", _now()))
        conn.execute("""
            INSERT INTO security_audit(actor_username,actor_role,action,method,path,status_code,ip_address,created_at)
            VALUES(?,?,?,?,?,?,?,?)
        """, (actor, "owner", "emergency_stop_" + ("enabled" if enabled else "disabled"),
              "POST", "/api/phase3/owner/emergency-stop", 200, "local", _now()))
        if enabled:
            # Stop all not-yet-completed persistent studio work immediately.
            studio_db = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve() / "sintu_studio.db"
            if studio_db.exists():
                import sqlite3
                with sqlite3.connect(studio_db, timeout=20) as studio:
                    studio.row_factory = sqlite3.Row
                    pending = studio.execute("SELECT job_id,status FROM studio_jobs WHERE status IN ('pending','queued','processing')").fetchall()
                    for job in pending:
                        studio.execute("INSERT INTO studio_job_events(job_id,from_status,to_status,note,created_at) VALUES(?,?,?,?,?)",
                            (job["job_id"], job["status"], "cancelled", "Owner Emergency Stop", _now()))
                    studio.execute("UPDATE studio_jobs SET status='cancelled',updated_at=?,error_log=CASE WHEN error_log='' THEN 'Cancelled by Owner Emergency Stop' ELSE error_log || char(10) || 'Cancelled by Owner Emergency Stop' END WHERE status IN ('pending','queued','processing')", (_now(),))
                    studio.commit()


class RegistrationInput(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=12, max_length=256)


class EmergencyStopInput(BaseModel):
    enabled: bool


def _actor(request: Request) -> dict:
    return getattr(request.state, "user", None) or {}


def _require_owner(request: Request) -> dict:
    actor = _actor(request)
    if not actor.get("is_owner"):
        raise HTTPException(status_code=403, detail="केवल Sintu Kumar Owner यह कार्रवाई कर सकते हैं।")
    return actor


def _route_group(path: str) -> str:
    if "/auth/" in path:
        return "authentication"
    if "/owner/" in path:
        return "owner_control"
    if "/admin/" in path:
        return "admin_operations"
    return "role_panel"


def record_request(request: Request, status_code: int = 200) -> None:
    """Record Phase 3 endpoint traffic without making telemetry a request dependency."""
    try:
        ensure_schema()
        actor = _actor(request)
        with connect() as conn:
            conn.execute(
                "INSERT INTO phase3_request_events(actor_username,actor_role,method,route_group,status_code,created_at) VALUES(?,?,?,?,?,?)",
                (str(actor.get("username") or "anonymous")[:80],
                 str("owner" if actor.get("is_owner") else actor.get("role") or "guest")[:20],
                 request.method, _route_group(request.url.path), status_code, _now()),
            )
    except sqlite3.Error:
        pass


@router.post("/register", status_code=201)
def register_user(payload: RegistrationInput, request: Request):
    """Public registration creates a least-privilege Viewer with no feature grants."""
    ensure_schema()
    client_ip = request.client.host if request.client else "unknown"
    allowed, retry_after = _REGISTRATION_LIMITER.check(client_ip, 5, 900)
    if not allowed:
        raise HTTPException(status_code=429, detail=f"Registration rate limit exceeded. {retry_after} seconds baad try karein.")
    if os.getenv("SINTU_ALLOW_REGISTRATION", "true").strip().lower() != "true":
        raise HTTPException(status_code=403, detail="नया registration फिलहाल बंद है।")
    owner_username = os.getenv("SINTU_OWNER_USERNAME", os.getenv("SINTU_ADMIN_USERNAME", "admin")).strip()
    if payload.username.casefold() == owner_username.casefold():
        raise HTTPException(status_code=409, detail="यह username Owner account के लिए सुरक्षित है।")
    from .main import _hash_password, db, access_control

    now = _now()
    try:
        with db() as conn:
            access_control.ensure_schema(conn)
            cursor = conn.execute(
                "INSERT INTO admin_users(username,password_hash,role,is_active,is_owner,created_at) VALUES(?,?,?,?,?,?)",
                (payload.username, _hash_password(payload.password), "viewer", 1, 0, now),
            )
            user_id = cursor.lastrowid
            conn.execute(
                "INSERT INTO phase3_registration_events(username,created_at) VALUES(?,?)",
                (payload.username, now),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=409, detail="यह username पहले से मौजूद है।") from None
    record_request(request)
    return {
        "id": user_id,
        "username": payload.username,
        "role": "viewer",
        "active": True,
        "feature_grants": [],
        "message": "Registration सफल। Owner से project access मिलने के बाद ही projects दिखाई देंगे।",
    }


@router.get("/panel")
def role_panel(request: Request):
    actor = _actor(request)
    if not actor:
        raise HTTPException(status_code=401, detail="Login required.")
    username = str(actor.get("username") or "")
    role = "owner" if actor.get("is_owner") else str(actor.get("role") or "viewer")
    if role == "owner":
        record_request(request)
        return {"panel": "owner", "username": username, "display_name": "Sintu Kumar",
                "authority": "highest", "next": "/panels"}
    if role == "admin":
        record_request(request)
        return {"panel": "admin", "username": username, "permissions": actor.get("features", []),
                "scope": "Only Owner-granted modules; moderation, queue monitoring and support."}
    with connect() as conn:
        projects = []
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='phase1_projects'").fetchone():
            projects.extend(dict(row) for row in conn.execute(
                "SELECT id,topic AS name,updated_at FROM phase1_projects WHERE owner_username=? ORDER BY updated_at DESC LIMIT 50",
                (username,)).fetchall())
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_projects'").fetchone():
            projects.extend(dict(row) for row in conn.execute(
                "SELECT id,name,updated_at FROM production_projects WHERE owner_username=? ORDER BY updated_at DESC LIMIT 50",
                (username,)).fetchall())
    record_request(request)
    return {"panel": "user", "username": username, "projects": projects,
            "message": "केवल आपके अपने projects दिखाए गए हैं।"}


@router.get("/owner/overview")
def owner_overview(request: Request):
    _require_owner(request)
    ensure_schema()
    with connect() as conn:
        def count(table: str) -> int:
            exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) if exists else 0

        request_count = count("phase3_request_events")
        registrations = count("phase3_registration_events")
        users = count("admin_users")
        active_users = int(conn.execute("SELECT COUNT(*) FROM admin_users WHERE is_active=1").fetchone()[0]) if users else 0
        audit = count("security_audit")
        recent_audit = [dict(row) for row in conn.execute(
            "SELECT id,actor_username,actor_role,action,method,path,status_code,created_at FROM security_audit ORDER BY id DESC LIMIT 20"
        ).fetchall()]
        by_role = {row["role"]: row["n"] for row in conn.execute(
            "SELECT role,COUNT(*) AS n FROM admin_users WHERE is_owner=0 GROUP BY role"
        ).fetchall()} if users else {}
        accounts = []
        if users:
            for row in conn.execute("SELECT id,username,role,is_active,is_owner,created_at FROM admin_users ORDER BY id").fetchall():
                item = dict(row)
                item["features"] = access_control.list_user_features(conn, row["id"])
                accounts.append(item)
        recent_requests = [dict(row) for row in conn.execute(
            "SELECT actor_username,actor_role,route_group,status_code,created_at FROM phase3_request_events ORDER BY id DESC LIMIT 20"
        ).fetchall()]
        phase1_project_count = count("phase1_projects")
        phase2_asset_count = count("phase2_assets")
        production_project_count = count("production_projects")
    record_request(request)
    return {
        "owner": "Sintu Kumar",
        "users": {"total": users, "active": active_users, "by_role": by_role, "registrations": registrations, "accounts": accounts},
        "feature_catalog": list(access_control.FEATURES),
        "storage": {"phase1_projects": phase1_project_count, "phase2_assets": phase2_asset_count,
                    "production_projects": production_project_count, "database": str(database_path())},
        "security": {"audit_events": audit, "recent_audit": recent_audit, "emergency_stop": is_emergency_stopped()},
        "api_usage": {"tracked_phase3_requests": request_count, "recent": recent_requests,
                      "quota_note": "यह SINTU request count है; Gemini/Groq provider quota का वास्तविक आँकड़ा provider dashboard से ही सत्यापित होगा।"},
        "publishing": {"enabled": os.getenv("SINTU_EXTERNAL_PUBLISHING_ENABLED", "false").lower() == "true",
                       "requires_separate_owner_approval": True},
        "zero_cost_mode": os.getenv("SINTU_ZERO_COST_MODE", "true").strip().lower() == "true",
    }


@router.post("/owner/emergency-stop")
def owner_emergency_stop(payload: EmergencyStopInput, request: Request):
    actor = _require_owner(request)
    set_emergency_stop(payload.enabled, str(actor.get("username") or "Sintu Kumar"))
    record_request(request)
    return {"emergency_stop": payload.enabled, "media_and_publishing_actions": "blocked" if payload.enabled else "environment_gates_still_apply"}


@router.get("/admin/queue")
def admin_queue(request: Request):
    actor = _actor(request)
    if not actor or actor.get("is_owner") or actor.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin role required.")
    with connect() as conn:
        tasks_exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'").fetchone()
        task_counts = {}
        if tasks_exists:
            task_counts = {row["status"]: row["n"] for row in conn.execute(
                "SELECT status,COUNT(*) AS n FROM tasks GROUP BY status"
            ).fetchall()}
        projects_exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='production_projects'").fetchone()
        projects = int(conn.execute("SELECT COUNT(*) FROM production_projects").fetchone()[0]) if projects_exists else 0
    record_request(request)
    return {"task_counts": task_counts, "production_projects": projects,
            "scope": "Queue and moderation metadata only; no Owner settings or private user content."}
