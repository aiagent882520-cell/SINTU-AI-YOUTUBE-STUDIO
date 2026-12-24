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
    route = source.split('@app.post("/api/studio-flow/guide/chat")', 1)[1].split("\n\n@", 1)[0]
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
    assert "Status tracking stopped locally" in source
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
    assert '"status": "cancelled" if cancelled else "failed"' in backend
    assert "_check_auto_film_cancelled(job_id)" in backend

    assert "Serialize the final success transition against Owner cancellation" in backend
    assert 'if job.get("cancel_requested"):' in backend
    assert 'job.update(\n                    status="completed"' in backend
    assert 'job.update(\n                    status="cancelled"' in backend
