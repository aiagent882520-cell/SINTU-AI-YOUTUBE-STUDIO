"""Unified entry points for the two persistent automation engines."""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import Response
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


def build_agent2_launch_pack(run: dict) -> dict:
    """Build a truthful export from persisted Agent 2 records; never invent a render."""
    result = run.get("result") if isinstance(run.get("result"), dict) else {}
    deliverables = result.get("deliverables") if isinstance(result.get("deliverables"), dict) else {}
    steps = run.get("steps") if isinstance(run.get("steps"), list) else []
    reviewers = result.get("reviewer_reports") if isinstance(result.get("reviewer_reports"), dict) else {}
    title = str(deliverables.get("YouTube SEO") or deliverables.get("SEO Specialist") or "").strip()
    description = str(deliverables.get("YouTube Description") or deliverables.get("Description Writer") or "").strip()
    tags = str(deliverables.get("YouTube Tags") or deliverables.get("Tag Specialist") or "").strip()
    thumbnail = str(deliverables.get("Thumbnail Designer") or deliverables.get("Thumbnail Prompt") or "").strip()
    script = next((str(value) for key, value in deliverables.items()
                   if "script" in str(key).casefold() and str(value).strip()), "")
    checker_steps = [item for item in steps if item.get("step_type") == "checker"]
    qa = {
        "agent_roles_total": len(AGENTS),
        "completed_builder_steps": sum(item.get("step_type") == "builder" and item.get("status") == "completed" for item in steps),
        "passed_checker_steps": sum(item.get("status") == "pass" for item in checker_steps),
        "failed_or_blocked_steps": sum(item.get("status") in {"failed", "blocked", "paused"} for item in steps),
        "reviewer_reports": reviewers,
        "status": run.get("status"),
    }
    render = result.get("render") if isinstance(result.get("render"), dict) else {}
    video_id = render.get("video_id") if isinstance(render.get("video_id"), str) else None
    video_url = f"/api/videos/{video_id}" if video_id else None
    pack = {
        "run_id": run.get("id"),
        "topic": run.get("topic", ""),
        "status": run.get("status", "unknown"),
        "youtube_seo_title": title or "SEO title pending specialist output",
        "youtube_description": description or "Description pending specialist output",
        "tags": tags or "Tags pending specialist output",
        "thumbnail_prompt": thumbnail or "Thumbnail prompt pending specialist output",
        "hindi_script_summary": script[:12000] or "Hindi script summary not present in persisted specialist outputs",
        "copyright_safety_checklist": [
            "Verify all images, clips, music and fonts have documented usage rights.",
            "Confirm narration and script are original or properly licensed.",
            "Check names, dates, quotations and factual claims against primary sources.",
            "Confirm no unauthorized logos, trademarks or misleading synthetic depictions.",
            "Complete human review before monetization or public release.",
        ],
        "qa_report": qa,
        "final_mp4": {"video_id": video_id, "url": video_url, "available": bool(video_url)},
        "video_url": video_url,
        "youtube_publish_approval_required": True,
        "paid_upgrades_allowed": False,
    }
    return pack


