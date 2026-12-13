"""Persistent format-aware worker/checker production runtime.

Each specialist and checker is a separate model invocation. The runtime is local-first,
records every result, stops on failed quality gates, and never publishes automatically.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone, timedelta
import time
from pathlib import Path
from typing import Any

from .studio_scope import get_format, production_plan
from .agent_orchestrator import format_team
from .agents import AGENTS
from .management_hierarchy import SENIOR_MANAGER_NAMES, management_hierarchy
from .ai_brain import generate_text, ProviderNotConfigured, ProviderRequestError
from .documentary_research import DOCUMENTARY_FORMAT_IDS, validate_documentary_evidence_for_production, build_research_prompt_context
from .research_evidence_store import get_research_evidence
from .research_discovery import discover_research_sources, ResearchDiscoveryError
from .production_factory_orchestrator import route_specialist_roles

DATA_DIR = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "production_runtime.sqlite3"
RESEARCH_EVIDENCE_DB_PATH = DATA_DIR / "sintu_studio.db"
# Initial attempt plus at most two checker-guided revisions.
try:
    MAX_REVISION_ATTEMPTS = max(0, min(2, int(os.getenv('SINTU_MAX_REVISION_ATTEMPTS', '2'))))
except ValueError:
    MAX_REVISION_ATTEMPTS = 2
REVIEWERS = [
    "Video Quality Reviewer",
    "Audio Quality Reviewer",
    "Visual Consistency Reviewer",
    "Copyright & Originality Reviewer",
    "Final Approval Reviewer",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_runtime_db() -> None:
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""CREATE TABLE IF NOT EXISTS production_runs (
            id TEXT PRIMARY KEY, format_id TEXT NOT NULL, topic TEXT NOT NULL,
            status TEXT NOT NULL, current_role TEXT, result_json TEXT,
            error TEXT, owner_username TEXT NOT NULL DEFAULT 'local',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(production_runs)").fetchall()}
        if "owner_username" not in columns:
            conn.execute("ALTER TABLE production_runs ADD COLUMN owner_username TEXT NOT NULL DEFAULT 'local'")
        for column, definition in (
            ("cancel_requested", "INTEGER NOT NULL DEFAULT 0"),
            ("worker_token", "TEXT"),
            ("lease_expires_at", "TEXT"),
            ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if column not in columns:
                conn.execute(f"ALTER TABLE production_runs ADD COLUMN {column} {definition}")
        conn.execute("""CREATE TABLE IF NOT EXISTS production_run_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            owner_username TEXT NOT NULL,
            from_status TEXT,
            to_status TEXT NOT NULL,
            event_type TEXT NOT NULL,
            details TEXT,
            created_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_production_run_events_owner ON production_run_events(run_id, owner_username, id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS production_steps (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
            sequence INTEGER NOT NULL, role TEXT NOT NULL, step_type TEXT NOT NULL,
            status TEXT NOT NULL, input_text TEXT, output_text TEXT,
            evidence_json TEXT, issues_json TEXT, attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            FOREIGN KEY(run_id) REFERENCES production_runs(id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_production_steps_run ON production_steps(run_id, sequence)")
        conn.execute("""CREATE TABLE IF NOT EXISTS production_pipeline_stages (
            run_id TEXT NOT NULL, sequence INTEGER NOT NULL, stage_id TEXT NOT NULL,
            department TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            approval TEXT NOT NULL, evidence TEXT, issues_json TEXT NOT NULL DEFAULT '[]',
            started_at TEXT, completed_at TEXT, updated_at TEXT NOT NULL,
            PRIMARY KEY(run_id, stage_id), UNIQUE(run_id, sequence),
            FOREIGN KEY(run_id) REFERENCES production_runs(id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pipeline_stages_run ON production_pipeline_stages(run_id, sequence)")
        conn.execute("""CREATE TABLE IF NOT EXISTS production_youtube_analytics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            owner_username TEXT NOT NULL,
            youtube_video_id TEXT NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            metrics_json TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'YouTube Analytics API',
            captured_at TEXT NOT NULL,
            UNIQUE(run_id,youtube_video_id,start_date,end_date),
            FOREIGN KEY(run_id) REFERENCES production_runs(id)
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_production_youtube_analytics_owner ON production_youtube_analytics(run_id,owner_username,captured_at)")
        # Backfill pre-ledger runs without inventing historical stage completion.
        from .production_factory_orchestrator import _STAGE_DEFINITIONS
        legacy_runs = conn.execute(
            """SELECT id,owner_username,status,updated_at FROM production_runs
               WHERE NOT EXISTS (
                   SELECT 1 FROM production_pipeline_stages s
                   WHERE s.run_id=production_runs.id
               )"""
        ).fetchall()
        for legacy in legacy_runs:
            for sequence, (stage_id, _name, department, _capabilities, approval) in enumerate(_STAGE_DEFINITIONS, 1):
                if legacy["status"] == "completed" and stage_id == "owner_review":
                    stage_status = "awaiting_owner"
                    issues = ["Legacy run requires explicit Owner approval before local media generation."]
                elif legacy["status"] == "completed" and sequence < 16:
                    stage_status = "skipped"
                    issues = ["Legacy run predates stage-level tracking; no per-stage evidence is available."]
                else:
                    stage_status = "pending"
                    issues = []
                conn.execute(
                    """INSERT INTO production_pipeline_stages
                       (run_id,sequence,stage_id,department,status,approval,issues_json,updated_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (legacy["id"], sequence, stage_id, department, stage_status,
                     approval, json.dumps(issues, ensure_ascii=False), legacy["updated_at"]),
                )
            conn.execute(
                """INSERT INTO production_run_events
                   (run_id,owner_username,from_status,to_status,event_type,details,created_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (legacy["id"], legacy["owner_username"], legacy["status"], legacy["status"],
                 "pipeline_ledger_backfilled",
                 "Legacy run received a 21-stage ledger; historical stage completion was not inferred.",
                 legacy["updated_at"]),
            )


def _selected_format(format_id: str) -> dict[str, Any] | None:
    if format_id == "__agent_catalog__":
        return {
            "id": format_id,
            "name": "Complete 61 Specialists + 5 Senior Agents Validation",
            "aspect_ratio": "16:9",
            "recommended_resolution": "1920x1080",
            "roles": list(AGENTS),
        }
    return get_format(format_id)


def create_run(format_id: str, topic: str, owner_username: str = "local") -> dict[str, Any]:
    selected = _selected_format(format_id)
    if not selected:
        raise ValueError("Unknown video format.")
    topic = (topic or "").strip()
    owner_username = (owner_username or "").strip()
    if not owner_username or len(owner_username) > 120:
        raise ValueError("Production run owner is invalid.")
    if not topic or len(topic) > 5000:
        raise ValueError("Topic must contain 1 to 5000 characters.")
    init_runtime_db()
    run_id = uuid.uuid4().hex
    now = _now()
    with _connect() as conn:
        conn.execute("""INSERT INTO production_runs
            (id,format_id,topic,status,owner_username,created_at,updated_at) VALUES(?,?,?,?,?,?,?)""",
            (run_id, format_id, topic, "queued", owner_username, now, now))
        _event(conn, run_id, owner_username, None, "queued", "run_created", "Production run created.")
        # Persist the stage contract separately from the legacy specialist/checker worker.
        from .production_factory_orchestrator import _STAGE_DEFINITIONS
        for sequence, (stage_id, _name, department, _capabilities, approval) in enumerate(_STAGE_DEFINITIONS, 1):
            conn.execute(
                """INSERT INTO production_pipeline_stages
                   (run_id,sequence,stage_id,department,status,approval,updated_at)
                   VALUES(?,?,?,?,?,?,?)""",
                (run_id, sequence, stage_id, department, "pending", approval, now),
            )
        _event(conn, run_id, owner_username, None, "queued", "pipeline_ledger_created",
               "Persisted 21-stage ledger; existing specialist/checker roles advance mapped stages, while media and post-production stages remain pending.")
    return get_run(run_id, owner_username)



def list_runs(owner_username: str = "local", limit: int = 20) -> list[dict[str, Any]]:
    """Return recent production runs for the authenticated owner, newest first."""
    init_runtime_db()
    safe_limit = max(1, min(int(limit), 100))
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id FROM production_runs WHERE owner_username=? ORDER BY updated_at DESC LIMIT ?",
            (owner_username, safe_limit),
        ).fetchall()
    return [run for row in rows if (run := get_run(row["id"], owner_username)) is not None]


def list_queued_runs(limit: int = 10) -> list[dict[str, str]]:
    """Return only queued work for the durable supervisor; paused runs require human review."""
    init_runtime_db()
    safe_limit = max(1, min(int(limit), 50))
    with _connect() as conn:
        rows = conn.execute(
            """SELECT id, owner_username FROM production_runs
               WHERE status='queued' AND cancel_requested=0
               ORDER BY created_at ASC LIMIT ?""",
            (safe_limit,),
        ).fetchall()
    return [{"id": row["id"], "owner_username": row["owner_username"]} for row in rows]



WORKER_LEASE_SECONDS = 900
MODEL_CALL_TIMEOUT_SECONDS = 300


class ProductionRunCancelled(Exception):
    """Raised when a worker loses ownership or its run is cancelled."""


class ProductionRunTimeout(Exception):
    """Raised when a model invocation exceeds the configured runtime budget."""


def _event(conn, run_id: str, owner: str, old_status: str | None,
           new_status: str, event_type: str, details: str | None = None) -> None:
    conn.execute(
        """INSERT INTO production_run_events
           (run_id,owner_username,from_status,to_status,event_type,details,created_at)
           VALUES(?,?,?,?,?,?,?)""",
        (run_id, owner, old_status, new_status, event_type, details, _now()),
    )


def _claim_run(run_id: str, owner_username: str | None = None) -> bool:
    """Atomically claim one queued/paused run and issue a fenced worker lease."""
    init_runtime_db()
    token = uuid.uuid4().hex
    now = datetime.now(timezone.utc)
    lease = (now + timedelta(seconds=WORKER_LEASE_SECONDS)).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        query = "SELECT status,owner_username FROM production_runs WHERE id=?"
        row = conn.execute(query, (run_id,)).fetchone()
        if not row or (owner_username is not None and row["owner_username"] != owner_username):
            return False
        if row["status"] not in {"queued", "paused"}:
            return False
        changed = conn.execute(
            """UPDATE production_runs SET status='running',current_role=NULL,error=NULL,
               worker_token=?,lease_expires_at=?,cancel_requested=0,
               attempt_count=attempt_count+1,updated_at=?
               WHERE id=? AND status IN ('queued','paused')""",
            (token, lease, _now(), run_id),
        ).rowcount
        if changed == 1:
            _event(conn, run_id, row["owner_username"], row["status"], "running",
                   "worker_claimed", "Atomic worker claim with fenced lease.")
    return changed == 1


def _worker_token(run_id: str, owner_username: str | None = None) -> str | None:
    with _connect() as conn:
        if owner_username is None:
            row = conn.execute("SELECT worker_token FROM production_runs WHERE id=?", (run_id,)).fetchone()
        else:
            row = conn.execute("SELECT worker_token FROM production_runs WHERE id=? AND owner_username=?",
                               (run_id, owner_username)).fetchone()
    return row["worker_token"] if row else None


def _renew_worker_lease(run_id: str, token: str) -> bool:
    now = _now()
    lease = (datetime.now(timezone.utc) + timedelta(seconds=WORKER_LEASE_SECONDS)).isoformat()
    with _connect() as conn:
        changed = conn.execute(
            """UPDATE production_runs SET lease_expires_at=?,updated_at=?
               WHERE id=? AND worker_token=? AND cancel_requested=0
               AND lease_expires_at>=? AND status IN ('running','reviewing')""",
            (lease, now, run_id, token, now),
        ).rowcount
    return changed == 1

def _audit_worker_event(run_id: str, owner_username: str | None, token: str,
                        event_type: str, details: str) -> None:
    """Append an event only while this worker still owns a live, uncancelled lease."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT owner_username,status,worker_token,cancel_requested,lease_expires_at "
            "FROM production_runs WHERE id=?", (run_id,)
        ).fetchone()
        if (not row or (owner_username is not None and row["owner_username"] != owner_username)
                or row["worker_token"] != token or row["cancel_requested"]
                or not row["lease_expires_at"] or row["lease_expires_at"] < _now()):
            raise ProductionRunCancelled("Worker ownership lost before audit event.")
        _event(conn, run_id, row["owner_username"], row["status"], row["status"],
               event_type, details)


def _cancellation_requested(run_id: str, owner_username: str | None, token: str) -> bool:
    with _connect() as conn:
        if owner_username is None:
            row = conn.execute("SELECT status,cancel_requested,worker_token,lease_expires_at FROM production_runs WHERE id=?",
                               (run_id,)).fetchone()
        else:
            row = conn.execute("SELECT status,cancel_requested,worker_token,lease_expires_at FROM production_runs WHERE id=? AND owner_username=?",
                               (run_id, owner_username)).fetchone()
    return (not row or row["worker_token"] != token or bool(row["cancel_requested"])
            or row["status"] in {"cancelling", "cancelled"}
            or not row["lease_expires_at"] or row["lease_expires_at"] < _now())


def _finish_cancel(run_id: str, owner_username: str | None, token: str | None = None) -> bool:
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if token is None:
            row = conn.execute("SELECT status,owner_username FROM production_runs WHERE id=?",
                               (run_id,)).fetchone()
        else:
            row = conn.execute("SELECT status,owner_username FROM production_runs WHERE id=? AND worker_token=?",
                               (run_id, token)).fetchone()
        if not row or (owner_username is not None and row["owner_username"] != owner_username):
            return False
        changed = conn.execute(
            """UPDATE production_runs SET status='cancelled',cancel_requested=1,
               current_role=NULL,error='Cancelled by owner.',worker_token=NULL,
               lease_expires_at=NULL,updated_at=?
               WHERE id=? AND status IN ('cancelling','queued','paused')""",
            (_now(), run_id),
        ).rowcount
        if changed:
            paused_stages = conn.execute(
                """UPDATE production_pipeline_stages SET status='paused',updated_at=?
                   WHERE run_id=? AND status='running'""", (_now(), run_id)
            ).rowcount
            if paused_stages:
                _event(conn, run_id, row["owner_username"], "running", "paused",
                       "pipeline_checkpoint_cancelled", f"paused_stage_count={paused_stages}")
            _event(conn, run_id, row["owner_username"], row["status"], "cancelled",
                   "cancellation_completed", "Worker stopped at a safe checkpoint; partial outputs were preserved.")
    return changed == 1


def request_cancel(run_id: str, owner_username: str) -> dict[str, Any] | None:
    """Owner-scoped, idempotent cancellation request; running providers stop at safe boundaries."""
    init_runtime_db()
    terminal = False
    target = None
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status,owner_username,cancel_requested FROM production_runs WHERE id=? AND owner_username=?",
                           (run_id, owner_username)).fetchone()
        if not row:
            return None
        status = row["status"]
        if status in {"completed", "failed", "blocked", "cancelled"}:
            terminal = True
        else:
            if status in {"queued", "paused"}:
                target = "cancelled"
                conn.execute(
                    """UPDATE production_runs SET status='cancelled',cancel_requested=1,
                       current_role=NULL,error='Cancelled by owner.',worker_token=NULL,
                       lease_expires_at=NULL,updated_at=? WHERE id=? AND owner_username=?""",
                    (_now(), run_id, owner_username),
                )
            else:
                target = "cancelling"
                conn.execute(
                    """UPDATE production_runs SET status='cancelling',cancel_requested=1,
                       error='Cancellation requested; waiting for the active worker safe point.',
                       updated_at=? WHERE id=? AND owner_username=? AND status IN ('running','reviewing','cancelling')""",
                    (_now(), run_id, owner_username),
                )
            if not row["cancel_requested"]:
                _event(conn, run_id, owner_username, status, target, "cancel_requested",
                       "Owner requested cancellation; no completed outputs are deleted.")
    if terminal:
        return get_run(run_id, owner_username)
    return get_run(run_id, owner_username)

def list_run_events(run_id: str, owner_username: str) -> list[dict[str, Any]] | None:
    init_runtime_db()
    with _connect() as conn:
        exists = conn.execute("SELECT 1 FROM production_runs WHERE id=? AND owner_username=?",
                              (run_id, owner_username)).fetchone()
        if not exists:
            return None
        rows = conn.execute(
            """SELECT from_status,to_status,event_type,details,created_at
               FROM production_run_events WHERE run_id=? AND owner_username=? ORDER BY id""",
            (run_id, owner_username),
        ).fetchall()
    return [dict(row) for row in rows]


def record_youtube_analytics_snapshot(
    run_id: str,
    owner_username: str,
    youtube_video_id: str,
    start_date: str,
    end_date: str,
    metrics: dict[str, Any],
) -> dict[str, Any]:
    """Persist official per-video YouTube metrics against an Owner-scoped production run."""
    if not re.fullmatch(r"[a-f0-9]{32}", str(run_id or "")):
        raise ValueError("Production run ID is invalid.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", str(youtube_video_id or "")):
        raise ValueError("YouTube video ID is invalid.")
    try:
        start = datetime.strptime(start_date, "%Y-%m-%d").date()
        end = datetime.strptime(end_date, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValueError("Analytics dates must use YYYY-MM-DD.") from None
    if end < start or (end - start).days > 364:
        raise ValueError("Analytics date range must be ordered and no longer than 365 days.")
    allowed = {
        "views", "estimatedMinutesWatched", "averageViewDuration",
        "subscribersGained", "subscribersLost", "estimatedRevenue",
        "estimatedAdRevenue", "estimatedRedPartnerRevenue", "grossRevenue",
        "adImpressions", "playbackBasedCpm",
    }
    if not isinstance(metrics, dict) or not metrics or set(metrics) - allowed:
        raise ValueError("Analytics metrics are empty or contain unsupported fields.")
    clean_metrics: dict[str, int | float] = {}
    for key, value in metrics.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("Analytics metric values must be numeric.")
        numeric = float(value)
        if numeric < 0 or numeric != numeric or numeric in (float("inf"), float("-inf")):
            raise ValueError("Analytics metric values must be finite and non-negative.")
        clean_metrics[key] = int(numeric) if key in {"views", "subscribersGained", "subscribersLost", "adImpressions"} else numeric
    init_runtime_db()
    now = _now()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute(
            "SELECT status FROM production_runs WHERE id=? AND owner_username=?",
            (run_id, owner_username),
        ).fetchone()
        if not run:
            raise LookupError("Production run not found for this Owner.")
        if run["status"] != "completed":
            raise ValueError("Analytics can only be attached to a completed production run.")
        conn.execute(
            """INSERT INTO production_youtube_analytics
               (run_id,owner_username,youtube_video_id,start_date,end_date,metrics_json,source,captured_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(run_id,youtube_video_id,start_date,end_date) DO UPDATE SET
               metrics_json=excluded.metrics_json,source=excluded.source,captured_at=excluded.captured_at""",
            (run_id, owner_username, youtube_video_id, start.isoformat(), end.isoformat(),
             json.dumps(clean_metrics, sort_keys=True, allow_nan=False), "YouTube Analytics API", now),
        )
        _event(conn, run_id, owner_username, run["status"], run["status"],
               "youtube_analytics_snapshot_recorded",
               f"video_id={youtube_video_id}; range={start.isoformat()}..{end.isoformat()}; metrics={','.join(sorted(clean_metrics))}")
        row = conn.execute(
            """SELECT run_id,youtube_video_id,start_date,end_date,metrics_json,source,captured_at
               FROM production_youtube_analytics
               WHERE run_id=? AND owner_username=? AND youtube_video_id=? AND start_date=? AND end_date=?""",
            (run_id, owner_username, youtube_video_id, start.isoformat(), end.isoformat()),
        ).fetchone()
    result = dict(row)
    result["metrics"] = json.loads(result.pop("metrics_json"))
    return result


def list_youtube_analytics_snapshots(run_id: str, owner_username: str) -> list[dict[str, Any]] | None:
    init_runtime_db()
    with _connect() as conn:
        exists = conn.execute("SELECT 1 FROM production_runs WHERE id=? AND owner_username=?",
                              (run_id, owner_username)).fetchone()
        if not exists:
            return None
        rows = conn.execute(
            """SELECT youtube_video_id,start_date,end_date,metrics_json,source,captured_at
               FROM production_youtube_analytics WHERE run_id=? AND owner_username=?
               ORDER BY captured_at DESC""",
            (run_id, owner_username),
        ).fetchall()
    snapshots = []
    for row in rows:
        item = dict(row)
        item["metrics"] = json.loads(item.pop("metrics_json"))
        snapshots.append(item)
    return snapshots



def complete_owner_evidence_stage(
    run_id: str,
    owner_username: str,
    stage_id: str,
    evidence: str,
) -> dict[str, Any] | None:
    """Complete a post-render publishing/analytics/learning checkpoint from verified Owner-scoped evidence."""
    allowed = {"publishing", "analytics_earnings", "learning"}
    if stage_id not in allowed:
        raise ValueError("Only publishing, analytics_earnings or learning evidence checkpoints are supported.")
    if not owner_username or len(owner_username) > 120:
        raise ValueError("Owner username is invalid.")
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 12000:
        raise ValueError("A bounded, non-empty evidence record is required.")
    init_runtime_db()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute(
            "SELECT owner_username,status,cancel_requested,result_json FROM production_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        stage = conn.execute(
            "SELECT sequence,status,approval FROM production_pipeline_stages WHERE run_id=? AND stage_id=?",
            (run_id, stage_id),
        ).fetchone()
        if not run or run["owner_username"] != owner_username or not stage:
            return None
        if run["status"] != "completed" or run["cancel_requested"]:
            raise PermissionError("Post-render evidence requires a completed, uncancelled Owner-scoped production run.")
        if stage_id == "publishing" and stage["approval"] != "owner_required":
            raise PermissionError("Publishing must remain an explicit Owner-gated stage.")
        if stage_id != "publishing" and stage["approval"] == "owner_required":
            raise PermissionError("Unexpected Owner-only approval policy for analytics evidence.")
        earlier = conn.execute(
            """SELECT stage_id,status FROM production_pipeline_stages
               WHERE run_id=? AND sequence<? ORDER BY sequence""",
            (run_id, stage["sequence"]),
        ).fetchall()
        incomplete = [item["stage_id"] for item in earlier if item["status"] not in {"completed", "skipped"}]
        if incomplete:
            raise ValueError("Earlier pipeline stages are incomplete: " + ", ".join(incomplete[:5]))
        if stage["status"] == "completed":
            conn.commit()
            return get_run(run_id, owner_username)
        if stage["status"] not in {"pending", "awaiting_owner", "paused"}:
            raise ValueError("Evidence checkpoint is not in a completable state.")
        previous_status = stage["status"]
        if stage_id == "publishing" and stage["status"] == "pending":
            conn.execute(
                "UPDATE production_pipeline_stages SET status='awaiting_owner',updated_at=? WHERE run_id=? AND stage_id=?",
                (_now(), run_id, stage_id),
            )
            _event(conn, run_id, owner_username, "pending", "awaiting_owner",
                   "pipeline_owner_gate", "Publishing completion follows a verified upload and authenticated Owner action.")
            previous_status = "awaiting_owner"
        now = _now()
        conn.execute(
            """UPDATE production_pipeline_stages SET status='completed',evidence=?,issues_json='[]',
               completed_at=?,updated_at=? WHERE run_id=? AND stage_id=?""",
            (evidence.strip(), now, now, run_id, stage_id),
        )
        _event(conn, run_id, owner_username, previous_status, "completed",
               "owner_evidence_stage_completed",
               f"stage={stage_id}; evidence_sha256={hashlib.sha256(evidence.encode('utf-8')).hexdigest()}")
        result_payload = json.loads(run["result_json"] or "null")
        if isinstance(result_payload, dict):
            dispatch = result_payload.get("pipeline_dispatch")
            if isinstance(dispatch, dict):
                for key in ("completed_stage_ids", "skipped_stage_ids", "awaiting_owner_stage_ids"):
                    dispatch[key] = [item for item in dispatch.get(key, []) if item != stage_id]
                dispatch.setdefault("completed_stage_ids", []).append(stage_id)
                dispatch["deferred_stage_ids"] = [
                    item for item in dispatch.get("deferred_stage_ids", []) if item != stage_id
                ]
                conn.execute(
                    "UPDATE production_runs SET result_json=?,updated_at=? WHERE id=? AND owner_username=?",
                    (json.dumps(result_payload, ensure_ascii=False), now, run_id, owner_username),
                )
    return get_run(run_id, owner_username)


def recover_stale_runs() -> int:
    """Fence expired workers and return their runs to a safe resumable/cancelled state."""
    init_runtime_db()
    now = _now()
    recovered = 0
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """SELECT id,owner_username,status,cancel_requested FROM production_runs
               WHERE status IN ('running','reviewing','cancelling') AND lease_expires_at IS NOT NULL
               AND lease_expires_at < ?""", (now,)
        ).fetchall()
        for row in rows:
            target = "cancelled" if row["cancel_requested"] else "paused"
            error = ("Cancellation completed after the worker lease expired."
                     if target == "cancelled" else
                     "Worker lease expired; run paused for safe checkpoint recovery.")
            changed = conn.execute(
                """UPDATE production_runs SET status=?,error=?,worker_token=NULL,
                   lease_expires_at=NULL,current_role=NULL,updated_at=?
                   WHERE id=? AND status IN ('running','reviewing','cancelling') AND lease_expires_at < ?""",
                (target, error, now, row["id"], now),
            ).rowcount
            if changed:
                _event(conn, row["id"], row["owner_username"], row["status"], target,
                       "stale_worker_recovered", error)
                if target == "paused":
                    stage_rows = conn.execute(
                        """UPDATE production_pipeline_stages SET status='paused',updated_at=?
                           WHERE run_id=? AND status='running'""",
                        (now, row["id"]),
                    ).rowcount
                    if stage_rows:
                        _event(conn, row["id"], row["owner_username"], "running", "paused",
                               "pipeline_checkpoint_recovered",
                               f"paused_stage_count={stage_rows}; incomplete work must be revalidated")
                recovered += 1
    return recovered


def get_run(run_id: str, owner_username: str | None = None) -> dict[str, Any] | None:
    # Polling a run also acts as a bounded watchdog for expired worker leases.
    recover_stale_runs()
    init_runtime_db()
    with _connect() as conn:
        if owner_username is None:
            row = conn.execute("SELECT * FROM production_runs WHERE id=?", (run_id,)).fetchone()
        else:
            row = conn.execute("SELECT * FROM production_runs WHERE id=? AND owner_username=?",
                               (run_id, owner_username)).fetchone()
        if not row:
            return None
        steps = conn.execute("SELECT sequence,role,step_type,status,output_text,evidence_json,issues_json,attempts FROM production_steps WHERE run_id=? ORDER BY sequence", (run_id,)).fetchall()
        pipeline_stages = conn.execute(
            """SELECT sequence,stage_id,department,status,approval,evidence,issues_json,
                      started_at,completed_at,updated_at
               FROM production_pipeline_stages WHERE run_id=? ORDER BY sequence""", (run_id,)
        ).fetchall()
    result = dict(row)
    result["result"] = json.loads(result.pop("result_json") or "null")
    result["pipeline_stages"] = []
    for item in pipeline_stages:
        stage = dict(item)
        stage["issues"] = json.loads(stage.pop("issues_json") or "[]")
        result["pipeline_stages"].append(stage)
    has_dispatch = bool(
        isinstance(result.get("result"), dict) and result["result"].get("pipeline_dispatch")
    )
    # Role dispatch exists, but the complete 21-stage lifecycle is not yet implemented.
    result["pipeline_stage_execution_implemented"] = False
    result["pipeline_stage_evidence_enforced"] = True
    result["pipeline_stage_role_dispatch_integrated"] = has_dispatch
    result["pipeline_stage_execution_scope"] = (
        "specialist/checker creative-package execution plus Owner-authorized local media and evidence-gated publishing/analytics checkpoints"
        if has_dispatch else "pipeline ledger only; no execution dispatch recorded"
    )
    result["steps"] = []
    for item in steps:
        step = dict(item)
        step["evidence"] = json.loads(step.pop("evidence_json") or "[]")
        step["issues"] = json.loads(step.pop("issues_json") or "[]")
        result["steps"].append(step)
    return result


def claim_next_pipeline_stage(
    run_id: str,
    *,
    owner_username: str,
    worker_token: str,
) -> dict[str, Any] | None:
    """Atomically claim the next ordered stage or surface its explicit Owner gate."""
    if not owner_username or not worker_token:
        raise ValueError("Owner and worker lease are required.")
    init_runtime_db()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute(
            """SELECT owner_username,status,worker_token,cancel_requested,lease_expires_at
               FROM production_runs WHERE id=?""", (run_id,)
        ).fetchone()
        now = _now()
        if (not run or run["owner_username"] != owner_username
                or run["status"] not in {"running", "reviewing"}
                or run["worker_token"] != worker_token or run["cancel_requested"]
                or not run["lease_expires_at"] or run["lease_expires_at"] < now):
            raise ProductionRunCancelled("A live fenced run lease is required to claim a pipeline stage.")
        stage = conn.execute(
            """SELECT sequence,stage_id,department,status,approval
               FROM production_pipeline_stages WHERE run_id=? AND status NOT IN ('completed','skipped')
               ORDER BY sequence LIMIT 1""", (run_id,)
        ).fetchone()
        if not stage:
            return None
        if stage["status"] in {"blocked", "awaiting_owner", "running"}:
            return dict(stage)
        previous = conn.execute(
            """SELECT stage_id FROM production_pipeline_stages
               WHERE run_id=? AND sequence<? AND status NOT IN ('completed','skipped')
               ORDER BY sequence LIMIT 1""", (run_id, stage["sequence"])
        ).fetchone()
        if previous:
            raise ValueError("Pipeline order violation; earlier stage is not complete.")
        if stage["approval"] == "owner_required":
            conn.execute(
                """UPDATE production_pipeline_stages SET status='awaiting_owner',updated_at=?
                   WHERE run_id=? AND stage_id=? AND status IN ('pending','paused')""",
                (now, run_id, stage["stage_id"]),
            )
            _event(conn, run_id, owner_username, stage["status"], "awaiting_owner",
                   "pipeline_owner_gate", f"stage={stage['stage_id']}; worker cannot self-approve")
            stage = dict(stage)
            stage["status"] = "awaiting_owner"
            return stage
        changed = conn.execute(
            """UPDATE production_pipeline_stages SET status='running',
               started_at=COALESCE(started_at,?),updated_at=?
               WHERE run_id=? AND stage_id=? AND status IN ('pending','paused')""",
            (now, now, run_id, stage["stage_id"]),
        ).rowcount
        if changed:
            _event(conn, run_id, owner_username, stage["status"], "running",
                   "pipeline_stage_claimed", f"stage={stage['stage_id']}; sequence={stage['sequence']}")
            stage = dict(stage)
            stage["status"] = "running"
        return stage


def transition_pipeline_stage(
    run_id: str,
    stage_id: str,
    status: str,
    *,
    owner_username: str,
    worker_token: str | None = None,
    evidence: str | None = None,
    issues: list[str] | None = None,
    owner_approved: bool = False,
) -> dict[str, Any] | None:
    """Persist an auditable stage transition with ordering, lease and approval checks."""
    allowed_statuses = {"pending", "running", "completed", "blocked", "paused", "awaiting_owner", "skipped"}
    if status not in allowed_statuses:
        raise ValueError("Unsupported pipeline stage status.")
    if not owner_username or len(owner_username) > 120:
        raise ValueError("Pipeline stage owner is invalid.")
    if status == "completed" and not (isinstance(evidence, str) and evidence.strip()):
        raise ValueError("A completed pipeline stage requires evidence.")
    if issues is not None and (not isinstance(issues, list) or any(not isinstance(x, str) for x in issues)):
        raise ValueError("Stage issues must be a list of strings.")
    init_runtime_db()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute(
            "SELECT owner_username,status,worker_token,cancel_requested,lease_expires_at,result_json FROM production_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        stage = conn.execute(
            "SELECT sequence,status,approval FROM production_pipeline_stages WHERE run_id=? AND stage_id=?",
            (run_id, stage_id),
        ).fetchone()
        if not run or run["owner_username"] != owner_username or not stage:
            return None
        if run["status"] in {"cancelled", "cancelling"} or run["cancel_requested"]:
            raise ProductionRunCancelled("Pipeline stage cannot change after cancellation.")
        if stage["approval"] == "owner_required" and status == "skipped":
            raise PermissionError("Owner-gated stages cannot be skipped.")
        if stage["approval"] == "owner_required" and status == "running":
            raise PermissionError("Owner-gated stages are not worker-executable.")
        if stage["approval"] == "owner_required" and status == "completed":
            if not owner_approved or stage["status"] != "awaiting_owner":
                raise PermissionError("An explicitly awaiting Owner gate is required before Owner approval.")
        if status in {"running", "awaiting_owner", "completed"}:
            earlier = conn.execute(
                """SELECT stage_id,status FROM production_pipeline_stages
                   WHERE run_id=? AND sequence<? ORDER BY sequence""",
                (run_id, stage["sequence"]),
            ).fetchall()
            incomplete = [item["stage_id"] for item in earlier if item["status"] not in {"completed", "skipped"}]
            if incomplete:
                raise ValueError("Earlier pipeline stages are incomplete: " + ", ".join(incomplete[:5]))
        if stage["approval"] != "owner_required":
            now = _now()
            if (not worker_token or run["worker_token"] != worker_token
                    or not run["lease_expires_at"] or run["lease_expires_at"] < now):
                raise ProductionRunCancelled("A live fenced worker lease is required to change this stage.")
        transitions = {
            "pending": {"running", "blocked", "awaiting_owner", "skipped"},
            "running": {"completed", "blocked", "paused", "awaiting_owner"},
            "paused": {"running", "blocked", "awaiting_owner"},
            "blocked": {"pending", "running", "awaiting_owner"},
            "awaiting_owner": {"completed", "paused"},
            "completed": set(),
            "skipped": set(),
        }
        if status not in transitions.get(stage["status"], set()):
            raise ValueError(f"Invalid pipeline stage transition: {stage['status']} -> {status}.")
        now = _now()
        started_at = now if status == "running" and stage["status"] != "running" else None
        completed_at = now if status == "completed" else None
        conn.execute(
            """UPDATE production_pipeline_stages SET status=?,evidence=COALESCE(?,evidence),
               issues_json=?,started_at=COALESCE(?,started_at),
               completed_at=COALESCE(?,completed_at),updated_at=?
               WHERE run_id=? AND stage_id=?""",
            (status, evidence, json.dumps(issues or [], ensure_ascii=False),
             started_at, completed_at, now, run_id, stage_id),
        )
        _event(conn, run_id, owner_username, stage["status"], status, "pipeline_stage_transition",
               f"stage={stage_id}; owner_approved={bool(owner_approved)}; evidence_present={bool(evidence)}")
        if status in {"completed", "skipped", "awaiting_owner"} and run["result_json"]:
            result_payload = json.loads(run["result_json"])
            dispatch = result_payload.get("pipeline_dispatch") if isinstance(result_payload, dict) else None
            if isinstance(dispatch, dict):
                groups = {
                    "completed": "completed_stage_ids",
                    "skipped": "skipped_stage_ids",
                    "awaiting_owner": "awaiting_owner_stage_ids",
                }
                for key in groups.values():
                    dispatch[key] = [item for item in dispatch.get(key, []) if item != stage_id]
                dispatch[groups[status]].append(stage_id)
                if status == "completed":
                    dispatch["deferred_stage_ids"] = [
                        item for item in dispatch.get("deferred_stage_ids", []) if item != stage_id
                    ]
                conn.execute(
                    "UPDATE production_runs SET result_json=?,updated_at=? WHERE id=? AND owner_username=?",
                    (json.dumps(result_payload, ensure_ascii=False), now, run_id, owner_username),
                )
    return get_run(run_id, owner_username)


def transition_owner_media_stage(
    run_id: str,
    stage_id: str,
    status: str,
    *,
    owner_username: str,
    evidence: str | None = None,
    issues: list[str] | None = None,
) -> dict[str, Any] | None:
    """Advance post-approval local media stages using evidence from their real executors."""
    media_stage_ids = {"generation", "audio", "editing", "localization", "branding", "render", "package"}
    if stage_id not in media_stage_ids:
        raise ValueError("Owner media action may only advance a post-approval media stage.")
    if status not in {"running", "completed", "paused"}:
        raise ValueError("Unsupported Owner media stage status.")
    if not owner_username or len(owner_username) > 120:
        raise ValueError("Owner username is invalid.")
    if status == "completed" and not (isinstance(evidence, str) and evidence.strip()):
        raise ValueError("Completed media stages require verified evidence.")
    if issues is not None and (not isinstance(issues, list) or any(not isinstance(item, str) for item in issues)):
        raise ValueError("Stage issues must be a list of strings.")
    init_runtime_db()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        run = conn.execute(
            "SELECT owner_username,status,cancel_requested,result_json FROM production_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        stage = conn.execute(
            "SELECT sequence,status FROM production_pipeline_stages WHERE run_id=? AND stage_id=?",
            (run_id, stage_id),
        ).fetchone()
        owner_review = conn.execute(
            "SELECT status FROM production_pipeline_stages WHERE run_id=? AND stage_id='owner_review'",
            (run_id,),
        ).fetchone()
        if not run or run["owner_username"] != owner_username or not stage or not owner_review:
            return None
        if run["status"] != "completed" or run["cancel_requested"]:
            raise PermissionError("Local media stages require a completed, uncancelled production package.")
        if owner_review["status"] != "completed":
            raise PermissionError("Human Owner Review must be completed before local media stages.")
        if status == "running":
            earlier = conn.execute(
                """SELECT stage_id,status FROM production_pipeline_stages
                   WHERE run_id=? AND sequence<? ORDER BY sequence""",
                (run_id, stage["sequence"]),
            ).fetchall()
            incomplete = [item["stage_id"] for item in earlier if item["status"] not in {"completed", "skipped"}]
            if incomplete:
                raise ValueError("Earlier pipeline stages are incomplete: " + ", ".join(incomplete[:5]))
        transitions = {
            "pending": {"running"},
            "paused": {"running"},
            "running": {"completed", "paused"},
            # An explicit authenticated Owner retry may regenerate an earlier
            # media checkpoint after a later stage failed. Final render/package
            # completion is guarded by the API and cannot be silently overwritten.
            "completed": {"running"} if stage_id in {"generation", "audio", "editing", "localization", "branding", "render"} else set(),
            # Pre-approval dispatch may skip a media stage with no text specialist;
            # an authenticated Owner media job can reopen that deferred checkpoint.
            "skipped": {"running"} if stage_id in {"generation", "audio", "editing", "localization", "branding"} else set(),
        }
        if status not in transitions.get(stage["status"], set()):
            raise ValueError(f"Invalid Owner media stage transition: {stage['status']} -> {status}.")
        now = _now()
        conn.execute(
            """UPDATE production_pipeline_stages SET status=?,evidence=COALESCE(?,evidence),
               issues_json=?,started_at=COALESCE(?,started_at),
               completed_at=COALESCE(?,completed_at),updated_at=?
               WHERE run_id=? AND stage_id=?""",
            (status, evidence, json.dumps(issues or [], ensure_ascii=False),
             now if status == "running" else None, now if status == "completed" else None,
             now, run_id, stage_id),
        )
        _event(
            conn, run_id, owner_username, stage["status"], status,
            "owner_media_stage_transition",
            f"stage={stage_id}; executor=authenticated_owner_local_media_action; evidence_present={bool(evidence)}",
        )
        if status == "completed" and run["result_json"]:
            result_payload = json.loads(run["result_json"])
            dispatch = result_payload.get("pipeline_dispatch") if isinstance(result_payload, dict) else None
            if isinstance(dispatch, dict):
                completed_ids = list(dispatch.get("completed_stage_ids") or [])
                if stage_id not in completed_ids:
                    completed_ids.append(stage_id)
                deferred_ids = [item for item in dispatch.get("deferred_stage_ids", []) if item != stage_id]
                dispatch["skipped_stage_ids"] = [
                    item for item in dispatch.get("skipped_stage_ids", []) if item != stage_id
                ]
                dispatch["awaiting_owner_stage_ids"] = [
                    item for item in dispatch.get("awaiting_owner_stage_ids", []) if item != stage_id
                ]
                dispatch["completed_stage_ids"] = completed_ids
                dispatch["deferred_stage_ids"] = deferred_ids
                conn.execute(
                    "UPDATE production_runs SET result_json=?,updated_at=? WHERE id=? AND owner_username=?",
                    (json.dumps(result_payload, ensure_ascii=False), now, run_id, owner_username),
                )
    return get_run(run_id, owner_username)


def _pause_active_pipeline_stage(
    run_id: str,
    owner_username: str | None,
    worker_token: str | None,
    stage_id: str | None,
    reason: str,
) -> None:
    """Persist a resumable checkpoint when a stage executor exits unexpectedly."""
    if not stage_id or not worker_token:
        return
    run = get_run(run_id, owner_username)
    stage = next((item for item in (run or {}).get("pipeline_stages", [])
                  if item["stage_id"] == stage_id), None)
    if stage and stage["status"] == "running":
        transition_pipeline_stage(
            run_id, stage_id, "paused", owner_username=owner_username or "local",
            worker_token=worker_token, issues=[reason[:500]],
        )


def _set_run(run_id: str, status: str, current_role: str | None = None,
             error: str | None = None, result: dict | None = None,
             worker_token: str | None = None) -> bool:
    """Persist a state transition with an audit event and optional worker fencing."""
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT status,owner_username,worker_token,lease_expires_at FROM production_runs WHERE id=?",
                           (run_id,)).fetchone()
        if not row or row["status"] == "cancelled":
            return False
        if row["status"] == "cancelling" and status != "cancelled":
            return False
        if worker_token is not None:
            allowed = {
                "queued": {"running", "cancelled"},
                "paused": {"running", "cancelled"},
                "running": {"running", "reviewing", "paused", "blocked", "failed", "completed", "cancelling", "cancelled"},
                "reviewing": {"reviewing", "running", "paused", "blocked", "failed", "completed", "cancelling", "cancelled"},
                "cancelling": {"cancelled"},
            }
            if status not in allowed.get(row["status"], set()):
                return False
            if (row["worker_token"] != worker_token or not row["lease_expires_at"]
                    or row["lease_expires_at"] < _now()):
                return False
        terminal = status in {"completed", "failed", "blocked", "paused", "cancelled"}
        changed = conn.execute(
            """UPDATE production_runs SET status=?,current_role=?,error=?,
               result_json=COALESCE(?,result_json),worker_token=CASE WHEN ? THEN NULL ELSE worker_token END,
               lease_expires_at=CASE WHEN ? THEN NULL ELSE lease_expires_at END,updated_at=?
               WHERE id=?""",
            (status, current_role, error,
             json.dumps(result, ensure_ascii=False) if result is not None else None,
             int(terminal), int(terminal), _now(), run_id),
        ).rowcount
        if changed and row["status"] != status:
            _event(conn, run_id, row["owner_username"], row["status"], status,
                   "state_transition", error)
    return changed == 1


def _save_step(run_id: str, sequence: int, role: str, step_type: str,
               status: str, input_text: str, output_text: str = "",
               evidence: list | None = None, issues: list | None = None,
               attempts: int = 1, worker_token: str | None = None) -> None:
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT owner_username,worker_token,cancel_requested,status,lease_expires_at FROM production_runs WHERE id=?",
            (run_id,),
        ).fetchone()
        if not row:
            raise ValueError("Production run not found.")
        if worker_token is not None and (
            row["worker_token"] != worker_token or row["cancel_requested"]
            or row["status"] in {"cancelling","cancelled"} or not row["lease_expires_at"]
            or row["lease_expires_at"] < _now()
        ):
            raise ProductionRunCancelled("Worker ownership lost or cancellation requested.")
        conn.execute("""INSERT INTO production_steps
            (run_id,sequence,role,step_type,status,input_text,output_text,evidence_json,issues_json,attempts,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (run_id, sequence, role, step_type, status, input_text, output_text,
             json.dumps(evidence or [], ensure_ascii=False), json.dumps(issues or [], ensure_ascii=False),
             attempts, _now(), _now()))
        _event(conn, run_id, row["owner_username"], None, status, "step_saved",
               f"{step_type}:{role}; attempt={attempts}")


def _approved_builder_output(steps: list[dict], role: str) -> str | None:
    """Return the latest builder output whose independent checker passed."""
    pending_output = None
    approved_output = None
    for step in sorted(steps, key=lambda item: item.get("sequence", 0)):
        if step.get("step_type") == "builder" and step.get("role") == role:
            pending_output = step.get("output_text") or ""
        elif step.get("step_type") == "checker" and step.get("role") == role + " Checker":
            approved_output = pending_output if step.get("status") == "pass" and pending_output else None
            pending_output = None
    return approved_output


def _approved_reviewer_report(steps: list[dict], reviewer: str) -> dict | None:
    """Rebuild a saved reviewer result only when its latest persisted verdict passed."""
    matches = [
        step for step in steps
        if step.get("step_type") == "reviewer" and step.get("role") == reviewer
    ]
    if not matches or matches[-1].get("status") != "pass":
        return None
    raw_output = matches[-1].get("output_text") or ""
    verdict = _review_payload(raw_output)
    if verdict["decision"] != "PASS":
        return None
    return {
        "decision": verdict["decision"],
        "evidence": verdict["evidence"],
        "issues": verdict["issues"],
        "revision_instructions": verdict["revision_instructions"],
        "raw_output": raw_output,
    }


def recover_interrupted_runs() -> int:
    """Recover legacy or expired jobs after restart without stealing live worker leases."""
    init_runtime_db()
    now = _now()
    recovered = 0
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        # A process startup must not steal a still-live worker's lease when
        # multiple API/worker processes share the same database. Legacy runs
        # without fencing metadata are recoverable immediately; fenced runs
        # are recovered only after their lease expires.
        rows = conn.execute(
            """SELECT id,owner_username,status,cancel_requested FROM production_runs
               WHERE status IN ('running','reviewing','cancelling')
               AND (worker_token IS NULL OR lease_expires_at IS NULL OR lease_expires_at < ?)""",
            (now,),
        ).fetchall()
        for row in rows:
            target = "cancelled" if row["cancel_requested"] or row["status"] == "cancelling" else "paused"
            error = ("Cancellation completed during application restart."
                     if target == "cancelled" else
                     "Application restarted during production. Resume from the last independently approved checkpoint.")
            changed = conn.execute(
                """UPDATE production_runs SET status=?,error=?,worker_token=NULL,
                   lease_expires_at=NULL,current_role=NULL,updated_at=?
                   WHERE id=? AND status IN ('running','reviewing','cancelling')""",
                (target, error, now, row["id"]),
            ).rowcount
            if changed:
                paused_stages = conn.execute(
                    """UPDATE production_pipeline_stages SET status='paused',updated_at=?
                       WHERE run_id=? AND status='running'""", (now, row["id"])
                ).rowcount
                if paused_stages:
                    _event(conn, row["id"], row["owner_username"], "running", "paused",
                           "pipeline_checkpoint_recovered", f"paused_stage_count={paused_stages}")
                _event(conn, row["id"], row["owner_username"], row["status"], target,
                       "restart_recovery", error)
                recovered += 1
    return recovered


def _checker_payload(text: str) -> dict:
    """Require machine-readable verdicts and evidence; fail closed on ambiguity."""
    candidate = (text or "").strip()
    match = re.search(r"\{[\s\S]*\}", candidate)
    if match:
        try:
            data = json.loads(match.group(0))
            decision = str(data.get("decision", "")).upper()
            evidence = data.get("evidence")
            issues = data.get("issues")
            instructions = data.get("revision_instructions", [])
            valid_lists = (isinstance(evidence, list) and all(isinstance(x, str) for x in evidence)
                           and isinstance(issues, list) and all(isinstance(x, str) for x in issues)
                           and isinstance(instructions, list) and all(isinstance(x, str) for x in instructions))
            if decision in {"PASS", "FAIL"} and valid_lists:
                if decision == "PASS" and (not evidence or issues):
                    return {"decision": "FAIL", "evidence": evidence,
                            "issues": ["PASS requires non-empty evidence and zero reported issues."],
                            "revision_instructions": ["Provide verifiable evidence and resolve all issues before PASS."]}
                return {"decision": decision, "evidence": evidence, "issues": issues,
                        "revision_instructions": instructions}
        except (ValueError, TypeError):
            pass
    return {"decision": "FAIL", "evidence": [],
            "issues": ["Checker did not return valid PASS/FAIL JSON with evidence."],
            "revision_instructions": ["Return the required JSON schema exactly."]}




def validate_scene_prompt_section(text: str, *, documentary: bool) -> dict[str, Any]:
    """Validate the numbered, text-free visual prompt handoff; never infer missing scenes."""
    source = str(text or "")
    match = re.search(
        r"(?im)^\s{0,3}#{0,6}\s*SCENE PROMPTS\s*:?[ \t]*$([\s\S]*?)(?=^\s{0,3}#{1,6}\s+|\Z)",
        source,
    )
    if not match:
        return {
            "valid": False,
            "scene_count": 0,
            "required_scene_count": 15 if documentary else "6-12",
            "issues": ["Required SCENE PROMPTS section is missing."],
        }

    numbered = []
    numbering = []
    malformed_lines = []
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        item = re.match(r"^\s*(\d{1,2})[.)]\s+(.+?)\s*$", line)
        if not item:
            malformed_lines.append(line.strip()[:120])
            continue
        numbering.append(int(item.group(1)))
        prompt = item.group(2).strip()
        if len(prompt) < 60:
            return {
                "valid": False,
                "scene_count": len(numbered) + 1,
                "required_scene_count": 15 if documentary else "6-12",
                "issues": ["Every scene prompt must contain at least 60 characters of shot detail."],
            }
        numbered.append(prompt)

    required = 15 if documentary else None
    normalized = [re.sub(r"\s+", " ", item).casefold() for item in numbered]
    issues = []
    if malformed_lines:
        issues.append(
            "Every non-empty scene prompt line must use numbered 1. prompt format; bullets and free text are rejected."
        )
    if numbering != list(range(1, len(numbering) + 1)):
        issues.append("Scene numbering must be sequential, unique, and start at 1.")
    if required is not None and len(numbered) != required:
        issues.append(f"Documentary requires exactly {required} numbered scene prompts.")
    if required is None and not 6 <= len(numbered) <= 12:
        issues.append("Non-documentary formats require 6 to 12 numbered scene prompts.")
    if len(set(normalized)) != len(normalized):
        issues.append("Scene prompts must be unique; duplicate prompts were found.")
    return {
        "valid": not issues,
        "scene_count": len(numbered),
        "required_scene_count": required if required is not None else "6-12",
        "issues": issues,
    }



def validate_preproduction_stage_output(stage_id: str, raw_output: str, *, documentary: bool) -> dict[str, Any]:
    """Validate structured preproduction artifacts before a stage can be marked complete."""
    if stage_id not in {"script", "storyboard", "character_bible", "visual_development"}:
        raise ValueError("Unsupported unassigned preproduction stage.")
    if not isinstance(raw_output, str) or not raw_output.strip() or len(raw_output) > 80000:
        raise ValueError("Preproduction output is empty or exceeds the handoff limit.")
    try:
        payload = json.loads(raw_output)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Preproduction executor must return a JSON object.") from None
    if not isinstance(payload, dict):
        raise ValueError("Preproduction executor must return a JSON object.")
    if stage_id == "script":
        title = payload.get("title")
        narration = payload.get("narration")
        if not isinstance(title, str) or not title.strip() or not isinstance(narration, str) or len(narration.strip()) < 250:
            raise ValueError("Script requires a title and at least 250 characters of narration.")
        letters = [char for char in narration if char.isalpha()]
        devanagari = sum(1 for char in letters if "\u0900" <= char <= "\u097f")
        ratio = devanagari / len(letters) if letters else 0.0
        if ratio < 0.90:
            raise ValueError("Hindi-first script requires at least 90 percent Devanagari letters.")
        dialogue = payload.get("dialogue", [])
        if not isinstance(dialogue, list) or any(not isinstance(item, str) or not item.strip() for item in dialogue):
            raise ValueError("Script dialogue must be an array of non-empty strings.")
        return {"kind": "script", "narration_characters": len(narration.strip()),
                "devanagari_letter_ratio": round(ratio, 4), "dialogue_count": len(dialogue),
                "status": "SCRIPT_DRAFT_VALIDATED_NOT_FACT_CHECKED"}
    if stage_id == "storyboard":
        prompts = payload.get("scene_prompts")
        if not isinstance(prompts, list) or any(not isinstance(item, str) for item in prompts):
            raise ValueError("Storyboard must contain a scene_prompts string array.")
        lines = "SCENE PROMPTS\n" + "\n".join(
            f"{index}. {prompt.strip()}" for index, prompt in enumerate(prompts, 1)
        )
        checked = validate_scene_prompt_section(lines, documentary=documentary)
        if not checked["valid"]:
            raise ValueError("Storyboard scene prompts are invalid: " + "; ".join(checked["issues"]))
        return {"kind": "storyboard", "scene_count": checked["scene_count"],
                "scene_prompt_validation": checked, "status": "STRUCTURE_VALIDATED_NOT_RENDERED"}
    if stage_id == "character_bible":
        characters = payload.get("characters")
        continuity = payload.get("continuity_rules")
        if not isinstance(characters, list) or not characters or any(
            not isinstance(item, dict) or not all(
                isinstance(item.get(key), str) and item[key].strip()
                for key in ("name", "visual_identity", "wardrobe", "voice")
            ) for item in characters
        ):
            raise ValueError("Character bible requires named characters with visual identity, wardrobe and voice.")
        if not isinstance(continuity, list) or not continuity or any(
            not isinstance(item, str) or len(item.strip()) < 20 for item in continuity
        ):
            raise ValueError("Character bible requires explicit, detailed continuity rules.")
        return {"kind": "character_bible", "character_count": len(characters),
                "continuity_rule_count": len(continuity), "status": "IDENTITY_BRIEF_VALIDATED_NOT_IMAGE_CONSISTENCY_PROVEN"}
    style_fields = ("visual_style", "lighting", "camera_language")
    if any(not isinstance(payload.get(key), str) or len(payload[key].strip()) < 20 for key in style_fields):
        raise ValueError("Visual development requires detailed visual style, lighting and camera language.")
    for key in ("color_palette", "scene_prompt_guidance"):
        values = payload.get(key)
        if not isinstance(values, list) or not values or any(
            not isinstance(item, str) or len(item.strip()) < 8 for item in values
        ):
            raise ValueError(f"Visual development requires a non-empty {key} string array.")
    return {"kind": "visual_development", "style_fields": list(style_fields),
            "palette_entries": len(payload["color_palette"]),
            "prompt_guidance_count": len(payload["scene_prompt_guidance"]),
            "status": "ART_DIRECTION_BRIEF_VALIDATED_NOT_IMAGE_GENERATED"}



def _review_payload(text: str) -> dict:
    """Parse a final reviewer verdict; malformed or ambiguous output fails closed."""
    verdict = _checker_payload(text)
    if verdict["decision"] == "FAIL" and any("valid PASS/FAIL JSON" in issue for issue in verdict["issues"]):
        return {"decision": "FAIL", "evidence": [],
                "issues": ["Reviewer did not return valid PASS/FAIL JSON with evidence."],
                "revision_instructions": ["Return JSON with decision, non-empty evidence, empty issues for PASS, and revision_instructions."]}
    return verdict


def _build_deterministic_strategy_payload(
    run: dict[str, Any],
    selected: dict[str, Any],
    research_record: dict[str, Any] | None,
) -> dict[str, Any]:
    """Create a transparent strategy framework without inventing audience or performance data."""
    topic = str(run.get("topic", "")).strip()
    format_id = str(run.get("format_id", "")).strip()
    if not topic or not format_id:
        raise ValueError("A valid topic and format are required for the strategy framework.")
    return {
        "kind": "deterministic_content_strategy",
        "schema_version": 1,
        "run_id": str(run.get("id", "")),
        "topic_sha256": hashlib.sha256(topic.encode("utf-8")).hexdigest(),
        "format_id": format_id,
        "format_name": selected.get("name"),
        "platform": "YouTube",
        "content_angle": "Topic-led explanatory treatment; factual claims must remain within reviewed source evidence.",
        "audience": {
            "status": "UNVALIDATED_HYPOTHESIS",
            "definition": "Validate the intended audience using the channel's actual analytics; no audience data was supplied.",
        },
        "hook_framework": "Open with one concise, topic-specific question; do not imply an unsupported fact.",
        "narrative_framework": [
            "Establish the question and why it matters.",
            "Explain the subject in a clear, logically ordered sequence.",
            "Separate verified facts from unresolved claims.",
            "Close with a concise takeaway and a relevant viewer question.",
        ],
        "visual_direction": "Derive shot choices from the approved storyboard; this strategy does not claim image or video generation.",
        "retention_guidance": [
            "Keep each section focused on one idea.",
            "Use meaningful scene transitions rather than repetitive filler.",
            "Ensure narration and visuals advance the same point.",
        ],
        "call_to_action": "Invite viewers to share a relevant question or perspective; do not promise outcomes.",
        "research_evidence_sha256": research_record.get("sha256") if research_record else None,
        "research_status": (
            "SOURCE_LEDGER_PRESENT_REQUIRES_HUMAN_FACT_CHECK"
            if research_record else "NO_VERIFIED_RESEARCH_LEDGER"
        ),
        "performance_forecast": "NOT_GENERATED_NO_CHANNEL_ANALYTICS",
        "status": "STRATEGY_FRAMEWORK_CREATED_NOT_PERFORMANCE_VALIDATED",
    }


def execute_run(run_id: str, owner_username: str | None = None) -> None:
    if not _claim_run(run_id, owner_username):
        return
    worker_token = _worker_token(run_id, owner_username)
    if not worker_token:
        return
    set_run_impl = _set_run
    save_step_impl = _save_step
    generate_impl = generate_text

    def set_run(*args, **kwargs):
        changed = set_run_impl(*args, worker_token=worker_token, **kwargs)
        if not changed and _cancellation_requested(run_id, owner_username, worker_token):
            raise ProductionRunCancelled("Cancellation requested or worker ownership lost.")
        return changed

    def save_step(*args, **kwargs):
        return save_step_impl(*args, worker_token=worker_token, **kwargs)

    def run_generate(prompt, workflow, provider):
        retry_limit = max(0, min(3, int(os.getenv("SINTU_MODEL_RETRY_ATTEMPTS", "2"))))
        for retry_index in range(retry_limit + 1):
            if _cancellation_requested(run_id, owner_username, worker_token):
                raise ProductionRunCancelled("Cancellation requested before model call.")
            if not _renew_worker_lease(run_id, worker_token):
                raise ProductionRunCancelled("Worker lease lost before model call.")
            started = time.monotonic()
            try:
                generated = generate_impl(prompt, workflow, provider)
                if not isinstance(generated, dict) or not isinstance(generated.get("output"), str) or not generated["output"].strip():
                    raise ProviderRequestError("Local model returned an empty response.")
                if len(generated["output"]) > 80000:
                    raise ProviderRequestError("Local model output exceeded the 80000-character handoff limit.")
            except ProviderRequestError as exc:
                message = str(exc)
                retryable = bool(re.search(r"\bHTTP (?:429|500|502|503|504)\b", message, re.IGNORECASE)) or "empty response" in message.casefold()
                if not retryable or retry_index >= retry_limit:
                    raise
                _audit_worker_event(
                    run_id, owner_username, worker_token, "model_call_retry",
                    f"attempt={retry_index + 1}; reason={message[:240]}"
                )
                if _cancellation_requested(run_id, owner_username, worker_token):
                    raise ProductionRunCancelled("Cancellation requested before provider retry.")
                time.sleep(min(4.0, 0.5 * (2 ** retry_index)))
                continue
            elapsed = time.monotonic() - started
            if elapsed > MODEL_CALL_TIMEOUT_SECONDS:
                raise ProductionRunTimeout(f"Model call exceeded {MODEL_CALL_TIMEOUT_SECONDS} seconds.")
            if _cancellation_requested(run_id, owner_username, worker_token):
                raise ProductionRunCancelled("Cancellation requested during model call.")
            if not _renew_worker_lease(run_id, worker_token):
                raise ProductionRunCancelled("Worker lease lost after model call.")
            return generated
        raise ProviderRequestError("Local model retry budget exhausted.")

    run = get_run(run_id, owner_username)
    if not run:
        return
    # Resolve the persisted owner before stage writes so callers that omit the
    # optional owner argument still retain correct owner-scoped ledger mutations.
    owner_username = owner_username or run.get("owner_username", "local")
    selected = _selected_format(run["format_id"])
    if not selected:
        set_run(run_id, "failed", error="Video format no longer exists.")
        return
    research_record = None
    research_context_instruction = ""
    if run["format_id"] in DOCUMENTARY_FORMAT_IDS:
        try:
            research_record = get_research_evidence(
                RESEARCH_EVIDENCE_DB_PATH, run_id, run.get("owner_username", "local")
            )
        except (ValueError, sqlite3.Error):
            set_run(run_id, "paused", current_role="Documentary Research Evidence",
                     error="Documentary run paused: research evidence integrity/storage check failed.")
            return
        if not research_record:
            set_run(run_id, "paused", current_role="Documentary Research Evidence",
                     error="Documentary run paused: source-linked research evidence is missing.")
            return
        evidence_validation = validate_documentary_evidence_for_production(research_record["package"])
        if (not evidence_validation["valid"]
                or evidence_validation["sha256"] != research_record["sha256"]
                or str(research_record["package"].get("topic", "")).strip().casefold()
                   != str(run.get("topic", "")).strip().casefold()):
            set_run(run_id, "paused", current_role="Documentary Research Evidence",
                     error="Documentary run paused: evidence topic, structure or integrity did not match this run.")
            return
        research_context_instruction = (
            "DOCUMENTARY RESEARCH EVIDENCE LEDGER (structural traceability only; not independently fact-verified):\n"
            + build_research_prompt_context(research_record["package"])
            + "\nUse this ledger as the factual-claim boundary. Preserve claim IDs and source IDs in relevant "
              "deliverables. Do not invent historical facts, source contents, quotations, dates or citations. "
              "Flag any claim not directly represented in this ledger for human research review. "
              "The checker may validate traceability but cannot claim it fetched or authenticated sources.\n"
        )
    try:
        team = format_team(run["format_id"])
        pairs = [item for item in team if item.get("role_type") == "specialist"]
        role_stage_map = route_specialist_roles([item["name"] for item in team if item.get("role_type") == "specialist"])
        owner_pair = next((item for item in pairs if item["name"] == "Owner Agent"), None)
        pairs = [item for item in pairs if item["name"] != "Owner Agent"]
        role_routing = route_specialist_roles([item["name"] for item in pairs])
        role_to_stage = {role: stage["stage_id"] for stage in role_routing["stages"] for role in stage["roles"]}
        stage_order = {stage["stage_id"]: stage["sequence"] for stage in run.get("pipeline_stages", [])}
        original_role_order = {item["name"]: index for index, item in enumerate(pairs)}
        pairs.sort(key=lambda item: (stage_order.get(role_to_stage.get(item["name"], ""), 999), original_role_order[item["name"]]))
        _audit_worker_event(
            run_id, owner_username, worker_token, "pipeline_role_routing",
            "mapped=" + json.dumps(role_routing["stages"], ensure_ascii=False)[:3000]
            + "; unmapped=" + json.dumps(role_routing["unmapped_roles"], ensure_ascii=False)[:1000],
        )
        for stage in role_routing["stages"]:
            stage_id = stage["stage_id"]
            # Selected preproduction stages remain pending for bounded local-AI fallback executors;
            # other unassigned stages are explicitly skipped rather than falsely completed.
            if (stage_id in {"intake", "planning", "research", "strategy",
                              "script", "storyboard", "character_bible", "visual_development"}
                    or stage_order.get(stage_id, 99) > stage_order.get("quality", 15)
                    or stage["roles"] or (stage_id == "quality" and REVIEWERS)
                    or (stage_id == "research" and research_record)):
                continue
            current = next((row for row in run.get("pipeline_stages", []) if row["stage_id"] == stage_id), None)
            if current and current["status"] in {"pending", "paused"}:
                transition_pipeline_stage(
                    run_id, stage_id, "skipped", owner_username=owner_username or "local",
                    worker_token=worker_token, issues=["No matching specialist is assigned by this format preset."],
                )
        active_pipeline_stage = None
        def stage_status(stage_id):
            current_run = get_run(run_id, owner_username)
            return next((row["status"] for row in (current_run or {}).get("pipeline_stages", []) if row["stage_id"] == stage_id), None)
        def start_pipeline_stage(stage_id):
            current_status = stage_status(stage_id)
            if current_status in {"pending", "paused"}:
                transition_pipeline_stage(
                    run_id, stage_id, "running", owner_username=owner_username or "local",
                    worker_token=worker_token,
                )
        def complete_pipeline_stage(stage_id, evidence=None):
            if stage_status(stage_id) != "running":
                return
            current_run = get_run(run_id, owner_username) or {}
            current_steps = current_run.get("steps", [])
            if stage_id == "quality":
                reviewer_evidence = []
                for reviewer, report in review_results.items():
                    if report.get("decision") != "PASS" or not report.get("raw_output"):
                        raise ValueError("Quality stage cannot complete without every passing reviewer report.")
                    reviewer_evidence.append({
                        "reviewer": reviewer,
                        "decision": "PASS",
                        "output_sha256": hashlib.sha256(report["raw_output"].encode("utf-8")).hexdigest(),
                        "evidence": report.get("evidence", []),
                    })
                evidence_payload = {
                    "kind": "independent_quality_review",
                    "reviewers": reviewer_evidence,
                    "specialist_checker_pass_count": sum(
                        1 for item in current_steps
                        if item.get("step_type") == "checker" and item.get("status") == "pass"
                    ),
                }
            elif stage_id == "research" and research_record and not next(
                (item.get("roles", []) for item in role_routing["stages"] if item["stage_id"] == "research"), []
            ):
                evidence_payload = {
                    "kind": "persisted_research_evidence",
                    "sha256": research_record["sha256"],
                    "source_count": research_record["validation"]["source_count"],
                    "claim_count": research_record["validation"]["claim_count"],
                    "status": "STRUCTURAL_TRACEABILITY_VALIDATED_NOT_FACT_VERIFIED",
                    "human_fact_check_required": True,
                }
            else:
                stage_roles = next(
                    (item.get("roles", []) for item in role_routing["stages"] if item["stage_id"] == stage_id),
                    [],
                )
                role_evidence = []
                for assigned_role in stage_roles:
                    builder = next(
                        (item for item in reversed(current_steps)
                         if item.get("role") == assigned_role
                         and item.get("step_type") == "builder"
                         and item.get("status") == "completed"
                         and isinstance(item.get("output_text"), str)
                         and item["output_text"].strip()),
                        None,
                    )
                    checker = next(
                        (item for item in current_steps
                         if item.get("role") == assigned_role + " Checker"
                         and item.get("step_type") == "checker"
                         and item.get("status") == "pass"
                         and (builder is not None)
                         and item.get("sequence", 0) > builder.get("sequence", 0)),
                        None,
                    )
                    if not builder or not checker:
                        raise ValueError(
                            f"Stage {stage_id} cannot complete: {assigned_role} lacks a passing builder/checker handoff."
                        )
                    role_evidence.append({
                        "role": assigned_role,
                        "builder_sequence": builder.get("sequence"),
                        "checker_sequence": checker.get("sequence"),
                        "output_sha256": hashlib.sha256(builder["output_text"].encode("utf-8")).hexdigest(),
                        "checker_evidence": checker.get("evidence", []),
                    })
                if stage_id in {"generation", "audio", "editing", "localization", "branding"}:
                    evidence_payload = {
                        "kind": "approved_media_handoff",
                        "stage_id": stage_id,
                        "roles": role_evidence,
                        "execution_status": "PLAN_APPROVED_NOT_EXECUTED",
                        "actual_execution": "deferred_until_authenticated_owner_approval_and_local_media_worker",
                    }
                else:
                    evidence_payload = {
                        "kind": "approved_specialist_stage",
                        "stage_id": stage_id,
                        "roles": role_evidence,
                    }
            if stage_id == "storyboard":
                storyboard_roles = [
                    role for role in stage_roles
                    if any(token in role.casefold() for token in (
                        "filmmaking director", "film director", "creative director",
                        "documentary producer", "storyboard", "shot planner",
                        "scene order agent", "cinematographer", "camera movement planner",
                    ))
                ]
                scene_validations = []
                for storyboard_role in storyboard_roles:
                    builder = next(
                        (item for item in reversed(current_steps)
                         if item.get("role") == storyboard_role
                         and item.get("step_type") == "builder"
                         and item.get("status") == "completed"
                         and isinstance(item.get("output_text"), str)),
                        None,
                    )
                    validation = validate_scene_prompt_section(
                        builder.get("output_text", "") if builder else "",
                        documentary=run["format_id"] in DOCUMENTARY_FORMAT_IDS,
                    )
                    scene_validations.append({"role": storyboard_role, **validation})
                if storyboard_roles and (
                    len(scene_validations) != len(storyboard_roles)
                    or any(not item["valid"] for item in scene_validations)
                ):
                    raise ValueError(
                        "Storyboard cannot complete: required unique numbered scene prompts are missing or invalid."
                    )
                evidence_payload = {
                    "kind": "validated_storyboard_handoff",
                    "stage_id": "storyboard",
                    "roles": role_evidence,
                    "scene_prompt_validation": scene_validations,
                    "status": "STRUCTURE_VALIDATED_NOT_RENDERED",
                }
            if stage_id == "fact_check":
                evidence_payload = {
                    "kind": "fact_check_review_boundary",
                    "stage_id": "fact_check",
                    "reviewer_roles": role_evidence,
                    "claim_verification": (
                        "OWNER_ATTESTED_EVIDENCE_PRESENT_NOT_INDEPENDENTLY_REVERIFIED"
                        if research_record else "NOT_PERFORMED"
                    ),
                    "status": (
                        "AI_REVIEW_PLUS_OWNER_ATTESTED_RESEARCH_LEDGER"
                        if research_record else "AI_REVIEW_ONLY_NOT_FACT_VERIFIED"
                    ),
                    "source_claim_semantic_verification": False,
                    "human_fact_check_required": not bool(research_record),
                    "automated_checker_is_not_human_attestation": True,
                }
            transition_pipeline_stage(
                run_id, stage_id, "completed", owner_username=owner_username or "local",
                worker_token=worker_token,
                evidence=json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
            )
        def execute_candidate_research():
            nonlocal research_context_instruction
            if stage_status("research") not in {"pending", "paused"}:
                return
            start_pipeline_stage("research")
            try:
                language = "hi" if re.search(r"[\u0900-\u097f]", str(run.get("topic", ""))) else "en"
                discovery = discover_research_sources(
                    str(run.get("topic", ""))[:1000], language=language, max_results_per_provider=3,
                )
                candidate_sources = discovery.get("sources", []) if isinstance(discovery, dict) else []
                if not candidate_sources:
                    raise ResearchDiscoveryError("No public source candidates were returned.")
                discovery_payload = {
                    "kind": "public_research_candidate_discovery",
                    "schema_version": 1,
                    "provider_status": discovery.get("provider_status", {}),
                    "source_count": len(candidate_sources),
                    "sources": candidate_sources[:10],
                    "claim_verification": "NOT_PERFORMED",
                    "claim_source_links_created_automatically": False,
                    "human_source_review_required": True,
                    "production_fact_check_pass": False,
                }
                transition_pipeline_stage(
                    run_id, "research", "completed", owner_username=owner_username or "local",
                    worker_token=worker_token,
                    evidence=json.dumps(discovery_payload, ensure_ascii=False, sort_keys=True),
                )
                research_context_instruction += (
                    "PUBLIC RESEARCH CANDIDATES (unverified; do not cite as proof or infer claim support):\\n"
                    + json.dumps(candidate_sources[:10], ensure_ascii=False)
                    + "\\nEvery factual claim remains unverified until a human links and reviews source evidence.\\n"
                )
            except (ResearchDiscoveryError, ValueError, TypeError) as exc:
                transition_pipeline_stage(
                    run_id, "research", "skipped", owner_username=owner_username or "local",
                    worker_token=worker_token,
                    issues=[f"Research discovery not completed: {str(exc)[:300]}", "Factual claims remain unverified."],
                )
        # Deterministic intake executor: validate and fingerprint the actual run brief
        # before any model handoff. This is evidence-backed execution, not a model claim.
        if stage_status("intake") in {"pending", "paused"}:
            start_pipeline_stage("intake")
            topic_text = str(run.get("topic", "")).strip()
            format_id = str(run.get("format_id", ""))
            intake_payload = {
                "kind": "deterministic_production_intake",
                "schema_version": 1,
                "run_id": run_id,
                "owner_scope": hashlib.sha256(owner_username.encode("utf-8")).hexdigest(),
                "topic_sha256": hashlib.sha256(topic_text.encode("utf-8")).hexdigest(),
                "topic_characters": len(topic_text),
                "format_id": format_id,
                "format_name": selected.get("name"),
                "aspect_ratio": selected.get("aspect_ratio"),
                "recommended_resolution": selected.get("recommended_resolution"),
                "documentary_evidence_required": run["format_id"] in DOCUMENTARY_FORMAT_IDS,
                "paid_services_enabled": False,
                "external_publishing_enabled": False,
                "owner_approval_required_before_media": True,
                "validation": "PASS",
            }
            if not topic_text or len(topic_text) > 5000 or not format_id:
                raise ValueError("Production intake validation failed.")
            transition_pipeline_stage(
                run_id, "intake", "completed", owner_username=owner_username or "local",
                worker_token=worker_token,
                evidence=json.dumps(intake_payload, ensure_ascii=False, sort_keys=True),
            )
        # Deterministic planning executor runs only when no planning specialist is
        # assigned. Specialist-led planning remains governed by its builder/checker gate.
        planning_roles = next(
            (item.get("roles", []) for item in role_routing["stages"] if item["stage_id"] == "planning"),
            [],
        )
        if not planning_roles and stage_status("planning") in {"pending", "paused"}:
            start_pipeline_stage("planning")
            topic_text = str(run.get("topic", "")).strip()
            documentary = run["format_id"] in DOCUMENTARY_FORMAT_IDS
            planning_payload = {
                "kind": "deterministic_production_plan",
                "schema_version": 1,
                "run_id": run_id,
                "topic_sha256": hashlib.sha256(topic_text.encode("utf-8")).hexdigest(),
                "format_id": run["format_id"],
                "format_name": selected.get("name"),
                "deliverables": [
                    "Hindi-first script and scene plan",
                    "visual prompts and continuity requirements",
                    "voice/audio assets",
                    "edit timeline and localization assets",
                    "quality report and delivery manifest",
                ],
                "acceptance_criteria": [
                    "All claims trace to supplied research evidence; unresolved claims remain flagged",
                    "Documentary visuals use real model inference or remain explicitly blocked",
                    "No procedural slideshow is represented as cinematic AI generation",
                    "Hindi-first narration meets the configured language validation threshold",
                    "Audio/video codecs, duration, dimensions and frame rate are probed before acceptance",
                    "Owner review is required before media generation and public publishing",
                ],
                "resource_constraints": {
                    "paid_services_enabled": False,
                    "external_gpu_or_hosting_enabled": False,
                    "local_open_source_preferred": True,
                    "budget_authorized": False,
                },
                "gated_actions": {
                    "media_generation": "owner_review_required",
                    "public_publishing": "explicit_owner_approval_per_action",
                    "deployment": "explicit_owner_approval_required",
                },
                "documentary_evidence_required": documentary,
                "research_evidence_sha256": research_record.get("sha256") if research_record else None,
                "status": "PLAN_CREATED_NOT_EXECUTED",
            }
            if not topic_text or len(topic_text) > 5000:
                raise ValueError("Production planning requires a valid topic.")
            transition_pipeline_stage(
                run_id, "planning", "completed", owner_username=owner_username or "local",
                worker_token=worker_token,
                evidence=json.dumps(planning_payload, ensure_ascii=False, sort_keys=True),
            )
        research_roles = next(
            (item.get("roles", []) for item in role_routing["stages"] if item["stage_id"] == "research"),
            [],
        )
        if not research_roles and not research_record and stage_status("research") in {"pending", "paused"}:
            execute_candidate_research()
        def execute_deterministic_strategy():
            strategy_roles = next(
                (item.get("roles", []) for item in role_routing["stages"] if item["stage_id"] == "strategy"),
                [],
            )
            if strategy_roles or stage_status("strategy") not in {"pending", "paused"}:
                return
            fact_check_status = stage_status("fact_check")
            if fact_check_status in {"pending", "paused", "running"}:
                return
            prior_stages = ("intake", "planning", "research", "fact_check")
            if any(stage_status(stage_id) not in {"completed", "skipped"} for stage_id in prior_stages):
                return
            start_pipeline_stage("strategy")
            strategy_payload = _build_deterministic_strategy_payload(run, selected, research_record)
            transition_pipeline_stage(
                run_id, "strategy", "completed", owner_username=owner_username or "local",
                worker_token=worker_token,
                evidence=json.dumps(strategy_payload, ensure_ascii=False, sort_keys=True),
            )

        existing_steps = run.get("steps", [])
        deliverables: dict[str, str] = {}
        management_reports: dict[str, str] = {}
        sequence = max((step.get("sequence", 0) for step in existing_steps), default=0)
        approved_roles = {}
        for pair in pairs:
            saved_output = _approved_builder_output(existing_steps, pair["name"])
            if saved_output is not None:
                approved_roles[pair["name"]] = saved_output
                if pair["name"] in SENIOR_MANAGER_NAMES:
                    management_reports[pair["name"]] = saved_output
                else:
                    deliverables[pair["name"]] = saved_output

        def execute_unassigned_preproduction_stages(before_sequence: int = 99) -> bool:
            """Run local-AI storyboard/character/art-direction handoffs when no specialist owns them."""
            nonlocal sequence
            documentary = run["format_id"] in DOCUMENTARY_FORMAT_IDS
            stage_specs = {
                "script": (
                    "Write a complete Hindi-first narration draft as JSON only with fields title, narration and dialogue. "
                    "Narration must contain at least 250 characters and at least 90 percent of alphabetic letters must be Devanagari. "
                    "Use only supplied evidence for factual claims; mark unsupported claims as questions or uncertainty. "
                    "Do not claim fact-checking, external research or media rendering."
                ),
                "storyboard": (
                    "Create the complete storyboard as JSON only: {\"scene_prompts\":[...]} . "
                    + ("Exactly 15" if documentary else "Between 6 and 12")
                    + " unique sequential detailed text-free visual shot prompts, each at least 60 characters. "
                    "Maintain visual continuity and camera language. Do not claim images or video were generated."
                ),
                "character_bible": (
                    "Create a character bible as JSON only: {\"characters\":[{\"name\":...,\"visual_identity\":...,"
                    "\"wardrobe\":...,\"voice\":...}],\"continuity_rules\":[...]} . "
                    "If no named fictional characters are needed, provide one clearly labelled narrator/presenter identity. "
                    "Never invent a real person's likeness or claim reference-conditioned images exist."
                ),
                "visual_development": (
                    "Create an art-direction brief as JSON only with string fields visual_style, lighting, camera_language "
                    "and non-empty string arrays color_palette and scene_prompt_guidance. "
                    "Describe a consistent cinematic visual language. This is a brief, not generated imagery."
                ),
            }
            role_map = {item["stage_id"]: item.get("roles", []) for item in role_routing["stages"]}
            for stage_id in ("script", "storyboard", "character_bible", "visual_development"):
                if stage_order.get(stage_id, 99) >= before_sequence or role_map.get(stage_id):
                    continue
                if stage_status(stage_id) not in {"pending", "paused"}:
                    continue
                start_pipeline_stage(stage_id)
                role_name = "SINTU " + stage_id.replace("_", " ").title() + " Executor"
                builder_prompt = (
                    "You are a bounded SINTU preproduction executor. Return one valid JSON object only. "
                    "Use the topic, selected format and earlier approved handoffs. Preserve uncertainty; do not fabricate research. "
                    "Hindi-first where narrative text is needed.\n"
                    f"Topic: {run['topic']}\nFormat: {selected['name']}\n"
                    f"Prior approved deliverables: {json.dumps({**deliverables, **management_reports}, ensure_ascii=False)[:16000]}\n"
                    + stage_specs[stage_id]
                )
                final_payload = None
                final_verdict = None
                for attempt in range(MAX_REVISION_ATTEMPTS + 1):
                    current_prompt = builder_prompt
                    if attempt:
                        current_prompt += (
                            "\nCorrect the prior JSON using these validation/checker issues: "
                            + json.dumps(final_verdict.get("issues", []), ensure_ascii=False)
                            + "\nPrevious output: " + previous_output[:16000]
                        )
                    worker = run_generate(current_prompt, "content", "local")
                    previous_output = worker["output"]
                    local_error = None
                    try:
                        final_payload = validate_preproduction_stage_output(
                            stage_id, previous_output, documentary=documentary
                        )
                    except ValueError as exc:
                        local_error = str(exc)
                    sequence += 1
                    save_step(run_id, sequence, role_name, "builder", "completed",
                              current_prompt, previous_output, attempts=attempt + 1)
                    checker_prompt = (
                        "Independently check this preproduction JSON for completeness, internal consistency, "
                        "topic fit, continuity and honesty. Return ONLY JSON with decision (PASS or FAIL), "
                        "evidence (non-empty array), issues (array), revision_instructions (array). "
                        "Do not claim rendering or image generation.\n"
                        f"Stage: {stage_id}\nOutput: {previous_output[:20000]}\n"
                        f"Structural validation: {local_error or 'PASS'}"
                    )
                    checked = run_generate(checker_prompt, "content", "local")
                    verdict = _checker_payload(checked["output"])
                    if local_error:
                        verdict["decision"] = "FAIL"
                        verdict["issues"] = (verdict.get("issues", []) + [local_error])[:20]
                    final_verdict = verdict
                    sequence += 1
                    save_step(run_id, sequence, role_name + " Checker", "checker",
                              verdict["decision"].lower(), checker_prompt, checked["output"],
                              verdict["evidence"], verdict["issues"], attempts=attempt + 1)
                    if verdict["decision"] == "PASS" and final_payload:
                        break
                if not final_verdict or final_verdict["decision"] != "PASS" or not final_payload:
                    transition_pipeline_stage(
                        run_id, stage_id, "paused", owner_username=owner_username or "local",
                        worker_token=worker_token,
                        issues=(final_verdict or {}).get("issues", ["Preproduction checker did not pass."]),
                    )
                    set_run(run_id, "paused", current_role=role_name + " Checker",
                            error=f"Preproduction stage {stage_id} did not pass its structural and independent checks.")
                    return False
                evidence_payload = {
                    **final_payload,
                    "schema_version": 1,
                    "stage_id": stage_id,
                    "executor": role_name,
                    "builder_output_sha256": hashlib.sha256(previous_output.encode("utf-8")).hexdigest(),
                    "checker_decision": "PASS",
                    "checker_evidence": final_verdict.get("evidence", []),
                    "execution_scope": "LOCAL_TEXT_MODEL_PREPRODUCTION_ONLY",
                    "media_generation_performed": False,
                }
                transition_pipeline_stage(
                    run_id, stage_id, "completed", owner_username=owner_username or "local",
                    worker_token=worker_token,
                    evidence=json.dumps(evidence_payload, ensure_ascii=False, sort_keys=True),
                )
            return True

        for pair in pairs:
            role = pair["name"]
            next_stage = role_to_stage.get(role)
            if next_stage != active_pipeline_stage:
                if active_pipeline_stage and active_pipeline_stage != "quality":
                    complete_pipeline_stage(active_pipeline_stage, "All assigned specialist deliverables passed their independent checkers.")
                if next_stage and stage_order.get(next_stage, 99) > stage_order.get("strategy", 5):
                    execute_deterministic_strategy()
                active_pipeline_stage = next_stage
                if (active_pipeline_stage
                        and not next(stage for stage in role_routing["stages"] if stage["stage_id"] == "research")["roles"]
                        and stage_order.get(active_pipeline_stage, 99) > stage_order.get("research", 3)
                        and stage_status("research") in {"pending", "paused"}):
                    if research_record:
                        start_pipeline_stage("research")
                        complete_pipeline_stage(
                            "research",
                            "Persisted documentary research ledger structurally validated; source contents still require human fact-check.",
                        )
                    else:
                        execute_candidate_research()
                if active_pipeline_stage:
                    if not execute_unassigned_preproduction_stages(
                        before_sequence=stage_order.get(active_pipeline_stage, 99)
                    ):
                        return
                    start_pipeline_stage(active_pipeline_stage)
            if role in approved_roles:
                continue
            checker = role + " Checker"
            set_run(run_id, "running", current_role=role)
            worker_prompt = (
                "You are a specialist builder in SINTU AI YOUTUBE STUDIO.\n"
                "Produce only your assigned deliverable, with concrete production-ready detail.\n"
                "HANDOFF INPUT CONTRACT: run ID and owner are enforced by the runtime; use the selected format, topic, role mission, persisted research ledger (if supplied), and only the previously approved worker/management deliverables included below. Treat missing upstream work as an unresolved dependency; never invent its output.\n"
                "HANDOFF OUTPUT CONTRACT: return a non-empty deliverable under 80000 characters; state assumptions and unresolved dependencies; preserve supplied claim/source IDs; distinguish completed work from recommendations; never claim external execution that did not occur.\n"
                "Video policy: Hindi Devanagari >=90%; English <=10%; no subtitles, captions, transcripts, "
                "titles, labels or text overlays in video frames. Only the final SINTU watermark is permitted.\n"
                f"Format: {selected['name']} ({selected['aspect_ratio']}, {selected['recommended_resolution']}).\n"
                f"Topic: {run['topic']}\nRole: {role}\nMission: {pair.get('mission','Perform your specialist task.')}\n"
                + research_context_instruction
                + "Previously approved specialist and management deliverables (actual prior-agent handoffs): "
                  + json.dumps({**deliverables, **management_reports}, ensure_ascii=False) + "\n"
                + (
                    "You are a senior management agent. Review completed specialist deliverables and earlier management reports; identify missing hand-offs, contradictions, risks and release blockers. Do not claim media was rendered or uploaded.\n"
                    "Current production evidence: " + json.dumps({**deliverables, **management_reports}, ensure_ascii=False) + "\n"
                    if role in SENIOR_MANAGER_NAMES else ""
                )
                + (
                    "Include a section headed exactly SCENE PROMPTS. "
                    + ("Provide exactly 15 unique numbered lines (1. prompt, 2. prompt...) in sequential order for this documentary format. "
                       if run["format_id"] in DOCUMENTARY_FORMAT_IDS
                       else "Provide 6 to 12 unique sequentially numbered lines (1. prompt, 2. prompt...). ")
                    + "Use numbered lines only; do not use bullets, prose outside the prompts, or skipped/repeated numbers. "
                    + "Each line must be a standalone, richly detailed, text-free visual shot prompt with subject, "
                      "setting, lighting and camera composition. Maintain character, location, wardrobe and prop "
                      "continuity across scenes. Do not include subtitles, words, labels or logos.\\n"
                    if any(term in role.casefold() for term in (
                        "ai video generator", "filmmaking director", "film director",
                        "creative director", "documentary producer", "storyboard",
                        "shot planner", "scene order agent", "cinematographer",
                        "camera movement planner",
                    ))
                    else ""
                )
                + "Use free/open-source tools by default. Do not claim external research, rendering or publishing occurred."
            )
            previous_output = ""
            verdict = None
            for attempt in range(MAX_REVISION_ATTEMPTS + 1):
                current_worker_prompt = worker_prompt
                if attempt:
                    current_worker_prompt = (
                        worker_prompt + "\nREVISION REQUIRED (attempt " + str(attempt) + "):\n"
                        "Correct the previous deliverable using the independent checker's exact findings. "
                        "Preserve correct material; do not invent evidence.\n"
                        "Checker issues: " + json.dumps(verdict["issues"], ensure_ascii=False) + "\n"
                        "Revision instructions: " + json.dumps(verdict["revision_instructions"], ensure_ascii=False) + "\n"
                        "Previous deliverable:\n" + previous_output
                    )
                worker = run_generate(current_worker_prompt, "content", "local")
                previous_output = worker["output"]
                sequence += 1
                save_step(run_id, sequence, role, "builder", "completed",
                           current_worker_prompt, worker["output"], attempts=attempt + 1)
                checker_prompt = (
                    "Act as an independent quality checker. Do not rewrite the work. "
                    "Evaluate accuracy, completeness, format fit, Hindi-first policy, clean text-free video frames, "
                    "copyright safety, the non-empty bounded-output contract, upstream dependency honesty, and actionable production detail. Return ONLY JSON with keys: "
                    "decision (PASS or FAIL), evidence (array), issues (array), revision_instructions (array).\n"
                    f"Topic: {run['topic']}\nSpecialist: {role}\n"
                    + research_context_instruction
                    + f"Revision attempt: {attempt + 1} of {MAX_REVISION_ATTEMPTS + 1}\n"
                    + f"Submitted work:\n{worker['output']}"
                )
                checked = run_generate(checker_prompt, "content", "local")
                verdict = _checker_payload(checked["output"])
                sequence += 1
                save_step(run_id, sequence, checker, "checker", verdict["decision"].lower(),
                           checker_prompt, checked["output"], verdict["evidence"], verdict["issues"],
                           attempts=attempt + 1)
                if verdict["decision"] == "PASS":
                    _audit_worker_event(
                        run_id, owner_username, worker_token, "agent_handoff_approved",
                        f"worker={role}; checker={checker}; attempt={attempt + 1}; upstream={','.join(sorted({**deliverables, **management_reports}.keys()))[:500]}"
                    )
                    if role in SENIOR_MANAGER_NAMES:
                        management_reports[role] = worker["output"]
                    else:
                        deliverables[role] = worker["output"]
                    break
            if verdict["decision"] != "PASS":
                if active_pipeline_stage and stage_status(active_pipeline_stage) == "running":
                    transition_pipeline_stage(
                        run_id, active_pipeline_stage, "paused",
                        owner_username=owner_username or "local", worker_token=worker_token,
                        issues=verdict["issues"],
                    )
                set_run(run_id, "paused", current_role=checker,
                         error="Independent checker failed after the bounded revision attempt. Run paused for human review.")
                return

        if active_pipeline_stage and active_pipeline_stage != "quality":
            complete_pipeline_stage(
                active_pipeline_stage,
                "All assigned specialist deliverables passed their independent checkers.",
            )
        if research_record and stage_status("research") == "pending":
            start_pipeline_stage("research")
            complete_pipeline_stage(
                "research",
                "Persisted documentary research ledger structurally validated; source contents still require human fact-check.",
            )
        execute_deterministic_strategy()
        if not execute_unassigned_preproduction_stages(
            before_sequence=stage_order.get("quality", 15)
        ):
            return
        if REVIEWERS:
            start_pipeline_stage("quality")
        review_results = {}
        for reviewer in REVIEWERS:
            saved_report = _approved_reviewer_report(existing_steps, reviewer)
            if saved_report is not None:
                review_results[reviewer] = saved_report
                continue
            set_run(run_id, "reviewing", current_role=reviewer)
            review_prompt = (
                "You are an independent final video production reviewer. Review the assembled production package "
                "for your discipline. Return ONLY JSON with decision (PASS or FAIL), evidence (array), "
                "issues (array), and revision_instructions (array). PASS only when evidence supports every "
                "critical acceptance criterion. Do not claim a rendered video.\n"
                f"Reviewer: {reviewer}\nTopic: {run['topic']}\n"
                + research_context_instruction
                + f"Package summary: {json.dumps({k:v[:3500] for k,v in {**deliverables, **management_reports}.items()}, ensure_ascii=False)}"
            )
            review = run_generate(review_prompt, "content", "local")
            verdict = _review_payload(review["output"])
            review_results[reviewer] = {
                "decision": verdict["decision"],
                "evidence": verdict["evidence"],
                "issues": verdict["issues"],
                "revision_instructions": verdict["revision_instructions"],
                "raw_output": review["output"],
            }
            sequence += 1
            save_step(run_id, sequence, reviewer, "reviewer", verdict["decision"].lower(),
                       review_prompt, review["output"], verdict["evidence"], verdict["issues"])
            if verdict["decision"] != "PASS":
                if stage_status("quality") == "running":
                    transition_pipeline_stage(
                        run_id, "quality", "paused", owner_username=owner_username or "local",
                        worker_token=worker_token, issues=verdict["issues"],
                    )
                set_run(run_id, "paused", current_role=reviewer,
                         error=f"Final reviewer failed: {reviewer}. Production run paused for correction.")
                return
        complete_pipeline_stage("quality", "All configured specialist checkers and final reviewers returned PASS.")
        # Owner Agent runs after all five independent final reviewers so it can
        # evaluate their actual reports. Its checker is separate, and it cannot
        # replace the authenticated human owner's publishing approval.
        if owner_pair:
            owner_prompt = (
                "You are the SINTU Owner Agent. Review the complete production package, "
                "the HR/Manager/GM/HO reports, and every final reviewer report below. "
                "Return a concise release-readiness recommendation with risks, unresolved "
                "items and a clear READY or NOT READY conclusion. Never claim the video "
                "was uploaded. Never treat your recommendation as human owner approval.\n"
                f"Topic: {run['topic']}\n"
                + research_context_instruction
                + "Production deliverables: " + json.dumps(deliverables, ensure_ascii=False) + "\n"
                "Senior management reports: " + json.dumps(management_reports, ensure_ascii=False) + "\n"
                "Final reviewer reports: " + json.dumps(review_results, ensure_ascii=False)
            )
            owner_output = ""
            owner_verdict = None
            for attempt in range(MAX_REVISION_ATTEMPTS + 1):
                current_prompt = owner_prompt
                if attempt:
                    current_prompt += (
                        "\nREVISION REQUIRED: address the independent checker's findings.\n"
                        "Issues: " + json.dumps(owner_verdict["issues"], ensure_ascii=False) + "\n"
                        "Instructions: " + json.dumps(owner_verdict["revision_instructions"], ensure_ascii=False) + "\n"
                        "Previous owner report: " + owner_output
                    )
                owner_worker = run_generate(current_prompt, "content", "local")
                owner_output = owner_worker["output"]
                sequence += 1
                save_step(run_id, sequence, "Owner Agent", "builder", "completed",
                           current_prompt, owner_output, attempts=attempt + 1)
                owner_checker_prompt = (
                    "Act as an independent quality checker for the Owner Agent. Verify that the owner report "
                    "uses the actual management and final reviewer evidence, identifies blockers, "
                    "does not invent a rendered/uploaded state, and does not bypass human approval. "
                    "Return ONLY JSON with decision (PASS or FAIL), evidence (array), issues (array), "
                    "and revision_instructions (array). PASS only if the report gives a clear READY or NOT READY verdict "
                    "and accurately reflects all five final reviewer reports. If READY, there must be no unresolved blockers. "
                    "If NOT READY, cite the real blocker; the runtime will pause for the human owner.\n"
                    "Owner report: " + owner_output + "\n"
                    "Reviewer evidence: " + json.dumps(review_results, ensure_ascii=False)
                )
                owner_checked = run_generate(owner_checker_prompt, "content", "local")
                owner_verdict = _checker_payload(owner_checked["output"])
                sequence += 1
                save_step(run_id, sequence, "Owner Agent Checker", "checker",
                           owner_verdict["decision"].lower(), owner_checker_prompt,
                           owner_checked["output"], owner_verdict["evidence"],
                           owner_verdict["issues"], attempts=attempt + 1)
                if owner_verdict["decision"] == "PASS":
                    _audit_worker_event(
                        run_id, owner_username, worker_token, "agent_handoff_approved",
                        "worker=Owner Agent; checker=Owner Agent Checker; stage=post-review"
                    )
                    management_reports["Owner Agent"] = owner_output
                    if re.search(r"\bNOT\s+READY\b", owner_output, re.IGNORECASE):
                        if stage_status("owner_review") == "pending":
                            transition_pipeline_stage(
                                run_id, "owner_review", "blocked",
                                owner_username=owner_username or "local", worker_token=worker_token,
                                issues=["Owner Agent identified release blockers; human review required."],
                            )
                        set_run(run_id, "paused", current_role="Owner Agent",
                                 error="Owner Agent identified release blockers; human review is required before continuing.")
                        return
                    if not re.search(r"\bREADY\b", owner_output, re.IGNORECASE):
                        if stage_status("owner_review") == "pending":
                            transition_pipeline_stage(
                                run_id, "owner_review", "blocked",
                                owner_username=owner_username or "local", worker_token=worker_token,
                                issues=["Owner Agent did not provide an explicit READY verdict."],
                            )
                        set_run(run_id, "paused", current_role="Owner Agent",
                                 error="Owner Agent did not provide an explicit READY verdict; human review is required.")
                        return
                    if stage_status("owner_review") in {"pending", "blocked"}:
                        transition_pipeline_stage(
                            run_id, "owner_review", "awaiting_owner",
                            owner_username=owner_username or "local", worker_token=worker_token,
                            issues=["AI Owner Agent recommendation is not human Owner approval."],
                        )
                    break
            if not owner_verdict or owner_verdict["decision"] != "PASS":
                if stage_status("owner_review") == "pending":
                    transition_pipeline_stage(
                        run_id, "owner_review", "blocked",
                        owner_username=owner_username or "local", worker_token=worker_token,
                        issues=["Owner Agent failed its independent checker."],
                    )
                set_run(run_id, "paused", current_role="Owner Agent Checker",
                         error="Owner Agent report failed its independent checker; human review required.")
                return
        else:
            if stage_status("owner_review") in {"pending", "blocked"}:
                transition_pipeline_stage(
                    run_id, "owner_review", "awaiting_owner",
                    owner_username=owner_username or "local", worker_token=worker_token,
                    issues=["Human Owner review is required; no Owner Agent was assigned."],
                )

        pipeline_stage_snapshot = get_run(run_id, owner_username) or {}
        pipeline_stage_rows = pipeline_stage_snapshot.get("pipeline_stages", [])
        result = {
            "format": selected,
            "role_stage_map": role_stage_map,
            "pipeline_stage_execution_implemented": False,
            "deliverables": deliverables,
            "research_evidence": ({
                "sha256": research_record["sha256"],
                "source_count": research_record["validation"]["source_count"],
                "claim_count": research_record["validation"]["claim_count"],
                "status": "STRUCTURAL_TRACEABILITY_VALIDATED_NOT_FACT_VERIFIED",
                "human_fact_check_required": True,
            } if research_record else None),
            "reviewer_reports": review_results,
            "management_reports": management_reports,
            "management_hierarchy": management_hierarchy(),
            "pipeline_dispatch": {
                "mode": "existing_specialist_checker_roles",
                "completed_stage_ids": [
                    stage["stage_id"] for stage in pipeline_stage_rows if stage["status"] == "completed"
                ],
                "skipped_stage_ids": [
                    stage["stage_id"] for stage in pipeline_stage_rows if stage["status"] == "skipped"
                ],
                "awaiting_owner_stage_ids": [
                    stage["stage_id"] for stage in pipeline_stage_rows if stage["status"] == "awaiting_owner"
                ],
                "applicable_stage_ids": [
                    stage["stage_id"] for stage in pipeline_stage_rows
                    if stage["status"] not in {"pending", "skipped"}
                ],
                "not_applicable_stage_ids": [
                    stage["stage_id"] for stage in pipeline_stage_rows
                    if stage["status"] == "skipped"
                ],
                "unmapped_worker_roles": role_routing["unmapped_roles"],
                "deferred_worker_roles": role_routing.get("deferred_roles", []),
                "deferred_stage_ids": [
                    "generation", "audio", "editing", "localization", "branding",
                    "render", "package", "publishing", "analytics_earnings", "learning",
                ],
                "post_owner_media_executor": "/api/production/runs/{run_id}/produce-media",
                "full_21_stage_execution": False,
            },
            "publishing_approval_required": True,
            "video_rendered": False,
            "published": False,
            "note": "Production package and reviewer reports generated. Media rendering and external publishing are separate explicit stages."
        }
        if _cancellation_requested(run_id, owner_username, worker_token):
            raise ProductionRunCancelled("Cancellation requested before completion.")
        set_run(run_id, "completed", result=result)
    except ProductionRunCancelled:
        _finish_cancel(run_id, owner_username, worker_token)
    except ProductionRunTimeout as exc:
        _pause_active_pipeline_stage(run_id, owner_username, worker_token,
                                     locals().get("active_pipeline_stage"), str(exc))
        set_run(run_id, "paused", error=str(exc))
    except (ProviderNotConfigured, ProviderRequestError) as exc:
        if _cancellation_requested(run_id, owner_username, worker_token):
            _finish_cancel(run_id, owner_username, worker_token)
        else:
            _pause_active_pipeline_stage(run_id, owner_username, worker_token,
                                         locals().get("active_pipeline_stage"), str(exc))
            set_run(run_id, "blocked", error=str(exc))
    except Exception as exc:
        if _cancellation_requested(run_id, owner_username, worker_token):
            _finish_cancel(run_id, owner_username, worker_token)
        else:
            _pause_active_pipeline_stage(run_id, owner_username, worker_token,
                                         locals().get("active_pipeline_stage"),
                                         f"Runtime error: {type(exc).__name__}")
            set_run(run_id, "failed", error=f"Production runtime error: {type(exc).__name__}: {str(exc)[:240]}")


def validate_publishable_render_binding(run: dict[str, Any], video_id: str) -> bool:
    """Require an Owner-scoped run's exact verified render and delivery package for publishing."""
    if not isinstance(run, dict) or not re.fullmatch(r"[a-f0-9]{32}", str(video_id or "")):
        return False
    if run.get("status") != "completed" or not isinstance(run.get("result"), dict):
        return False
    stages = {
        stage.get("stage_id"): stage.get("status")
        for stage in run.get("pipeline_stages", [])
        if isinstance(stage, dict)
    }
    if stages.get("render") != "completed" or stages.get("package") != "completed":
        return False
    attached = run["result"].get("render")
    if not isinstance(attached, dict):
        return False
    # Renderers return a flat render result; some adapters wrap it in {"render": ...}.
    render = attached.get("render") if isinstance(attached.get("render"), dict) else attached
    quality = render.get("quality_report")
    return (
        render.get("filename") == video_id + ".mp4"
        and isinstance(quality, dict)
        and quality.get("verified") is True
        and isinstance(render.get("provenance_manifest"), str)
        and bool(render["provenance_manifest"].strip())
    )


def attach_render_result(run_id: str, render_result: dict[str, Any],
                         owner_username: str | None = None) -> dict[str, Any]:
    """Attach a separately rendered MP4 to a completed production package."""
    run = get_run(run_id, owner_username)
    if not run:
        raise ValueError("Production run not found.")
    if run["status"] != "completed" or not isinstance(run.get("result"), dict):
        raise ValueError("Only a completed, quality-approved production package can be rendered.")
    result = dict(run["result"])
    result["render"] = dict(render_result)
    result["video_rendered"] = True
    result["published"] = False
    _set_run(run_id, "completed", current_role=None, result=result)
    return get_run(run_id)
