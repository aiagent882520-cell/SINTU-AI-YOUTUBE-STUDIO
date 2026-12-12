"""Durable SQLite leases for SINTU render jobs.

Claims are serialized with BEGIN IMMEDIATE. Lease tokens fence stale workers:
a worker whose lease expired/reassigned cannot heartbeat or publish a result.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _db_path() -> Path:
    return Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve() / "sintu_studio.db"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime | None = None) -> str:
    return (value or _now()).isoformat(timespec="microseconds")


def _connect() -> sqlite3.Connection:
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def ensure_schema() -> None:
    # Serialize schema creation and migrations across API requests and workers.
    # Without the write lock, two processes can both observe a missing column
    # and race to ALTER TABLE, causing "duplicate column name" during first use.
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS studio_render_queue (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, project_id TEXT NOT NULL,
                status TEXT NOT NULL, payload_json TEXT NOT NULL, result_json TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            )
        """)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(studio_render_queue)")}
        migrations = {
            "lease_owner": "TEXT",
            "lease_token": "TEXT",
            "lease_expires_at": "TEXT",
            "heartbeat_at": "TEXT",
            "available_at": "TEXT",
            "attempts": "INTEGER NOT NULL DEFAULT 0",
            "max_attempts": "INTEGER NOT NULL DEFAULT 4",
            "last_error": "TEXT",
            "idempotency_key": "TEXT",
            "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
            "progress_json": "TEXT NOT NULL DEFAULT '{}'",
        }
        for name, declaration in migrations.items():
            if name not in columns:
                conn.execute(f"ALTER TABLE studio_render_queue ADD COLUMN {name} {declaration}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_render_queue_claim ON studio_render_queue(status, available_at, created_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_render_queue_lease ON studio_render_queue(status, lease_expires_at)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_render_queue_idempotency ON studio_render_queue(owner, idempotency_key) WHERE idempotency_key IS NOT NULL")


def _decode(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    item = dict(row)
    item["payload"] = json.loads(item.pop("payload_json"))
    item["progress"] = json.loads(item.pop("progress_json", "{}") or "{}")
    encoded = item.pop("result_json", None)
    item["result"] = json.loads(encoded) if encoded else None
    return item


def enqueue(owner: str, project_id: str, payload: dict, *, max_attempts: int = 4,
            idempotency_key: str | None = None) -> dict:
    ensure_schema()
    if not owner or not project_id or not isinstance(payload, dict):
        raise ValueError("owner, project_id and object payload are required")
    if not 1 <= int(max_attempts) <= 20:
        raise ValueError("max_attempts must be between 1 and 20")
    if idempotency_key is not None and (
        not isinstance(idempotency_key, str) or not idempotency_key.strip()
        or len(idempotency_key) > 200
    ):
        raise ValueError("idempotency_key must be 1-200 non-empty characters")
    import uuid
    item_id, now = uuid.uuid4().hex, _stamp()
    encoded_payload = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if idempotency_key is not None:
            existing = conn.execute(
                "SELECT * FROM studio_render_queue WHERE owner=? AND idempotency_key=?",
                (owner, idempotency_key),
            ).fetchone()
            if existing is not None:
                existing_item = _decode(existing)
                if existing_item["project_id"] != project_id or existing_item["payload"] != payload:
                    raise ValueError("idempotency_key was already used for a different render request")
                return existing_item
        conn.execute(
            """INSERT INTO studio_render_queue
               (id,owner,project_id,status,payload_json,created_at,updated_at,
                available_at,max_attempts,attempts,idempotency_key)
               VALUES(?,?,?,'queued',?,?,?,?,?,0,?)""",
            (item_id, owner, project_id, encoded_payload, now, now, now, max_attempts, idempotency_key),
        )
        row = conn.execute("SELECT * FROM studio_render_queue WHERE id=?", (item_id,)).fetchone()
    return _decode(row)


def recover_expired_leases(*, now: datetime | None = None) -> dict:
    """Requeue expired work or dead-letter jobs whose retry budget is exhausted."""
    ensure_schema()
    current = _stamp(now)
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """UPDATE studio_render_queue SET status='cancelled',cancel_requested=0,
               lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,
               last_error='Cancelled while recovering expired worker lease.',updated_at=?
               WHERE status='running' AND cancel_requested=1
                 AND lease_expires_at IS NOT NULL AND lease_expires_at<=?""",
            (current, current),
        )
        dead = conn.execute(
            """UPDATE studio_render_queue
               SET status='dead_letter',last_error=COALESCE(last_error,'Worker lease expired; retry budget exhausted.'),
                   lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,cancel_requested=0,updated_at=?
               WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at<=?
                 AND cancel_requested=0 AND attempts>=max_attempts""", (current, current)
        ).rowcount
        queued = conn.execute(
            """UPDATE studio_render_queue
               SET status='queued',available_at=?,last_error=CASE WHEN cancel_requested=1 THEN 'Cancelled during worker recovery.' ELSE COALESCE(last_error,'Worker lease expired; job recovered.') END,
                   lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,cancel_requested=0,updated_at=?
               WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at<=?
                 AND cancel_requested=0 AND attempts<max_attempts""", (current, current, current)
        ).rowcount
    return {"requeued": queued, "dead_lettered": dead}


