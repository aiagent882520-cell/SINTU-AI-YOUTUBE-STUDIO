from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_guide_agent_uses_conversational_director_intake():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "conversational Film Director and Production Manager" in source
    assert "ask exactly ONE useful question per reply" in source
    assert "2D documentary, 3D documentary, 3D long film, YouTube long, Short, Reel" in source
    assert "PLAN_READY: YES" in source
    assert "PLAN_READY: NO" in source
    assert '"/api/studio-flow/guide/chat"' in source


def test_guide_agent_requires_explicit_approval_before_starting_specialist_workflow():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "explicitStart&&planReady&&!file" in source
    assert '"/api/phase2/auto-film"' in source
    assert "approvedPlan.text.match" in source
    assert "video_format:videoFormat" in source
    assert "visual_style:visualStyle" in source
    assert "TOPIC" in source
    assert "DURATION_MINUTES" in source
    assert "supportedFormats.includes(approvedFormat)" in source
    assert "Bilingual mode अभी उपलब्ध नहीं है" in source
    assert "इस Auto Film pipeline में voice आवश्यक है" in source
    assert "pollAutoFilm(autoRun)" in source
    assert '"/api/automation/engines/21/start"' not in source
    assert "if(explicitStart&&!planReady)" in source
    assert "fake MP4 नहीं बनेगा" in source


def test_new_chat_resets_intake_and_plan_approval_state():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "guideHistory=[];planReady=false" in source
    assert "Requirements interview · production अभी शुरू नहीं हुई" in source


def test_server_enforces_guide_director_interview_and_safety_policy():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    route = source.split("async def _studio_guide_chat_impl", 1)[1].split('\n\n@app.post("/api/studio-flow/guide/job")', 1)[0]
    assert "You are SINTU Guide Director" in route
    assert "exactly ONE concise, high-value question" in route
    assert "Do not start any production, enqueue agents" in route
    assert "FORMAT_ID:" in route and "PLAN_READY: YES" in route
    assert "source-linked documentary evidence" in route
    assert "Publishing always requires a separate explicit Owner approval" in route
    assert "guide_knowledge_prompt()" in route
    assert "TOPIC:" in route and "VISUAL_STYLE:" in route and "DURATION_MINUTES:" in route
    assert "exact supported format id" in route
    assert "not rigged/mesh-based 3D animation" in route


def test_guide_chat_frontend_sends_user_message_to_server_policy():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "const userMessage = message;" in source
    assert "Research → Hindi script → scene visuals → voice/SRT → FFmpeg MP4 pipeline" in source
    assert "Stop tracking" in source
    assert '"Stop tracking"' in source
    assert '"/api/phase2/auto-film/"+encodeURIComponent(autoRun)+"/cancel"' in source
    assert '"/api/phase2/auto-film/"' in source
    assert "Publishing अलग Owner approval के बिना बंद है" in source


def test_auto_film_cancel_is_connected_to_guide_stop_button_and_server_endpoint():
    frontend = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    backend = (ROOT / "app" / "phase2_studio.py").read_text(encoding="utf-8")
    assert 'if(autoKind==="auto-film")' in frontend
    assert 'method:"POST"' in frontend
    assert '"/cancel"' in frontend
    assert '@router.post("/auto-film/{job_id}/cancel")' in backend
    assert 'job.get("owner") != _owner(request)' in backend
    assert 'job["cancel_requested"] = True' in backend
    assert 'status="cancelled" if cancelled else "failed"' in backend
    assert "_check_auto_film_cancelled(job_id)" in backend

    assert "Serialize the final success transition against Owner cancellation" in backend
    assert 'if job.get("cancel_requested"):' in backend
    assert 'job.update(\n                    status="completed"' in backend
    assert 'job.update(\n                    status="cancelled"' in backend


def test_guide_agent_confirmation_variations_button_and_agent_deduplication():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    for phrase in ["बनाएं", "बनाओ", "banao", "banaye", "banado", "start", "ok", "ok start",
                   "yes", "ha", "haan", "shuru", "shuru karo", "go", "create"]:
        assert f'"{phrase}"' in source
    assert 'normalize("NFKC").toLocaleLowerCase' in source
    assert "शुरू करें · Start Video (₹0)" in source
    assert 'startButton.addEventListener("click"' in source
    assert 'last.textContent===rendered' in source
    assert 'who==="Agent"||who==="Guide Director"' in source


def test_owner_zero_cost_autofilm_exception_does_not_unlock_paid_or_publishing(monkeypatch):
    from app.policy import (
        external_publishing_allowed,
        paid_upgrades_allowed,
        zero_cost_owner_autofilm_allowed,
    )
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "false")
    monkeypatch.setenv("SINTU_EXTERNAL_PUBLISHING_ENABLED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "false")
    assert zero_cost_owner_autofilm_allowed(is_owner=True, explicit_confirmation=True) is True
    assert zero_cost_owner_autofilm_allowed(is_owner=False, explicit_confirmation=True) is False
    assert zero_cost_owner_autofilm_allowed(is_owner=True, explicit_confirmation=False) is False
    assert paid_upgrades_allowed() is False
    assert external_publishing_allowed() is False
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "false")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "true")
    assert zero_cost_owner_autofilm_allowed(is_owner=True, explicit_confirmation=True) is False


def test_production_pause_returns_owner_action_instead_of_dead_end_text():
    source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    middleware = source.split("async def application_firewall", 1)[1].split("\n\nSESSION_COOKIE", 1)[0]
    assert 'path == "/api/phase2/auto-film"' in middleware
    assert "zero_cost_owner_autofilm_allowed" in middleware
    assert "owner_confirm_zero_cost_autofilm" in middleware
    assert "button_label" in middleware
    assert "External publishing is disabled" in middleware


def test_studio_flow_mic_permission_error_has_clear_chrome_hint():
    source = (ROOT / "app" / "static" / "studio_flow.js").read_text(encoding="utf-8")
    assert 'event.error === "not-allowed"' in source
    assert "Chrome Site Settings में Microphone permission Allow करें (या सीधे टाइप करें)।" in source
    main_source = (ROOT / "app" / "main.py").read_text(encoding="utf-8")
    assert main_source.count('microphone=(self)') == 2
    assert 'microphone=()' not in main_source


def test_owner_confirmed_zero_cost_autofilm_passes_only_the_paused_autofilm_gate(monkeypatch):
    from fastapi.testclient import TestClient
    from app import main, phase2_studio

    monkeypatch.setattr(main, "_auth_required", lambda: False)
    monkeypatch.setattr(main, "production_actions_allowed", lambda: False)
    monkeypatch.setattr(main, "is_emergency_stopped", lambda: False)
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "false")
    queued = []
    monkeypatch.setattr(phase2_studio._RENDER_EXECUTOR, "submit", lambda *args: queued.append(args))
    client = TestClient(main.app)
    payload = {
        "topic": "Owner zero-cost regression test",
        "provider": "groq",
        "language": "hindi",
        "voice": "pratham",
    }

    paused = client.post("/api/phase2/auto-film", json=payload)
    assert paused.status_code == 503
    assert paused.json()["action"] == "owner_confirm_zero_cost_autofilm"
    assert paused.json()["button_label"] == "शुरू करें · Start Video (₹0)"

    started = client.post(
        "/api/phase2/auto-film",
        headers={"X-SINTU-Owner-Zero-Cost-Confirm": "yes"},
        json=payload,
    )
    assert started.status_code == 202, started.text
    assert len(queued) == 1
