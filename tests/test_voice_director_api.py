import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app import main


def _client(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_OWNER_OTP_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    monkeypatch.setenv("SINTU_EXTERNAL_PUBLISHING_ENABLED", "false")
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "voice-api-test.sqlite3")
    main._LOGIN_LIMITER.reset()
    main._FIREWALL_LIMITER.reset()
    main.init_db()
    return TestClient(main.app)


def _voice_payload():
    return {
        "characters": [{
            "character_id": "narrator-1",
            "name": "Narrator",
            "age_group": "adult",
            "gender": "male",
            "role": "documentary narrator",
        }],
        "dialogue_segments": [{
            "segment_id": "dialogue-1",
            "character_id": "narrator-1",
            "scene_index": 1,
            "text": "यह कहानी एक ऐतिहासिक घटना से शुरू होती है।",
            "emotion": "serious",
            "offset_seconds": 0.2,
        }],
    }


def _fake_mix(tmp_path, captured):
    audio_path = tmp_path / f"{uuid.uuid4().hex}.wav"
    audio_path.write_bytes(b"RIFF" + b"\x00" * 64)

    def mix(characters, segments, scene_durations, **kwargs):
        captured["characters"] = characters
        captured["segments"] = segments
        captured["scene_durations"] = scene_durations
        captured["owner_is_verified"] = kwargs["owner_is_verified"]
        return {
            "audio_path": audio_path,
            "temporary_paths": [audio_path],
            "duration_seconds": sum(scene_durations),
            "provider": "Local Piper TTS",
            "format": "WAV / PCM s16le / 48 kHz stereo",
        }

    return audio_path, mix


def test_storyboard_render_api_connects_dialogue_and_preserves_cleanup(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    captured = {}
    audio_path, fake_mix = _fake_mix(tmp_path, captured)
    monkeypatch.setattr(main, "synthesize_dialogue_track", fake_mix)

    def fake_render(title, scenes, seconds, **kwargs):
        captured["audio_path"] = kwargs["audio_path"]
        return {"video_id": "a" * 32, "url": "/api/videos/" + "a" * 32}

    monkeypatch.setattr(main, "render_storyboard", fake_render)
    response = client.post("/api/render", json={
        "title": "Hindi dialogue render",
        "scenes": ["एक दृश्य"],
        "seconds_per_scene": 4,
        **_voice_payload(),
    })

    assert response.status_code == 200, response.text
    assert captured["scene_durations"] == [4.0]
    assert captured["owner_is_verified"] is True
    assert captured["segments"][0]["scene_index"] == 1
    assert captured["audio_path"] == audio_path
    assert response.json()["dialogue_voice_director"]["provider"] == "Local Piper TTS"
    assert not audio_path.exists()


def test_mixed_image_video_timeline_uses_actual_trimmed_scene_durations(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    image_dir = tmp_path / "images"
    video_dir = tmp_path / "generated_ai_videos"
    image_dir.mkdir()
    video_dir.mkdir()
    image_id = "b" * 32
    video_id = "c" * 32
    (image_dir / f"{image_id}.jpg").write_bytes(b"image-fixture")
    (video_dir / f"{video_id}.mp4").write_bytes(b"video-fixture")
    monkeypatch.setattr(main, "IMAGE_DIR", image_dir)
    monkeypatch.setattr(main, "AI_VIDEO_DIR", video_dir)
    monkeypatch.setattr(main, "probe_media_duration", lambda path: 5.0)

    captured = {}
    audio_path, fake_mix = _fake_mix(tmp_path, captured)
    monkeypatch.setattr(main, "synthesize_dialogue_track", fake_mix)

    def fake_mixed(items, title, scenes, **kwargs):
        captured["items"] = items
        captured["audio_path"] = kwargs["audio_path"]
        return {"video_id": "d" * 32, "url": "/api/videos/" + "d" * 32}

    monkeypatch.setattr(main, "render_mixed_timeline", fake_mixed)
    response = client.post("/api/render", json={
        "title": "Mixed Hindi dialogue",
        "scenes": ["Still scene", "Trimmed motion scene"],
        "timeline_items": [
            {"kind": "image", "asset_id": image_id, "duration": 3, "transition": "cut"},
            {"kind": "video", "asset_id": video_id, "trim_start": 1, "trim_end": 4,
             "audio_volume": 0.5, "transition": "fade"},
        ],
        **_voice_payload(),
    })

    assert response.status_code == 200, response.text
    assert captured["scene_durations"] == [3.0, 3.0]
    assert captured["audio_path"] == audio_path
    assert [item["kind"] for item in captured["items"]] == ["image", "video"]
    assert response.json()["dialogue_voice_director"]["provider"] == "Local Piper TTS"
    assert not audio_path.exists()


def test_render_api_requires_characters_and_dialogue_segments_together(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    response = client.post("/api/render", json={
        "title": "Incomplete dialogue",
        "scenes": ["एक दृश्य"],
        "characters": _voice_payload()["characters"],
    })
    assert response.status_code == 422


def test_voice_profile_capability_api_reports_real_installed_state(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "list_voice_profile_capabilities", lambda: {
        "profiles": [{
            "profile_id": "pratham-adult-male",
            "display_name": "Pratham",
            "gender": "male",
            "age_groups": ["adult"],
            "roles": None,
            "engine": "Piper TTS",
            "installed": False,
            "capability_source": "built_in_profile",
            "supported_emotions": [],
        }],
        "profile_count": 1,
        "available_age_groups": [],
        "unsupported_age_groups": ["adult", "adolescent", "child", "elderly"],
        "emotion_controls_available": False,
        "identity_level": "stable_profile_assignment_only",
        "biometric_voice_verification": False,
        "dialogue_provider_policy": "local Piper only; no eSpeak or paid/cloud fallback",
    })
    response = client.get("/api/voice/profiles")
    assert response.status_code == 200
    body = response.json()
    assert body["profiles"][0]["installed"] is False
    assert body["emotion_controls_available"] is False
    assert "child" in body["unsupported_age_groups"]


def test_voice_profile_capability_api_fails_closed_on_bad_config(tmp_path, monkeypatch):
    client = _client(tmp_path, monkeypatch)
    monkeypatch.setattr(
        main, "list_voice_profile_capabilities",
        lambda: (_ for _ in ()).throw(ValueError("voice profile configuration invalid")),
    )
    response = client.get("/api/voice/profiles")
    assert response.status_code == 503
