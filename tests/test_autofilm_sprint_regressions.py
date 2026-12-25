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
    assert "planReady=isProductionPlanReady(result.output)" in source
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

    dashboard = Path("app/static/index.html").read_text(encoding="utf-8")
    studio = Path("app/static/studio_flow.html").read_text(encoding="utf-8")
    assert re.search(r'<script\s+src="/static/guide_agent_drawer\.js\?v=[^"]+"', dashboard)
    assert re.search(r'<script\s+src="/static/studio_flow\.js\?v=[^"]+"', studio)



def test_guide_director_prompt_requires_clean_final_plan_ready_marker():
    from pathlib import Path

    source = Path("app/main.py").read_text(encoding="utf-8")
    assert "CRITICAL OUTPUT CONTRACT" in source
    assert r"PLAN_READY: YES\n" in source
    assert "PLAN_READY: YES. " not in source
