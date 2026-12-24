"""Owner plan settings; paid adapters are deliberately unavailable."""
import os
from typing import Literal
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, ConfigDict

router = APIRouter(prefix="/api/studio", tags=["Studio plan"])
PROVIDERS = {
    "veo": ("Veo 3.1", "VEO_API_KEY"),
    "kling": ("Kling", "KLING_API_KEY"),
    "runway": ("Runway", "RUNWAY_API_KEY"),
    "avatar": ("HeyGen / D-ID Avatar", "HEYGEN_API_KEY"),
    "openai_image": ("OpenAI Paid Image", "OPENAI_API_KEY"),
}
def _owner(request):
    user = getattr(request.state, "user", None) or {}
    if not user.get("is_owner"):
        raise HTTPException(403, "Owner account required.")
def _db():
    from .main import db
    return db()
def _schema(c):
    c.execute("""CREATE TABLE IF NOT EXISTS studio_plan_settings (
        id INTEGER PRIMARY KEY CHECK(id=1), default_mode TEXT NOT NULL DEFAULT 'free',
        allow_paid_upgrades INTEGER NOT NULL DEFAULT 0)""")
    c.execute("INSERT OR IGNORE INTO studio_plan_settings(id) VALUES(1)")
def settings():
    with _db() as c:
        _schema(c)
        row = c.execute("SELECT * FROM studio_plan_settings WHERE id=1").fetchone()
    approved = bool(row["allow_paid_upgrades"])
    locked = os.getenv("SINTU_ZERO_COST_MODE", "true").lower() == "true" or os.getenv("ALLOW_PAID_UPGRADES", "false").lower() != "true"
    return {"default_mode": row["default_mode"], "allow_paid_upgrades": approved,
            "global_locked": locked, "zero_cost_mode": locked or not approved,
            "providers": [{"id": k, "name": name, "key_env": env,
                "key_configured": bool(os.getenv(env, "").strip()), "adapter_available": False,
                "cost_note": "Paid usage; check provider pricing before enabling."}
                for k, (name, env) in PROVIDERS.items()]}
class PlanUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_mode: Literal["free", "paid"]
    allow_paid_upgrades: bool
@router.get("/plan-settings")
def get_plan(request: Request):
    _owner(request)
    return settings()
@router.post("/plan-settings")
def update_plan(payload: PlanUpdate, request: Request):
    _owner(request)
    with _db() as c:
        _schema(c)
        c.execute("UPDATE studio_plan_settings SET default_mode=?, allow_paid_upgrades=? WHERE id=1",
                  (payload.default_mode, int(payload.allow_paid_upgrades)))
    return settings()
def require_paid_provider(provider):
    """Future paid adapters must call this before any external request."""
    if provider not in PROVIDERS:
        raise HTTPException(400, "Unknown provider")
    s = settings()
    p = next(x for x in s["providers"] if x["id"] == provider)
    if s["zero_cost_mode"] or not p["key_configured"]:
        raise HTTPException(403, "Add API Key & Enable Paid Approval in Settings")
    raise HTTPException(503, "Paid provider adapter not implemented")
