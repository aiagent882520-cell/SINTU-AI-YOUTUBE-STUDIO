"""Capability-oriented provider catalogue for the SINTU production factory.

Catalogue entries describe candidates and current local adapters. A catalogue entry is
not proof that a third-party service is installed, licensed, authenticated or live.
"""
from __future__ import annotations

from typing import Any

# Stable IDs are API-safe. Keep status honest: only local adapters already present in
# the repository are marked integrated; external products remain planned candidates.
_PROVIDER_ROWS = [
    ("local_ollama", "Ollama", "text", "free_local", "integrated", ["text", "planning", "script", "analysis"]),
    ("local_openai_compatible", "llama.cpp / LocalAI / LM Studio", "text", "free_local", "integrated", ["text", "planning", "script", "analysis"]),
    ("openai_api", "OpenAI API", "text", "paid_optional", "adapter_available_credentials_optional", ["text", "reasoning", "vision", "audio"]),
    ("gemini_api", "Google Gemini API", "multimodal", "free_tier_or_paid", "adapter_available_credentials_optional", ["text", "image", "video", "audio", "research"]),
    ("anthropic_api", "Anthropic Claude API", "text", "paid_optional", "adapter_available_credentials_optional", ["text", "reasoning", "analysis"]),
    ("deepseek_api", "DeepSeek API", "text", "paid_optional", "adapter_available_credentials_optional", ["text", "reasoning", "coding"]),
    ("comfyui", "ComfyUI", "image_video", "free_local", "optional_local_engine", ["image", "image_to_image", "video_workflows"]),
    ("blender", "Blender", "3d_video", "free_open_source", "optional_local_engine", ["3d", "animation", "render"]),
    ("ffmpeg", "FFmpeg", "media", "free_open_source", "optional_local_engine", ["video", "audio", "transcode", "quality_check"]),
    ("piper", "Piper TTS", "audio", "free_open_source", "optional_local_engine", ["text_to_speech"]),
    ("whisper", "Whisper", "audio", "free_open_source", "planned", ["speech_to_text", "transcription"]),
    ("kdenlive", "Kdenlive", "video", "free_open_source", "planned_desktop_tool", ["video_editing"]),
    ("krita", "Krita", "image", "free_open_source", "planned_desktop_tool", ["image", "painting", "animation"]),
    ("gimp", "GIMP", "image", "free_open_source", "planned_desktop_tool", ["image_editing", "thumbnail"]),
    ("inkscape", "Inkscape", "design", "free_open_source", "planned_desktop_tool", ["vector", "logo", "diagram"]),
    ("audacity", "Audacity", "audio", "free_open_source", "planned_desktop_tool", ["audio_editing"]),
    ("n8n", "n8n", "automation", "free_self_hosted_or_paid_cloud", "planned", ["workflow_automation"]),
    ("dify", "Dify", "agents", "free_self_hosted_or_paid_cloud", "planned", ["agent_workflows"]),
    ("playwright", "Playwright", "testing", "free_open_source", "integrated_test_dependency", ["browser_testing"]),
    ("pytest", "pytest", "testing", "free_open_source", "integrated_test_dependency", ["python_testing"]),
    ("semgrep", "Semgrep", "security", "free_tier_or_paid", "planned", ["static_analysis"]),
    ("trivy", "Trivy", "security", "free_open_source", "planned", ["container_and_dependency_scan"]),
    ("gitleaks", "Gitleaks", "security", "free_open_source", "planned", ["secret_scan"]),
    ("canva", "Canva", "design", "free_tier_or_paid", "external_optional", ["thumbnail", "social_graphics", "presentation"]),
    ("photoshop", "Adobe Photoshop", "image", "paid_optional", "external_optional", ["image_editing", "thumbnail"]),
    ("midjourney", "Midjourney", "image", "paid_optional", "external_optional", ["image_generation"]),
    ("ideogram", "Ideogram", "image", "free_tier_or_paid", "external_optional", ["image_generation", "text_in_image"]),
    ("runway", "Runway", "video", "free_tier_or_paid", "external_optional", ["video_generation", "video_editing"]),
    ("kling", "Kling AI", "video", "free_tier_or_paid", "external_optional", ["video_generation"]),
    ("elevenlabs", "ElevenLabs", "audio", "free_tier_or_paid", "external_optional", ["text_to_speech", "voice"]),
    ("artlist", "Artlist", "audio", "paid_optional", "external_optional", ["licensed_music", "sound_effects"]),
    ("perplexity", "Perplexity", "research", "free_tier_or_paid", "external_optional", ["web_research"]),
    ("vidiq", "vidIQ", "youtube", "free_tier_or_paid", "external_optional", ["youtube_seo", "channel_research"]),
    ("tubebuddy", "TubeBuddy", "youtube", "free_tier_or_paid", "external_optional", ["youtube_seo"]),
    ("semrush", "Semrush", "research_marketing", "paid_optional", "external_optional", ["seo", "competitor_research"]),
    ("ahrefs", "Ahrefs", "research_marketing", "paid_optional", "external_optional", ["seo", "backlinks"]),
    ("metabase", "Metabase", "analytics", "free_open_source", "planned", ["business_analytics"]),
    ("libreoffice", "LibreOffice", "documents", "free_open_source", "planned_desktop_tool", ["pdf", "documents", "spreadsheets", "presentations"]),
]

def list_providers(*, include_external: bool = True) -> list[dict[str, Any]]:
    """Return sanitized provider metadata; never returns credentials or secret values."""
    rows = []
    for provider_id, name, category, pricing, status, capabilities in _PROVIDER_ROWS:
        if not include_external and status == "external_optional":
            continue
        rows.append({
            "id": provider_id,
            "name": name,
            "category": category,
            "pricing": pricing,
            "status": status,
            "capabilities": list(capabilities),
            "credential_values_exposed": False,
        })
    return rows

