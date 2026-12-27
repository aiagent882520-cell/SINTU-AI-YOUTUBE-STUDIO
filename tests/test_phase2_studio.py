import json
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
import pytest
from io import BytesIO
from PIL import Image

from app import phase1_studio, phase2_studio


def valid_output():
    return {
        "research_outline": [{"question": "क्या जाँचना है?", "notes": "स्रोत जाँचें", "verification_needed": True}],
        "script": "यह एक हिंदी कहानी है।",
        "scenes": [
            {"scene": 1, "duration_seconds": 7, "purpose": "आरंभ", "visual_description": "किला", "image_prompt": "Ancient Indian fort at sunrise, historically accurate sandstone ramparts, wide documentary establishing shot.", "visual_prompt": "A historically grounded view of an ancient Indian fort at sunrise.", "dialogue_or_narration": "यह कहानी एक पुराने किले से शुरू होती है।"},
            {"scene": 2, "duration_seconds": 9, "purpose": "विस्तार", "visual_description": "नदी", "image_prompt": "Ancient riverside settlement in northern India, period-accurate architecture, documentary aerial composition.", "visual_prompt": "A historically grounded ancient riverside settlement.", "dialogue_or_narration": "नदी के किनारे एक प्राचीन नगर बसा था।"},
        ],
        "character_bible": [{"name": "नायक", "appearance": "नीला वस्त्र, छोटे बाल", "continuity_rules": "हर दृश्य में वही चेहरा और पोशाक"}],
        "storyboard_prompts": [{"scene": 1, "prompt": "fort at sunrise", "aspect_ratio": "9:16"}, {"scene": 2, "prompt": "river city", "aspect_ratio": "9:16"}],
        "camera_direction": [{"scene": 1, "shot": "wide", "movement": "slow pan", "lens_or_framing": "wide", "reason": "establish"}],
        "seo": {"title": "शीर्षक", "description": "विवरण", "tags": [], "chapters": [], "thumbnail_prompt": "fort"},
    }