@router.get("/engines")
def list_automation_engines():
    return {
        "engines": [
            {"id": "21", "name": "Agent 1 — 21 Automation", "total": 21,
             "mode": "format-aware specialist/checker production worker",
             "progress_source": "persisted 21-stage production ledger", "available": True},
            {"id": "61", "name": "Agent 2 — 61 Full Automation", "total": len(AGENTS),
             "mode": "complete specialist-agent catalog worker",
             "progress_source": "persisted specialist/checker steps", "available": len(AGENTS) == 61},
        ],
        "runtime_providers": resolve_runtime_providers(),
        "paid_auto_activation": False, "publishing_enabled": False,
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
            save_research_evidence(_evidence_db_path(), run["id"], owner, payload.research_evidence, validation)
        except Exception:
            raise HTTPException(status_code=503, detail="Research evidence could not be persisted; automation was not started.") from None
    background_tasks.add_task(execute_run, run["id"], owner)
    return {
        "engine_id": engine_id, "run_id": run["id"], "status": run["status"],
        "total": 21 if engine_id == "21" else len(AGENTS),
        "detail": "Persistent specialist/checker worker queued; progress is read from its SQLite ledger.",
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
    stages, steps = run.get("pipeline_stages") or [], run.get("steps") or []
    raw_status = str(run.get("status") or "unknown")
    if engine_id == "21":
        total = 21
        completed = sum(stage.get("status") == "completed" for stage in stages)
        blocked = sum(stage.get("status") in {"blocked", "paused", "failed"} for stage in stages)
        awaiting_approval = sum(stage.get("status") in {"awaiting_owner", "awaiting_approval"} or (stage.get("stage_id") == "owner_review" and raw_status == "completed" and stage.get("status") not in {"completed", "skipped"}) for stage in stages)
        skipped = sum(stage.get("status") == "skipped" for stage in stages)
        items = stages
        basis = "persisted 21-stage ledger; skipped, pending and unrecorded stages are never counted as completed"
    else:
        total = len(AGENTS)
        builder_steps = [step for step in steps if step.get("step_type") == "builder"]
        completed = min(total, sum(step.get("status") == "completed" for step in builder_steps))
        blocked = sum(step.get("status") in {"blocked", "failed", "paused"} for step in steps)
        awaiting_approval = sum(step.get("status") in {"awaiting_owner", "awaiting_approval"} for step in steps)
        awaiting_approval += sum(
            stage.get("stage_id") == "owner_review" and raw_status == "completed"
            and stage.get("status") not in {"completed", "skipped"}
            for stage in stages
        )
        skipped = sum(step.get("status") == "skipped" for step in steps)
        items = steps
        basis = "persisted specialist builder records; checker records do not inflate the 61-role completion count"
    display_status = ("awaiting_approval" if awaiting_approval else "completed" if raw_status == "completed" else "failed" if raw_status == "failed" else "blocked" if raw_status in {"blocked", "paused", "cancelled"} else "running" if raw_status in {"queued", "running", "reviewing", "cancelling"} else "blocked")
    return {
        "engine_id": engine_id, "run_id": run_id, "status": raw_status,
        "display_status": display_status, "raw_status": raw_status,
        "current_role": run.get("current_role"), "completed": completed, "total": total,
        "blocked": blocked, "awaiting_approval": awaiting_approval, "skipped": skipped, "error": run.get("error"),
        "progress_percent": round(completed * 100 / max(total, 1)),
        "items": items, "progress_basis": basis,
        "pipeline_stage_execution_implemented": run.get("pipeline_stage_execution_implemented", False),
        "video_id": ((run.get("result") or {}).get("render") or {}).get("video_id"),
        "video_url": ((run.get("result") or {}).get("render") or {}).get("url"),
        "runtime_providers": resolve_runtime_providers(),
        "paid_auto_activation": False, "publishing_enabled": False,
    }


@router.get("/agent2/{run_id}/launch-pack")
def download_agent2_launch_pack(run_id: str, request: Request, format: str = "json"):
    if format not in {"json", "markdown"}:
        raise HTTPException(status_code=400, detail="format must be json or markdown.")
    run = get_run(run_id, _owner(request))
    if not run or run.get("format_id") != "__agent_catalog__":
        raise HTTPException(status_code=404, detail="Agent 2 run not found.")
    if run.get("status") not in {"completed", "paused", "failed", "blocked"}:
        raise HTTPException(status_code=409, detail="Launch Pack is available after the Agent 2 run reaches a terminal state.")
    pack = build_agent2_launch_pack(run)
    if format == "json":
        return pack
    lines = [
        "# SINTU Agent 2 Launch Pack", f"Topic: {pack['topic']}", f"Run: {run_id}",
        f"Run status: {pack['status']}", "", "## YouTube SEO title", pack["youtube_seo_title"],
        "", "## Description", pack["youtube_description"], "", "## Tags", pack["tags"],
        "", "## Thumbnail prompt", pack["thumbnail_prompt"], "", "## Hindi script summary",
        pack["hindi_script_summary"], "", "## Copyright safety checklist",
    ]
    lines.extend(f"- [ ] {item}" for item in pack["copyright_safety_checklist"])
    lines.extend(["", "## QA report", f"Agent roles: {pack['qa_report']['agent_roles_total']}",
                  f"Builder outputs completed: {pack['qa_report']['completed_builder_steps']}",
                  f"Checker passes: {pack['qa_report']['passed_checker_steps']}",
                  f"Failed/blocked steps: {pack['qa_report']['failed_or_blocked_steps']}",
                  "", "## Final MP4", pack["final_mp4"]["url"] or "No verified Final MP4 is attached to this Agent 2 run.",
                  "", "YouTube publishing requires explicit human approval."])
    return Response("\n".join(lines), media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="SINTU-Agent2-{run_id}-Launch-Pack.md"'})
