import json

from app.agents import AGENTS, list_agents
from app.agent_orchestrator import catalog_team, CATALOG_WORKER_ROLES
import app.production_runtime as runtime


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


def _fake_scene_prompt_output(prompt: str) -> str | None:
    lower = prompt.lower()
    if "include a section headed exactly scene prompts" not in lower:
        return None
    count = 15 if "exactly 15 unique numbered lines" in lower else 6
    lines = [
        f"{index}. A distinct cinematic shot of subject {index} in a grounded location, "
        f"with motivated natural lighting, layered foreground and background depth, "
        f"and deliberate camera framing that advances the visual story of scene {index}."
        for index in range(1, count + 1)
    ]
    return "SCENE PROMPTS\\n" + "\\n".join(lines)


def test_full_catalog_run_executes_each_worker_checker_and_final_review(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "DB_PATH", tmp_path / "catalog.sqlite3")
    calls = []

    def fake_generate(prompt, workflow, provider):
        calls.append(prompt)
        is_gate = "independent quality checker" in prompt.lower() or "final video production reviewer" in prompt.lower()
        scene_output = _fake_scene_prompt_output(prompt)
        if "you are the sintu owner agent" in prompt.lower():
            output = "READY — all specialist, senior management and final review gates passed."
        elif is_gate:
            output = json.dumps({"decision": "PASS", "evidence": ["role output checked against its mission"],
                                 "issues": [], "revision_instructions": []})
        else:
            output = scene_output or "Role-specific test deliverable."
        return {"output": output, "provider": "test", "model": "fixture"}

    monkeypatch.setattr(runtime, "generate_text", fake_generate)
    run = runtime.create_run("__agent_catalog__", "End-to-end catalog validation", "test-owner")
    runtime.execute_run(run["id"], "test-owner")
    result = runtime.get_run(run["id"], "test-owner")

    assert result["status"] == "completed", result.get("error")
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
