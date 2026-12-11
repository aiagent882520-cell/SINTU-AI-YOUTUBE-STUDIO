import json

from app.agents import AGENTS, list_agents
from app.agent_orchestrator import catalog_team, CATALOG_WORKER_ROLES
import app.production_runtime as runtime

def fake_storyboard_image_executor(storyboard, aspect_ratio):
    """Isolate text-orchestration tests from real ComfyUI inference."""
    shots = storyboard.get("shots", [])
    anchor = "a" * 32
    frames = []
    for index, _shot in enumerate(shots, start=1):
        frames.append({
            "shot_number": index,
            "image_id": f"{index:032x}",
            "provider": "ComfyUI (local AI) [test fixture]",
            "width": 768,
            "height": 1360,
            "format": "JPEG",
            "reference_image_id": None if index == 1 else anchor,
            "reference_conditioning": None if index == 1 else "workflow_placeholder_submitted",
        })
    return {
        "kind": "comfyui_ai_storyboard_frames",
        "provider": "ComfyUI (local AI) [test fixture]",
        "frame_count": len(frames),
        "continuity_anchor_image_id": anchor,
        "frames": frames,
        "identity_consistency_claim": "test fixture only; no real inference or visual QA",
    }



def test_catalog_contains_every_unique_core_and_specialist_role_with_distinct_checkers():
    team = catalog_team()
    workers = [item for item in team if item["role_type"] == "specialist"]
    checkers = [item for item in team if item["role_type"] == "independent_checker"]
    assert len(AGENTS) == 61
    assert len(workers) == len(checkers) == len(CATALOG_WORKER_ROLES)
    assert len(CATALOG_WORKER_ROLES) > len(AGENTS) + len(runtime.SENIOR_MANAGER_NAMES) - 1
    assert [item["name"] for item in workers] == list(CATALOG_WORKER_ROLES)
    assert set(AGENTS).issubset({item["name"] for item in workers})
    from app.studio_scope import SPECIALIST_ROLES
    assert set(SPECIALIST_ROLES).issubset({item["name"] for item in workers})
    assert all(item["checks"] == worker["name"] for worker, item in zip(workers, checkers))
    assert all(item["name"] != item["checks"] for item in checkers)
    assert all(item["status"] == "Registered role; not a continuously running agent" for item in list_agents())
    assert all(item["execution_mode"] == "invoked_on_demand_through_local_model_gateway" for item in list_agents())


def test_full_catalog_run_executes_each_worker_checker_and_final_review(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB_PATH", tmp_path / "catalog.sqlite3")
    monkeypatch.setattr(runtime, "_execute_ai_storyboard_images", fake_storyboard_image_executor)
    calls = []

    def fake_generate(prompt, workflow, provider):
        calls.append(prompt)
        is_gate = "independent quality checker" in prompt.lower() or "final video production reviewer" in prompt.lower()
        if "you are the sintu owner agent" in prompt.lower():
            output = "READY — all specialist, senior management and final review gates passed."
        elif is_gate:
            output = json.dumps({"decision": "PASS", "evidence": ["role output checked against its mission"],
                                 "issues": [], "revision_instructions": []})
        elif any(f"role: {name}" in prompt.lower() for name in ("storyboard artist", "filmmaking director", "film director", "creative director", "documentary producer", "music video director", "storyboard", "shot planner", "scene order agent", "cinematographer", "camera movement planner")):
            output = "# SCENE PROMPTS\n" + "\n".join(
                f"{i}. Cinematic test shot {i}: subject, setting, lighting and camera composition."
                for i in range(1, 7)
            )
        elif any(f"role: {name}" in prompt.lower() for name in ("character designer", "character consistency agent")) or "character bible" in prompt.lower():
            output = (
                "# CHARACTER BIBLE\n"
                "1. Identity: fictional lead\n"
                "2. Appearance: consistent facial features\n"
                "3. Voice: Hindi adult voice\n"
                "4. Wardrobe: fixed blue jacket\n"
                "5. Continuity: preserve face and outfit across scenes"
            )
        else:
            output = "Role-specific test deliverable."
        return {"output": output, "provider": "test", "model": "fixture"}

    monkeypatch.setattr(runtime, "generate_text", fake_generate)
    run = runtime.create_run("__agent_catalog__", "End-to-end catalog validation", "test-owner")
    runtime.execute_run(run["id"], "test-owner")
    result = runtime.get_run(run["id"], "test-owner")

    assert result["status"] == "paused", result.get("error")
    assert "Earlier pipeline stages are incomplete: audio" in result["error"]
    assert len([step for step in result["steps"] if step["step_type"] == "builder"]) == len(CATALOG_WORKER_ROLES)
    assert len([step for step in result["steps"] if step["step_type"] == "checker"]) == len(CATALOG_WORKER_ROLES)
    assert len([step for step in result["steps"] if step["step_type"] == "reviewer"]) == 5
    assert len(result["result"]["deliverables"]) == len(CATALOG_WORKER_ROLES) - len(runtime.SENIOR_MANAGER_NAMES)
    assert result["result"]["video_rendered"] is False
    assert result["result"]["published"] is False
    assert set(result["result"]["management_reports"]) == set(runtime.SENIOR_MANAGER_NAMES)
    assert len(calls) == len(CATALOG_WORKER_ROLES) * 2 + len(runtime.REVIEWERS)
    handoffs = [event for event in runtime.list_run_events(run["id"], "test-owner")
                if event["event_type"] == "agent_handoff_approved"]
    assert len(handoffs) == len(CATALOG_WORKER_ROLES)


def test_full_catalog_run_pauses_on_first_failed_independent_checker(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB_PATH", tmp_path / "catalog-fail.sqlite3")
    calls = []

    def fake_generate(prompt, workflow, provider):
        calls.append(prompt)
        if "independent quality checker" in prompt.lower():
            return {"output": json.dumps({
                "decision": "FAIL", "evidence": [], "issues": ["missing evidence"],
                "revision_instructions": ["supply concrete evidence"],
            }), "provider": "test", "model": "fixture"}
        return {"output": "Draft output.", "provider": "test", "model": "fixture"}

    monkeypatch.setattr(runtime, "generate_text", fake_generate)
    run = runtime.create_run("__agent_catalog__", "Failure gate test")
    runtime.execute_run(run["id"])
    result = runtime.get_run(run["id"])

    assert result["status"] == "paused", result.get("error")
    assert result["current_role"] == AGENTS[0] + " Checker"
    assert len([step for step in result["steps"] if step["step_type"] == "builder"]) == 3
    assert len([step for step in result["steps"] if step["step_type"] == "checker"]) == 3
    assert not any(step["step_type"] == "reviewer" for step in result["steps"])
