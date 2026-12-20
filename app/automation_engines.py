"""Unified entry points for the two real production automation engines.

Engine 21 runs the existing format-aware specialist/checker production worker and
exposes its persisted 21-stage ledger. Engine 61 runs the existing complete agent
catalog worker. Progress is derived only from persisted worker records.
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from pydantic import BaseModel, Field

from .agents import AGENTS
from .documentary_research import DOCUMENTARY_FORMAT_IDS, validate_documentary_evidence_for_production
from .production_runtime import create_run, execute_run, get_run
from .research_evidence_store import save_research_evidence
from .ai_brain import resolve_runtime_providers


def _evidence_db_path() -> Path:
    root = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root / "sintu_studio.db"

router = APIRouter(prefix="/api/automation", tags=["Unified Automation Engines"])


class EngineStartRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=5000)
    format_id: str = Field(default="youtube-long", min_length=1, max_length=80)
    research_evidence: dict | None = None


def _owner(request: Request) -> str:
    return str((getattr(request.state, "user", None) or {}).get("username") or "local")[:120]


@router.get("/engines")
def list_automation_engines():
    return {
        "engines": [
            {"id": "21", "name": "Agent 1 — 21 Automation", "total": 21,
             "mode": "format-aware specialist/checker production worker",
             "progress_source": "persisted 21-stage production ledger",
             "available": True},
            {"id": "61", "name": "Agent 2 — 61 Full Automation", "total": len(AGENTS),
             "mode": "complete specialist-agent catalog worker",
             "progress_source": "persisted specialist/checker steps",
             "available": len(AGENTS) == 61},
        ],
        "runtime_providers": resolve_runtime_providers(),
        "paid_auto_activation": False,
        "publishing_enabled": False,
    }


@router.post("/engines/{engine_id}/start")
def start_automation_engine(
    engine_id: str, payload: EngineStartRequest, background_tasks: BackgroundTasks, request: Request
):
    if engine_id not in {"21", "61"}:
        raise HTTPException(status_code=404, detail="Unknown automation engine.")
    if engine_id == "61" and len(AGENTS) != 61:
        raise HTTPException(status_code=503, detail=f"61-agent catalog unavailable: repository has {len(AGENTS)} specialist definitions.")
    owner = _owner(request)
    format_id = "__agent_catalog__" if engine_id == "61" else payload.format_id
    if engine_id == "21" and payload.format_id in DOCUMENTARY_FORMAT_IDS:
        evidence = payload.research_evidence
        if not isinstance(evidence, dict):
            raise HTTPException(status_code=422, detail="Documentary automation requires source-linked research_evidence.")
        if str(evidence.get("topic", "")).strip().casefold() != payload.topic.strip().casefold():
            raise HTTPException(status_code=422, detail="Research evidence topic must match the requested topic.")
        validation = validate_documentary_evidence_for_production(evidence)
        if not validation["valid"]:
            raise HTTPException(status_code=422, detail={"message": "Research evidence failed validation.", "validation": validation})
    try:
        run = create_run(format_id, payload.topic, owner)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if engine_id == "21" and payload.format_id in DOCUMENTARY_FORMAT_IDS:
        try:
            save_research_evidence(
                _evidence_db_path(),
                run["id"], owner, payload.research_evidence, validation,
            )
        except Exception:
            raise HTTPException(status_code=503, detail="Research evidence could not be persisted; automation was not started.") from None
    background_tasks.add_task(execute_run, run["id"], owner)
    return {
        "engine_id": engine_id, "run_id": run["id"], "status": run["status"],
        "total": 21 if engine_id == "21" else len(AGENTS),
        "detail": "Existing persistent specialist/checker worker queued; progress is read from its SQLite ledger.",
        "paid_auto_activation": False, "publishing_enabled": False,
    }


@router.get("/engines/{engine_id}/runs/{run_id}")
def automation_engine_status(engine_id: str, run_id: str, request: Request):
    if engine_id not in {"21", "61"}:
        raise HTTPException(status_code=404, detail="Unknown automation engine.")
    run = get_run(run_id, _owner(request))
    if not run:
        raise HTTPException(status_code=404, detail="Automation run not found.")
    if engine_id == "61" and run.get("format_id") != "__agent_catalog__":
        raise HTTPException(status_code=409, detail="Run does not belong to the 61-agent catalog.")
    if engine_id == "21" and run.get("format_id") == "__agent_catalog__":
        raise HTTPException(status_code=409, detail="Run belongs to the 61-agent catalog.")
    stages = run.get("pipeline_stages") or []
    steps = run.get("steps") or []
    if engine_id == "21":
        total = 21
        completed = sum(stage.get("status") in {"completed", "skipped"} for stage in stages)
        blocked = sum(stage.get("status") in {"blocked", "awaiting_owner", "paused"} for stage in stages)
        items = stages
        progress_basis = "persisted 21-stage ledger; unrecorded stages are not counted as complete"
    else:
        total = len(AGENTS)
        completed = min(total, sum(step.get("status") == "completed" for step in steps))
        blocked = sum(step.get("status") in {"blocked", "failed", "paused"} for step in steps)
        items = steps
        progress_basis = "persisted specialist/checker step records; only completed steps count"
    return {
        "engine_id": engine_id, "run_id": run_id, "status": run.get("status"),
        "current_role": run.get("current_role"), "completed": completed, "total": total,
        "blocked": blocked, "progress_percent": round(completed * 100 / max(total, 1)),
        "items": items, "progress_basis": progress_basis,
        "pipeline_stage_execution_implemented": run.get("pipeline_stage_execution_implemented", False),
        "runtime_providers": resolve_runtime_providers(),
        "paid_auto_activation": False, "publishing_enabled": False,
    }