def provider_summary() -> dict[str, Any]:
    rows = list_providers()
    counts: dict[str, int] = {}
    for row in rows:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    return {
        "total": len(rows),
        "integrated_or_runtime_supported": sum(
            row["status"] in {"integrated", "adapter_available_credentials_optional", "optional_local_engine", "integrated_test_dependency"}
            for row in rows
        ),
        "planned_or_external": sum(
            row["status"] in {"planned", "planned_desktop_tool", "external_optional"}
            for row in rows
        ),
        "status_counts": counts,
        "free_first": True,
        "paid_auto_activation": False,
        "note": "Catalogue presence is not proof of installation, credentials, license clearance or live health.",
    }


# Capability-based live readiness registry. Metadata never implies provider availability.
from fastapi import APIRouter
import os, shutil, importlib.util
router = APIRouter(prefix="/api/providers", tags=["Capability Provider Registry"])
CAPABILITIES = ("text", "image", "image_edit", "image_to_video", "text_to_video", "video_to_video", "voice", "audio")
PAID_LOCKED = {"veo", "kling", "runway", "openai_paid", "imagen"}

def _cap_entry(provider_id, model, tier, ready, ops, cost_note, max_mb=0, duration=0, resolutions=None, refs=False, frames=False):
    locked = provider_id in PAID_LOCKED
    return {"provider_id": provider_id, "model": model, "supported_ops": ops,
            "auth_status": "locked" if locked else ("configured" if ready else "not_configured"),
            "tier": "paid_locked" if locked else tier,
            "cost_note": "Paid provider locked until revenue and explicit owner approval." if locked else cost_note,
            "max_input_mb": max_mb, "max_duration_s": duration, "supported_resolutions": resolutions or [],
            "supports_ref_images": refs, "supports_start_end_frames": frames, "ready": bool(ready and not locked)}

def capability_registry():
    groq = bool(os.getenv("GROQ_API_KEY", "").strip()) and os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip() in {"openai/gpt-oss-120b", "llama-3.3-70b-versatile"}
    cloudflare = bool(os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip() and os.getenv("CLOUDFLARE_API_TOKEN", "").strip())
    workflow = os.getenv("SINTU_I2V_WORKFLOW", "").strip()
    comfy = False  # No verified workflow execution adapter is wired yet; never report ready.
    edge = importlib.util.find_spec("edge_tts") is not None
    ffmpeg = bool(shutil.which("ffmpeg"))
    return {
      "text": [_cap_entry("groq_free", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"), "free", groq, ["text", "planning", "motion_plan"], "Groq Free quota applies.", 2)],
      "image": [_cap_entry("cloudflare_flux_schnell", "@cf/black-forest-labs/flux-1-schnell", "free", cloudflare, ["text_to_image"], "Cloudflare free allocation; quota not guaranteed.", 10, 0, ["1024x1024"]), _cap_entry("imagen", "Imagen", "paid_locked", False, ["text_to_image"], "Paid locked.")],
      "image_edit": [_cap_entry("comfyui_image_edit", "ComfyUI image workflow", "self_hosted", False, ["image_to_image"], "No verified image-edit executor is connected.", 25), _cap_entry("openai_paid", "OpenAI image editing", "paid_locked", False, ["image_to_image"], "Paid locked.")],
      "image_to_video": [_cap_entry("comfyui_wan_ltx", "Wan 2.1 / LTX-Video", "self_hosted", comfy, ["image_to_video"], "Self-hosted only.", 25, 10, ["576p", "720p"], True, True)] + [_cap_entry(pid, label, "paid_locked", False, ["image_to_video"], "Paid locked.") for pid, label in (("veo", "Veo"), ("kling", "Kling"), ("runway", "Runway"))],
      "text_to_video": [_cap_entry("comfyui_t2v", "Local T2V workflow", "self_hosted", bool(os.getenv("COMFYUI_URL") and os.getenv("SINTU_T2V_WORKFLOW")), ["text_to_video"], "Self-hosted only.", 2, 10, ["576p", "720p"]), _cap_entry("veo", "Veo", "paid_locked", False, ["text_to_video"], "Paid locked.")],
      "video_to_video": [_cap_entry("comfyui_v2v", "Local V2V workflow", "self_hosted", bool(os.getenv("COMFYUI_URL") and os.getenv("SINTU_V2V_WORKFLOW")), ["video_to_video"], "Self-hosted only.", 100, 60, ["720p"], True, True), _cap_entry("runway", "Runway", "paid_locked", False, ["video_to_video"], "Paid locked.")],
      "voice": [_cap_entry("edge_tts", "edge-tts", "free", edge, ["text_to_speech"], "Free network TTS; service availability applies.", 2, 3600)],
      "audio": [_cap_entry("ffmpeg", "FFmpeg", "free", ffmpeg, ["mix", "duck", "transcode", "sfx"], "Local processing only.", 500, 3600)]
    }

@router.get("/capabilities")
def get_capabilities():
    return {"capabilities": capability_registry(), "paid_lock_enforced": True}

@router.get("/status")
def get_provider_status():
    data = capability_registry()
    return {"capabilities": data, "ready_capabilities": [key for key, values in data.items() if any(item["ready"] for item in values)],
            "paid_providers_locked": sorted(PAID_LOCKED), "zero_cost_mode": os.getenv("SINTU_ZERO_COST_MODE", "true").lower() == "true"}

@router.get("/capabilities/{capability}")
def get_capability(capability: str):
    from fastapi import HTTPException
    if capability not in CAPABILITIES:
        raise HTTPException(status_code=404, detail="Unknown capability.")
    return {"capability": capability, "providers": capability_registry()[capability]}