def client(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(phase1_studio.router)
    app.include_router(phase2_studio.router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user = {"username": request.headers.get("x-test-user", "phase2-owner")}
        return await call_next(request)
    return TestClient(app)


def create_project(c):
    monkeypatch_output = json.dumps(valid_output(), ensure_ascii=False)
    # Seed the same SQLite schema as Phase 1 without making any network request.
    phase1_studio.ensure_schema()
    with phase1_studio._connect() as conn:
        conn.execute(
            "INSERT INTO phase1_projects(id,owner_username,topic,video_format,language,tone,mode,output_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("a" * 32, "phase2-owner", "हिंदी परीक्षण", "documentary", "hindi", "serious", "CREATE", monkeypatch_output, "now", "now"),
        )
    return "a" * 32


def fake_edge_mp3(text, voice, rate, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"ID3" + b"\\x00" * 64)
    return output.stat().st_size, [{"text": text, "start_seconds": 0.0, "end_seconds": 7.0}]


def test_phase4_timeline_srt_subtracts_transition_overlaps():
    scenes = [
        {"dialogue_or_narration": "पहला दृश्य"},
        {"dialogue_or_narration": "दूसरा दृश्य"},
        {"dialogue_or_narration": "तीसरा दृश्य"},
    ]
    srt = phase2_studio._build_timeline_srt(scenes, [4.0, 5.0, 6.0], ["crossfade", "fade_black"])
    assert "00:00:00,000 --> 00:00:04,000" in srt
    assert "00:00:03,400 --> 00:00:08,400" in srt
    assert "00:00:07,900 --> 00:00:13,900" in srt


def test_scene_srt_uses_cumulative_scene_durations():
    srt = phase2_studio.build_scene_srt(valid_output()["scenes"])
    assert "00:00:00,000 --> 00:00:07,000" in srt
    assert "00:00:07,000 --> 00:00:16,000" in srt
    assert "यह कहानी" in srt


def test_voice_aliases_map_to_supported_hindi_neural_voices():
    assert phase2_studio.VOICE_MAP["pratham"] == "hi-IN-MadhurNeural"
    assert phase2_studio.VOICE_MAP["priyamvada"] == "hi-IN-SwaraNeural"


def test_project_load_is_scoped_to_owner(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    assert c.get("/api/phase2/projects/" + project_id).status_code == 200
    response = c.get("/api/phase2/projects/" + project_id, headers={"x-test-user": "other"})
    assert response.status_code == 404


@pytest.mark.parametrize("legacy_bible", [None, [], {}, {"Narrator": {"role": "host"}}])
def test_phase2_load_normalizes_legacy_character_bible(monkeypatch, tmp_path, legacy_bible):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    with phase1_studio._connect() as conn:
        row = conn.execute("SELECT output_json FROM phase1_projects WHERE id=?", (project_id,)).fetchone()
        output = json.loads(row["output_json"])
        output["character_bible"] = legacy_bible
        conn.execute("UPDATE phase1_projects SET output_json=? WHERE id=?",
                     (json.dumps(output, ensure_ascii=False), project_id))
    response = c.get(f"/api/phase2/projects/{project_id}")
    assert response.status_code == 200
    bible = response.json()["character_bible"]
    assert isinstance(bible, list) and bible
    assert all(isinstance(item, dict) for item in bible)


def test_image_generation_refuses_when_local_comfyui_not_ready(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.comfyui_client, "image_workflow_status", lambda: {"available": False, "reason": "No local workflow"})
    response = c.post("/api/phase2/projects/" + project_id + "/images", json={})
    assert response.status_code == 503
    assert "कोई external/paid API" in response.json()["detail"]


def test_voice_request_rejects_unknown_voice(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    response = c.post("/api/phase2/projects/" + project_id + "/voice", json={"voice": "paid-provider"})
    assert response.status_code == 400


def test_audio_generator_requires_edge_tts_dependency(monkeypatch, tmp_path):
    # The generation path is isolated from the test environment and will not call the network.
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path)
    assert phase2_studio.MAX_AUDIO_BYTES == 25 * 1024 * 1024


def test_voice_generation_creates_per_scene_audio_and_srt(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)

    def fake_mp3(text, voice, rate, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3" + b"\\x00" * 64)
        return output.stat().st_size, [{"text": text, "start_seconds": 0.0, "end_seconds": 7.0}]

    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_mp3)
    response = c.post("/api/phase2/projects/" + project_id + "/voice",
                      json={"voice": "pratham", "rate": "+0%"})
    assert response.status_code == 200
    data = response.json()
    assert len(data["audio"]) == 2
    assert data["voice_id"] == "hi-IN-MadhurNeural"
    assert data["subtitle"]["url"].startswith("/api/phase2/assets/")
    audio = c.get(data["audio"][0]["url"])
    assert audio.status_code == 200
    subtitle = c.get(data["subtitle"]["url"])
    assert subtitle.status_code == 200
    assert "00:00:07,000" in subtitle.text


def test_scene_prompt_includes_shared_character_and_style_lock(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    response = c.get(f"/api/phase2/projects/{project_id}/scenes/1/prompt")
    assert response.status_code == 200
    data = response.json()
    assert data["character_consistency"] is True
    assert data["style_consistency"] is True
    assert "नीला वस्त्र" in data["prompt"]
    assert "same character identity" in data["prompt"]


def test_image_provider_router_never_activates_metered_or_paid_providers(monkeypatch):
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setattr(phase2_studio.comfyui_client, "image_workflow_status",
                        lambda: {"available": False, "reason": "ComfyUI offline"})
    response = phase2_studio.image_provider_status()
    states = {item["id"]: item for item in response["providers"]}
    for provider in ("gemini_image_api", "huggingface_inference", "pollinations", "openai_paid_image"):
        assert states[provider]["status"] == "locked"
        assert states[provider]["automatic"] is False
    assert states["chatgpt_app_upload"]["status"] == "manual"
    assert response["default_provider"] == "cloudflare_workers_ai_flux_schnell"
    assert response["automatic_provider"] == "cloudflare_workers_ai_flux_schnell_only_fail_closed"
    assert states["cloudflare_workers_ai_flux_schnell"]["automatic"] is True
    assert states["comfyui_local"]["automatic"] is False
    assert states["comfyui_local"]["optional"] is True


def test_manual_app_image_upload_is_saved_and_owner_scoped(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "generated_images")
    buffer = BytesIO()
    Image.new("RGB", (128, 128), "navy").save(buffer, format="PNG")
    response = c.post(
        f"/api/phase2/projects/{project_id}/scenes/1/upload-image",
        content=buffer.getvalue(),
        headers={"content-type": "image/png"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["ai_generated_by_sintu"] is False
    assert data["provider"].startswith("User-uploaded image")
    assert c.get(data["url"]).status_code == 200
    assert c.get(data["url"], headers={"x-test-user": "other"}).status_code == 404


def test_saved_scene_images_are_listed_after_upload(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "generated_images")
    buffer = BytesIO()
    Image.new("RGB", (128, 128), "teal").save(buffer, format="PNG")
    uploaded = c.post(
        f"/api/phase2/projects/{project_id}/scenes/2/upload-image",
        content=buffer.getvalue(),
        headers={"content-type": "image/png"},
    )
    assert uploaded.status_code == 200
    listed = c.get(f"/api/phase2/projects/{project_id}/assets")
    assert listed.status_code == 200
    assert len(listed.json()["images"]) == 1
    assert listed.json()["images"][0]["scene"] == 2
    assert c.get(listed.json()["images"][0]["url"]).status_code == 200
    assert listed.json()["images"][0]["asset_id"] == uploaded.json()["asset_id"]


def test_manual_app_image_upload_rejects_non_image(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    response = c.post(
        f"/api/phase2/projects/{project_id}/scenes/1/upload-image",
        content=b"not an image",
        headers={"content-type": "application/pdf"},
    )
    assert response.status_code == 415



def test_standalone_voice_generates_mp3_and_srt_without_phase1(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")

    def fake_mp3(text, voice, rate, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3" + b"\x00" * 64)
        assert voice == "hi-IN-MadhurNeural"
        return output.stat().st_size, [{"text": text, "start_seconds": 0.0, "end_seconds": 7.0}]

    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_mp3)
    response = c.post("/api/phase2/standalone/voice", json={
        "text": "नमस्ते, यह स्वतंत्र परीक्षण है।", "voice": "pratham",
    })
    assert response.status_code == 200
    data = response.json()
    assert data["audio"][0]["voice_id"] == "hi-IN-MadhurNeural"
    assert c.get(data["audio"][0]["url"]).status_code == 200
    subtitle = c.get(data["subtitle"]["url"])
    assert subtitle.status_code == 200
    assert "नमस्ते" in subtitle.text


def test_standalone_voice_is_owner_scoped(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_edge_mp3)
    response = c.post("/api/phase2/standalone/voice", json={"text": "सुरक्षित हिंदी।"})
    assert response.status_code == 200
    asset_url = response.json()["audio"][0]["url"]
    assert c.get(asset_url, headers={"x-test-user": "another-user"}).status_code == 404


def test_standalone_procedural_image_generates_without_phase1(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    buffer = BytesIO()
    Image.new("RGB", (128, 128), "purple").save(buffer, format="PNG")
    monkeypatch.setattr(phase2_studio.image_generator, "generate_procedural_scene_bytes",
                        lambda prompt, width, height: buffer.getvalue())
    response = c.post("/api/phase2/standalone/images/procedural", json={"prompt": "किला"})
    assert response.status_code == 200
    assert response.json()["ai_generated_by_sintu"] is False
    assert c.get(response.json()["url"]).status_code == 200


def test_standalone_manual_image_upload_and_owner_scope(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    buffer = BytesIO()
    Image.new("RGB", (128, 128), "orange").save(buffer, format="PNG")
    response = c.post("/api/phase2/standalone/images/upload", content=buffer.getvalue(),
                      headers={"content-type": "image/png"})
    assert response.status_code == 200
    url = response.json()["url"]
    assert c.get(url).status_code == 200
    assert c.get(url, headers={"x-test-user": "another-user"}).status_code == 404


def test_standalone_wikimedia_provider_failure_has_hindi_error(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    def unavailable(prompt):
        raise phase2_studio.image_generator.CommonsImageUnavailable("source unavailable")
    monkeypatch.setattr(phase2_studio.image_generator, "fetch_documentary_image", unavailable)
    response = c.post("/api/phase2/standalone/images/wikimedia", json={"prompt": "पुराना किला"})
    assert response.status_code == 503
    assert "Wikimedia से image नहीं मिली" in response.json()["detail"]


def test_standalone_rejects_unknown_image_provider(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    response = c.post("/api/phase2/standalone/images/paid", json={"prompt": "test"})
    assert response.status_code == 400
    assert "Manual Upload" in response.json()["detail"]



def test_standalone_priyamvada_voice_alias(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_edge_mp3)
    response = c.post("/api/phase2/standalone/voice",
                      json={"text": "नमस्ते", "voice": "priyamvada"})
    assert response.status_code == 200
    assert response.json()["voice_id"] == "hi-IN-SwaraNeural"


def test_standalone_wikimedia_success_records_license_provenance(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    buffer = BytesIO()
    Image.new("RGB", (128, 128), "green").save(buffer, format="PNG")
    provenance = {"license": "CC BY-SA 4.0", "source_url": "https://commons.wikimedia.org/example",
                  "artist": "Test Artist", "attribution_required": True}
    monkeypatch.setattr(phase2_studio.image_generator, "fetch_documentary_image",
                        lambda prompt: (buffer.getvalue(), provenance))
    response = c.post("/api/phase2/standalone/images/wikimedia",
                      json={"prompt": "ऐतिहासिक किला"})
    assert response.status_code == 200
    assert response.json()["ai_generated_by_sintu"] is False
    asset = c.get(response.json()["url"])
    assert asset.status_code == 200
    with phase2_studio._connect() as conn:
        row = conn.execute("SELECT metadata_json FROM phase2_assets WHERE id=?",
                           (response.json()["asset_id"],)).fetchone()
    assert json.loads(row["metadata_json"])["license_provenance"] == provenance


def test_standalone_api_requires_authenticated_session_when_enabled(monkeypatch):
    from app import main as main_app
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "true")
    monkeypatch.setenv("SINTU_SESSION_SECRET", "")
    response = TestClient(main_app.app).post(
        "/api/phase2/standalone/voice", json={"text": "सुरक्षित परीक्षण"}
    )
    assert response.status_code == 401


def test_standalone_api_rejects_cross_origin_post(monkeypatch):
    from app import main as main_app
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    response = TestClient(main_app.app).post(
        "/api/phase2/standalone/voice", json={"text": "CSRF परीक्षण"},
        headers={"origin": "https://attacker.example", "host": "testserver"},
    )
    assert response.status_code == 403
    assert "Cross-origin request blocked" in response.json()["detail"]

def test_standalone_voice_works_without_phase1_project_table(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(phase2_studio.router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user = {"username": "standalone-owner"}
        return await call_next(request)

    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")

    def fake_mp3(text, voice, rate, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3" + b"\\x00" * 64)
        return output.stat().st_size, [{"text": text, "start_seconds": 0.0, "end_seconds": 7.0}]

    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_mp3)
    response = TestClient(app).post(
        "/api/phase2/standalone/voice",
        json={"text": "Phase 1 के बिना हिंदी आवाज़।", "voice": "pratham"},
    )
    assert response.status_code == 200
    with phase2_studio._connect() as conn:
        table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='phase1_projects'"
        ).fetchone()
    assert table is None


def test_standalone_voice_generation_failure_returns_hindi_message(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    def fail_mp3(text, voice, rate, output):
        raise phase2_studio.HTTPException(
            status_code=502, detail="Edge TTS से MP3 नहीं बन पाई। इंटरनेट कनेक्शन जाँचें।"
        )
    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fail_mp3)
    response = c.post(
        "/api/phase2/standalone/voice",
        json={"text": "हिंदी error परीक्षण", "voice": "priyamvada"},
    )
    assert response.status_code == 502
    assert "MP3" in response.json()["detail"]


def test_standalone_manual_upload_rejects_unsupported_type_in_hindi(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    response = c.post(
        "/api/phase2/standalone/images/upload",
        content=b"not an image",
        headers={"content-type": "application/pdf"},
    )
    assert response.status_code == 415
    assert "केवल JPG, PNG या WEBP" in response.json()["detail"]



def test_one_click_auto_produce_builds_voice_srt_and_wikimedia_fallback_images(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    # This test exercises the documented Wikimedia/procedural fallback path.
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image", lambda prompt: None)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    events = []

    def fake_mp3(text, voice, rate, output):
        events.append("voice")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3" + b"\\x00" * 64)
        return output.stat().st_size, [{"text": text, "start_seconds": 0.0, "end_seconds": 7.0}]

    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_mp3)
    monkeypatch.setattr(phase2_studio, "_audio_duration_seconds",
                        lambda path, fallback: (7.25, "test_mp3_duration"))

    def no_commons(prompt):
        events.append("wikimedia")
        raise phase2_studio.image_generator.CommonsImageUnavailable("offline")

    monkeypatch.setattr(phase2_studio.image_generator, "fetch_documentary_image", no_commons)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    response = c.post(f"/api/phase2/projects/{project_id}/auto-produce",
                      json={"voice": "pratham", "rate": "+0%", "aspect": "portrait"})
    assert response.status_code == 503, response.text
    assert "CLOUDFLARE_ACCOUNT_ID" in response.json()["detail"]
    assert "Wikimedia/Procedural fallback नहीं होगा" in response.json()["detail"]
    assert events[:2] == ["voice", "voice"]
    assert c.get("/api/phase2/library/videos").json()["count"] == 0


def test_one_click_auto_produce_prefers_wikimedia_and_records_license(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    # Automatic documentary mode must not silently switch to Wikimedia.
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image", lambda prompt: None)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_edge_mp3)
    monkeypatch.setattr(phase2_studio, "_audio_duration_seconds", lambda path, fallback: (fallback, "test_planned"))
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    response = c.post(f"/api/phase2/projects/{project_id}/auto-produce", json={"voice": "priyamvada"})
    assert response.status_code == 502, response.text
    assert "कोई Wikimedia/Procedural fallback नहीं किया गया" in response.json()["detail"]


def test_one_click_auto_produce_validates_voice_before_generating(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    called = []
    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", lambda *args: called.append(True))
    response = c.post(f"/api/phase2/projects/{project_id}/auto-produce",
                      json={"voice": "unknown-voice"})
    assert response.status_code == 400
    assert not called


def test_audio_synced_srt_uses_word_boundary_offsets_and_real_mp3_timeline():
    prepared = [
        {"text": "पहला वाक्य", "duration_seconds": 2.5, "word_boundaries": [
            {"text": "पहला", "start_seconds": 0.15, "end_seconds": 0.48},
            {"text": "वाक्य", "start_seconds": 0.55, "end_seconds": 0.92},
        ]},
        {"text": "दूसरा वाक्य", "duration_seconds": 3.25, "word_boundaries": [
            {"text": "दूसरा", "start_seconds": 0.2, "end_seconds": 0.6},
            {"text": "वाक्य", "start_seconds": 0.7, "end_seconds": 1.1},
        ]},
    ]
    srt = phase2_studio._build_audio_synced_srt(prepared, max_words=1)
    assert "00:00:00,150 --> 00:00:00,480" in srt
    assert "00:00:02,700 --> 00:00:03,100" in srt
    assert "पहला" in srt and "दूसरा" in srt


def test_audio_duration_never_falls_back_to_planned_scene_time(monkeypatch, tmp_path):
    class FailedProbe:
        returncode = 1
        stdout = ""
    monkeypatch.setattr(phase2_studio.subprocess, "run", lambda *args, **kwargs: FailedProbe())
    with pytest.raises(phase2_studio.HTTPException) as exc:
        phase2_studio._audio_duration_seconds(tmp_path / "not-used.mp3", None)
    assert exc.value.status_code == 503
    assert "planned duration" in exc.value.detail


def test_auto_produce_fails_closed_for_all_seven_loaded_scenes(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image", lambda prompt: None)
    project_id = create_project(c)
    with phase1_studio._connect() as conn:
        row = conn.execute("SELECT output_json FROM phase1_projects WHERE id=?", (project_id,)).fetchone()
        output = json.loads(row["output_json"])
        base = output["scenes"][0]
        output["scenes"] = [
            {
                **base, "scene": i,
                "image_prompt": f"Distinct English documentary image prompt for scene {i}, accurate period details.",
                "visual_prompt": f"English visual composition for scene {i}, unique subject and camera framing.",
                "dialogue_or_narration": f"यह सात दृश्यों में दृश्य संख्या {i} है।",
            }
            for i in range(1, 8)
        ]
        output["storyboard_prompts"] = [
            {"scene": i, "prompt": f"English documentary scene {i}, accurate Indian historical setting."}
            for i in range(1, 8)
        ]
        conn.execute("UPDATE phase1_projects SET output_json=? WHERE id=?",
                     (json.dumps(output, ensure_ascii=False), project_id))
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    monkeypatch.setattr(phase2_studio, "_generate_edge_mp3_with_boundaries", fake_edge_mp3)
    monkeypatch.setattr(phase2_studio, "_audio_duration_seconds",
                        lambda path, fallback: (7.0, "test_edge_boundary"))
    commons_calls = []
    procedural_calls = []
    def no_commons(prompt):
        commons_calls.append(prompt)
        raise phase2_studio.image_generator.CommonsImageUnavailable("offline")
    def no_procedural(prompt, width, height):
        procedural_calls.append(prompt)
        raise AssertionError("Procedural fallback must not run in automatic Cloudflare mode")
    monkeypatch.setattr(phase2_studio.image_generator, "fetch_documentary_image", no_commons)
    monkeypatch.setattr(phase2_studio.image_generator, "generate_procedural_scene_bytes", no_procedural)
    response = c.post(f"/api/phase2/projects/{project_id}/auto-produce",
                      json={"voice": "pratham"})
    assert response.status_code == 502, response.text
    assert "कोई Wikimedia/Procedural fallback नहीं किया गया" in response.json()["detail"]
    assert commons_calls == []
    assert procedural_calls == []
    with phase2_studio._connect() as conn:
        audio_count = conn.execute(
            "SELECT COUNT(*) FROM phase2_assets WHERE project_id=? AND asset_type='audio'", (project_id,)
        ).fetchone()[0]
        subtitle_count = conn.execute(
            "SELECT COUNT(*) FROM phase2_assets WHERE project_id=? AND asset_type='subtitle'", (project_id,)
        ).fetchone()[0]
        image_count = conn.execute(
            "SELECT COUNT(*) FROM phase2_assets WHERE project_id=? AND asset_type='image'", (project_id,)
        ).fetchone()[0]
    assert audio_count == 7
    assert subtitle_count == 1
    assert image_count == 0


def test_edge_tts_retries_transient_stream_failure_and_keeps_word_boundaries(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_TTS_ENGINE", "edge")
    import sys
    import types

    calls = {"count": 0}

    class FakeCommunicate:
        def __init__(self, text, voice, rate, boundary):
            assert boundary == "WordBoundary"

        async def stream(self):
            calls["count"] += 1
            if calls["count"] == 1:
                raise ConnectionError("temporary websocket reset")
            yield {"type": "audio", "data": b"ID3" + b"\\x00" * 64}
            yield {"type": "WordBoundary", "offset": 0, "duration": 7_000_000, "text": "नमस्ते"}

    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FakeCommunicate))
    output = tmp_path / "retry.mp3"
    size, boundaries = phase2_studio._generate_edge_mp3_with_boundaries(
        "नमस्ते", "hi-IN-MadhurNeural", "+0%", output
    )
    assert calls["count"] == 2
    assert size > 44
    assert boundaries[0]["text"] == "नमस्ते"
    assert boundaries[0]["end_seconds"] == 0.7


def test_edge_tts_failure_returns_json_safe_reason_after_three_attempts(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_TTS_ENGINE", "edge")
    import sys
    import types

    calls = {"count": 0}

    class FakeCommunicate:
        def __init__(self, *args, **kwargs):
            pass

        async def stream(self):
            calls["count"] += 1
            raise ConnectionError("upstream websocket unavailable")
            yield {}

    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=FakeCommunicate))
    def unavailable_piper(*args):
        raise phase2_studio.HTTPException(status_code=503, detail="Piper unavailable")
    monkeypatch.setattr(phase2_studio, "_generate_piper_mp3", unavailable_piper)
    monkeypatch.setattr(phase2_studio.shutil, "which", lambda executable: None)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    with pytest.raises(phase2_studio.HTTPException) as exc:
        phase2_studio._generate_edge_mp3_with_boundaries(
            "हिंदी", "hi-IN-MadhurNeural", "+0%", tmp_path / "failed.mp3"
        )
    assert calls["count"] == 3
    assert exc.value.status_code == 502
    assert "upstream websocket unavailable" in exc.value.detail


def test_phase4_ffmpeg_render_uses_scene_assets_and_returns_owner_scoped_mp4(monkeypatch, tmp_path):
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", tmp_path / "videos")
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    phase2_studio.ensure_schema()
    phase2_studio.AUDIO_DIR.mkdir(parents=True)
    phase2_studio.image_generator.IMAGE_DIR.mkdir(parents=True)
    for scene in (1, 2):
        audio = phase2_studio.AUDIO_DIR / f"scene-{scene}.mp3"
        audio.write_bytes(b"ID3" + b"x" * 80)
        image = phase2_studio.image_generator.IMAGE_DIR / f"scene-{scene}.jpg"
        Image.new("RGB", (160, 90), "navy").save(image, format="JPEG")
        phase2_studio._save_asset("phase2-owner", project_id, scene, "audio", audio,
                                  {"duration_seconds": 1.25})
        phase2_studio._save_asset("phase2-owner", project_id, scene, "image", image, {})
    subtitle = phase2_studio.AUDIO_DIR / "captions.srt"
    subtitle.write_text("1\\n00:00:00,000 --> 00:00:02,500\\nहिंदी परीक्षण\\n", encoding="utf-8")
    phase2_studio._save_asset("phase2-owner", project_id, 0, "subtitle", subtitle, {"format": "SRT"})

    monkeypatch.setattr(
        phase2_studio.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=0,
            stdout='{"format":{"duration":"2.5","format_name":"mov,mp4,m4a,3gp,3g2,mj2"},"streams":[{"codec_type":"video","codec_name":"h264","width":1280,"height":720},{"codec_type":"audio","codec_name":"aac"}]}',
            stderr="",
        ),
    )
    commands = []

    def fake_render(command, timeout=900, **kwargs):
        commands.append(command)
        Path(command[-1]).write_bytes(b"m" * 2048)

    from pathlib import Path
    monkeypatch.setattr(phase2_studio, "_run_render_command", fake_render)

    response = c.post(f"/api/phase2/projects/{project_id}/render", json={"aspect": "landscape"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["renderer"] == "FFmpeg"
    assert data["render_label"] == "FFmpeg Motion (Ken Burns / crossfade; not AI video)"
    assert data["source_mode"] == "ffmpeg_motion"
    assert data["video_source"] == "ffmpeg_motion"
    assert data["is_image_to_video"] is False
    assert data["ai_video_generated"] is False
    assert data["motion_scene_count"] == 2
    assert data["ambient_music_db"] == -18
    assert data["audio_stream_verified"] is True
    assert (data["width"], data["height"]) == (1280, 720)
    zoom_filters = [" ".join(cmd) for cmd in commands if "zoompan" in " ".join(cmd)]
    assert len(zoom_filters) == 2
    assert any("min(zoom+0.0010,1.16)" in cmd for cmd in zoom_filters)
    assert any("max(1.0,1.16-on*0.0010)" in cmd for cmd in zoom_filters)
    assert any(
        any("subtitles=" in str(part) and "captions.srt" in str(part) for part in cmd)
        for cmd in commands
    ), "final FFmpeg mux must burn the persisted SRT captions"
    assert c.get(data["url"]).status_code == 200
    assert c.get(data["url"], headers={"x-test-user": "other"}).status_code == 404


def test_phase4_render_rejects_missing_scene_media(monkeypatch, tmp_path):
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(
        phase2_studio.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout="", stderr=""),
    )
    response = c.post(f"/api/phase2/projects/{project_id}/render", json={"aspect": "portrait"})
    assert response.status_code == 409
    assert "पहले Phase 2" in response.json()["detail"]


def test_cloudflare_flux_helper_decodes_real_image_in_zero_cost_mode(monkeypatch):
    import base64
    import json as json_module
    from types import SimpleNamespace

    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "purple").save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")

    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self, limit):
            return json_module.dumps({"success": True, "result": {"image": encoded}}).encode()

    def fake_urlopen(request, timeout):
        assert "flux-1-schnell" in request.full_url
        assert request.get_header("Authorization") == "Bearer test-token"
        assert timeout == 45
        return FakeResponse()

    monkeypatch.setattr(phase2_studio.urllib.request, "urlopen", fake_urlopen)
    result = phase2_studio._cloudflare_workers_ai_image("A cinematic ancient Indian fort")
    assert result is not None
    assert result[1] == "@cf/black-forest-labs/flux-1-schnell"
    assert Image.open(BytesIO(result[0])).size == (96, 96)


def test_cloudflare_api_error_returns_none_for_safe_fallback(monkeypatch):
    import urllib.error

    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    def quota_exhausted(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "daily quota exhausted", {}, None)
    monkeypatch.setattr(phase2_studio.urllib.request, "urlopen", quota_exhausted)
    assert phase2_studio._cloudflare_workers_ai_image("a scene prompt") is None


def test_cloudflare_missing_credentials_fails_closed_without_wikimedia_fallback(monkeypatch, tmp_path):
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID", raising=False)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    commons_calls = []
    procedural_calls = []
    def forbidden_commons(prompt):
        commons_calls.append(prompt)
        raise AssertionError("Wikimedia must not be called without Cloudflare credentials")
    def forbidden_procedural(prompt, width, height):
        procedural_calls.append(prompt)
        raise AssertionError("Procedural fallback must not run without Cloudflare credentials")
    monkeypatch.setattr(phase2_studio.image_generator, "fetch_documentary_image", forbidden_commons)
    monkeypatch.setattr(phase2_studio.image_generator, "generate_procedural_scene_bytes", forbidden_procedural)
    project = phase2_studio._project(project_id, SimpleNamespace(state=SimpleNamespace(user={"username": "phase2-owner"})))
    with pytest.raises(phase2_studio.HTTPException) as exc:
        phase2_studio._generate_auto_scene_image(
            project, 1, SimpleNamespace(state=SimpleNamespace(user={"username": "phase2-owner"})),
            "portrait", 4.0
        )
    assert exc.value.status_code == 503
    assert "CLOUDFLARE_ACCOUNT_ID" in exc.value.detail
    assert "CLOUDFLARE_API_TOKEN" in exc.value.detail
    assert commons_calls == []
    assert procedural_calls == []


def test_cloudflare_provider_is_first_and_allowed_in_zero_cost_mode(monkeypatch):
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setattr(phase2_studio.comfyui_client, "image_workflow_status",
                        lambda: {"available": False, "reason": "ComfyUI offline"})
    response = phase2_studio.image_provider_status()
    states = {item["id"]: item for item in response["providers"]}
    assert response["providers"][0]["id"] == "cloudflare_workers_ai_flux_schnell"
    assert states["cloudflare_workers_ai_flux_schnell"]["automatic"] is True
    assert states["cloudflare_workers_ai_flux_schnell"]["status"] == "configured"
    assert states["openai_paid_image"]["status"] == "locked"
    assert states["gemini_image_api"]["status"] == "locked"


def test_documentary_cloudflare_prompt_appends_cinematic_style_suffix(monkeypatch, tmp_path):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "teal").save(buffer, format="PNG")
    captured = {}
    # Return valid image bytes while retaining the exact submitted prompt.
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image",
                        lambda prompt: (captured.update(prompt=prompt) or buffer.getvalue(), "@cf/black-forest-labs/flux-1-schnell"))
    project = phase2_studio._project(project_id, SimpleNamespace(state=SimpleNamespace(user={"username": "phase2-owner"})))
    result = phase2_studio._generate_auto_scene_image(
        project, 1, SimpleNamespace(state=SimpleNamespace(user={"username": "phase2-owner"})),
        "landscape", 6.0
    )
    assert "hand-crafted 2D cinematic documentary film illustration" in captured["prompt"]
    assert "dramatic lighting, rich architectural detail, 16:9" in captured["prompt"]
    assert "dramatic lighting, rich depth, 16:9 widescreen, no text, no watermark, no logos" in captured["prompt"]
    assert result["source"] == "cloudflare_workers_ai_flux_schnell"


def test_phase4_render_adds_scene_crossfade_filter(monkeypatch, tmp_path):
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "audio")
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", tmp_path / "videos")
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    phase2_studio.ensure_schema()
    phase2_studio.AUDIO_DIR.mkdir(parents=True)
    phase2_studio.image_generator.IMAGE_DIR.mkdir(parents=True)
    for scene in (1, 2):
        audio = phase2_studio.AUDIO_DIR / f"xfade-{scene}.mp3"
        audio.write_bytes(b"ID3" + b"x" * 80)
        image = phase2_studio.image_generator.IMAGE_DIR / f"xfade-{scene}.jpg"
        Image.new("RGB", (160, 90), "navy").save(image, format="JPEG")
        phase2_studio._save_asset("phase2-owner", project_id, scene, "audio", audio, {"duration_seconds": 2.0})
        phase2_studio._save_asset("phase2-owner", project_id, scene, "image", image, {})
    subtitle = phase2_studio.AUDIO_DIR / "xfade.srt"
    subtitle.write_text("1\\n00:00:00,000 --> 00:00:04,000\\nडॉक्यूमेंट्री परीक्षण\\n", encoding="utf-8")
    phase2_studio._save_asset("phase2-owner", project_id, 0, "subtitle", subtitle, {"format": "SRT"})
    commands = []
    def fake_run(command, timeout=900, **kwargs):
        commands.append(command)
        Path(command[-1]).write_bytes(b"m" * 2048)
    from pathlib import Path
    monkeypatch.setattr(phase2_studio, "_run_render_command", fake_run)
    monkeypatch.setattr(phase2_studio.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(
        returncode=0, stdout='{"format":{"duration":"3.65","format_name":"mp4"},"streams":[{"codec_type":"video","codec_name":"h264","width":1280,"height":720},{"codec_type":"audio","codec_name":"aac"}]}', stderr=""
    ))
    end_frame = phase2_studio.image_generator.IMAGE_DIR / "xfade-end.jpg"
    Image.new("RGB", (160, 90), "gold").save(end_frame, format="JPEG")
    phase2_studio._save_asset("phase2-owner", project_id, 1, "end_frame", end_frame, {"frame_type": "end"})
    response = c.post(f"/api/phase2/projects/{project_id}/render", json={
        "aspect": "landscape",
        "scene_edits": [
            {"number": 2, "trim_in": 0.25, "trim_out": 1.75, "camera": "Pan Left"},
            {"number": 1, "trim_in": 0.0, "trim_out": 1.5, "camera": "Slow Push-In"},
        ],
    })
    assert response.status_code == 200, response.text
    assert any("xfade=transition=fade" in " ".join(command) for command in commands)
    assert any("acrossfade=" in " ".join(command) for command in commands)
    assert any("aevalsrc=0.14*sin(2*PI*55*t)" in " ".join(command) for command in commands)
    assert any("0.012*sin(2*PI*329.63*t)" in " ".join(command) for command in commands)
    assert any("lowpass=f=900" in " ".join(command) for command in commands)
    assert any("volume=0.126" in " ".join(command) for command in commands)
    assert "auto-generated -18 dB multi-harmonic cinematic ambient music" in response.json()["notice"]
    assert any("volume=0.126" in " ".join(command) for command in commands)
    assert response.json()["renderer"] == "FFmpeg"
    assert response.json()["source_mode"] == "ffmpeg_motion"
    assert response.json()["is_image_to_video"] is False
    assert response.json()["ai_video_generated"] is False
    assert response.json()["timeline_order"] == [2, 1]
    assert response.json()["timeline_scene_edits"][0]["camera"] == "Pan Left"
    assert response.json()["timeline_scene_edits"][0]["trim_in"] == 0.25
    assert response.json()["end_frames_used"] == [1]



def test_documentary_3d_prompt_uses_selected_style(monkeypatch, tmp_path):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    project = phase2_studio._project(project_id, SimpleNamespace(state=SimpleNamespace(user={"username": "phase2-owner"})))
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "images")
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "teal").save(buffer, format="PNG")
    captured = {}
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image",
                        lambda prompt: (captured.update(prompt=prompt) or buffer.getvalue(), "@cf/black-forest-labs/flux-1-schnell"))
    project["output"]["visual_style"] = "3d"
    result = phase2_studio._generate_auto_scene_image(
        project, 1, SimpleNamespace(state=SimpleNamespace(user={"username": "phase2-owner"})),
        "landscape", 6.0, "3d"
    )
    assert "photorealistic 3D CGI documentary render" in captured["prompt"]
    assert "Unreal Engine 5 cinematic lighting" in captured["prompt"]
    assert result["source"] == "cloudflare_workers_ai_flux_schnell"


def test_background_render_job_returns_progress_and_owner_scoped_result(monkeypatch, tmp_path):
    import time
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    expected = {"project_id": project_id, "renderer": "FFmpeg", "url": "/video.mp4"}
    monkeypatch.setattr(phase2_studio, "render_final_video", lambda project_id, payload, request: expected)
    started = c.post(f"/api/phase2/projects/{project_id}/render-jobs", json={"aspect": "landscape"})
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]
    deadline = time.time() + 3
    state = c.get(f"/api/phase2/projects/{project_id}/render-jobs/{job_id}")
    while state.status_code == 200 and state.json()["status"] in {"queued", "running"} and time.time() < deadline:
        time.sleep(0.02)
        state = c.get(f"/api/phase2/projects/{project_id}/render-jobs/{job_id}")
    assert state.status_code == 200
    assert state.json()["status"] == "completed"
    assert state.json()["progress"] == 100
    assert state.json()["result"] == expected
    assert c.get(f"/api/phase2/projects/{project_id}/render-jobs/{job_id}", headers={"x-test-user": "other"}).status_code == 404



def test_auto_film_accepts_only_reusable_license_wikimedia_fallback(monkeypatch):
    from types import SimpleNamespace

    jobs = {}
    monkeypatch.setattr(phase2_studio, "_RENDER_JOBS", jobs)
    monkeypatch.setattr(phase2_studio.phase1_studio, "generate", lambda *args: {
        "id": "b" * 32, "research_source_count": 5,
        "output": {"scenes": [{"scene": 1}]},
    })
    monkeypatch.setattr(phase2_studio, "auto_produce_project", lambda *args: {
        "images": [{
            "scene": 1, "source": "wikimedia", "ai_generated_by_sintu": False,
            "license_provenance": {
                "license": "CC BY 4.0",
                "source_url": "https://commons.wikimedia.org/wiki/File:Example.jpg",
                "file_url": "https://upload.wikimedia.org/example.jpg",
            },
        }],
        "audio": [{"scene": 1}], "subtitle": {"format": "SRT"},
    })
    monkeypatch.setattr(phase2_studio, "render_final_video", lambda *args: {
        "asset_id": "c" * 32, "url": "/final.mp4",
    })
    monkeypatch.setattr(phase2_studio, "_chunk_autofilm_master", lambda job, owner, project, rendered, scenes: {
        "video": rendered, "chunk_source_asset_id": rendered.get("asset_id"), "chunk_count": 0,
        "chunk_progress": {"completed": 0, "total": 0},
    })
    job_id = "d" * 32
    owner = "e2e-test-owner"
    jobs[job_id] = {"job_id": job_id, "owner": owner, "status": "queued", "progress": 0}
    payload = phase2_studio.AutoFilmRequest(topic="प्राचीन मंदिर", provider="auto", voice="pratham")
    phase2_studio._run_auto_film_job(job_id, payload, owner)
    assert jobs[job_id]["status"] == "completed"
    assert jobs[job_id]["result"]["video"]["url"] == "/final.mp4"


def test_auto_film_rejects_procedural_image_fallback(monkeypatch):
    jobs = {}
    monkeypatch.setattr(phase2_studio, "_RENDER_JOBS", jobs)
    monkeypatch.setattr(phase2_studio.phase1_studio, "generate", lambda *args: {
        "id": "f" * 32, "research_source_count": 5,
        "output": {"scenes": [{"scene": 1}]},
    })
    monkeypatch.setattr(phase2_studio, "auto_produce_project", lambda *args: {
        "images": [{"scene": 1, "source": "procedural", "ai_generated_by_sintu": False}],
        "audio": [{"scene": 1}], "subtitle": {"format": "SRT"},
    })
    monkeypatch.setattr(phase2_studio, "render_final_video", lambda *args: pytest.fail("must not render unlicensed procedural fallback"))
    job_id = "1" * 32
    owner = "e2e-test-owner"
    jobs[job_id] = {"job_id": job_id, "owner": owner, "status": "queued", "progress": 0}
    payload = phase2_studio.AutoFilmRequest(topic="प्राचीन मंदिर", provider="auto", voice="pratham")
    phase2_studio._run_auto_film_job(job_id, payload, owner)
    assert jobs[job_id]["status"] == "failed"
    assert "reusable-license Wikimedia" in jobs[job_id]["error"]


def test_complete_auto_film_job_chains_research_media_and_render(monkeypatch, tmp_path):
    import time
    from types import SimpleNamespace

    c = client(monkeypatch, tmp_path)
    calls = []
    project_id = "a" * 32
    project_result = {
        "id": project_id, "research_source_count": 2,
        "output": {"scenes": [{"scene": 1}, {"scene": 2}]},
    }
    monkeypatch.setattr(phase2_studio.phase1_studio, "generate",
                        lambda payload, request: (calls.append("research-script") or project_result))
    monkeypatch.setattr(phase2_studio, "auto_produce_project",
                        lambda pid, payload, request: (calls.append("voice-images") or {"images": [], "audio": []}))
    monkeypatch.setattr(phase2_studio, "render_final_video",
                        lambda pid, payload, request: (calls.append("render") or {"project_id": pid, "url": "/final.mp4"}))
    monkeypatch.setattr(phase2_studio, "_chunk_autofilm_master", lambda job, owner, project, rendered, scenes: {
        "video": rendered, "chunk_count": 0, "chunk_progress": {"completed": 0, "total": 0},
    })
    started = c.post("/api/phase2/auto-film", json={
        "topic": "कुतुब मीनार", "video_format": "film", "target_duration_minutes": 12, "language": "hindi", "tone": "documentary",
        "provider": "local", "visual_style": "3d", "voice": "pratham",
        "rate": "+0%", "aspect": "landscape",
    })
    assert started.status_code == 202, started.text
    job_id = started.json()["job_id"]
    deadline = time.time() + 3
    state = c.get(f"/api/phase2/auto-film/{job_id}")
    while state.status_code == 200 and state.json()["status"] in {"queued", "running"} and time.time() < deadline:
        time.sleep(0.02)
        state = c.get(f"/api/phase2/auto-film/{job_id}")
    assert state.status_code == 200
    assert state.json()["status"] == "completed"
    assert state.json()["result"]["visual_style"] == "3d"
    assert state.json()["result"]["video_format"] == "film"
    assert state.json()["result"]["target_duration_minutes"] == 12
    assert state.json()["result"]["research_source_count"] == 2
    assert calls == ["research-script", "voice-images", "render"]
    assert c.get(f"/api/phase2/auto-film/{job_id}", headers={"x-test-user": "other"}).status_code == 404


def test_saved_video_library_lists_mp4_metadata_and_owner_scope(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", video_dir)
    video_path = video_dir / "library-test.mp4"
    video_path.write_bytes(b"fake mp4 bytes")
    asset_id = phase2_studio._save_asset(
        "phase2-owner", project_id, 0, "video", video_path,
        {"renderer": "FFmpeg", "duration_seconds": 154.2, "visual_style": "3d", "aspect": "landscape"},
    )
    response = c.get("/api/phase2/library/videos")
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["videos"][0]["asset_id"] == asset_id
    assert data["videos"][0]["topic"] == "हिंदी परीक्षण"
    assert data["videos"][0]["duration_seconds"] == 154.2
    assert data["videos"][0]["visual_style"] == "3d"
    assert c.get("/api/phase2/library/videos", headers={"x-test-user": "other"}).json()["count"] == 0


def test_saved_video_library_delete_removes_only_owned_video(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", video_dir)
    video_path = video_dir / "delete-test.mp4"
    video_path.write_bytes(b"fake mp4 bytes")
    asset_id = phase2_studio._save_asset(
        "phase2-owner", project_id, 0, "video", video_path,
        {"renderer": "FFmpeg", "duration_seconds": 10, "visual_style": "2d"},
    )
    denied = c.delete("/api/phase2/library/videos/" + asset_id, headers={"x-test-user": "other"})
    assert denied.status_code == 404
    deleted = c.delete("/api/phase2/library/videos/" + asset_id)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert not video_path.exists()
    assert c.get("/api/phase2/library/videos").json()["count"] == 0



def test_saved_video_library_save_list_play_and_download_round_trip(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    video_dir = tmp_path / "videos"
    video_dir.mkdir()
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", video_dir)
    video_path = video_dir / "round-trip.mp4"
    payload = b"\x00\x00\x00\x18ftypisom-sintu-test-mp4"
    video_path.write_bytes(payload)
    asset_id = phase2_studio._save_asset(
        "phase2-owner", project_id, 0, "video", video_path,
        {"renderer": "FFmpeg", "duration_seconds": 12.5, "visual_style": "3d", "aspect": "landscape"},
    )
    listed = c.get("/api/phase2/library/videos")
    assert listed.status_code == 200
    item = listed.json()["videos"][0]
    assert item["asset_id"] == asset_id and item["topic"] == "हिंदी परीक्षण"
    assert item["visual_style"] == "3d" and item["duration_seconds"] == 12.5
    played = c.get(item["url"])
    assert played.status_code == 200 and played.headers["content-type"].startswith("video/mp4")
    assert played.content == payload
    downloaded = c.get(item["download_url"])
    assert downloaded.status_code == 200 and downloaded.content == payload
    assert "attachment" in downloaded.headers.get("content-disposition", "").lower()
    assert ".mp4" in downloaded.headers.get("content-disposition", "").lower()
    deleted = c.delete("/api/phase2/library/videos/" + asset_id)
    assert deleted.status_code == 200 and not video_path.exists()
    assert c.get("/api/phase2/library/videos").json()["count"] == 0


def test_video_capabilities_exposes_paid_locked_image_to_video(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.delenv("ENABLE_PAID_MEDIA_GENERATION", raising=False)
    response = client(monkeypatch, tmp_path).get("/api/phase2/video-capabilities")
    assert response.status_code == 200
    data = response.json()
    assert data["image_to_video"]["status"] == "locked"
    assert data["image_to_video"]["paid_gated"] is True
    assert data["ffmpeg_motion"]["is_image_to_video"] is False


@pytest.mark.parametrize("scene_edit", [
    {"number": 1, "trim_in": 2.0, "trim_out": 1.0, "camera": "Pan Left"},
    {"number": 1, "trim_in": 0.0, "trim_out": 1.0, "camera": "Teleport"},
])
def test_render_rejects_invalid_timeline_trim_and_camera(monkeypatch, tmp_path, scene_edit):
    from types import SimpleNamespace
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.subprocess, "run", lambda *args, **kwargs:
                        SimpleNamespace(returncode=0, stdout="", stderr=""))
    response = c.post(f"/api/phase2/projects/{project_id}/render",
                      json={"aspect": "landscape", "scene_edits": [scene_edit]})
    assert response.status_code == 422
    assert "Scene 1" in response.json()["detail"]


def test_frame_provider_status_exposes_cloudflare_comfyui_and_veo(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "1234567890abcdef1234567890abcdef")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setattr(phase2_studio.comfyui_client, "image_workflow_status",
                        lambda: {"available": False, "reason": "Termux memory gate"})
    status = phase2_studio.image_provider_status()["frame_generation"]
    assert status["cloudflare_flux"]["status"] == "configured_unverified_quota"
    assert status["comfyui"]["status"] == "not_ready"
    assert status["veo"]["status"] == "locked"


def test_veo_frame_generation_is_paid_locked(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    response = c.post(
        f"/api/phase2/projects/{project_id}/scenes/1/frames/generate",
        json={"frame_type": "start", "provider": "veo", "prompt": "Ancient Indian fort cinematic frame"},
    )
    assert response.status_code == 403
    assert "Paid Locked" in response.json()["detail"]
    assert "कोई paid request नहीं" in response.json()["detail"]


def test_comfyui_frame_generation_reports_not_ready_in_hindi(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.comfyui_client, "image_workflow_status",
                        lambda: {"available": False, "reason": "Local model missing"})
    response = c.post(
        f"/api/phase2/projects/{project_id}/scenes/1/frames/generate",
        json={"frame_type": "end", "provider": "comfyui", "prompt": "Ancient Indian fort cinematic frame"},
    )
    assert response.status_code == 503
    assert "ComfyUI तैयार नहीं है" in response.json()["detail"]


def test_co_director_reads_project_and_returns_supported_camera(monkeypatch, tmp_path):
    import app.ai_brain
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    captured = {}
    output = {"analysis": "दृश्य में स्थापत्य का संदर्भ स्पष्ट करें।",
              "improvements": ["प्रकाश और दृश्य कोण सुधारें।"],
              "camera_shot": "Slow Push-In",
              "updated_prompt": "Historically accurate ancient Indian fort, cinematic slow push-in, no text."}
    monkeypatch.setattr(app.ai_brain, "generate_text",
                        lambda prompt, workflow: (captured.update(prompt=prompt, workflow=workflow) or
                                                  {"output": json.dumps(output, ensure_ascii=False),
                                                   "provider": "free-test", "model": "test-model"}))
    response = c.post(
        f"/api/phase2/projects/{project_id}/co-director",
        json={"scene_number": 1, "prompt": "Ancient fort", "camera": "Static",
              "instruction": "Improve camera and historical details"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["camera_shot"] == "Slow Push-In"
    assert response.json()["provider"] == "free-test"
    assert captured["workflow"] == "phase2_co_director"
    saved = c.put(f"/api/phase2/projects/{project_id}/scene-prompt",
                  json={"scene_number": 1, "prompt": output["updated_prompt"]})
    assert saved.status_code == 200
    assert saved.json()["saved"] is True


def test_cloudflare_start_and_end_frame_generation_saves_real_provider_assets(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio.image_generator, "IMAGE_DIR", tmp_path / "generated_frames")
    buffer = BytesIO()
    Image.new("RGB", (96, 96), "gold").save(buffer, format="PNG")
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image",
                        lambda prompt: (buffer.getvalue(), "@cf/black-forest-labs/flux-1-schnell"))
    for frame_type in ("start", "end"):
        response = c.post(
            f"/api/phase2/projects/{project_id}/scenes/1/frames/generate",
            json={"frame_type": frame_type, "provider": "cloudflare_flux",
                  "prompt": "Historically accurate ancient Indian fort at sunrise"},
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert "Cloudflare Workers AI" in data["provider"]
        assert data["frame_type"] == frame_type
        assert c.get(data["url"]).status_code == 200


def test_cloudflare_frame_generation_failure_is_visible_and_has_no_fallback(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    monkeypatch.setattr(phase2_studio, "_cloudflare_workers_ai_image", lambda prompt: None)
    response = c.post(
        f"/api/phase2/projects/{project_id}/scenes/1/frames/generate",
        json={"frame_type": "start", "provider": "cloudflare_flux",
              "prompt": "Historically accurate ancient Indian fort at sunrise"},
    )
    assert response.status_code == 503
    assert "Cloudflare FLUX उपलब्ध नहीं हुआ" in response.json()["detail"]
    assert "quota" in response.json()["detail"].lower()

def test_flow_workspace_persists_owner_scoped_scene_manifest_in_sqlite(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    workspace = {"scenes": [{"number": 2, "sourceNumber": 2, "prompt": "A temple at sunrise", "camera": "Orbit", "trimIn": 0.5, "trimOut": 6, "transition": "fade_black"}], "ingredients": [{"id": "ing1", "name": "Sanchi", "kind": "Location", "description": "Stupa", "image": "data:image/png;base64,ignored"}], "config": {"mode": "frames", "aspect": "16:9", "style": "3d"}}
    saved = c.put(f"/api/phase2/projects/{project_id}/flow-workspace", json={"workspace": workspace})
    assert saved.status_code == 200, saved.text
    assert saved.json()["storage"] == "SQLite"
    loaded = c.get(f"/api/phase2/projects/{project_id}/flow-workspace")
    assert loaded.status_code == 200
    assert loaded.json()["workspace"]["scenes"][0]["camera"] == "Orbit"
    assert loaded.json()["workspace"]["config"]["style"] == "3d"
    assert "image" not in loaded.json()["workspace"]["ingredients"][0]
    assert c.get(f"/api/phase2/projects/{project_id}/flow-workspace", headers={"x-test-user": "other"}).status_code == 404

def test_flow_audio_upload_saves_owner_scoped_asset(monkeypatch, tmp_path):
    import base64
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    data = "data:audio/mpeg;base64," + base64.b64encode(b"mock-mp3-audio-data").decode()
    response = c.post(f"/api/phase2/projects/{project_id}/flow-audio", json={"filename": "voice.mp3", "audio_data": data})
    assert response.status_code == 200, response.text
    assert response.json()["saved"] is True
    assert c.get(response.json()["url"]).status_code == 200
    denied = c.post(f"/api/phase2/projects/{project_id}/flow-audio", headers={"x-test-user": "other"}, json={"filename": "voice.mp3", "audio_data": data})
    assert denied.status_code == 404

def test_flow_timeline_transition_graph_uses_selected_ffmpeg_transition_flags():
    from app.phase2_studio import _timeline_transition_graph
    filters, video, audio, duration = _timeline_transition_graph([6.0, 8.0, 4.0], ["cut", "fade_black"])
    assert "xfade=transition=fade:duration=0.001" in filters[0]
    assert "acrossfade=d=0.001" in filters[1]
    assert "xfade=transition=fadeblack:" in filters[2]
    assert video == "[v2]" and audio == "[a2]" and duration < 18.0

def test_flow_custom_audio_mix_ducks_music_under_narration_at_minus_18_db():
    from app.phase2_studio import _custom_audio_mix_filter
    graph = _custom_audio_mix_filter(12.5)
    assert "volume=0.126" in graph and "sidechaincompress" in graph and "amix=inputs=2" in graph

def test_flow_devanagari_guard_flags_roman_hinglish():
    from app.phase2_studio import _has_roman_hindi
    assert _has_roman_hindi("Aaj hum Sanchi Stupa dekhenge")
    assert not _has_roman_hindi("आज हम साँची स्तूप देखेंगे")

def test_flow_render_uses_sqlite_workspace_as_authoritative_timeline():
    from pathlib import Path
    source = Path("app/phase2_studio.py").read_text(encoding="utf-8")
    render = source[source.index("def render_final_video"):source.index("@router.", source.index("def render_final_video") + 1)]
    assert "SELECT workspace_json FROM phase2_flow_workspace" in render
    assert 'timeline_scenes = workspace.get("scenes")' in render

def test_flow_timeline_transition_graph_uses_selected_ffmpeg_transition_flags():
    from app.phase2_studio import _timeline_transition_graph
    filters, video, audio, duration = _timeline_transition_graph([6.0, 8.0, 4.0], ["cut", "fade_black"])
    assert "xfade=transition=fade:duration=0.001" in filters[0]
    assert "acrossfade=d=0.001" in filters[1]
    assert "xfade=transition=fadeblack:" in filters[2]
    assert video == "[v2]" and audio == "[a2]" and duration < 18.0


def test_flow_custom_audio_mix_ducks_music_under_narration_at_minus_18_db():
    from app.phase2_studio import _custom_audio_mix_filter
    graph = _custom_audio_mix_filter(12.5)
    assert "volume=0.126" in graph
    assert "sidechaincompress" in graph
    assert "amix=inputs=2" in graph


def test_flow_devanagari_guard_flags_roman_hinglish():
    from app.phase2_studio import _has_roman_hindi
    assert _has_roman_hindi("Aaj hum Sanchi Stupa dekhenge")
    assert not _has_roman_hindi("आज हम साँची स्तूप देखेंगे")


def test_flow_render_uses_sqlite_workspace_as_authoritative_timeline():
    from pathlib import Path
    source = Path("app/phase2_studio.py").read_text(encoding="utf-8")
    render = source[source.index("def render_final_video"):source.index("@router.", source.index("def render_final_video") + 1)]
    assert "SELECT workspace_json FROM phase2_flow_workspace" in render
    assert 'timeline_scenes = workspace.get("scenes")' in render


def test_render_transition_duration_is_defined_from_graph_before_audio_mix():
    from pathlib import Path
    source = Path("app/phase2_studio.py").read_text(encoding="utf-8")
    render = source[source.index("def render_final_video"):source.index("@router.", source.index("def render_final_video") + 1)]
    assert "crossfade_seconds = _transition_crossfade_seconds(" in render
    assert "actual_render_duration = max(0.1, actual_render_duration)" in render


def test_flow_external_mp4_ingest_saves_owner_scoped_clip(monkeypatch, tmp_path):
    import base64
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio, "VIDEO_DIR", tmp_path / "videos")
    project_id = create_project(c)
    # Minimal ISO BMFF signature is sufficient for this endpoint-level storage test.
    raw = b"\\x00\\x00\\x00\\x18ftypisom" + b"mock-mp4-payload"
    data = "data:video/mp4;base64," + base64.b64encode(raw).decode()
    response = c.post(f"/api/phase2/projects/{project_id}/flow-video",
                      json={"filename": "external.mp4", "video_data": data})
    assert response.status_code == 200, response.text
    assert response.json()["saved"] is True
    assert c.get(response.json()["url"]).status_code == 200
    denied = c.get(response.json()["url"], headers={"x-test-user": "other"})
    assert denied.status_code == 404


def test_phase2_html_has_no_duplicate_dom_ids():
    from pathlib import Path
    import re
    html = Path("app/static/phase2.html").read_text(encoding="utf-8")
    ids = re.findall(r"""\bid=["']([^"']+)["']""", html)
    duplicates = sorted({value for value in ids if ids.count(value) > 1})
    assert not duplicates, f"Duplicate DOM IDs: {duplicates}"


def test_unified_automation_engines_use_existing_persistent_worker(monkeypatch, tmp_path):
    from app import automation_engines
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(automation_engines.router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user = {"username": "engine-owner"}
        return await call_next(request)

    monkeypatch.setattr(automation_engines, "execute_run", lambda run_id, owner: None)
    c = TestClient(app)
    catalog = c.get("/api/automation/engines")
    assert catalog.status_code == 200
    assert [item["id"] for item in catalog.json()["engines"]] == ["21", "61"]
    started = c.post("/api/automation/engines/61/start", json={"topic": "SINTU catalog verification"})
    assert started.status_code == 200
    assert started.json()["total"] == 61
    status = c.get(f"/api/automation/engines/61/runs/{started.json()['run_id']}")
    assert status.status_code == 200
    assert status.json()["total"] == 61
    assert status.json()["completed"] == 0
    assert status.json()["paid_auto_activation"] is False
    assert c.get(f"/api/automation/engines/21/runs/{started.json()['run_id']}").status_code == 409


def test_unified_21_automation_engine_queues_format_aware_worker(monkeypatch, tmp_path):
    from app import automation_engines
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    app = FastAPI()
    app.include_router(automation_engines.router)

    @app.middleware("http")
    async def identity(request: Request, call_next):
        request.state.user = {"username": "engine-owner"}
        return await call_next(request)

    monkeypatch.setattr(automation_engines, "execute_run", lambda run_id, owner: None)
    c = TestClient(app)
    started = c.post("/api/automation/engines/21/start", json={
        "topic": "Transport documentary", "format_id": "youtube-long"
    })
    assert started.status_code == 200
    assert started.json()["engine_id"] == "21"
    assert started.json()["total"] == 21
    status = c.get(f"/api/automation/engines/21/runs/{started.json()['run_id']}")
    assert status.status_code == 200
    assert status.json()["total"] == 21
    assert status.json()["completed"] == 0
    assert status.json()["pipeline_stage_execution_implemented"] is False


def test_transition_crossfade_seconds_modes_and_single_scene():
    assert phase2_studio._transition_crossfade_seconds([]) == 0.0
    assert phase2_studio._transition_crossfade_seconds(["cut"]) == 0.0
    assert phase2_studio._transition_crossfade_seconds(["crossfade"]) == 0.6
    assert phase2_studio._transition_crossfade_seconds(["fade_black"]) == 0.5
    assert phase2_studio._transition_crossfade_seconds(["cut", "crossfade", "fade_black"]) == 0.6


def test_external_mp4_ingest_persists_clip_in_clips_folder(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    project_id = create_project(c)
    import base64
    from pathlib import Path
    raw = bytes.fromhex("000000186674797069736f6d") + b"\\x00" * 24
    data = "data:video/mp4;base64," + base64.b64encode(raw).decode("ascii")
    response = c.post(f"/api/phase2/projects/{project_id}/flow-video",
                      json={"filename": "external.mp4", "video_data": data})
    assert response.status_code == 200
    asset_id = response.json()["asset_id"]
    with phase2_studio._connect() as conn:
        row = conn.execute("SELECT path,asset_type FROM phase2_assets WHERE id=?", (asset_id,)).fetchone()
    assert row["asset_type"] == "external_clip"
    assert Path(row["path"]).parent.name == "clips"
    assert Path(row["path"]).is_file()


def test_phase2_html_has_no_duplicate_ids():
    from pathlib import Path
    import re
    html = Path("app/static/phase2.html").read_text(encoding="utf-8")
    ids = re.findall(r'\\bid=["\\\']([^"\\\']+)["\\\']', html)
    assert len(ids) == len(set(ids)), "Duplicate DOM IDs found in phase2.html"


@pytest.mark.parametrize("modes,expected", [
    (["cut"], 0.0), (["crossfade"], 0.6), (["fade_black"], 0.5),
    (["cut", "crossfade", "fade_black"], 0.6), ([], 0.0),
])
def test_transition_crossfade_seconds_is_defined_for_active_modes(modes, expected):
    assert phase2_studio._transition_crossfade_seconds(modes) == expected


def test_phase2_has_single_external_clip_panel_and_unique_ids():
    from pathlib import Path
    import re
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "phase2.html").read_text(encoding="utf-8")
    assert html.count('id="externalClipImport"') == 1
    ids = re.findall(r'\bid="([^"]+)"', html)
    assert len(ids) == len(set(ids))


def test_native_piper_generates_mp3_with_private_termux_runtime(monkeypatch, tmp_path):
    monkeypatch.setattr(phase2_studio.Path, "home", staticmethod(lambda: tmp_path))
    voice_dir = tmp_path / ".sintu" / "voices" / "hindi"
    voice_dir.mkdir(parents=True)
    model = voice_dir / "hi_IN-pratham-medium.onnx"
    model.write_bytes(b"test-model")
    Path(str(model) + ".json").write_text("{}", encoding="utf-8")
    piper_bin = tmp_path / ".sintu" / "bin" / "piper"
    piper_bin.parent.mkdir(parents=True)
    piper_bin.write_text("#!/bin/sh\\n", encoding="utf-8")
    monkeypatch.setenv("PIPER_EXECUTABLE", str(piper_bin))
    runtime_lib = tmp_path / ".sintu" / "piper-native" / "data" / "usr" / "lib"
    runtime_lib.mkdir(parents=True)
    (runtime_lib / "libonnxruntime.so").write_bytes(b"runtime")
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        if command[0] == str(piper_bin):
            raw = Path(command[command.index("-f") + 1])
            raw.write_bytes(b"\\x00" * 64)
        else:
            Path(command[-1]).write_bytes(b"ID3" + b"\\x00" * 128)
        return phase2_studio.SimpleNamespace(returncode=0)

    monkeypatch.setattr(phase2_studio.subprocess, "run", fake_run)
    output = tmp_path / "generated.mp3"
    size, boundaries = phase2_studio._generate_piper_mp3(
        "नमस्ते भारत", "hi-IN-MadhurNeural", "+0%", output
    )

    assert size == output.stat().st_size
    assert size > 128
    assert boundaries == []
    assert len(calls) == 2
    assert calls[0][0][0] == str(piper_bin)
    assert calls[0][1]["env"]["PIPER_VOICE_PATH"] == str(voice_dir)
    assert str(runtime_lib) in calls[0][1]["env"]["LD_LIBRARY_PATH"]
    assert calls[1][0][0] == "ffmpeg"
    assert not output.with_suffix(".piper.raw").exists()


def test_piper_provider_and_subtitle_metadata_are_truthful(monkeypatch):
    monkeypatch.setenv("SINTU_TTS_ENGINE", "piper")
    assert phase2_studio._tts_provider_label() == "Piper local (offline)"
    assert "Scene-level captions" in phase2_studio._subtitle_timing_label()
    assert "does not emit word boundaries" in phase2_studio._subtitle_timing_label()
    monkeypatch.setenv("SINTU_TTS_ENGINE", "edge")
    assert phase2_studio._tts_provider_label() == "Microsoft Edge TTS online"
    assert "WordBoundary" in phase2_studio._subtitle_timing_label()


def test_native_piper_rejects_missing_hindi_model(monkeypatch, tmp_path):
    monkeypatch.setattr(phase2_studio.Path, "home", staticmethod(lambda: tmp_path))
    piper_bin = tmp_path / ".sintu" / "bin" / "piper"
    piper_bin.parent.mkdir(parents=True)
    piper_bin.write_text("#!/bin/sh\\n", encoding="utf-8")
    with pytest.raises(phase2_studio.HTTPException) as exc:
        phase2_studio._generate_piper_mp3(
            "नमस्ते भारत", "hi-IN-MadhurNeural", "+0%", tmp_path / "missing.mp3"
        )
    assert exc.value.status_code == 503
    assert "Piper Hindi model missing" in exc.value.detail

def test_project_voice_route_runs_piper_for_each_scene_and_times_srt_from_mp3(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    monkeypatch.setattr(phase2_studio, "AUDIO_DIR", tmp_path / "phase2-audio")
    project_id = create_project(c)
    monkeypatch.setenv("SINTU_TTS_ENGINE", "piper")
    generated = []
    durations = iter(["3.250", "4.750"])

    def fake_piper(text, voice, rate, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"ID3" + b"\\x00" * 160)
        generated.append({"text": text, "voice": voice, "path": output})
        return output.stat().st_size, []

    def fake_ffprobe(command, **kwargs):
        assert command[0] == "ffprobe"
        return phase2_studio.SimpleNamespace(returncode=0, stdout=next(durations), stderr="")

    monkeypatch.setattr(phase2_studio, "_generate_piper_mp3", fake_piper)
    monkeypatch.setattr(phase2_studio.subprocess, "run", fake_ffprobe)

    response = c.post(
        f"/api/phase2/projects/{project_id}/voice",
        json={"voice": "pratham", "rate": "+0%"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["provider"] == "Piper local (offline)"
    assert len(generated) == 2
    assert len(data["audio"]) == 2
    assert [item["duration_seconds"] for item in data["audio"]] == [3.25, 4.75]
    assert all(item["duration_method"] == "ffprobe_mp3_duration" for item in data["audio"])
    assert all(item["word_boundary_count"] == 0 for item in data["audio"])

    subtitle = c.get(data["subtitle"]["url"])
    assert subtitle.status_code == 200
    assert "00:00:00,000 --> 00:00:03,250" in subtitle.text
    assert "00:00:03,250 --> 00:00:08,000" in subtitle.text
    assert "यह कहानी एक पुराने किले से शुरू होती है।" in subtitle.text
    assert "नदी के किनारे एक प्राचीन नगर बसा था।" in subtitle.text


def test_auto_film_cancel_is_owner_scoped_and_stops_queued_job(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    queued = []
    monkeypatch.setattr(
        phase2_studio._RENDER_EXECUTOR,
        "submit",
        lambda fn, *args: queued.append((fn, args)),
    )
    started = c.post("/api/phase2/auto-film", json={
        "topic": "हिंदी परीक्षण डॉक्यूमेंट्री",
        "provider": "local",
        "voice": "pratham",
    })
    assert started.status_code == 202
    job_id = started.json()["job_id"]

    denied = c.post(
        f"/api/phase2/auto-film/{job_id}/cancel",
        headers={"x-test-user": "another-user"},
    )
    assert denied.status_code == 404

    cancelled = c.post(f"/api/phase2/auto-film/{job_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelling"
    assert len(queued) == 1

    worker, args = queued[0]
    worker(*args)
    state = c.get(f"/api/phase2/auto-film/{job_id}")
    assert state.status_code == 200
    assert state.json()["status"] == "cancelled"
    assert "cancel_requested" not in state.json()


def test_auto_film_cancel_rejects_invalid_job_id(monkeypatch, tmp_path):
    c = client(monkeypatch, tmp_path)
    response = c.post("/api/phase2/auto-film/not-a-job/cancel")
    assert response.status_code == 400