def claim_next(worker_id: str, *, lease_seconds: int = 900, owner: str | None = None, project_id_prefix: str | None = None, now: datetime | None = None) -> dict | None:
    ensure_schema()
    if not worker_id or len(worker_id) > 200 or not 15 <= int(lease_seconds) <= 86400:
        raise ValueError("worker_id or lease_seconds is invalid")
    now = now or _now()
    now_s, expiry = _stamp(now), _stamp(now + timedelta(seconds=lease_seconds))
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # Reclaim expired leases inside the same write transaction as claiming.
        conn.execute(
            """UPDATE studio_render_queue SET status=CASE WHEN cancel_requested=1 THEN 'cancelled' WHEN attempts>=max_attempts THEN 'dead_letter' ELSE 'queued' END,
               available_at=?,last_error=CASE WHEN cancel_requested=1 THEN 'Cancelled while recovering expired worker lease.' ELSE COALESCE(last_error,'Worker lease expired; job recovered.') END,
               lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,cancel_requested=0,updated_at=?
               WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at<=?""",
            (now_s, now_s, now_s),
        )
        sql = "SELECT id FROM studio_render_queue WHERE status='queued' AND COALESCE(available_at,created_at)<=?"
        args: list = [now_s]
        if owner is not None:
            sql += " AND owner=?"
            args.append(owner)
        if project_id_prefix is not None:
            if not project_id_prefix or len(project_id_prefix) > 200:
                raise ValueError("project_id_prefix is invalid")
            sql += " AND project_id LIKE ?"
            args.append(project_id_prefix.replace("%", "\\%").replace("_", "\\_") + "%")
        sql += " ORDER BY created_at,id LIMIT 1"
        selected = conn.execute(sql, args).fetchone()
        if selected is None:
            return None
        token = secrets.token_urlsafe(32)
        changed = conn.execute(
            """UPDATE studio_render_queue SET status='running',lease_owner=?,lease_token=?,
               lease_expires_at=?,heartbeat_at=?,attempts=attempts+1,updated_at=?
               WHERE id=? AND status='queued'""",
            (worker_id, token, expiry, now_s, now_s, selected["id"]),
        )
        if changed.rowcount != 1:
            return None
        row = conn.execute("SELECT * FROM studio_render_queue WHERE id=?", (selected["id"],)).fetchone()
    item = _decode(row)
    item["lease_token"] = token
    return item


def claim_item(owner: str, item_id: str, worker_id: str, *, lease_seconds: int = 1800) -> dict | None:
    ensure_schema()
    if not 15 <= int(lease_seconds) <= 86400:
        raise ValueError("lease_seconds is invalid")
    now = _now()
    now_s, expiry = _stamp(now), _stamp(now + timedelta(seconds=lease_seconds))
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """UPDATE studio_render_queue SET status=CASE WHEN cancel_requested=1 THEN 'cancelled' WHEN attempts>=max_attempts THEN 'dead_letter' ELSE 'queued' END,
               available_at=?,lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,cancel_requested=0,updated_at=?
               WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at<=?""",
            (now_s, now_s, now_s),
        )
        token = secrets.token_urlsafe(32)
        changed = conn.execute(
            """UPDATE studio_render_queue SET status='running',lease_owner=?,lease_token=?,
               lease_expires_at=?,heartbeat_at=?,attempts=attempts+1,updated_at=?
               WHERE id=? AND owner=? AND status='queued' AND COALESCE(available_at,created_at)<=?""",
            (worker_id, token, expiry, now_s, now_s, item_id, owner, now_s),
        )
        if changed.rowcount != 1:
            return None
        row = conn.execute("SELECT * FROM studio_render_queue WHERE id=?", (item_id,)).fetchone()
    item = _decode(row)
    item["lease_token"] = token
    return item


