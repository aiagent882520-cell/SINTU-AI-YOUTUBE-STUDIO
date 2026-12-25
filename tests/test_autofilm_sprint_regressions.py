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
