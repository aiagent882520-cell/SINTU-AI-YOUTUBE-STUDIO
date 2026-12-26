"""Owner-scoped SQLite memory and deterministic intent helpers for SINTU Guide Agent."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _path() -> Path:
    return Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve() / "sintu_studio.db"


def _connect():
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def ensure_schema() -> None:
    with _connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS guide_sessions (
            owner_key TEXT PRIMARY KEY, active_plan_json TEXT NOT NULL DEFAULT '{}',
            preferences_json TEXT NOT NULL DEFAULT '{}', last_job_id TEXT,
            updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS guide_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner_key TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant')),
            content TEXT NOT NULL, intent TEXT, provider TEXT, created_at TEXT NOT NULL)""")
        # CREATE TABLE IF NOT EXISTS does not evolve tables on existing installs.
        session_columns = {row["name"] for row in conn.execute("PRAGMA table_info(guide_sessions)")}
        for column, declaration in {
            "active_plan_json": "TEXT NOT NULL DEFAULT '{}'",
            "preferences_json": "TEXT NOT NULL DEFAULT '{}'",
            "last_job_id": "TEXT",
            "updated_at": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if column not in session_columns:
                conn.execute(f"ALTER TABLE guide_sessions ADD COLUMN {column} {declaration}")
        message_columns = {row["name"] for row in conn.execute("PRAGMA table_info(guide_messages)")}
        for column, declaration in {
            "intent": "TEXT", "provider": "TEXT",
            "attachments_json": "TEXT NOT NULL DEFAULT '[]'",
            "created_at": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if column not in message_columns:
                conn.execute(f"ALTER TABLE guide_messages ADD COLUMN {column} {declaration}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_guide_messages_owner_id ON guide_messages(owner_key,id DESC)")


def load_session(owner_key: str) -> dict:
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM guide_sessions WHERE owner_key=?", (str(owner_key),)).fetchone()
        messages = conn.execute(
            "SELECT role,content,intent,provider,attachments_json,created_at FROM guide_messages WHERE owner_key=? ORDER BY id DESC LIMIT 16",
            (str(owner_key),),
        ).fetchall()
    if row is None:
        return {"active_plan": {}, "preferences": {}, "last_job_id": None, "history": []}
    return {
        "active_plan": json.loads(row["active_plan_json"] or "{}"),
        "preferences": json.loads(row["preferences_json"] or "{}"),
        "last_job_id": row["last_job_id"],
        "history": [{**dict(item), "attachments": json.loads(item["attachments_json"] or "[]")} for item in reversed(messages)],
    }


def save_turn(owner_key: str, user_text: str, assistant_text: str, *, intent: str,
              provider: str = "", active_plan: dict | None = None,
              preferences: dict | None = None, last_job_id: str | None = None, attachments: list[dict] | None = None) -> None:
    ensure_schema()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT INTO guide_sessions(owner_key,active_plan_json,preferences_json,last_job_id,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(owner_key) DO UPDATE SET
            active_plan_json=excluded.active_plan_json, preferences_json=excluded.preferences_json,
            last_job_id=COALESCE(excluded.last_job_id,guide_sessions.last_job_id),updated_at=excluded.updated_at""",
            (str(owner_key), json.dumps(active_plan or {}, ensure_ascii=False),
             json.dumps(preferences or {}, ensure_ascii=False), last_job_id, now))
        conn.executemany(
            "INSERT INTO guide_messages(owner_key,role,content,intent,provider,attachments_json,created_at) VALUES(?,?,?,?,?,?,?)",
            [(str(owner_key), "user", user_text[:4000], intent, "", "[]", now),
             (str(owner_key), "assistant", assistant_text[:12000], intent, provider[:80],
              json.dumps(attachments or [], ensure_ascii=False)[:200000], now)],
        )
        conn.execute("""DELETE FROM guide_messages WHERE owner_key=? AND id NOT IN
            (SELECT id FROM guide_messages WHERE owner_key=? ORDER BY id DESC LIMIT 80)""",
            (str(owner_key), str(owner_key)))


def set_last_job(owner_key: str, job_id: str) -> None:
    """Persist the job ID and consume the approved plan to prevent accidental duplicate starts."""
    ensure_schema()
    with _connect() as conn:
        conn.execute("UPDATE guide_sessions SET last_job_id=?,active_plan_json='{}',updated_at=? WHERE owner_key=?",
                     (job_id, datetime.now(timezone.utc).isoformat(), str(owner_key)))


def reset_conversation(owner_key: str) -> None:
    """Start a fresh owner chat while preserving preferences and the last job pointer."""
    ensure_schema()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("UPDATE guide_sessions SET active_plan_json='{}',updated_at=? WHERE owner_key=?",
                     (datetime.now(timezone.utc).isoformat(), str(owner_key)))
        conn.execute("DELETE FROM guide_messages WHERE owner_key=?", (str(owner_key),))


def extract_plan(text: str) -> dict:
    source = str(text or "")
    patterns = {
        "topic": r"^TOPIC\s*:\s*(.+?)\s*$",
        "format_id": r"^FORMAT_ID\s*:\s*([a-z0-9-]+)\s*$",
        "visual_style": r"^VISUAL_STYLE\s*:\s*(2d|3d)\s*$",
        "aspect_ratio": r"^ASPECT_RATIO\s*:\s*(9:16|16:9|1:1|portrait|landscape|square)\s*$",
        "duration_minutes": r"^DURATION_MINUTES\s*:\s*(\d+)\s*$",
        "voice": r"^VOICE\s*:\s*(pratham|priyamvada)\s*$",
    }
    result = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, source, re.I | re.M)
        if match:
            value = match.group(1).strip()
            result[key] = int(value) if key == "duration_minutes" else value.lower() if key in {"format_id","visual_style","voice"} else value
    return result


def is_ready(plan: dict) -> bool:
    return all(plan.get(key) for key in ("topic", "format_id", "visual_style", "aspect_ratio", "duration_minutes", "voice"))


def is_confirmation(message: str) -> bool:
    value = re.sub(r"[.!?।]+$", "", str(message or "").strip().lower())
    value = re.sub(r"\s+", " ", value)
    return value in {
        "ok start", "start ok", "approve ok start", "start", "banao", "बनाओ", "बनाएं",
        "बनाएँ", "बनाइए", "shuru karo", "शुरू करो", "शुरु करो", "chalao", "चलाओ",
        "go", "yes", "हाँ", "हां", "ha", "haan",
    }


def classify_intent(message: str, plan: dict) -> str:
    value = str(message or "").strip().lower()
    if is_confirmation(value) and is_ready(plan):
        return "CONFIRM_START"
    if re.search(r"\b(status|progress|job id|kya hua|क्या हुआ|स्थिति|स्टेटस|कितना हुआ)\b", value):
        return "STATUS_CHECK"
    if re.search(r"\b(cancel|stop|रोक|बंद करो|cancel job)\b", value):
        return "TROUBLESHOOT"
    if plan and re.search(r"(9\s*:\s*16|16\s*:\s*9|1\s*:\s*1|\b2d\b|\b3d\b|pratham|priyamvada|voice|format|duration|मिनट|वॉइस|आवाज़|आस्पेक्ट|short|long|reel)", value):
        return "MODIFY_PLAN"
    if re.search(r"(brainstorm|ideas|idea|आइडिया|विचार|सोचो|suggest)", value):
        return "BRAINSTORM"
    if re.search(r"(error|failed|problem|issue|काम नहीं|नहीं चल|ट्रबल|help|कैसे ठीक|समस्या|not working)", value):
        return "TECH_HELP"
    if re.search(r"(video|वीडियो|short|reel|documentary|डॉक्यूमेंट्री|फिल्म|फिल्म बन|वीडियो बन|youtube|यूट्यूब|production plan)", value):
        return "NEW_VIDEO_PLAN"
    return "GENERAL_CHAT"

def modify_plan(plan: dict, message: str) -> tuple[dict, list[str]]:
    updated = dict(plan or {})
    value = str(message or "").lower()
    changes = []
    if re.search(r"\bshorts?\b", value):
        if updated.get("format_id") != "youtube-shorts":
            updated["format_id"] = "youtube-shorts"; changes.append("Format → YouTube Short")
        if updated.get("aspect_ratio") != "9:16":
            updated["aspect_ratio"] = "9:16"; changes.append("Aspect ratio → 9:16")
    elif re.search(r"\breel\b", value):
        if updated.get("format_id") != "instagram-reels":
            updated["format_id"] = "instagram-reels"; changes.append("Format → Instagram Reel")
        if updated.get("aspect_ratio") != "9:16":
            updated["aspect_ratio"] = "9:16"; changes.append("Aspect ratio → 9:16")
    elif re.search(r"\blong\b", value):
        if updated.get("format_id") != "youtube-long":
            updated["format_id"] = "youtube-long"; changes.append("Format → YouTube Long")
        if updated.get("aspect_ratio") != "16:9":
            updated["aspect_ratio"] = "16:9"; changes.append("Aspect ratio → 16:9")
    aspect = re.search(r"(9\s*:\s*16|16\s*:\s*9|1\s*:\s*1)", value)
    if aspect:
        new = re.sub(r"\s+", "", aspect.group(1))
        if updated.get("aspect_ratio") != new:
            updated["aspect_ratio"] = new
            changes.append("Aspect ratio → " + new)
    if re.search(r"\b2d\b", value) and updated.get("visual_style") != "2d":
        updated["visual_style"] = "2d"; changes.append("Visual style → 2D")
    elif re.search(r"\b3d\b", value) and updated.get("visual_style") != "3d":
        updated["visual_style"] = "3d"; changes.append("Visual style → 3D")
    if "priyamvada" in value and updated.get("voice") != "priyamvada":
        updated["voice"] = "priyamvada"; changes.append("Voice → Priyamvada")
    elif "pratham" in value and updated.get("voice") != "pratham":
        updated["voice"] = "pratham"; changes.append("Voice → Pratham")
    duration = re.search(r"(\d{1,3})\s*(?:min(?:ute)?s?|मिनट)", value)
    if duration:
        new_duration = max(1, min(180, int(duration.group(1))))
        if updated.get("duration_minutes") != new_duration:
            updated["duration_minutes"] = new_duration; changes.append(f"Duration → {new_duration} min")
    return updated, changes
