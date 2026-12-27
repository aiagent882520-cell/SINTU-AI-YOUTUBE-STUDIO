"""Phase 1 Hindi-first documentary research, script and scene studio.

Documentary topics are researched before script generation; media production is
handled by Phase 2. Research references are retained with explicit limitations.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from .ai_brain import ProviderNotConfigured, ProviderRequestError, generate_text
from .documentary_research_api import ResearchUnavailable, research_topic

router = APIRouter(prefix="/api/phase1", tags=["Phase 1 Script & Scene Studio"])
ROOT = Path(__file__).resolve().parent.parent


def _db_path() -> Path:
    base = Path(os.getenv("SINTU_DATA_DIR", str(ROOT))).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base / "sintu_studio.db"


def _connect():
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    return conn


def ensure_schema():
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS phase1_projects (
                id TEXT PRIMARY KEY,
                owner_username TEXT NOT NULL,
                topic TEXT NOT NULL,
                video_format TEXT NOT NULL,
                language TEXT NOT NULL,
                tone TEXT NOT NULL,
                mode TEXT NOT NULL,
                output_json TEXT NOT NULL DEFAULT '{}',
                provider TEXT,
                model TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_phase1_projects_owner ON phase1_projects(owner_username, updated_at DESC)")


def _owner(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return str(user.get("username") or "local")[:120]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProjectInput(BaseModel):
    topic: str = Field(min_length=3, max_length=4000)
    video_format: Literal["short", "long", "documentary", "film", "series"]
    language: Literal["hindi", "english"] = "hindi"
    tone: str = Field(default="engaging", min_length=2, max_length=80)
    visual_style: Literal["2d", "3d"] = "2d"


class GenerateInput(ProjectInput):
    mode: Literal["PLAN", "CREATE", "REFINE"] = "CREATE"
    provider: Literal["auto", "local", "gemini", "groq"] = "auto"
    refinement: str = Field(default="", max_length=4000)
    previous_output: dict = Field(default_factory=dict)


REQUIRED_OUTPUT_KEYS = {
    "research_outline", "script", "scenes", "character_bible",
    "storyboard_prompts", "camera_direction", "seo"
}


def normalize_character_bible(value) -> list[dict]:
    """Normalize AI character data; documentaries always have a usable narrator/host."""
    if isinstance(value, dict):
        # Accept either one character object or a name -> character-details mapping.
        if any(key in value for key in ("name", "role", "appearance", "personality", "continuity_rules")):
            candidates = [value]
        else:
            candidates = [
                ({"name": str(name), **details} if isinstance(details, dict)
                 else {"name": str(name), "appearance": str(details)})
                for name, details in value.items()
            ]
    elif isinstance(value, list):
        candidates = value
    else:
        candidates = []

    normalized = []
    for index, item in enumerate(candidates, 1):
        if isinstance(item, str) and item.strip():
            item = {"name": item.strip(), "role": "character"}
        if not isinstance(item, dict):
            continue
        entry = {str(key): val for key, val in item.items()}
        entry["name"] = str(entry.get("name") or entry.get("character") or f"मुख्य पात्र {index}").strip()
        entry["role"] = str(entry.get("role") or ("narrator" if index == 1 else "character")).strip()
        entry["appearance"] = str(entry.get("appearance") or "दृश्य के अनुसार स्वाभाविक और स्थिर रूप").strip()
        entry["personality"] = str(entry.get("personality") or "स्पष्ट, विषयानुकूल और विश्वसनीय").strip()
        entry["continuity_rules"] = str(entry.get("continuity_rules") or "हर दृश्य में पहचान, रूप और प्रस्तुति एक जैसी रखें।").strip()
        normalized.append(entry)

    if not normalized:
        normalized.append({
            "name": "Narrator / Host",
            "role": "narrator",
            "appearance": "डॉक्यूमेंट्री का तटस्थ कथावाचक; आवश्यकता हो तो केवल voice-over",
            "personality": "स्पष्ट, विश्वसनीय, शिक्षाप्रद और विषयानुकूल",
            "continuity_rules": "कथावाचक की आवाज़ और प्रस्तुति पूरे प्रोजेक्ट में एक जैसी रखें; ऐतिहासिक पात्र न गढ़ें।",
        })
    return normalized


def _json_object_candidate(raw: str) -> str:
    """Extract one complete JSON object, tolerating fences or brief model preambles."""
    value = raw.strip().lstrip("\ufeff")
    fenced = re.fullmatch(r"```(?:json)?\s*([\s\S]*?)\s*```", value, re.IGNORECASE)
    if fenced:
        value = fenced.group(1).strip()
    start = value.find("{")
    if start < 0:
        return value
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(value)):
        char = value[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return value[start:index + 1]
    return value[start:]


def _parse_output(raw: str) -> dict:
    value = _json_object_candidate(raw)
    try:
        result = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        raise HTTPException(status_code=502, detail="AI का JSON अधूरा या गलत format में था। Output save नहीं किया गया। एक सुरक्षित retry करें।") from None
    if not isinstance(result, dict) or not REQUIRED_OUTPUT_KEYS.issubset(result):
        raise HTTPException(status_code=502, detail="AI output में जरूरी sections अधूरे हैं। Output save नहीं किया गया।")
    # character_bible is normalized instead of rejecting otherwise valid AI packages.
    result["character_bible"] = normalize_character_bible(result.get("character_bible"))
    for key in ("research_outline", "scenes", "storyboard_prompts", "camera_direction"):
        if not isinstance(result[key], list) or not result[key]:
            raise HTTPException(status_code=502, detail="AI output में " + key + " खाली है या list format में नहीं है।")
    if not all(isinstance(item, dict) for item in result["scenes"]):
        raise HTTPException(status_code=502, detail="AI output के scene records सही object format में नहीं हैं।")
    if not isinstance(result["script"], str) or not result["script"].strip():
        raise HTTPException(status_code=502, detail="AI output में script खाली है।")
    if not isinstance(result["seo"], dict):
        raise HTTPException(status_code=502, detail="AI output में SEO section गलत है।")
    for key in ("title", "description", "tags", "chapters", "thumbnail_prompt"):
        if key not in result["seo"]:
            raise HTTPException(status_code=502, detail="AI output में SEO का " + key + " section नहीं है।")
    if not isinstance(result["seo"]["tags"], list) or not isinstance(result["seo"]["chapters"], list):
        raise HTTPException(status_code=502, detail="AI output में SEO tags और chapters list होनी चाहिए।")
    return result


_HINDI_CONTEXT_REPAIRS = (
    (re.compile(r"(?<!\w)मानव\s+शरीफ(?!\w)"), "मानव शरीर", "मानव शरीफ", "मानव शरीर"),
    (re.compile(r"(?<!\w)विंम्स(?!\w)"), "विंग्स", "विंम्स", "विंग्स"),
    (re.compile(r"(?<!\w)तेरती(?!\w)"), "तैरती", "तेरती", "तैरती"),
    (re.compile(r"(?<!\w)(?:यह|एक)\s+करवत(?!\w)"), "यह चमत्कार", "करवत", "चमत्कार"),
)


def proofread_hindi_text(value: str) -> tuple[str, list[dict]]:
    """Conservative, auditable Hindi speech correction; preserves valid names/words."""
    if not isinstance(value, str) or not value:
        return value, []
    corrected, changes = value, []
    for pattern, replacement, wrong, right in _HINDI_CONTEXT_REPAIRS:
        if pattern.search(corrected):
            corrected = pattern.sub(replacement, corrected)
            changes.append({"from": wrong, "to": right})
    return corrected, changes


def proofread_hindi_output(output: dict) -> list[dict]:
    """Correct known transcription errors in script and spoken scene fields."""
    changes = []
    if isinstance(output.get("script"), str):
        output["script"], found = proofread_hindi_text(output["script"])
        changes.extend({"field": "script", **item} for item in found)
    for index, scene in enumerate(output.get("scenes") or [], 1):
        if not isinstance(scene, dict):
            continue
        key = "dialogue_or_narration" if isinstance(scene.get("dialogue_or_narration"), str) else "narration"
        if isinstance(scene.get(key), str):
            scene[key], found = proofread_hindi_text(scene[key])
            changes.extend({"field": f"scenes[{index}].{key}", **item} for item in found)
    return changes


def _validate_hindi_narration(output: dict) -> None:
    """Fail closed when Hindi narration contains any Roman/Latin-script text."""
    fields = [("script", output.get("script", ""))]
    for index, scene in enumerate(output.get("scenes") or [], 1):
        fields.append((f"scene {index} dialogue_or_narration",
                       scene.get("dialogue_or_narration") or scene.get("narration") or ""))
    for field, value in fields:
        if not isinstance(value, str) or not value.strip():
            raise HTTPException(status_code=502, detail=f"Hindi narration gate: {field} खाली है। केवल देवनागरी हिंदी narration स्वीकार होगी।")
        if re.search(r"[A-Za-z]", value):
            raise HTTPException(status_code=502, detail=f"Hindi narration gate: {field} में Roman/English अक्षर मिले। Hinglish/Latin script ब्लॉक है; देवनागरी हिंदी में दोबारा बनाएं।")


def _validate_documentary_output(output: dict, research: dict, visual_style: str) -> None:
    scenes = output.get("scenes") or []
    if len(scenes) != 12:
        raise HTTPException(status_code=502, detail=f"Documentary fact/scene gate: exactly 12 scenes required; AI returned {len(scenes)}. Output save नहीं हुआ।")
    source_ids = {
        str(source.get("id")) for source in (research.get("sources") or [])
        if isinstance(source, dict) and source.get("id")
    }
    if not source_ids:
        raise HTTPException(status_code=503, detail="Documentary fact gate: research source IDs उपलब्ध नहीं हैं।")
    required_style = (
        "hand-crafted 2D cinematic documentary film illustration"
        if visual_style == "2d" else "photorealistic 3D CGI documentary render"
    )
    outline = output.get("research_outline") or []
    if not any(isinstance(item, dict) and str(item.get("question") or "").strip() for item in outline):
        raise HTTPException(status_code=502, detail="Documentary research gate: research_outline में सत्यापन योग्य प्रश्न नहीं हैं।")
    for item in outline:
        if not isinstance(item, dict) or not str(item.get("question") or "").strip():
            raise HTTPException(status_code=502, detail="Documentary research gate: हर research outline entry में question जरूरी है।")
        cited_outline = item.get("source_ids") or []
        if not isinstance(cited_outline, list) or not any(str(source_id) in source_ids for source_id in cited_outline):
            raise HTTPException(status_code=502, detail="Documentary research gate: हर research outline entry में valid source_ids जरूरी हैं।")
    for index, scene in enumerate(scenes, 1):
        for field in ("image_prompt", "visual_prompt"):
            prompt = str(scene.get(field) or "").strip()
            if re.search(r"[\u0900-\u097F]", prompt):
                raise HTTPException(status_code=502, detail=f"Documentary scene {index}: {field} केवल English में होना चाहिए।")
            if len(re.findall(r"\b[\w'-]+\b", prompt)) < 25:
                raise HTTPException(status_code=502, detail=f"Documentary scene {index}: {field} में कम से कम 25 English words चाहिए। Output save नहीं हुआ।")
            if required_style not in prompt:
                raise HTTPException(status_code=502, detail=f"Documentary scene {index}: {field} में चुना हुआ {visual_style.upper()} style नहीं है। Output save नहीं हुआ।")
        cited = scene.get("source_ids")
        if not isinstance(cited, list) or not cited or not any(str(item) in source_ids for item in cited):
            raise HTTPException(status_code=502, detail=f"Documentary scene {index}: valid research source_ids नहीं मिले। Unsupported scene save नहीं हुआ।")


def _enforce_documentary_visual_style(output: dict, visual_style: str) -> None:
    """Deterministically apply the selected visual style before strict validation."""
    required_style = (
        "hand-crafted 2D cinematic documentary film illustration"
        if visual_style == "2d" else "photorealistic 3D CGI documentary render"
    )
    opposite_style = (
        "photorealistic 3D CGI documentary render"
        if visual_style == "2d" else "hand-crafted 2D cinematic documentary film illustration"
    )
    for index, scene in enumerate(output.get("scenes") or [], 1):
        if not isinstance(scene, dict):
            continue
        for field in ("image_prompt", "visual_prompt"):
            prompt = str(scene.get(field) or "").strip()
            if opposite_style.casefold() in prompt.casefold():
                raise HTTPException(
                    status_code=502,
                    detail=f"Documentary scene {index}: {field} में चुने हुए {visual_style.upper()} style के विपरीत style मिला। Output save नहीं हुआ।",
                )
            if required_style.casefold() not in prompt.casefold():
                scene[field] = f"{prompt.rstrip(' .')}. {required_style}.".strip() if prompt else required_style


def _prompt(payload: GenerateInput, research: dict | None = None) -> str:
    language = "स्वाभाविक हिंदी (देवनागरी)" if payload.language == "hindi" else "clear natural English"
    mode_instructions = {
        "PLAN": "Create a planning-first but complete structured package. Mark unverified facts and research tasks clearly.",
        "CREATE": "Create a complete production-ready first draft with detailed scenes and practical camera direction.",
        "REFINE": "Improve the supplied previous package according to the refinement request. Preserve correct details and return the full revised package.",
    }[payload.mode]
    documentary_instructions = ""
    ship_visual_instructions = ""
    if re.search(r"ship|cargo|container|rudder|propeller|जहाज़|जहाज|पोत|मालवाहक|कंटेनर|रडर|प्रोपेलर", payload.topic, re.IGNORECASE):
        ship_visual_instructions = """