def heartbeat(item_id: str, lease_token: str, *, lease_seconds: int = 1800) -> bool:
    ensure_schema()
    now = _now()
    with _connect() as conn:
        changed = conn.execute(
            """UPDATE studio_render_queue SET heartbeat_at=?,lease_expires_at=?,updated_at=?
               WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>?""",
            (_stamp(now), _stamp(now + timedelta(seconds=lease_seconds)), _stamp(now), item_id, lease_token, _stamp(now)),
        )
    return changed.rowcount == 1


def complete(item_id: str, lease_token: str, result: dict) -> bool:
    ensure_schema()
    now = _stamp()
    with _connect() as conn:
        changed = conn.execute(
            """UPDATE studio_render_queue SET status='completed',result_json=?,last_error=NULL,
               lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,updated_at=?
               WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>? AND cancel_requested=0""",
            (json.dumps(result, ensure_ascii=False), now, item_id, lease_token, now),
        )
    return changed.rowcount == 1


def fail(item_id: str, lease_token: str, error: str, *, retry_base_seconds: int = 15) -> str | None:
    ensure_schema()
    now_dt, now = _now(), _stamp()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT attempts,max_attempts,cancel_requested FROM studio_render_queue WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>?",
            (item_id, lease_token, now),
        ).fetchone()
        if row is None:
            return None
        if row["cancel_requested"]:
            conn.execute(
                "UPDATE studio_render_queue SET status='cancelled',cancel_requested=0,lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,updated_at=? WHERE id=? AND lease_token=?",
                (now, item_id, lease_token),
            )
            return "cancelled"
        retry = row["attempts"] < row["max_attempts"]
        delay = min(3600, max(1, retry_base_seconds) * (2 ** max(0, row["attempts"] - 1)))
        status = "queued" if retry else "dead_letter"
        available = _stamp(now_dt + timedelta(seconds=delay)) if retry else now
        conn.execute(
            """UPDATE studio_render_queue SET status=?,available_at=?,last_error=?,
               lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,updated_at=?
               WHERE id=? AND lease_token=?""",
            (status, available, str(error)[:2000], now, item_id, lease_token),
        )
    return status


def update_progress(item_id: str, lease_token: str, progress: dict) -> bool:
    """Merge a bounded progress checkpoint while the caller still owns the live lease."""
    ensure_schema()
    if not isinstance(progress, dict):
        raise ValueError("progress must be an object")
    now = _stamp()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT progress_json FROM studio_render_queue WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>?",
            (item_id, lease_token, now),
        ).fetchone()
        if row is None:
            return False
        current = json.loads(row["progress_json"] or "{}")
        # Preserve a bounded, append-only execution trace as well as the latest
        # checkpoint fields. This lets the Owner dashboard show what actually
        # happened across retries without growing the SQLite row indefinitely.
        previous_history = current.get("history")
        history = list(previous_history) if isinstance(previous_history, list) else []
        event = {
            key: progress[key]
            for key in ("phase", "detail", "updated_at", "render_percent",
                        "scene_completed", "scene_total", "render_reused",
                        "asset_type", "asset_completed", "asset_total", "asset_reused",
                        "video_scene_completed", "video_scene_total", "video_clip_mode",
                        "video_clips_reused", "video_clip_id", "video_provider",
                        "character_consistency_mode", "camera_direction_mode",
                        "video_clip_attempt", "video_clip_retries", "video_clip_retrying",
                        "scene_continuity_mode", "scene_continuity_warnings",
                        "scene_transition_mode", "clip_boundary_count",
                        "clip_boundary_passed", "clip_boundary_smoothness",
                        "av_sync_passed", "av_start_offset_seconds",
                        "av_duration_delta_seconds", "subtitle_cue_count",
                        "subtitle_hindi_ratio")
            if key in progress
        }
        # Keep the append-only trace useful for a restart audit: record the
        # exact asset IDs, providers, prompt hashes, byte sizes and SHA-256 values
        # for every media boundary, without copying filesystem paths or secrets.
        scene_video_clips = progress.get("scene_video_clips")
        if isinstance(scene_video_clips, list) and scene_video_clips:
            latest_clip = scene_video_clips[-1]
            if isinstance(latest_clip, dict):
                event["scene_video_clip"] = {
                    key: latest_clip[key]
                    for key in ("video_id", "provider", "prompt_sha256", "reference_image_id", "sha256", "size_bytes")
                    if key in latest_clip
                }
        scene_images = progress.get("scene_images")
        if isinstance(scene_images, list) and scene_images:
            latest_scene = scene_images[-1]
            if isinstance(latest_scene, dict):
                event["scene_image"] = {
                    key: latest_scene[key]
                    for key in ("image_id", "provider", "reference_image_id", "prompt_sha256", "sha256", "size_bytes")
                    if key in latest_scene
                }
        for field, allowed in (
            ("audio_asset", ("audio_id", "filename", "provider", "sha256", "size_bytes")),
            ("music_asset", ("music_id", "filename", "provider", "sha256", "size_bytes")),
            ("verified_render", ("video_id", "filename", "provider", "sha256", "size_bytes",
                                 "manifest_sha256", "verified")),
            ("delivery_package", ("filename", "sha256", "size_bytes", "file_count", "verified")),
        ):
            artifact = progress.get(field)
            if isinstance(artifact, dict):
                event[field] = {
                    key: artifact[key] for key in allowed
                    if key in artifact and isinstance(artifact[key], (str, int, float, bool))
                }
        if event:
            history.append(event)
            history = history[-100:]
        current.update(progress)
        if history:
            current["history"] = history
        encoded = json.dumps(current, ensure_ascii=False, sort_keys=True)
        changed = conn.execute(
            "UPDATE studio_render_queue SET progress_json=?,updated_at=? WHERE id=? AND status='running' AND lease_token=? AND lease_expires_at>?",
            (encoded, now, item_id, lease_token, now),
        )
        return changed.rowcount == 1


