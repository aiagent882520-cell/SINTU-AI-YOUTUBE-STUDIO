"""Owner-scoped editing preferences for the SINTU Guide Agent.

Preferences are operational defaults, not permission to publish or spend money.
"""
from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api/guide/preferences", tags=["Guide Agent Preferences"])


def _database_path() -> Path:
    root = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    return root / "sintu_guide_preferences.sqlite3"


@contextmanager
def _connect():
    connection = sqlite3.connect(_database_path(), timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS guide_preferences (
            owner_user_id INTEGER PRIMARY KEY,
            language TEXT NOT NULL DEFAULT 'Hindi',
            format TEXT NOT NULL DEFAULT 'youtube-long',
            visual_style TEXT NOT NULL DEFAULT 'cinematic-documentary',
            voice TEXT NOT NULL DEFAULT 'Pratham',
            watermark TEXT NOT NULL DEFAULT 'sintu-configured',
            watermark_text TEXT NOT NULL DEFAULT 'SINTU AI',
            watermark_corner TEXT NOT NULL DEFAULT 'bottom_right',
            watermark_opacity REAL NOT NULL DEFAULT 0.8,
            watermark_png_path TEXT,
            copyright_mode TEXT NOT NULL DEFAULT 'original-and-rights-cleared',
            cost_mode TEXT NOT NULL DEFAULT 'zero-cost',
            revenue_priority TEXT NOT NULL DEFAULT 'high',
            auto_publish INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    existing = {row[1] for row in connection.execute("PRAGMA table_info(guide_preferences)")}
    migrations = {
        "watermark_text": "ALTER TABLE guide_preferences ADD COLUMN watermark_text TEXT NOT NULL DEFAULT 'SINTU AI'",
        "watermark_corner": "ALTER TABLE guide_preferences ADD COLUMN watermark_corner TEXT NOT NULL DEFAULT 'bottom_right'",
        "watermark_opacity": "ALTER TABLE guide_preferences ADD COLUMN watermark_opacity REAL NOT NULL DEFAULT 0.8",
        "watermark_png_path": "ALTER TABLE guide_preferences ADD COLUMN watermark_png_path TEXT",
    }
    for column, statement in migrations.items():
        if column not in existing:
            connection.execute(statement)
    connection.commit()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


class GuidePreferencesInput(BaseModel):
    language: str = Field(default="Hindi", pattern=r"^(Hindi|English|Bilingual)$")
    format: str = Field(default="youtube-long", pattern=r"^(youtube-long|youtube-short|instagram-reel|facebook-video)$")
    visual_style: str = Field(default="cinematic-documentary", pattern=r"^(cinematic-documentary|educational|storytelling|devotional|comedy|minimal)$")
    voice: str = Field(default="Pratham", pattern=r"^(Pratham|Priyamvada|none)$")
    watermark: str = Field(default="sintu-configured", pattern=r"^(sintu-configured|text-fallback|none)$")
    copyright_mode: str = Field(default="original-and-rights-cleared", pattern=r"^(original-and-rights-cleared)$")
    cost_mode: str = Field(default="zero-cost", pattern=r"^(zero-cost)$")
    revenue_priority: str = Field(default="high", pattern=r"^(high|balanced|low)$")
    auto_publish: bool = False
    watermark_text: str = Field(default="SINTU AI", min_length=1, max_length=64)
    watermark_corner: str = Field(default="bottom_right", pattern=r"^(bottom_right|bottom_left|top_right|top_left)$")
    watermark_opacity: float = Field(default=0.8, ge=0.1, le=1.0)


def _owner_id(request: Request) -> int:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="Login required.")
    try:
        owner_id = int(user.get("id") or 0)
    except (TypeError, ValueError):
        owner_id = 0
    # Local zero-auth mode still exposes the configured local Owner session.
    # Give that single local Owner a stable preference key instead of rejecting
    # id=0; authenticated accounts always retain their real database user ID.
    if owner_id <= 0 and user.get("is_owner"):
        owner_id = 1
    if owner_id <= 0:
        raise HTTPException(status_code=401, detail="Valid account session required.")
    return owner_id


def get_guide_preferences(owner_user_id: int) -> dict[str, Any]:
    if owner_user_id <= 0:
        raise ValueError("owner_user_id must be positive")
    with _connect() as connection:
        row = connection.execute(
            "SELECT * FROM guide_preferences WHERE owner_user_id=?", (owner_user_id,)
        ).fetchone()
        if row is None:
            connection.execute(
                "INSERT INTO guide_preferences(owner_user_id) VALUES(?)", (owner_user_id,)
            )
            row = connection.execute(
                "SELECT * FROM guide_preferences WHERE owner_user_id=?", (owner_user_id,)
            ).fetchone()
    result = dict(row)
    result["auto_publish"] = bool(result["auto_publish"])
    return result


def preferences_prompt(owner_user_id: int) -> str:
    prefs = get_guide_preferences(owner_user_id)
    return (
        "OWNER-SAVED VIDEO EDITING PREFERENCES (follow for drafts and production plans):\n"
        f"- Language: {prefs['language']}\n"
        f"- Default format: {prefs['format']}\n"
        f"- Visual style: {prefs['visual_style']}\n"
        f"- Preferred voice: {prefs['voice']}\n"
        f"- Watermark policy: {prefs['watermark']} ({prefs['watermark_text']}, {prefs['watermark_corner']}, opacity {prefs['watermark_opacity']})\n"
        f"- Copyright policy: {prefs['copyright_mode']}\n"
        f"- Cost policy: {prefs['cost_mode']} (never call paid APIs)\n"
        f"- Revenue priority: {prefs['revenue_priority']}\n"
        f"- Auto-publish preference: {prefs['auto_publish']} (this is NOT authorization; "
        "never publish without the separate explicit owner approval and platform safety gates).\n"
        "If a required asset, voice, watermark file, or tool is unavailable, report that honestly; "
        "never claim it was applied."
    )


@router.get("")
def read_preferences(request: Request):
    return {"preferences": get_guide_preferences(_owner_id(request))}


@router.put("")
def save_preferences(payload: GuidePreferencesInput, request: Request):
    owner_id = _owner_id(request)
    values = payload.model_dump()
    with _connect() as connection:
        connection.execute(
            """INSERT INTO guide_preferences(
                owner_user_id,language,format,visual_style,voice,watermark,
                copyright_mode,cost_mode,revenue_priority,auto_publish,
                watermark_text,watermark_corner,watermark_opacity,updated_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
            ON CONFLICT(owner_user_id) DO UPDATE SET
                language=excluded.language,format=excluded.format,
                visual_style=excluded.visual_style,voice=excluded.voice,
                watermark=excluded.watermark,copyright_mode=excluded.copyright_mode,
                cost_mode=excluded.cost_mode,revenue_priority=excluded.revenue_priority,
                auto_publish=excluded.auto_publish,watermark_text=excluded.watermark_text,
                watermark_corner=excluded.watermark_corner,watermark_opacity=excluded.watermark_opacity,
                updated_at=CURRENT_TIMESTAMP""",
            (owner_id, values["language"], values["format"], values["visual_style"],
             values["voice"], values["watermark"], values["copyright_mode"],
             values["cost_mode"], values["revenue_priority"], int(values["auto_publish"]),
             values["watermark_text"], values["watermark_corner"], values["watermark_opacity"]),
        )
    return {"preferences": get_guide_preferences(owner_id), "saved": True}


@router.post("/watermark-png")
async def upload_watermark_png(request: Request, filename: str = "watermark.png"):
    owner_id = _owner_id(request)
    if Path(filename).suffix.lower() != ".png" or not re.fullmatch(r"[A-Za-z0-9._ -]{1,120}\.png", filename, re.I):
        raise HTTPException(status_code=415, detail="Only a PNG watermark filename is accepted.")
    payload = await request.body()
    if not payload or len(payload) > 2 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PNG watermark must be between 1 byte and 2 MiB.")
    if not payload.startswith(bytes.fromhex("89504e470d0a1a0a")):
        raise HTTPException(status_code=422, detail="Uploaded file is not a valid PNG.")
    root = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve()
    directory = root / "owner_watermarks"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / (str(owner_id) + ".png")
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_bytes(payload)
    temporary.replace(target)
    with _connect() as connection:
        connection.execute(
            "UPDATE guide_preferences SET watermark_png_path=?,updated_at=CURRENT_TIMESTAMP WHERE owner_user_id=?",
            ("/api/guide/preferences/watermark-png", owner_id),
        )
    return {"saved": True, "preferences": get_guide_preferences(owner_id)}


@router.get("/watermark-png")
def read_watermark_png(request: Request):
    owner_id = _owner_id(request)
    root = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve()
    target = root / "owner_watermarks" / (str(owner_id) + ".png")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="No custom PNG watermark is saved.")
    return FileResponse(target, media_type="image/png", filename="sintu-watermark.png")