- SHIP TECHNICAL VISUAL LOCK: Depict a modern steel container/cargo ship with stacked intermodal containers, steel hull, bridge/superstructure, stern, propeller and rudder only when the narration discusses those parts. Never substitute a wooden sailing ship, wooden boat, sail, mast, pirate ship, ship's steering wheel, or a white studio background.
- When narration says "Rudder/रडर", the image subject MUST be the modern steel cargo ship rudder: a vertical steel steering blade/fin mounted at the stern, shown underwater behind the propeller. A rudder is NOT a steering wheel. When narration says "propeller/प्रोपेलर", show the stern propeller blades, not a steering wheel.
- Every ship image prompt must name the exact component and viewpoint (for example: "modern steel container ship rudder underwater at the stern, behind the propeller") and preserve the same modern vessel design across scenes.
"""
    style_suffix = ("hand-crafted 2D cinematic documentary film illustration, dramatic lighting, rich architectural detail, 16:9" if payload.visual_style == "2d" else "photorealistic 3D CGI documentary render, Unreal Engine 5 cinematic lighting, aerial perspective, 16:9")
    if payload.video_format == "documentary":
        documentary_instructions = f"""
DOCUMENTARY VIDEO PRESET — ADVANCED MULTI-SCENE STORYBOARD ENGINE (MANDATORY):
- Generate exactly 12 sequential scenes (never fewer than 10 and never more than 12) that tell one complete documentary story: suspenseful hook, geographic context, historical setting, origins, people/culture, evidence and architecture, investigation, mystery/turning point, consequences, present-day relevance, and memorable conclusion.
- STRICT VISUAL VARIETY: every scene must use a different camera angle/framing AND a different physical location or clearly distinct viewpoint from the immediately previous scene. Never repeat an interior, doorway, aerial composition, camera position, or near-identical frame in consecutive scenes.
- Use a varied shot progression across the 12 scenes: extreme-wide aerial/drone exterior establishing view; grand exterior/entrance with surrounding landscape and people; atmospheric historical reconstruction with period-accurate people/culture; architectural macro/detail close-up; interior/sanctum only when historically relevant; elevated oblique/site-plan view; ground-level tracking/crowd/environment shot; evidence/artifact investigation close-up; dramatic mystery/turning-point composition; regional landscape/context wide shot; present-day exterior/cultural continuity; outro wide sunset/sunrise montage. Adapt locations and facts to the actual topic; do not force a temple interior or invent a monument.
- Every scene's image_prompt and visual_prompt must each contain 25–40 or more meaningful English words (target 35–55 words), explicitly specifying subject, distinct location, camera angle/framing, lighting/time of day, atmosphere/environment/people, historical period accuracy, and composition. Avoid short generic phrases and avoid reusing the same prompt structure verbatim.
- Every scene must have a unique camera_direction shot and movement; alternate aerial, wide, eye-level, low-angle, macro, over-shoulder, elevated and tracking perspectives. State a purposeful cinematic movement such as slow push-in, pull-back, lateral pan, crane rise, or orbit.
- Open with a 15–25 second suspenseful but fact-responsible hook. Build deep historical/contextual narrative: chronology, geography, causes, people and institutions, technology/material culture, consequences, competing interpretations and uncertainties. Separate established facts from hypotheses and flag claims requiring source verification.
- Structure a compelling arc: hook, context, investigation/evidence, turning point, consequences and memorable conclusion. Avoid repetitive generic filler.
- Write every scene's dialogue_or_narration for Pratham's clear Hindi male voice-over: natural spoken Devanagari, pronounceable names, short breath-friendly sentences, purposeful pauses, dramatic emphasis, and no spoken stage directions.
- STYLE SELECTOR is mandatory: selected style is {payload.visual_style.upper()}. Every scene prompt must include this exact style direction: {style_suffix}. Add no contradictory style cues.
- Architectural subjects must be shown as subject-matched exteriors, aerial/drone views, pillars, carvings, rooflines and landscape. Use human faces only when the verified narration is specifically about a named person or relevant cultural practice. Negative prompt: no random close-up faces, no unrelated monks, no Mughal dome when describing a Nagara/Kalinga Hindu temple.
- Label reconstructions as illustrative reconstruction, never archival evidence. Give each scene a curiosity bridge/transition. Never fabricate quotations, dates, primary sources, historical locations, or evidence.
- Include a detailed research outline with the key questions, evidence to collect, source checks, chronology and unresolved uncertainties; keep the research outline explicit in the returned JSON.\n- Each factual scene must include source_ids referencing the supplied research bundle; facts not present in sources must be marked uncertain and omitted from definitive narration. Never copy source wording: use facts only and create original Hindi narration, original dialogue, scene construction and prompts.
"""
    return f"""You are the Hindi-first SINTU AI YOUTUBE STUDIO script and scene architect.
