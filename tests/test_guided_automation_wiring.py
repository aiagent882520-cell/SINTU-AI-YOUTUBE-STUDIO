from pathlib import Path
from types import SimpleNamespace

import pytest

from app import automation_engines


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def avoid_live_provider_probes(monkeypatch):
    monkeypatch.setattr(automation_engines, "resolve_runtime_providers", lambda: {})


def request_for_owner():
    return SimpleNamespace(state=SimpleNamespace(user={"username": "owner"}))


def test_agent1_progress_counts_only_completed_stages_and_surfaces_owner_approval(monkeypatch):
    monkeypatch.setattr(automation_engines, "get_run", lambda *_: {
        "id": "run-21",
        "format_id": "youtube-long",
        "status": "completed",
        "current_role": "Owner Review",
        "pipeline_stages": [
            {"stage_id": "research", "status": "completed"},
            {"stage_id": "script", "status": "skipped"},
            {"stage_id": "owner_review", "status": "pending"},
        ],
        "steps": [],
        "result": {},
        "error": None,
    })
    result = automation_engines.automation_engine_status("21", "run-21", request_for_owner())
    assert result["completed"] == 1
    assert result["skipped"] == 1
    assert result["awaiting_approval"] == 1
    assert result["display_status"] == "awaiting_approval"
    assert result["raw_status"] == "completed"


def test_agent2_progress_counts_builder_roles_not_checker_steps(monkeypatch):
    monkeypatch.setattr(automation_engines, "get_run", lambda *_: {
        "id": "run-61",
        "format_id": "__agent_catalog__",
        "status": "running",
        "current_role": "Script Writer",
        "pipeline_stages": [],
        "steps": [
            {"step_type": "builder", "status": "completed"},
            {"step_type": "checker", "status": "completed"},
            {"step_type": "builder", "status": "blocked"},
        ],
        "result": {},
        "error": None,
    })
    result = automation_engines.automation_engine_status("61", "run-61", request_for_owner())
    assert result["completed"] == 1
    assert result["blocked"] == 1
    assert result["display_status"] == "running"


def test_paused_and_failed_worker_states_are_not_reported_as_completed(monkeypatch):
    for raw, expected in (("paused", "blocked"), ("failed", "failed"), ("cancelled", "blocked")):
        monkeypatch.setattr(automation_engines, "get_run", lambda *_args, _raw=raw: {
            "id": "run", "format_id": "youtube-long", "status": _raw,
            "pipeline_stages": [], "steps": [], "result": {}, "error": "test reason",
        })
        result = automation_engines.automation_engine_status("21", "run", request_for_owner())
        assert result["display_status"] == expected
        assert result["completed"] == 0


def test_studio_flow_automation_and_subtitle_controls_are_backend_wired():
    html = (ROOT / "app" / "static" / "studio_flow.html").read_text(encoding="utf-8")
    script = (ROOT / "app" / "static" / "studio_flow.js").read_text(encoding="utf-8")
    engine_script = (ROOT / "app" / "static" / "automation_engines.js").read_text(encoding="utf-8")
    assert 'data-automation-start="21"' in html
    assert 'data-automation-start="61"' in html
    assert 'src="/static/automation_engines.js?v=2"' in html
    assert '"/api/audio-subtitles/projects/"+pid+"/subtitles/export"' in script
    assert 'json("PATCH",patch)' in script
    assert '"/api/automation/engines/"+id+"/runs/"' in engine_script
    assert '"awaiting_approval"' in engine_script


def test_guide_agent_drawer_exposes_both_engines_without_auto_publish():
    drawer = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    agents = (ROOT / "app" / "agents.py").read_text(encoding="utf-8")
    catalog = (ROOT / "app" / "static" / "agent_catalog.js").read_text(encoding="utf-8")
    assert 'option value="21">Agent 1 — 21 Automation' in drawer
    assert 'option value="61">Agent 2 — 61 Full Automation' in drawer
    assert '"/api/automation/engines/"+engine+"/start"' in drawer
    assert "publishing_enabled" in (ROOT / "app" / "automation_engines.py").read_text(encoding="utf-8")
    assert "Google Flow" not in agents
    assert "Google Flow" not in catalog


def test_agent2_completed_worker_waits_for_owner_review(monkeypatch):
    monkeypatch.setattr(automation_engines, "get_run", lambda *_: {
        "id": "run-61-review", "format_id": "__agent_catalog__", "status": "completed",
        "current_role": "Final Approval Reviewer",
        "pipeline_stages": [{"stage_id": "owner_review", "status": "pending"}],
        "steps": [{"step_type": "builder", "status": "completed"}],
        "result": {}, "error": None,
    })
    result = automation_engines.automation_engine_status("61", "run-61-review", request_for_owner())
    assert result["display_status"] == "awaiting_approval"
    assert result["awaiting_approval"] == 1
