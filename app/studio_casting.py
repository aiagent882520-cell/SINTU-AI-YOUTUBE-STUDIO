"""Persistent character bible, role-based casting and location continuity APIs."""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from . import phase1_studio
from .ai_brain import ProviderNotConfigured, ProviderRequestError, generate_text

router = APIRouter(prefix="/api/studio-casting", tags=["SINTU Character & Casting Studio"])
jobs_router = APIRouter(prefix="/api/studio", tags=["Persistent Studio Jobs"])
ROOT = Path(__file__).resolve().parent.parent
MAX_REFERENCE_BYTES = 10 * 1024 * 1024
REFERENCE_TYPES = {"front", "side", "three_quarter", "full_body", "close_up", "expression", "costume"}
JOB_STATES = {"pending", "queued", "processing", "completed", "failed", "cancelled", "retrying"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db_path() -> Path:
    root = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / "sintu_studio.db"


def _connect():
    conn = sqlite3.connect(_db_path(), timeout=20)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def ensure_schema() -> None:
    """Idempotent additive migrations; existing Phase 1/2/3 tables are untouched."""
    with _connect() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS characters (
            character_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'character', age_appearance TEXT NOT NULL DEFAULT '',
            appearance_json TEXT NOT NULL DEFAULT '{}', costume TEXT NOT NULL DEFAULT '',
            voice_identity TEXT NOT NULL DEFAULT '', personality TEXT NOT NULL DEFAULT '',
            relationships_json TEXT NOT NULL DEFAULT '{}', walking_style TEXT NOT NULL DEFAULT '',
            speaking_style TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS character_references (
            ref_id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(character_id) ON DELETE CASCADE,
            view_type TEXT NOT NULL CHECK(view_type IN ('front','side','three_quarter','full_body','close_up','expression','costume')),
            asset_path TEXT NOT NULL, created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS locations (
            location_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '', environment_notes TEXT NOT NULL DEFAULT '',
            lighting_default TEXT NOT NULL DEFAULT '', weather_default TEXT NOT NULL DEFAULT '',
            ref_asset_path TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS scene_locations (scene_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, location_id TEXT NOT NULL REFERENCES locations(location_id), updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS scene_characters (
            scene_id TEXT NOT NULL, character_id TEXT NOT NULL REFERENCES characters(character_id) ON DELETE CASCADE,
            role_in_scene TEXT NOT NULL DEFAULT '', entry_action TEXT NOT NULL DEFAULT '',
            exit_action TEXT NOT NULL DEFAULT '', position TEXT NOT NULL DEFAULT '',
            dialogue_text TEXT NOT NULL DEFAULT '', emotional_state TEXT NOT NULL DEFAULT '',
            costume_override TEXT NOT NULL DEFAULT '', PRIMARY KEY(scene_id, character_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS studio_versions (
            version_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL, version INTEGER NOT NULL, payload_json TEXT NOT NULL,
            created_at TEXT NOT NULL, UNIQUE(entity_type, entity_id, version))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS scene_fact_checks (project_id TEXT NOT NULL, scene_id TEXT NOT NULL, source_urls_json TEXT NOT NULL DEFAULT '[]', verification_status TEXT NOT NULL DEFAULT 'uncertain' CHECK(verification_status IN ('verified','uncertain','disputed')), archival_disclaimer TEXT NOT NULL DEFAULT 'Generated visuals are illustrative, not archival footage.', updated_at TEXT NOT NULL, PRIMARY KEY(project_id,scene_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS studio_jobs (
            job_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, job_type TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('pending','queued','processing','completed','failed','cancelled','retrying')),
            payload_json TEXT NOT NULL DEFAULT '{}', result_json TEXT NOT NULL DEFAULT '{}',
            retries INTEGER NOT NULL DEFAULT 0, max_retries INTEGER NOT NULL DEFAULT 3,
            available_at TEXT NOT NULL, backoff_seconds INTEGER NOT NULL DEFAULT 5,
            error_log TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_characters_project ON characters(project_id, name)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_locations_project ON locations(project_id, name)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scene_characters_scene ON scene_characters(scene_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_studio_jobs_ready ON studio_jobs(status, available_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS studio_job_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL, from_status TEXT NOT NULL,
            to_status TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_studio_job_events_job ON studio_job_events(job_id,event_id)")
        # Older Termux databases may already have studio_versions with a
        # partial legacy schema. Add the indexed columns before creating the index.
        version_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(studio_versions)").fetchall()
        }
        legacy_migrations = (
            ("entity_type", "TEXT NOT NULL DEFAULT ''"),
            ("entity_id", "TEXT NOT NULL DEFAULT ''"),
            ("version", "INTEGER NOT NULL DEFAULT 1"),
        )
        for column_name, column_definition in legacy_migrations:
            if column_name not in version_columns:
                conn.execute(
                    f"ALTER TABLE studio_versions ADD COLUMN {column_name} {column_definition}"
                )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_studio_versions_entity ON studio_versions(entity_type, entity_id, version)")



def recover_interrupted_jobs() -> int:
    """Run once during application startup, not during ordinary API requests."""
    ensure_schema()
    with _connect() as conn:
        cur = conn.execute("""UPDATE studio_jobs SET status='retrying', available_at=?, updated_at=?,
            error_log=CASE WHEN error_log='' THEN 'Recovered after process restart' ELSE error_log || char(10) || 'Recovered after process restart' END
            WHERE status='processing' AND retries < max_retries""", (_now(), _now()))
        recovered = cur.rowcount
        conn.execute("""UPDATE studio_jobs SET status='failed', updated_at=?,
            error_log=CASE WHEN error_log='' THEN 'Retry limit reached during restart recovery' ELSE error_log || char(10) || 'Retry limit reached during restart recovery' END
            WHERE status='processing' AND retries >= max_retries""", (_now(),))
    return max(0, recovered)


EXECUTABLE_EXTENSIONS = {".exe", ".com", ".bat", ".cmd", ".sh", ".ps1", ".py", ".js", ".mjs", ".jar", ".apk", ".so", ".dll", ".msi"}

def safe_upload_filename(filename: str | None) -> bool:
    name = str(filename or "").replace(chr(92), "/")
    path = Path(name)
    return bool(name and ".." not in path.parts and not name.startswith("/") and path.suffix.lower() not in EXECUTABLE_EXTENSIONS)


def _owner(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return str(user.get("username") or "local")[:120]


def _project(project_id: str, request: Request) -> dict:
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    project = phase1_studio.get_project(project_id, request)
    if not project.get("output"):
        raise HTTPException(status_code=409, detail="Project has no Phase 1 story output.")
    return project


def _json(value, default):
    try:
        parsed = json.loads(value or "")
        return parsed if isinstance(parsed, type(default)) else default
    except (TypeError, ValueError):
        return default


def _snapshot(entity_type: str, entity_id: str, project_id: str, version: int, payload: dict) -> None:
    with _connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO studio_versions(version_id,project_id,entity_type,entity_id,version,payload_json,created_at) VALUES(?,?,?,?,?,?,?)",
            (secrets.token_hex(16), project_id, entity_type, entity_id, version,
             json.dumps(payload, ensure_ascii=False), _now()),
        )


def _character_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["appearance"] = _json(data.pop("appearance_json"), {})
    data["relationships"] = _json(data.pop("relationships_json"), {})
    return data


class CharacterInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    role: str = Field(default="character", max_length=120)
    age_appearance: str = Field(default="", max_length=120)
    appearance: dict = Field(default_factory=dict)
    costume: str = Field(default="", max_length=500)
    voice_identity: str = Field(default="", max_length=160)
    personality: str = Field(default="", max_length=1000)
    relationships: dict = Field(default_factory=dict)
    walking_style: str = Field(default="", max_length=500)
    speaking_style: str = Field(default="", max_length=500)


class LocationInput(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    category: str = Field(default="", max_length=120)
    environment_notes: str = Field(default="", max_length=2000)
    lighting_default: str = Field(default="", max_length=300)
    weather_default: str = Field(default="", max_length=300)


class CastMember(BaseModel):
    character_id: str = Field(min_length=8, max_length=64)
    role_in_scene: str = Field(default="", max_length=120)
    entry_action: str = Field(default="", max_length=500)
    exit_action: str = Field(default="", max_length=500)
    position: str = Field(default="", max_length=240)
    dialogue_text: str = Field(default="", max_length=4000)
    emotional_state: str = Field(default="", max_length=160)
    costume_override: str = Field(default="", max_length=300)


class CastListInput(BaseModel):
    characters: list[CastMember] = Field(default_factory=list, max_length=40)


class StudioJobInput(BaseModel):
    job_type: str = Field(min_length=2, max_length=100)
    payload: dict = Field(default_factory=dict)
    max_retries: int = Field(default=3, ge=0, le=10)


def validate_cast_list(scene_id: str, members: list[dict], valid_character_ids: set[str]) -> list[dict]:
    """Reject duplicate, unknown and uncast characters; callers provide the scene's expected cast."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", scene_id):
        raise ValueError("Invalid scene ID.")
    seen = set()
    normalized = []
    for member in members:
        character_id = str(member.get("character_id") or "")
        if character_id not in valid_character_ids:
            raise ValueError(f"Character {character_id!r} does not belong to this project.")
        if character_id in seen:
            raise ValueError(f"Character {character_id!r} appears more than once in the cast list.")
        seen.add(character_id)
        normalized.append(dict(member))
    return normalized


def _scene_ids(project: dict) -> set[str]:
    result = set()
    for index, scene in enumerate(project.get("output", {}).get("scenes", []), 1):
        raw = str(scene.get("scene") or index)
        result.update({raw, f"scene-{raw}", f"scene_{raw}"})
    return result


@router.get("/projects/{project_id}/characters")
def list_characters(project_id: str, request: Request):
    ensure_schema()
    _project(project_id, request)
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM characters WHERE project_id=? ORDER BY created_at,name", (project_id,)).fetchall()
    return {"characters": [_character_dict(row) for row in rows]}


@router.post("/projects/{project_id}/characters", status_code=201)
def create_character(project_id: str, payload: CharacterInput, request: Request):
    ensure_schema()
    _project(project_id, request)
    character_id, now = secrets.token_hex(16), _now()
    data = payload.model_dump()
    with _connect() as conn:
        conn.execute("""INSERT INTO characters(character_id,project_id,name,role,age_appearance,appearance_json,costume,voice_identity,personality,relationships_json,walking_style,speaking_style,version,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
            (character_id, project_id, data["name"].strip(), data["role"], data["age_appearance"],
             json.dumps(data["appearance"], ensure_ascii=False), data["costume"], data["voice_identity"],
             data["personality"], json.dumps(data["relationships"], ensure_ascii=False),
             data["walking_style"], data["speaking_style"], now))
    _snapshot("character", character_id, project_id, 1, data)
    return {"character": {"character_id": character_id, "project_id": project_id, **data, "version": 1, "created_at": now}}


@router.put("/characters/{character_id}")
def update_character(character_id: str, payload: CharacterInput, request: Request):
    ensure_schema()
    data = payload.model_dump()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM characters WHERE character_id=?", (character_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Character not found.")
        _project(row["project_id"], request)
        version = int(row["version"]) + 1
        conn.execute("""UPDATE characters SET name=?,role=?,age_appearance=?,appearance_json=?,costume=?,voice_identity=?,personality=?,relationships_json=?,walking_style=?,speaking_style=?,version=? WHERE character_id=?""",
            (data["name"].strip(), data["role"], data["age_appearance"], json.dumps(data["appearance"], ensure_ascii=False),
             data["costume"], data["voice_identity"], data["personality"], json.dumps(data["relationships"], ensure_ascii=False),
             data["walking_style"], data["speaking_style"], version, character_id))
    _snapshot("character", character_id, row["project_id"], version, data)
    return {"character_id": character_id, "version": version, "saved": True}


@router.delete("/characters/{character_id}")
def delete_character(character_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM characters WHERE character_id=?", (character_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Character not found.")
        _project(row["project_id"], request)
        conn.execute("DELETE FROM characters WHERE character_id=?", (character_id,))
    return {"deleted": True, "character_id": character_id}


@router.get("/characters/{character_id}/references")
def list_references(character_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        character = conn.execute("SELECT * FROM characters WHERE character_id=?", (character_id,)).fetchone()
        if not character:
            raise HTTPException(status_code=404, detail="Character not found.")
        _project(character["project_id"], request)
        rows = conn.execute("SELECT * FROM character_references WHERE character_id=? ORDER BY created_at", (character_id,)).fetchall()
    return {"references": [dict(row) for row in rows]}


@router.post("/characters/{character_id}/references", status_code=201)
async def upload_character_reference(character_id: str, request: Request, view_type: Literal["front","side","three_quarter","full_body","close_up","expression","costume"], file: UploadFile = File(...)):
    ensure_schema()
    with _connect() as conn:
        character = conn.execute("SELECT * FROM characters WHERE character_id=?", (character_id,)).fetchone()
    if not character:
        raise HTTPException(status_code=404, detail="Character not found.")
    _project(character["project_id"], request)
    if not safe_upload_filename(file.filename):
        raise HTTPException(status_code=415, detail="Unsafe upload filename or executable extension rejected.")
    if file.content_type not in {"image/jpeg", "image/png", "image/webp"}:
        raise HTTPException(status_code=415, detail="Only JPEG, PNG and WEBP reference images are supported.")
    raw = await file.read(MAX_REFERENCE_BYTES + 1)
    if not raw or len(raw) > MAX_REFERENCE_BYTES:
        raise HTTPException(status_code=413, detail="Reference image must be between 1 byte and 10 MB.")
    try:
        from PIL import Image
        import io
        image = Image.open(io.BytesIO(raw))
        image.verify()
        ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}[file.content_type]
    except Exception:
        raise HTTPException(status_code=415, detail="Uploaded file is not a valid supported image.") from None
    owner_key = hashlib.sha256(_owner(request).encode()).hexdigest()[:20]
    base = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve() / "studio_assets" / owner_key / character_id
    base.mkdir(parents=True, exist_ok=True)
    ref_id = secrets.token_hex(16)
    path = base / (ref_id + ext)
    path.write_bytes(raw)
    with _connect() as conn:
        conn.execute("INSERT INTO character_references(ref_id,character_id,view_type,asset_path,created_at) VALUES(?,?,?,?,?)",
                     (ref_id, character_id, view_type, str(path), _now()))
    return {"ref_id": ref_id, "character_id": character_id, "view_type": view_type, "bytes": len(raw), "saved": True}


@router.delete("/characters/{character_id}/references/{ref_id}")
def delete_character_reference(character_id: str, ref_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        character = conn.execute("SELECT * FROM characters WHERE character_id=?", (character_id,)).fetchone()
        if not character:
            raise HTTPException(status_code=404, detail="Character not found.")
        _project(character["project_id"], request)
        ref = conn.execute("SELECT * FROM character_references WHERE ref_id=? AND character_id=?", (ref_id, character_id)).fetchone()
        if not ref:
            raise HTTPException(status_code=404, detail="Reference not found.")
        conn.execute("DELETE FROM character_references WHERE ref_id=?", (ref_id,))
    return {"deleted": True, "ref_id": ref_id}


@router.get("/projects/{project_id}/locations")
def list_locations(project_id: str, request: Request):
    ensure_schema()
    _project(project_id, request)
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM locations WHERE project_id=? ORDER BY created_at,name", (project_id,)).fetchall()
    return {"locations": [dict(row) for row in rows]}


@router.post("/projects/{project_id}/locations", status_code=201)
def create_location(project_id: str, payload: LocationInput, request: Request):
    ensure_schema()
    _project(project_id, request)
    location_id, now = secrets.token_hex(16), _now()
    data = payload.model_dump()
    with _connect() as conn:
        conn.execute("INSERT INTO locations(location_id,project_id,name,category,environment_notes,lighting_default,weather_default,created_at) VALUES(?,?,?,?,?,?,?,?)",
                     (location_id, project_id, data["name"].strip(), data["category"], data["environment_notes"],
                      data["lighting_default"], data["weather_default"], now))
    _snapshot("location", location_id, project_id, 1, data)
    return {"location": {"location_id": location_id, "project_id": project_id, **data, "created_at": now}}


@router.put("/locations/{location_id}")
def update_location(location_id: str, payload: LocationInput, request: Request):
    ensure_schema()
    data = payload.model_dump()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM locations WHERE location_id=?", (location_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Location not found.")
        _project(row["project_id"], request)
        conn.execute("UPDATE locations SET name=?,category=?,environment_notes=?,lighting_default=?,weather_default=? WHERE location_id=?",
                     (data["name"].strip(), data["category"], data["environment_notes"], data["lighting_default"], data["weather_default"], location_id))
    return {"location_id": location_id, "saved": True}


@router.delete("/locations/{location_id}")
def delete_location(location_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM locations WHERE location_id=?", (location_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Location not found.")
        _project(row["project_id"], request)
        conn.execute("DELETE FROM locations WHERE location_id=?", (location_id,))
    return {"deleted": True, "location_id": location_id}


@router.get("/projects/{project_id}/scenes/{scene_id}/cast-list")
def get_cast_list(project_id: str, scene_id: str, request: Request):
    ensure_schema()
    project = _project(project_id, request)
    if scene_id not in _scene_ids(project):
        raise HTTPException(status_code=404, detail="Scene does not exist in this project.")
    with _connect() as conn:
        rows = conn.execute("""SELECT sc.*,c.name,c.role,c.voice_identity FROM scene_characters sc
            JOIN characters c ON c.character_id=sc.character_id WHERE c.project_id=? AND sc.scene_id=? ORDER BY c.name""",
            (project_id, scene_id)).fetchall()
    return {"scene_id": scene_id, "characters": [dict(row) for row in rows]}


@router.put("/projects/{project_id}/scenes/{scene_id}/cast-list")
def save_cast_list(project_id: str, scene_id: str, payload: CastListInput, request: Request):
    ensure_schema()
    project = _project(project_id, request)
    if scene_id not in _scene_ids(project):
        raise HTTPException(status_code=404, detail="Scene does not exist in this project.")
    with _connect() as conn:
        ids = {row["character_id"] for row in conn.execute("SELECT character_id FROM characters WHERE project_id=?", (project_id,)).fetchall()}
        members = [item.model_dump() for item in payload.characters]
        try:
            normalized = validate_cast_list(scene_id, members, ids)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        conn.execute("DELETE FROM scene_characters WHERE scene_id=? AND character_id IN (SELECT character_id FROM characters WHERE project_id=?)", (scene_id, project_id))
        for member in normalized:
            conn.execute("""INSERT INTO scene_characters(scene_id,character_id,role_in_scene,entry_action,exit_action,position,dialogue_text,emotional_state,costume_override)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                (scene_id, member["character_id"], member["role_in_scene"], member["entry_action"], member["exit_action"],
                 member["position"], member["dialogue_text"], member["emotional_state"], member["costume_override"]))
    return {"scene_id": scene_id, "cast_count": len(normalized), "characters": normalized, "saved": True}


@router.post("/projects/{project_id}/auto-extract")
def auto_extract_project(project_id: str, request: Request):
    """Resolve existing Phase 1 story material through the configured free Groq text provider."""
    ensure_schema()
    project = _project(project_id, request)
    source = {
        "topic": project.get("topic"), "script": project.get("output", {}).get("script", ""),
        "character_bible": project.get("output", {}).get("character_bible", []),
        "scenes": project.get("output", {}).get("scenes", []),
    }
    prompt = ("Extract structured film continuity data from this existing SINTU project. "
              "Return JSON only with keys characters, locations, scene_characters. "
              "characters: array of {name,role,age_appearance,appearance,costume,voice_identity,personality,relationships,walking_style,speaking_style}. "
              "locations: array of {name,category,environment_notes,lighting_default,weather_default}. "
              "scene_characters: array of {scene_id,character_name,role_in_scene,entry_action,exit_action,position,dialogue_text,emotional_state,costume_override}. "
              "Only assign characters actually supported by each scene. Never invent names or locations. "
              "Use scene_id as scene- followed by its scene number. Input:\n" + json.dumps(source, ensure_ascii=False)[:24000])
    try:
        result = generate_text(prompt, "content", "groq")
        raw = str(result.get("output") or "")
        start, end = raw.find("{"), raw.rfind("}")
        data = json.loads(raw[start:end + 1])
        if not all(isinstance(data.get(key), list) for key in ("characters", "locations", "scene_characters")):
            raise ValueError("Groq output is missing required arrays.")
    except (ProviderNotConfigured, ProviderRequestError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=503, detail=f"Groq free structured resolver unavailable or invalid: {str(exc)[:220]}") from None
    saved_characters = []
    name_to_id = {}
    for item in data["characters"]:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            continue
        payload = CharacterInput(
            name=str(item["name"])[:120], role=str(item.get("role") or "character")[:120],
            age_appearance=str(item.get("age_appearance") or "")[:120],
            appearance=item.get("appearance") if isinstance(item.get("appearance"), dict) else {"description": str(item.get("appearance") or "")},
            costume=str(item.get("costume") or "")[:500], voice_identity=str(item.get("voice_identity") or "")[:160],
            personality=str(item.get("personality") or "")[:1000],
            relationships=item.get("relationships") if isinstance(item.get("relationships"), dict) else {},
            walking_style=str(item.get("walking_style") or "")[:500], speaking_style=str(item.get("speaking_style") or "")[:500])
        saved = create_character(project_id, payload, request)["character"]
        saved_characters.append(saved)
        name_to_id[payload.name.casefold()] = saved["character_id"]
    saved_locations = []
    for item in data["locations"]:
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            payload = LocationInput(name=str(item["name"])[:160], category=str(item.get("category") or "")[:120],
                environment_notes=str(item.get("environment_notes") or "")[:2000],
                lighting_default=str(item.get("lighting_default") or "")[:300],
                weather_default=str(item.get("weather_default") or "")[:300])
            saved_locations.append(create_location(project_id, payload, request)["location"])
    cast_saved = 0
    for item in data["scene_characters"]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("character_name") or "").casefold()
        character_id = name_to_id.get(name)
        scene_id = str(item.get("scene_id") or "")
        if character_id and scene_id in _scene_ids(project):
            member = CastMember(character_id=character_id, role_in_scene=str(item.get("role_in_scene") or "")[:120],
                entry_action=str(item.get("entry_action") or "")[:500], exit_action=str(item.get("exit_action") or "")[:500],
                position=str(item.get("position") or "")[:240], dialogue_text=str(item.get("dialogue_text") or "")[:4000],
                emotional_state=str(item.get("emotional_state") or "")[:160], costume_override=str(item.get("costume_override") or "")[:300])
            current = get_cast_list(project_id, scene_id, request)["characters"]
            members = [CastMember(**{k: v for k, v in row.items() if k in CastMember.model_fields}).model_dump() for row in current]
            members.append(member)
            save_cast_list(project_id, scene_id, CastListInput(characters=members), request)
            cast_saved += 1
    return {"provider": "groq", "characters_saved": len(saved_characters), "locations_saved": len(saved_locations),
            "scene_cast_assignments_saved": cast_saved, "notice": "Extracted and saved from the existing Phase 1 project; review each cast list."}


@router.get("/projects/{project_id}/versions")
def list_versions(project_id: str, request: Request):
    ensure_schema()
    _project(project_id, request)
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM studio_versions WHERE project_id=? ORDER BY created_at DESC LIMIT 200", (project_id,)).fetchall()
    return {"versions": [dict(row) for row in rows]}


@router.post("/projects/{project_id}/jobs", status_code=201)
def enqueue_studio_job(project_id: str, payload: StudioJobInput, request: Request):
    ensure_schema()
    _project(project_id, request)
    job_id, now = secrets.token_hex(16), _now()
    with _connect() as conn:
        conn.execute("""INSERT INTO studio_jobs(job_id,project_id,job_type,status,payload_json,max_retries,available_at,created_at,updated_at)
            VALUES(?,?,?,'queued',?,?,?,?,?)""",
            (job_id, project_id, payload.job_type, json.dumps(payload.payload, ensure_ascii=False),
             payload.max_retries, now, now, now))
    return {"job_id": job_id, "status": "queued", "persisted": True}


def claim_next_job() -> dict | None:
    """Atomically claim one due job; safe for concurrent worker processes."""
    ensure_schema()
    now = _now()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("""SELECT * FROM studio_jobs WHERE status IN ('queued','pending','retrying')
            AND available_at<=? AND retries<=max_retries ORDER BY created_at LIMIT 1""", (now,)).fetchone()
        if not row:
            return None
        conn.execute("UPDATE studio_jobs SET status='processing',updated_at=? WHERE job_id=? AND status IN ('queued','pending','retrying')",
                     (now, row["job_id"]))
        result = dict(row)
        result["status"] = "processing"
        result["payload"] = _json(result.pop("payload_json"), {})
        result["result"] = _json(result.pop("result_json"), {})
        return result


def transition_studio_job(job_id: str, status: str, result: dict | None = None, error: str = "") -> dict:
    if status not in JOB_STATES:
        raise ValueError("Invalid studio job status.")
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM studio_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise KeyError(job_id)
        retries = int(row["retries"])
        backoff = int(row["backoff_seconds"])
        available_at = row["available_at"]
        if status == "retrying":
            retries += 1
            backoff = min(3600, max(1, backoff * (2 ** min(retries - 1, 8))))
            from datetime import timedelta
            available_at = (datetime.now(timezone.utc) + timedelta(seconds=backoff)).isoformat()
            if retries > int(row["max_retries"]):
                status = "failed"
        errors = str(row["error_log"] or "")
        if error:
            errors = (errors + ("\n" if errors else "") + error[:2000])[-12000:]
        conn.execute("""UPDATE studio_jobs SET status=?,result_json=?,retries=?,backoff_seconds=?,
            available_at=?,error_log=?,updated_at=? WHERE job_id=?""",
            (status, json.dumps(result or {}, ensure_ascii=False), retries, backoff, available_at, errors, _now(), job_id))
        return {"job_id": job_id, "status": status, "retries": retries, "backoff_seconds": backoff}


@jobs_router.post("/jobs/{job_id}/cancel")
@router.post("/jobs/{job_id}/cancel")
def cancel_studio_job(job_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM studio_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Studio job not found.")
        _project(row["project_id"], request)
        if row["status"] not in {"pending", "queued", "processing"}:
            raise HTTPException(status_code=409, detail=f"Cannot cancel job in {row['status']} state.")
        conn.execute("UPDATE studio_jobs SET status='cancelled',updated_at=?,error_log=? WHERE job_id=?",
                     (_now(), ((row["error_log"] or "") + "\\nCancelled by project owner").strip(), job_id))
        conn.execute("INSERT INTO studio_job_events(job_id,from_status,to_status,note,created_at) VALUES(?,?,?,?,?)",
                     (job_id, row["status"], "cancelled", "Cancelled by project owner", _now()))
    return {"job_id": job_id, "status": "cancelled", "persisted": True}


@jobs_router.post("/jobs/{job_id}/retry")
@router.post("/jobs/{job_id}/retry")
def retry_studio_job(job_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM studio_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Studio job not found.")
        _project(row["project_id"], request)
        if row["status"] not in {"failed", "cancelled"}:
            raise HTTPException(status_code=409, detail=f"Cannot retry job in {row['status']} state.")
        now = _now()
        conn.execute("UPDATE studio_jobs SET status='retrying',retries=retries+1,updated_at=? WHERE job_id=?", (now, job_id))
        conn.execute("INSERT INTO studio_job_events(job_id,from_status,to_status,note,created_at) VALUES(?,?,?,?,?)",
                     (job_id, row["status"], "retrying", "Retry requested by project owner", now))
        conn.execute("UPDATE studio_jobs SET status='queued',available_at=?,updated_at=?,error_log=error_log || char(10) || 'Retry queued by project owner' WHERE job_id=?",
                     (now, now, job_id))
        conn.execute("INSERT INTO studio_job_events(job_id,from_status,to_status,note,created_at) VALUES(?,?,?,?,?)",
                     (job_id, "retrying", "queued", "Retry queued for worker", now))
    return {"job_id": job_id, "transitions": ["retrying", "queued"], "status": "queued", "persisted": True}


@router.get("/jobs/{job_id}")
def get_studio_job(job_id: str, request: Request):
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM studio_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Studio job not found.")
        _project(row["project_id"], request)
    data = dict(row)
    data["payload"] = _json(data.pop("payload_json"), {})
    data["result"] = _json(data.pop("result_json"), {})
    return data


def validate_scene_location(location_project_id: str | None, project_id: str) -> bool:
    """A scene can only reference a location owned by the same project."""
    return bool(location_project_id and location_project_id == project_id)


class SceneLocationInput(BaseModel):
    location_id: str | None = Field(default=None, min_length=8, max_length=64)


class SceneFactCheckInput(BaseModel):
    source_urls: list[str] = Field(default_factory=list, max_length=30)
    verification_status: Literal["verified", "uncertain", "disputed"] = "uncertain"
    archival_disclaimer: str = Field(default="Generated visuals are illustrative, not archival footage.", max_length=500)


@router.get("/projects/{project_id}/scenes/fact-check")
def get_scene_fact_checks(project_id: str, request: Request):
    project = _project(project_id, request)
    scenes = project.get("output", {}).get("scenes", [])
    ids = {str(scene.get("scene") or i) for i, scene in enumerate(scenes, 1)}
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM scene_fact_checks WHERE project_id=?", (project_id,)).fetchall()
    saved = {row["scene_id"]: {"source_urls": _json(row["source_urls_json"], []), "verification_status": row["verification_status"], "archival_disclaimer": row["archival_disclaimer"]} for row in rows}
    return {"scenes": {sid: saved.get(sid, {"source_urls": [], "verification_status": "uncertain", "archival_disclaimer": "Generated visuals are illustrative, not archival footage."}) for sid in ids}}


@router.put("/projects/{project_id}/scenes/{scene_id}/fact-check")
def save_scene_fact_check(project_id: str, scene_id: str, payload: SceneFactCheckInput, request: Request):
    project = _project(project_id, request)
    if scene_id not in _scene_ids(project):
        raise HTTPException(status_code=404, detail="Scene does not exist in this project.")
    urls = [str(url).strip() for url in payload.source_urls]
    if any(not url.startswith("https://") or any(ch.isspace() for ch in url) for url in urls):
        raise HTTPException(status_code=422, detail="Source URLs must be valid HTTPS links.")
    disclaimer = payload.archival_disclaimer.strip() or "Generated visuals are illustrative, not archival footage."
    with _connect() as conn:
        conn.execute("""INSERT INTO scene_fact_checks(project_id,scene_id,source_urls_json,verification_status,archival_disclaimer,updated_at) VALUES(?,?,?,?,?,?) ON CONFLICT(project_id,scene_id) DO UPDATE SET source_urls_json=excluded.source_urls_json,verification_status=excluded.verification_status,archival_disclaimer=excluded.archival_disclaimer,updated_at=excluded.updated_at""", (project_id, scene_id, json.dumps(urls), payload.verification_status, disclaimer, _now()))
    return {"scene_id": scene_id, "source_urls": urls, "verification_status": payload.verification_status, "archival_disclaimer": disclaimer, "saved": True}


@router.get("/projects/{project_id}/scenes/{scene_id}/location")
def get_scene_location(project_id: str, scene_id: str, request: Request):
    ensure_schema()
    project = _project(project_id, request)
    if scene_id not in _scene_ids(project):
        raise HTTPException(status_code=404, detail="Scene does not exist in this project.")
    with _connect() as conn:
        row = conn.execute(
            "SELECT sl.location_id,l.name FROM scene_locations sl JOIN locations l ON l.location_id=sl.location_id WHERE sl.project_id=? AND sl.scene_id=?",
            (project_id, scene_id),
        ).fetchone()
    return {"scene_id": scene_id, "location_id": row["location_id"] if row else None,
            "location_name": row["name"] if row else None}


@router.put("/projects/{project_id}/scenes/{scene_id}/location")
def set_scene_location(project_id: str, scene_id: str, payload: SceneLocationInput, request: Request):
    ensure_schema()
    project = _project(project_id, request)
    if scene_id not in _scene_ids(project):
        raise HTTPException(status_code=404, detail="Scene does not exist in this project.")
    with _connect() as conn:
        if payload.location_id:
            exists = conn.execute(
                "SELECT 1 FROM locations WHERE location_id=? AND project_id=?",
                (payload.location_id, project_id),
            ).fetchone()
            if not exists:
                raise HTTPException(status_code=422, detail="Location does not belong to this project.")
            conn.execute(
                """INSERT INTO scene_locations(scene_id,project_id,location_id,updated_at) VALUES(?,?,?,?)
                ON CONFLICT(scene_id) DO UPDATE SET project_id=excluded.project_id,
                location_id=excluded.location_id,updated_at=excluded.updated_at""",
                (scene_id, project_id, payload.location_id, _now()),
            )
        else:
            conn.execute("DELETE FROM scene_locations WHERE scene_id=? AND project_id=?", (scene_id, project_id))
    return {"scene_id": scene_id, "location_id": payload.location_id, "saved": True}


@router.get("/characters/{character_id}/references/{ref_id}/file")
def reference_file(character_id: str, ref_id: str, request: Request):
    """Serve a reference only after checking access to its owning project."""
    from fastapi.responses import FileResponse
    ensure_schema()
    with _connect() as conn:
        character = conn.execute(
            "SELECT project_id FROM characters WHERE character_id=?", (character_id,)
        ).fetchone()
        if not character:
            raise HTTPException(404, "Character not found")
        _project(character["project_id"], request)
        ref = conn.execute(
            "SELECT asset_path FROM character_references WHERE character_id=? AND ref_id=?",
            (character_id, ref_id),
        ).fetchone()
    if not ref:
        raise HTTPException(404, "Reference not found")
    path = Path(ref["asset_path"]).resolve()
    root = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve() / "studio_assets"
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(404, "Reference unavailable")
    return FileResponse(path)