Return ONLY one valid JSON object. No markdown fences, no text outside JSON.
Use {language} for all user-facing creative content. Tone: {payload.tone}.
Topic: {payload.topic}
Video format: {payload.video_format}
Visual style: {payload.visual_style.upper()}. Every scene image_prompt, visual_prompt and storyboard prompt must explicitly follow this visual direction: {style_suffix}.
Mode: {payload.mode}
Task: {mode_instructions}
{documentary_instructions}
{ship_visual_instructions}
Refinement request: {payload.refinement or "No extra refinement request."}
Previous package (if any): {json.dumps(payload.previous_output, ensure_ascii=False)[:18000]}
Research bundle (fetched BEFORE script generation; treat as factual research context, not text to copy):
{json.dumps(research or {}, ensure_ascii=False)[:24000]}
Use source titles and URLs from this bundle. If no bundle is supplied, do not claim live research. Every scene must cite source_ids and distinguish established information from uncertainty. Do not copy source sentences; generate original creative wording.
For short, long, documentary, film, and series, choose a sensible scene count and pacing. For documentary, distinguish established background from claims requiring source verification.
The "character_bible" MUST ALWAYS be a non-empty JSON list/array of character objects, never null, never an empty list, and never a bare dictionary/object. Include at least one Narrator or Host entry for documentaries and educational topics; include main characters when applicable. If no on-screen character is needed, use a voice-over Narrator/Host with continuity rules. Each entry must include name, role, appearance, personality, continuity_rules.
Return this exact JSON shape:
{{
 "research_outline":[{{"question":"...","notes":"...","verification_needed":true,"source_ids":["wiki-123"]}}],
 "script":"Full narration/dialogue script",
 "scenes":[{{"scene":1,"duration_seconds":10,"purpose":"...","visual_description":"...","image_prompt":"Detailed English-only image prompt...","visual_prompt":"Detailed English-only visual prompt...","source_ids":["wiki-123"],"dialogue_or_narration":"...","transition":"...","story_beat":"..."}}],
 "character_bible":[{{"name":"...","role":"...","appearance":"...","personality":"...","continuity_rules":"..."}}],
 "storyboard_prompts":[{{"scene":1,"prompt":"...","negative_prompt":"...","aspect_ratio":"16:9"}}],
 "camera_direction":[{{"scene":1,"shot":"...","movement":"...","lens_or_framing":"...","reason":"..."}}],
 "seo":{{"title":"...","description":"...","tags":["..."],"chapters":[{{"time":"00:00","title":"..."}}],"thumbnail_prompt":"..."}}
}}
LANGUAGE AND VISUAL PROMPT CONTRACT (MANDATORY):
- STRICT HINDI NARRATION GATE: when language=hindi, script and every scenes[].dialogue_or_narration MUST contain Devanagari Hindi only. Absolutely no Roman Hinglish, Latin letters, English words, Latin acronyms or Romanized pronunciation. Write technical terms and acronyms as pronounceable Devanagari Hindi (for example, आई ए सी, not IAC); if uncertain, use a clear Hindi equivalent. This is enforced after generation; invalid narration is rejected and not saved.
- The complete story, script, dialogue_or_narration, research notes, scene purpose, transitions, SEO title/description and all user-facing narrative content MUST be natural Hindi in Devanagari when language=hindi.
- Every scene's image_prompt and visual_prompt MUST be detailed, clear, grammatically correct ENGLISH ONLY. Include the exact technical subject and component; do not use vague visual nouns for mechanical parts. Every visual prompt MUST include the exact safety phrase: strictly no text, no letters, no words on hull. Do not write these visual prompt fields in Hindi or transliteration. Include the actual subject, setting, period-accurate clothing/architecture/objects, composition, lighting, camera/framing and documentary realism.
- Every storyboard_prompts[].prompt MUST also be detailed ENGLISH ONLY and must agree with that scene's image_prompt and visual_prompt. Keep negative_prompt in English.
- Keep famous Indian and historical proper nouns exactly as supplied in the topic/research context. Preserve canonical English spellings in English visual prompts. Never rename, corrupt spelling, merge locations, or invent alternate identities.
- FACT GUARD: do not invent historical locations, monuments, rulers, dates, events, artifacts or architectural details. Use verified/context-provided facts only; mark uncertain visuals as reconstruction/illustrative, never archival evidence.
- The JSON keys and schema stay unchanged; only specified visual-prompt values are English.
The storyboard prompts are text prompts only. Do not claim images, voice, audio, or video were generated.
"""


@router.get("/projects")
def list_projects(request: Request):
    ensure_schema()
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id,topic,video_format,language,tone,mode,provider,model,created_at,updated_at FROM phase1_projects WHERE owner_username=? ORDER BY updated_at DESC LIMIT 100",
            (_owner(request),),
        ).fetchall()
    return {"projects": [dict(row) for row in rows], "storage": "sqlite"}


@router.post("/projects", status_code=201)
def create_project(payload: ProjectInput, request: Request):
    ensure_schema()
    project_id = secrets.token_hex(16)
    now = _now()
    with _connect() as conn:
        conn.execute(
            "INSERT INTO phase1_projects(id,owner_username,topic,video_format,language,tone,mode,output_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'{}',?,?)",
            (project_id, _owner(request), payload.topic.strip(), payload.video_format,
             payload.language, payload.tone.strip(), "CREATE", now, now),
        )
    return {"id": project_id, "saved": True, "storage": "sqlite"}


@router.get("/projects/{project_id}")
def get_project(project_id: str, request: Request):
    if not re.fullmatch(r"[a-f0-9]{32}", project_id):
        raise HTTPException(status_code=400, detail="Invalid project ID.")
    ensure_schema()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM phase1_projects WHERE id=? AND owner_username=?", (project_id, _owner(request))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Project not found.")
    result = dict(row)
    result["output"] = json.loads(result.pop("output_json"))
    return result


@router.post("/generate")
def generate(payload: GenerateInput, request: Request):
    ensure_schema()
    if payload.mode == "REFINE" and not payload.previous_output:
        raise HTTPException(status_code=400, detail="REFINE के लिए previous_output जरूरी है। पहले saved project खोलें।")
    if payload.mode == "REFINE" and not payload.refinement.strip():
        raise HTTPException(status_code=400, detail="REFINE mode में बताएं कि क्या सुधारना है।")
    project_id = secrets.token_hex(16)
    now = _now()
    research = None
    if payload.video_format == "documentary":
        try:
            research = research_topic(payload.topic)
        except (ResearchUnavailable, OSError, ValueError, TimeoutError) as exc:
            raise HTTPException(status_code=503, detail=f"Script से पहले live research जरूरी है, लेकिन source उपलब्ध नहीं हुआ: {str(exc)[:240]}") from None
    try:
        result = generate_text(_prompt(payload, research), "content", payload.provider)
    except ProviderNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except ProviderRequestError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None
    try:
        output = _parse_output(result["output"])
    except HTTPException as parse_error:
        if parse_error.status_code != 502 or "JSON अधूरा या गलत format" not in str(parse_error.detail):
            raise
        # One bounded repair attempt using the same explicitly selected provider.
        # This never saves partial or fabricated data and never changes provider tier.
        repair_prompt = (
            "Repair the following model response into ONE complete, syntactically valid JSON object. "
            "Preserve all factual content and values; do not invent missing facts or scenes. "
            "Do not summarize, omit required keys, add markdown, or write explanations. "
            "If the source is truncated and cannot be repaired faithfully, return an empty JSON object {}.\\n\\n"
            + str(result["output"])[:48000]
        )
        try:
            repaired = generate_text(repair_prompt, "content", payload.provider)
            result = {**result, "output": repaired["output"], "provider": repaired["provider"], "model": repaired["model"]}
            output = _parse_output(result["output"])
        except (HTTPException, ProviderNotConfigured, ProviderRequestError) as repair_error:
            detail = repair_error.detail if isinstance(repair_error, HTTPException) else str(repair_error)
            raise HTTPException(status_code=502, detail=f"AI JSON repair भी सफल नहीं हुआ; कुछ save नहीं किया गया। कारण: {str(detail)[:240]}") from None
    if payload.language == "hindi":
        proofread_changes = proofread_hindi_output(output)
        output["hindi_proofread"] = {"applied": bool(proofread_changes), "changes": proofread_changes}
        try:
            _validate_hindi_narration(output)
        except HTTPException as narration_error:
            if narration_error.status_code != 502 or "Hindi narration gate" not in str(narration_error.detail):
                raise
            # Repair only spoken narration, retaining research, scene structure and English visual prompts.
            narration_repair_prompt = (
                "You are repairing a Hindi documentary JSON package. Return the COMPLETE original JSON object. "
                "Rewrite ONLY the top-level script and each scenes[].dialogue_or_narration (or narration) value "
                "into natural, pronounceable Devanagari Hindi. No A-Z letters, Roman Hinglish, English acronyms, "
                "or Romanized words in those spoken fields. Convert technical terms and names to readable Devanagari. "
                "Do NOT change research facts, source_ids, scene count, scene order, durations, visual descriptions, "
                "English image_prompt/visual_prompt/storyboard prompts, camera directions, or SEO. Do not invent facts. "
                "Preserve all JSON keys and return valid JSON only.\\n\\n"
                + json.dumps(output, ensure_ascii=False)[:48000]
            )
            try:
                repaired = generate_text(narration_repair_prompt, "content", payload.provider)
                result = {**result, "provider": repaired["provider"], "model": repaired["model"]}
                output = _parse_output(repaired["output"])
                _validate_hindi_narration(output)
            except (HTTPException, ProviderNotConfigured, ProviderRequestError) as repair_error:
                detail = repair_error.detail if isinstance(repair_error, HTTPException) else str(repair_error)
                raise HTTPException(status_code=502, detail=f"Hindi narration auto-repair सफल नहीं हुआ; कुछ save नहीं किया गया। कारण: {str(detail)[:240]}") from None
    if payload.video_format == "documentary":
        _enforce_documentary_visual_style(output, payload.visual_style)
        _validate_documentary_output(output, research or {}, payload.visual_style)
        safety_suffix = " strictly no text, no letters, no words on hull; no lettering, no labels, no logos, no watermark, no typography."
        for scene in output.get("scenes", []):
            for field in ("image_prompt", "visual_prompt"):
                prompt_text = str(scene.get(field) or "").strip()
                if "strictly no text, no letters, no words on hull" not in prompt_text.casefold():
                    scene[field] = (prompt_text + safety_suffix).strip()
        for item in output.get("storyboard_prompts", []):
            if isinstance(item, dict):
                storyboard = str(item.get("prompt") or "").strip()
                if "strictly no text, no letters, no words on hull" not in storyboard.casefold():
                    item["prompt"] = (storyboard + safety_suffix).strip()
    output["visual_style"] = payload.visual_style
    output["research"] = research or {"research_status": "not_required", "sources": []}
    output["research_performed_before_script"] = bool(research and research.get("sources"))
    with _connect() as conn:
        conn.execute(
            "INSERT INTO phase1_projects(id,owner_username,topic,video_format,language,tone,mode,output_json,provider,model,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (project_id, _owner(request), payload.topic.strip(), payload.video_format,
             payload.language, payload.tone.strip(), payload.mode, json.dumps(output, ensure_ascii=False),
             result["provider"], result["model"], now, now),
        )
    return {"id": project_id, "saved": True, "mode": payload.mode,
            "provider": result["provider"], "model": result["model"],
            "output": output, "media_generated": False,
            "live_research_performed": bool(research and research.get("sources")),
            "research_source_count": len((research or {}).get("sources", [])),
            "visual_style": payload.visual_style}


@router.get("/projects/{project_id}/export.json")
def export_json(project_id: str, request: Request):
    project = get_project(project_id, request)
    return project


@router.get("/projects/{project_id}/export.md", response_class=PlainTextResponse)
def export_markdown(project_id: str, request: Request):
    project = get_project(project_id, request)
    output = project["output"]
    sections = [
        "# " + project["topic"],
        f"**Format:** {project['video_format']}  ",
        f"**Language:** {project['language']}  ",
        f"**Tone:** {project['tone']}  ",
        f"**AI provider/model:** {project.get('provider') or 'Not generated'} / {project.get('model') or '—'}",
        "\n## Research outline\n" + json.dumps(output.get("research_outline", []), ensure_ascii=False, indent=2),
        "\n## Script\n" + output.get("script", ""),
        "\n## Scenes\n" + json.dumps(output.get("scenes", []), ensure_ascii=False, indent=2),
        "\n## Character Bible\n" + json.dumps(output.get("character_bible", []), ensure_ascii=False, indent=2),
        "\n## Storyboard prompts\n" + json.dumps(output.get("storyboard_prompts", []), ensure_ascii=False, indent=2),
        "\n## Camera direction\n" + json.dumps(output.get("camera_direction", []), ensure_ascii=False, indent=2),
        "\n## YouTube SEO\n" + json.dumps(output.get("seo", {}), ensure_ascii=False, indent=2),
        "\n> Text-only production package. Images, voice, audio and video have not been generated.",
    ]
    return "\n\n".join(sections) + "\n"
