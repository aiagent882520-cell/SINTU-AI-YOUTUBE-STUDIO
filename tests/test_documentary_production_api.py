"""HTTP acceptance for the durable documentary media queue contract."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import main


def test_documentary_factory_api_durably_queues_owner_approved_media(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The HTTP route queues work; the background worker owns rendering."""
    run_id = "a" * 32
    run = {
        "status": "completed",
        "format_id": "documentary",
        "topic": "भारत के ऐतिहासिक किले",
        "result": {"deliverables": {}},
        "pipeline_stages": [{"stage_id": "owner_review", "status": "completed"}],
    }
    queued = {
        "id": "media-job-123",
        "status": "queued",
    }
    captured: dict = {}

    def fake_enqueue(owner, project_id, payload, *, max_attempts, idempotency_key):
        captured.update({
            "owner": owner,
            "project_id": project_id,
            "payload": payload,
            "max_attempts": max_attempts,
            "idempotency_key": idempotency_key,
        })
        return queued

    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setattr(main, "get_production_run", lambda *_args: run)
    monkeypatch.setattr(main.durable_render_queue, "enqueue", fake_enqueue)
    monkeypatch.setattr(main, "client_address_allowed", lambda *_args: True)
    monkeypatch.setattr(main, "production_actions_allowed", lambda: True)
    monkeypatch.setattr(main, "recover_interrupted_runs", lambda: None)
    monkeypatch.setattr(main.durable_render_queue, "recover_expired_leases", lambda: None)
    monkeypatch.setattr(main.production_factory_supervisor, "start", lambda: None)
    monkeypatch.setattr(main.production_factory_supervisor, "stop", lambda: None)
    monkeypatch.setattr(main, "start_flow_auto_import", lambda *_args: None)
    monkeypatch.setattr(main, "stop_flow_auto_import", lambda: None)

    media_input = {
        "scene_prompts": [f"Documentary scene {index}" for index in range(15)],
        "narration": "भारत के ऐतिहासिक किलों की कहानी।",
        "subtitles": ["इतिहास की एक झलक।"] * 15,
        "burn_subtitles": True,
        "sound_effects_enabled": True,
        "seconds_per_scene": 4,
        "resolution": "720x1280",
        "fps": 24,
        "quality": "standard",
    }

    with TestClient(main.app) as client:
        response = client.post(
            f"/api/production/runs/{run_id}/produce-media",
            json=media_input,
        )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result == {
        "run_id": run_id,
        "queue_id": "media-job-123",
        "queue_status": "queued",
        "status_url": "/api/production/media-jobs/media-job-123",
        "cancel_url": "/api/production/media-jobs/media-job-123/cancel",
        "detail": (
            "Media job durably queued. The local worker will execute it "
            "after Owner approval and revalidate all evidence gates."
        ),
        "published": False,
    }
    assert captured["owner"] == "local"
    assert captured["project_id"] == main.MEDIA_PROJECT_PREFIX + run_id
    assert captured["payload"]["run_id"] == run_id
    # The API persists the complete validated Pydantic model, including its
    # defaults, so queued workers receive a stable, explicit render contract.
    assert captured["payload"]["media_input"] == {
        **media_input,
        "camera_directions": [],
        "camera_direction": None,
        "scene_transitions": [],
        "sound_effects_volume": 0.18,
        "voice": "male",
    }
    assert captured["max_attempts"] == 2
    assert captured["idempotency_key"] == "production-media:" + run_id


def test_documentary_scene_count_gate_requires_exactly_15_prompts():
    prompts = [f"Distinct documentary scene {index}" for index in range(15)]
    assert main._documentary_scene_count_error("documentary", prompts) is None
    assert "exactly 15" in main._documentary_scene_count_error("documentary", prompts[:14])
    assert "exactly 15" in main._documentary_scene_count_error("documentary", prompts + ["extra scene"])
    assert "unique scene prompts" in main._documentary_scene_count_error("documentary", prompts[:-1] + [prompts[0]])
    assert main._documentary_scene_count_error("shorts", prompts[:5]) is None


def test_documentary_image_gate_rejects_procedural_and_stock_fallbacks():
    assert main._documentary_image_requirement_error({
        "ai_available": False,
        "local_available": True,
        "local_engine": "SINTU Procedural Art (offline)",
        "local_diagnostics": {"reason": "ComfyUI is unavailable."},
    }) == (
        "Documentary production requires real local ComfyUI AI images for every scene; "
        "procedural artwork is not accepted as AI. ComfyUI is unavailable."
    )
    assert main._documentary_image_requirement_error({
        "ai_available": True,
        "local_available": True,
        "ai_engine": "ComfyUI (local generative AI)",
    }) is None


def test_documentary_voice_gate_rejects_espeak_and_accepts_piper():
    health = {"local_voices": {
        "male": {"available": True, "engine": "eSpeak NG Hindi"},
        "female": {"available": True, "engine": "Piper TTS"},
    }}
    assert main._documentary_voice_requirement_error("documentary", health, "male")
    assert main._documentary_voice_requirement_error("documentary", health, "female") is None
    assert main._documentary_voice_requirement_error("2d-cartoon", health, "male") is None



def test_documentary_video_gate_rejects_still_image_slideshow_fallback():
    assert main._documentary_video_requirement_error({
        "local_image_to_video_available": False,
        "local_image_to_video_diagnostics": {"reason": "ComfyUI I2V workflow is unavailable."},
    }) == (
        "Documentary production requires real local AI image-to-video motion for every scene; "
        "still-image camera pans and procedural slideshow output are not accepted. "
        "ComfyUI I2V workflow is unavailable."
    )
    assert main._documentary_video_requirement_error({
        "local_image_to_video_available": True,
    }) is None



def test_cinematic_video_gate_rejects_still_image_slideshow_fallback():
    assert main._cinematic_video_requirement_error({
        "local_image_to_video_available": False,
        "local_image_to_video_diagnostics": {"reason": "I2V model is not installed."},
    }) == (
        "AI cinematic video production requires real local image-to-video motion for every scene; "
        "still-image camera pans and slideshow output are not accepted as AI video. "
        "I2V model is not installed."
    )
    assert main._cinematic_video_requirement_error({
        "local_image_to_video_available": True,
    }) is None



def test_cinematic_image_gate_rejects_procedural_illustration_fallback():
    assert main._cinematic_image_requirement_error({
        "ai_available": False,
        "local_available": True,
        "local_engine": "SINTU Procedural Art (offline)",
        "local_diagnostics": {"reason": "ComfyUI is offline."},
    }) == (
        "AI cinematic production requires real local ComfyUI generative-AI images for every scene; "
        "procedural illustrations are not accepted as AI images. ComfyUI is offline."
    )
    assert main._cinematic_image_requirement_error({
        "ai_available": True,
        "local_available": True,
        "ai_engine": "ComfyUI (local generative AI)",
    }) is None