def get_item(owner: str, item_id: str) -> dict | None:
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM studio_render_queue WHERE id=? AND owner=?", (item_id, owner)).fetchone()
    return _decode(row)


def cancel_queued(owner: str, item_id: str) -> dict | None:
    """Cancel only work that has not been leased; active renders require worker fencing."""
    ensure_schema()
    now = _stamp()
    with _connect() as conn:
        changed = conn.execute(
            """UPDATE studio_render_queue SET status='cancelled',updated_at=?
               WHERE id=? AND owner=? AND status='queued'""",
            (now, item_id, owner),
        )
        if changed.rowcount != 1:
            return None
        row = conn.execute("SELECT * FROM studio_render_queue WHERE id=?", (item_id,)).fetchone()
    return _decode(row)



def cancellation_requested(item_id: str, lease_token: str) -> bool:
    """Read a durable cancellation intent fenced by the active lease."""
    ensure_schema()
    with _connect() as conn:
        row = conn.execute(
            "SELECT cancel_requested FROM studio_render_queue WHERE id=? AND status='running' AND lease_token=?",
            (item_id, lease_token),
        ).fetchone()
    return bool(row and row["cancel_requested"])


def request_cancel(owner: str, item_id: str) -> dict | None:
    """Cancel queued work or persist cancellation intent for its active lease owner."""
    ensure_schema()
    now = _stamp()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE studio_render_queue SET status='cancelled',updated_at=? WHERE id=? AND owner=? AND status='queued'",
            (now, item_id, owner),
        )
        conn.execute(
            "UPDATE studio_render_queue SET cancel_requested=1,updated_at=? WHERE id=? AND owner=? AND status='running' AND cancel_requested=0",
            (now, item_id, owner),
        )
        row = conn.execute("SELECT * FROM studio_render_queue WHERE id=? AND owner=?", (item_id, owner)).fetchone()
    return _decode(row)


def finalize_cancelled(item_id: str, lease_token: str) -> bool:
    """Commit cancellation only after renderer cleanup has unwound."""
    ensure_schema()
    now = _stamp()
    with _connect() as conn:
        changed = conn.execute(
            "UPDATE studio_render_queue SET status='cancelled',cancel_requested=0,lease_owner=NULL,lease_token=NULL,lease_expires_at=NULL,heartbeat_at=NULL,updated_at=? WHERE id=? AND status='running' AND lease_token=? AND cancel_requested=1 AND lease_expires_at>?",
            (now, item_id, lease_token, now),
        )
    return changed.rowcount == 1


def list_items(owner: str, *, project_id_prefix: str | None = None, limit: int = 50) -> list[dict]:
    """List a bounded, owner-scoped queue view without exposing lease tokens."""
    ensure_schema()
    if not owner or not 1 <= int(limit) <= 200:
        raise ValueError("owner and limit between 1 and 200 are required")
    sql = "SELECT * FROM studio_render_queue WHERE owner=?"
    args: list = [owner]
    if project_id_prefix is not None:
        if not project_id_prefix or len(project_id_prefix) > 200:
            raise ValueError("project_id_prefix is invalid")
        sql += " AND project_id LIKE ? ESCAPE '\\'"
        args.append(project_id_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
    sql += " ORDER BY created_at DESC,id DESC LIMIT ?"
    args.append(int(limit))
    with _connect() as conn:
        rows = conn.execute(sql, args).fetchall()
    items = []
    for row in rows:
        item = _decode(row)
        item.pop("lease_token", None)
        items.append(item)
    return items
