from fastapi import HTTPException

from app import durable_render_queue, phase2_studio


def test_auto_film_job_persists_status_cancel_and_verified_mp4(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    durable_render_queue.save_auto_film_job({
        "job_id": "a" * 32, "owner": "owner", "project_id": "b" * 32,
        "status": "completed", "progress": 100, "message": "verified",
        "cancel_requested": False, "payload": {"topic": "भारत"},
        "result": {"video": {"asset_id": "asset-1", "url": "/api/phase2/assets/asset-1",
                             "download_url": "/api/phase2/assets/asset-1?download=1",
                             "size_bytes": 2048, "duration_seconds": 12.0,
                             "codec": "H.264/AAC", "audio_stream_verified": True}},
    })
    saved = durable_render_queue.get_auto_film_job("owner", "a" * 32)
    assert saved["status"] == "completed"
    assert saved["payload"]["topic"] == "भारत"
    assert saved["verified_mp4"]["asset_id"] == "asset-1"
    assert durable_render_queue.get_auto_film_job("other", "a" * 32) is None


def test_orphaned_autofilm_job_is_reported_interrupted_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    durable_render_queue.save_auto_film_job({
        "job_id": "c" * 32, "owner": "owner", "status": "running",
        "progress": 42, "message": "rendering", "cancel_requested": True,
        "payload": {"topic": "भारत"}, "created_at": "2026-12-25T00:00:00+00:00",
    })
    saved = durable_render_queue.get_auto_film_job("owner", "c" * 32)
    assert saved["status"] == "interrupted"
    assert saved["progress"] == 42
    assert saved["cancel_requested"] is True


def test_autofilm_request_accepts_owner_watermark_options():
    request = phase2_studio.AutoFilmRequest(
        topic="भारत", watermark_text="SINTU AI", watermark_position="top_left",
        watermark_opacity=0.6, watermark_logo_data="",
    )
    assert request.watermark_position == "top_left"
    assert request.watermark_opacity == 0.6


def test_local_voice_fallback_uses_piper_and_reports_notice(monkeypatch, tmp_path):
    output = tmp_path / "voice.mp3"
    monkeypatch.setattr(phase2_studio, "_generate_piper_mp3", lambda *args: (2048, []))
    result = phase2_studio._generate_local_voice_fallback(
        "भारत की अर्थव्यवस्था", phase2_studio.VOICE_MAP["priyamvada"], "+0%", output, "Edge failed"
    )
    assert result == (2048, [])
    assert "Piper" in phase2_studio._RENDER_LOCAL.voice_fallback_notice


def test_female_voice_does_not_silently_change_to_espeak(monkeypatch, tmp_path):
    def missing_piper(*args):
        raise HTTPException(status_code=503, detail="Piper model missing")
    monkeypatch.setattr(phase2_studio, "_generate_piper_mp3", missing_piper)
    monkeypatch.setattr(phase2_studio.shutil, "which", lambda _: "/usr/bin/espeak-ng")
    try:
        phase2_studio._generate_local_voice_fallback(
            "भारत की अर्थव्यवस्था", phase2_studio.VOICE_MAP["priyamvada"], "+0%",
            tmp_path / "voice.mp3", "Edge failed",
        )
    except HTTPException as exc:
        assert "speaker बदलना सुरक्षित नहीं होगा" in exc.detail
    else:
        raise AssertionError("Priyamvada must not silently fall back to a different eSpeak speaker")


def test_legacy_start_contract_has_owner_confirmation_and_deduplication():
    from pathlib import Path
    source = Path("app/static/studio_flow.js").read_text(encoding="utf-8")
    assert 'const startConfirmations = new Set(["ok start", "banao"' in source
    assert "legacyOwnerApproved = true" in source
    assert "last.textContent === rendered" in source
    assert 'X-SINTU-Owner-Zero-Cost-Confirm' in source
    assert 'provider:"auto"' in source


def test_primary_workflow_external_handoffs_are_removed():
    from pathlib import Path
    flow = Path("app/static/studio_flow.js").read_text(encoding="utf-8")
    guide = Path("app/static/guide_agent_drawer.js").read_text(encoding="utf-8")
    index = Path("app/static/index.html").read_text(encoding="utf-8")
    phase2 = Path("app/static/phase2.js").read_text(encoding="utf-8")
    assert "Open ChatGPT" not in flow
    assert "https://chatgpt.com/" not in guide
    assert "Google AI Studio — app" not in index
    assert "window.open(\"https://chatgpt.com/\"" not in phase2



def test_guide_director_complete_structured_plan_enables_start_without_ready_marker():
    from pathlib import Path

    source = Path("app/static/guide_agent_drawer.js").read_text(encoding="utf-8")
    helper = source.split("const isProductionPlanReady =", 1)[1].split("const latestApprovedPlan", 1)[0]
    assert "TOPIC" in helper
    assert "FORMAT_ID" in helper
    assert "VISUAL_STYLE" in helper
    assert "DURATION_MINUTES" in helper
    assert "Production Plan तैयार है" in helper
    assert "const approvedPlan=latestApprovedPlan()" in source
    assert "planReady=Boolean(result.plan_ready)||isProductionPlanReady(result.output)" in source
    assert 'startButton.textContent="शुरू करें · Start Video (₹0)"' in source
    assert 'startButton.addEventListener("click",()=>{if(autoBusy||busy)return;$("sgInput").value="OK START";send();})' in source
    assert 'startOptions.headers["X-SINTU-Owner-Zero-Cost-Confirm"]="yes"' in source


def test_guide_chatgpt_handoffs_absent_from_primary_drawer_and_studio_flow():
    from pathlib import Path

    for path in (Path("app/static/guide_agent_drawer.js"), Path("app/static/studio_flow.js")):
        source = path.read_text(encoding="utf-8")
        assert "ChatGPT खोलें" not in source
        assert "Open ChatGPT" not in source
        assert "chatgpt.com" not in source


def test_guide_and_studio_scripts_have_static_cache_busting():
    from pathlib import Path
    import re

    dashboard = Path("app/static/dashboard.html").read_text(encoding="utf-8")
    studio = Path("app/static/studio_flow.html").read_text(encoding="utf-8")
    assert re.search(r'<script\s+src="/static/guide_agent_drawer\.js\?v=[^"]+"', dashboard)
    assert re.search(r'<script\s+src="/static/studio_flow\.js\?v=[^"]+"', studio)



def test_guide_director_prompt_requires_clean_final_plan_ready_marker():
    from pathlib import Path

    source = Path("app/main.py").read_text(encoding="utf-8")
    assert "CRITICAL OUTPUT CONTRACT" in source
    assert r"PLAN_READY: YES\n" in source
    assert "PLAN_READY: YES. " not in source


def test_missing_piper_binary_falls_back_to_espeak_for_pratham(monkeypatch, tmp_path):
    from pathlib import Path

    output = tmp_path / "voice.mp3"

    def missing_piper(*args):
        raise FileNotFoundError(2, "No such file or directory", "piper")

    def fake_run(command, **kwargs):
        if command[1:2] == ["--voices=hi"]:
            return type("Result", (), {
                "returncode": 0,
                "stdout": "Pty Language Age/Gender VoiceName\n 5 hi M default Hindi\n",
                "stderr": "",
            })()
        if "-w" in command:
            Path(command[command.index("-w") + 1]).write_bytes(b"RIFF-wav")
        elif command[0] == "ffmpeg":
            Path(command[-1]).write_bytes(b"\xff\xfb" + b"audio" * 40)
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(phase2_studio, "_generate_piper_mp3", missing_piper)
    monkeypatch.setattr(phase2_studio.shutil, "which", lambda name: "/usr/bin/espeak-ng" if name == "espeak-ng" else None)
    monkeypatch.setattr(phase2_studio.subprocess, "run", fake_run)

    size, boundaries = phase2_studio._generate_local_voice_fallback(
        "भारत की अर्थव्यवस्था", phase2_studio.VOICE_MAP["pratham"], "+0%", output, "Edge websocket failed"
    )

    assert size == output.stat().st_size
    assert size >= 128
    assert boundaries == []
    assert "eSpeak NG" in phase2_studio._RENDER_LOCAL.voice_fallback_notice
    assert "Pratham neural voice नहीं है" in phase2_studio._RENDER_LOCAL.voice_fallback_notice


def test_missing_piper_binary_never_swaps_priyamvada_to_espeak(monkeypatch, tmp_path):
    def missing_piper(*args):
        raise FileNotFoundError(2, "No such file or directory", "piper")

    monkeypatch.setattr(phase2_studio, "_generate_piper_mp3", missing_piper)
    monkeypatch.setattr(phase2_studio.shutil, "which", lambda name: "/usr/bin/espeak-ng" if name == "espeak-ng" else None)

    try:
        phase2_studio._generate_local_voice_fallback(
            "भारत की अर्थव्यवस्था", phase2_studio.VOICE_MAP["priyamvada"], "+0%",
            tmp_path / "voice.mp3", "Edge websocket failed",
        )
    except HTTPException as exc:
        assert "Priyamvada" in exc.detail
        assert "speaker बदलना सुरक्षित नहीं होगा" in exc.detail
    else:
        raise AssertionError("Priyamvada must never be silently replaced by eSpeak male voice")


def test_failed_autofilm_job_keeps_progress_below_100_and_deduplicates_error():
    from pathlib import Path

    source = Path("app/phase2_studio.py").read_text(encoding="utf-8")
    drawer = Path("app/static/guide_agent_drawer.js").read_text(encoding="utf-8")
    assert 'status="failed", progress=min(99, current_progress)' in source
    assert 'status="cancelled" if cancelled else "failed"' in source
    assert 'Auto Film · FAILED · ' in drawer
    assert 'all.indexOf(value)===index' in drawer
    assert 'failed?Math.min(99,progress):progress' in drawer



def test_guide_v2_natural_confirmation_phrases_require_a_complete_saved_plan():
    from app import guide_memory

    plan = {
        "topic": "भारत की अर्थव्यवस्था", "format_id": "youtube-long",
        "visual_style": "2d", "aspect_ratio": "16:9",
        "duration_minutes": 8, "voice": "pratham",
    }
    for phrase in ("Start ok", "Approve ok start", "shuru karo", "OK START"):
        assert guide_memory.classify_intent(phrase, plan) == "CONFIRM_START"
    assert guide_memory.classify_intent("OK START", {}) != "CONFIRM_START"


def test_guide_v2_modify_plan_preserves_every_unchanged_field():
    from app import guide_memory

    original = {
        "topic": "भारत की अर्थव्यवस्था", "format_id": "youtube-long",
        "visual_style": "3d", "aspect_ratio": "16:9",
        "duration_minutes": 12, "voice": "pratham", "audience": "students",
    }
    updated, changes = guide_memory.modify_plan(original, "9:16 karo")
    assert updated["aspect_ratio"] == "9:16"
    for key in ("topic", "format_id", "visual_style", "duration_minutes", "voice", "audience"):
        assert updated[key] == original[key]
    assert changes == ["Aspect ratio → 9:16"]

    short_plan, short_changes = guide_memory.modify_plan(original, "Short 9:16")
    assert short_plan["format_id"] == "youtube-shorts"
    assert short_plan["aspect_ratio"] == "9:16"
    assert short_plan["topic"] == original["topic"]
    assert "Format → YouTube Short" in short_changes


def test_guide_v2_general_chat_is_not_routed_to_production_plan():
    from app import guide_memory
    from pathlib import Path

    assert guide_memory.classify_intent("Explain inflation in simple Hindi", {}) == "GENERAL_CHAT"
    assert guide_memory.classify_intent("भारत की अर्थव्यवस्था पर डॉक्यूमेंट्री बनाओ", {}) == "NEW_VIDEO_PLAN"
    assert guide_memory.classify_intent("brainstorm video ideas", {}) == "BRAINSTORM"
    assert guide_memory.classify_intent("video render failed", {}) == "TECH_HELP"
    source = Path("app/main.py").read_text(encoding="utf-8")
    assert 'task = "Answer the user\'s actual question naturally and concisely. Do not invent a video plan or emit production markers."' in source
    assert 'if intent == "NEW_VIDEO_PLAN":' in source


def test_guide_v2_sqlite_memory_persists_plan_preferences_history_and_job(tmp_path, monkeypatch):
    from app import guide_memory, durable_render_queue

    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    job_id = "d" * 32
    durable_render_queue.save_auto_film_job({
        "job_id": job_id, "owner": "owner-v2", "status": "completed",
        "progress": 100, "message": "verified", "cancel_requested": False,
        "payload": {"topic": "भारत"}, "result": {"video": {
            "asset_id": "asset-v2", "url": "/api/phase2/assets/asset-v2", "size_bytes": 2048,
        }},
    })
    plan = {
        "topic": "भारत", "format_id": "youtube-long", "visual_style": "2d",
        "aspect_ratio": "16:9", "duration_minutes": 5, "voice": "pratham",
    }
    guide_memory.save_turn(
        "owner-v2", "भारत पर video बनाओ", "Plan तैयार", intent="NEW_VIDEO_PLAN",
        provider="groq", active_plan=plan, preferences={"voice": "Pratham"}, last_job_id=job_id,
    )
    session = guide_memory.load_session("owner-v2")
    assert session["active_plan"] == plan
    assert session["preferences"] == {"voice": "Pratham"}
    assert session["last_job_id"] == job_id
    assert [item["role"] for item in session["history"]] == ["user", "assistant"]
    saved_job = durable_render_queue.get_auto_film_job("owner-v2", job_id)
    assert saved_job["status"] == "completed"
    assert saved_job["verified_mp4"]["asset_id"] == "asset-v2"


def test_guide_v2_owner_zero_cost_gate_and_no_external_handoff_are_preserved():
    from pathlib import Path

    main = Path("app/main.py").read_text(encoding="utf-8")
    drawer = Path("app/static/guide_agent_drawer.js").read_text(encoding="utf-8")
    assert 'if not actor.get("is_owner")' in main
    assert "zero_cost_owner_autofilm_allowed" in main
    assert "durable_render_queue.get_auto_film_job(owner_key, last_job_id)" in main
    assert 'action = "cancel_autofilm"' in main
    assert "production_actions_allowed()" in main
    assert "sintu_dual_brain.run_planner" in main
    assert '("groq", "gemini", "local")' in main
    assert "chatgpt.com" not in drawer
    assert "Google Flow" not in drawer



def test_guide_new_chat_clears_plan_and_history_but_preserves_job_and_preferences(tmp_path, monkeypatch):
    from app import guide_memory

    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    plan = {
        "topic": "भारत", "format_id": "youtube-long", "visual_style": "2d",
        "aspect_ratio": "16:9", "duration_minutes": 5, "voice": "pratham",
    }
    guide_memory.save_turn("owner-reset", "create video", "plan", intent="NEW_VIDEO_PLAN",
                           active_plan=plan, preferences={"voice": "Pratham"})
    guide_memory.set_last_job("owner-reset", "e" * 32)
    guide_memory.save_turn("owner-reset", "change to 3D", "updated", intent="MODIFY_PLAN",
                           active_plan={**plan, "visual_style": "3d"}, preferences={"voice": "Priyamvada"})
    guide_memory.reset_conversation("owner-reset")
    session = guide_memory.load_session("owner-reset")
    assert session["active_plan"] == {}
    assert session["history"] == []
    assert session["last_job_id"] == "e" * 32
    assert session["preferences"] == {"voice": "Priyamvada"}


def test_unified_sintu_ai_mobile_chat_task_composer_and_navigation():
    from pathlib import Path

    drawer = Path("app/static/guide_agent_drawer.js").read_text(encoding="utf-8")
    index = Path("app/static/dashboard.html").read_text(encoding="utf-8")
    main = Path("app/main.py").read_text(encoding="utf-8")
    assert 'id="sgChatMode"' in drawer and 'id="sgTaskMode"' in drawer
    assert 'class="sgComposer"' in drawer
    assert 'id="sgAttach"' in drawer and 'id="sgMic"' in drawer
    assert 'id="sgSend"' in drawer and 'id="sgStop"' in drawer
    assert 'id="sgSidebar"' in drawer
    assert 'href="/photos"' in drawer and 'href="/studio-flow"' in drawer
    assert 'guide_agent_drawer.js?v=20261225-8' in index
    assert 'mode:guideMode' in drawer and 'mode == "task"' in main
    assert '/api/studio-flow/guide/history' in main and 'sgHistory' in drawer
    assert "chatgpt.com" not in drawer and "Google Flow" not in drawer
    assert "Pro 🔒" in drawer and "Free ₹0" in drawer


def test_unified_sintu_ai_chat_task_mode_and_mic_permissions():
    from pathlib import Path

    drawer = Path("app/static/guide_agent_drawer.js").read_text(encoding="utf-8")
    assert 'placeholder="Ask SINTU AI..."' in drawer
    assert 'placeholder="Describe video task..."' in drawer
    assert 'window.SpeechRecognition||window.webkitSpeechRecognition' in drawer
    assert 'event.error==="not-allowed"' in drawer
    assert 'Visual inspection is not available through the current configured free-provider route' in drawer


def test_root_is_native_sintu_ai_chat_home_without_dashboard_overlay():
    from pathlib import Path

    index = Path("app/static/index.html").read_text(encoding="utf-8")
    assert 'id="menuButton"' in index
    assert 'SINTU AI' in index and 'Groq ₹0' not in index
    assert "Hi Sintu, what's on your mind?" in index
    assert 'id="chatMode"' in index and 'id="taskMode"' in index
    assert 'id="composer"' in index and 'placeholder="Ask SINTU AI..."' in index
    import re
    assert re.search(r"sintu_home\.css\?v=\d{8}-\d+", index)
    assert re.search(r"sintu_home\.js\?v=\d{8}-\d+", index)
    assert "premium-dashboard" not in index
    assert "premium-bottom-nav" not in index
    assert "guide_agent_drawer.js" not in index


def test_profile_sheet_has_live_health_session_watermark_and_logout_controls():
    from pathlib import Path

    index = Path("app/static/index.html").read_text(encoding="utf-8")
    script = Path("app/static/sintu_home.js").read_text(encoding="utf-8")
    preferences = Path("app/guide_preferences.py").read_text(encoding="utf-8")
    assert 'id="profileTitle"' in index and 'id="providerReadiness"' in index
    assert 'id="watermarkText"' in index and 'id="watermarkCorner"' in index
    assert 'id="watermarkOpacity"' in index and 'id="watermarkPng"' in index
    assert 'id="clearCacheButton"' in index and 'id="logoutButton"' in index
    assert 'request("/api/health")' in script
    assert 'request("/api/auth/session")' in script
    assert 'request("/api/guide/preferences")' in script
    assert 'request("/api/guide/preferences/watermark-png?' in script
    assert "watermark_text" in preferences and "watermark_corner" in preferences
    assert "watermark_opacity" in preferences and "watermark_png_path" in preferences


def test_service_worker_invalidates_old_caches_and_never_caches_html():
    from pathlib import Path

    sw = Path("app/static/sw.js").read_text(encoding="utf-8")
    register = Path("app/static/register-sw.js").read_text(encoding="utf-8")
    main = Path("app/main.py").read_text(encoding="utf-8")
    import re
    assert re.search(r'CACHE_NAME = "sintu-studio-shell-v\d+"', sw)
    assert "keys.filter(key => key !== CACHE_NAME).map(key => caches.delete(key))" in sw
    assert 'url.pathname === "/index.html"' in sw
    assert 'fetch(new Request(request, { cache: "no-store" }))' in sw
    assert 'updateViaCache: "none"' in register
    assert 'Cache-Control' in main and 'no-store, no-cache, must-revalidate, max-age=0' in main
    assert 'def legacy_dashboard()' in main and 'STATIC / "dashboard.html"' in main


def test_native_home_preserves_zero_cost_paid_lock_and_no_external_ai_handoff():
    from pathlib import Path

    index = Path("app/static/index.html").read_text(encoding="utf-8")
    script = Path("app/static/sintu_home.js").read_text(encoding="utf-8")
    main = Path("app/main.py").read_text(encoding="utf-8")
    assert "Free ₹0" in index and "Paid APIs Locked" in index
    assert "Paid APIs remain disabled" in script
    assert "zero_cost_owner_autofilm_allowed" in main
    assert "chatgpt.com" not in index + script
    assert "Google Flow" not in index + script


def test_local_owner_profile_preferences_have_stable_id_without_authentication():
    from types import SimpleNamespace
    from app import guide_preferences

    local_owner = SimpleNamespace(state=SimpleNamespace(user={
        "id": 0, "is_owner": True, "username": "local", "role": "admin",
    }))
    assert guide_preferences._owner_id(local_owner) == 1

    anonymous = SimpleNamespace(state=SimpleNamespace(user={
        "id": 0, "is_owner": False,
    }))
    try:
        guide_preferences._owner_id(anonymous)
    except HTTPException as exc:
        assert exc.status_code == 401
    else:
        raise AssertionError("An anonymous non-owner must not access owner watermark settings")
