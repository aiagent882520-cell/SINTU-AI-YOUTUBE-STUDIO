import json

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from app import phase1_studio


def valid_output():
    return {
        "research_outline": [{"question": "कौन से तथ्य सत्यापित करने हैं?", "notes": "प्राथमिक स्रोत देखें", "verification_needed": True, "source_ids": ["wiki-1"]}],
        "script": "यह हिंदी में एक नमूना कथन है।",
        "scenes": [{"scene": 1, "duration_seconds": 8, "purpose": "परिचय", "visual_description": "दृश्य विवरण", "image_prompt": "Detailed English documentary image prompt for the scene.", "visual_prompt": "English-only visual composition and lighting prompt.", "dialogue_or_narration": "नमस्ते", "transition": "cut", "story_beat": "hook"}],
        "character_bible": [{"name": "कथावाचक", "role": "narrator", "appearance": "लागू नहीं", "personality": "स्पष्ट", "continuity_rules": "एक जैसा स्वर"}],
        "storyboard_prompts": [{"scene": 1, "prompt": "cinematic scene prompt", "negative_prompt": "text", "aspect_ratio": "16:9"}],
        "camera_direction": [{"scene": 1, "shot": "wide", "movement": "slow dolly", "lens_or_framing": "wide", "reason": "establish location"}],
        "seo": {"title": "नमूना शीर्षक", "description": "विवरण", "tags": ["हिंदी"], "chapters": [{"time": "00:00", "title": "शुरुआत"}], "thumbnail_prompt": "thumbnail concept"},
    }


def make_client():
    app = FastAPI()
    app.include_router(phase1_studio.router)

    @app.middleware("http")
    async def test_identity(request: Request, call_next):
        request.state.user = {"username": request.headers.get("x-test-user", "owner-a")}
        return await call_next(request)

    return TestClient(app)



def valid_documentary_output(style="2d"):
    output = valid_output()
    style_prefix = (
        "hand-crafted 2D cinematic documentary film illustration, dramatic lighting, rich architectural detail, "
        if style == "2d" else
        "photorealistic 3D CGI documentary render, Unreal Engine 5 cinematic lighting, aerial perspective, "
    )
    prompt = (
        style_prefix + "sixteenth century stone monument exterior in its verified Indian city, aerial drone camera framing, "
        "golden sunrise atmosphere, detailed pillars and carvings, historically grounded landscape, no text, no logos."
    )
    output["scenes"] = [
        {**output["scenes"][0], "scene": i, "image_prompt": prompt,
         "visual_prompt": prompt, "source_ids": ["wiki-1"]}
        for i in range(1, 13)
    ]
    return output


def test_parse_output_accepts_complete_structured_package():
    parsed = phase1_studio._parse_output(json.dumps(valid_output(), ensure_ascii=False))
    assert parsed["scenes"][0]["scene"] == 1
    assert parsed["seo"]["title"] == "नमूना शीर्षक"

def test_parse_output_extracts_json_from_fence_or_short_preamble():
    raw = "यह रहा परिणाम:\\n```json\\n" + json.dumps(valid_output(), ensure_ascii=False) + "\\n```"
    parsed = phase1_studio._parse_output(raw)
    assert parsed["seo"]["title"] == "नमूना शीर्षक"


def test_parse_output_rejects_truncated_json_without_saving():
    with pytest.raises(Exception, match="JSON अधूरा"):
        phase1_studio._parse_output('{"script":"अधूरा"')


@pytest.mark.parametrize("raw", ["not json", "{}", '["wrong root"]'])
def test_parse_output_rejects_invalid_or_incomplete_payload(raw):
    with pytest.raises(Exception):
        phase1_studio._parse_output(raw)


@pytest.mark.parametrize("character_bible", [None, [], {}, {"Host": {"role": "host", "appearance": "Neutral presenter"}}, {"name": "Guide", "role": "narrator"}])
def test_parse_output_normalizes_empty_or_dict_character_bible(character_bible):
    output = valid_output()
    output["character_bible"] = character_bible
    parsed = phase1_studio._parse_output(json.dumps(output, ensure_ascii=False))
    assert isinstance(parsed["character_bible"], list)
    assert parsed["character_bible"]
    assert all(isinstance(item, dict) for item in parsed["character_bible"])
    assert parsed["character_bible"][0]["name"]


def test_documentary_prompt_requires_non_empty_character_list():
    payload = phase1_studio.GenerateInput(
        topic="जलवायु परिवर्तन", video_format="documentary",
        language="hindi", tone="educational", mode="CREATE", provider="local"
    )
    prompt = phase1_studio._prompt(payload)
    assert "non-empty JSON list/array" in prompt
    assert "Narrator or Host" in prompt


def test_parse_output_rejects_empty_scene_sections():
    output = valid_output()
    output["scenes"] = []
    with pytest.raises(Exception):
        phase1_studio._parse_output(json.dumps(output, ensure_ascii=False))


def test_refine_requires_previous_output_and_instruction(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    client = make_client()
    base = {
        "topic": "भारत का इतिहास", "video_format": "documentary",
        "language": "hindi", "tone": "serious", "mode": "REFINE", "provider": "local"
    }
    response = client.post("/api/phase1/generate", json=base)
    assert response.status_code == 400
    base["previous_output"] = valid_output()
    response = client.post("/api/phase1/generate", json=base)
    assert response.status_code == 400
    assert "सुधार" in response.json()["detail"]


def test_prompt_contains_hindi_mode_and_no_fake_media_claims():
    payload = phase1_studio.GenerateInput(
        topic="भारत का इतिहास", video_format="documentary",
        language="hindi", tone="serious", mode="PLAN", provider="local"
    )
    prompt = phase1_studio._prompt(payload)
    assert "स्वाभाविक हिंदी (देवनागरी)" in prompt
    assert "research outline" in prompt
    assert "Return ONLY one valid JSON object" in prompt


def test_generate_auto_repairs_roman_hindi_narration_before_saving(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    bad = valid_output()
    bad["script"] = "This is Roman Hinglish."
    bad["scenes"][0]["dialogue_or_narration"] = "Hello dosto"
    good = valid_output()
    calls = []

    def fake_generate(prompt, workflow, provider):
        calls.append(prompt)
        output = bad if len(calls) == 1 else good
        return {"provider": provider, "model": "test-local", "output": json.dumps(output, ensure_ascii=False)}

    monkeypatch.setattr(phase1_studio, "generate_text", fake_generate)
    response = make_client().post("/api/phase1/generate", json={
        "topic": "भारत का इतिहास", "video_format": "short",
        "language": "hindi", "tone": "serious", "mode": "CREATE", "provider": "local"
    })
    assert response.status_code == 200
    assert response.json()["saved"] is True
    assert len(calls) == 2
    assert "Rewrite ONLY the top-level script" in calls[1]
    assert response.json()["output"]["script"] == good["script"]


def test_generate_persists_sqlite_and_exports_json_markdown(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    output = valid_documentary_output()
    calls = {}

    def fake_generate(prompt, workflow, provider):
        calls["provider"] = provider
        return {"provider": provider, "model": "test-local", "output": json.dumps(output, ensure_ascii=False)}

    monkeypatch.setattr(phase1_studio, "generate_text", fake_generate)
    monkeypatch.setattr(phase1_studio, "research_topic", lambda topic: {"topic": topic, "research_status": "sources_found_secondary_review_required", "sources": [{"id": "wiki-1", "title": "भारत का इतिहास", "url": "https://en.wikipedia.org/wiki/History_of_India"}], "commons_candidates": []})
    client = make_client()
    response = client.post("/api/phase1/generate", json={
        "topic": "भारत का इतिहास", "video_format": "documentary",
        "language": "hindi", "tone": "serious", "mode": "CREATE", "provider": "local"
    })
    assert response.status_code == 200
    data = response.json()
    assert data["saved"] is True
    assert data["provider"] == "local"
    assert data["media_generated"] is False
    assert data["live_research_performed"] is True
    assert data["research_source_count"] == 1
    assert data["output"]["visual_style"] == "2d"
    assert calls["provider"] == "local"

    loaded = client.get("/api/phase1/projects/" + data["id"])
    assert loaded.status_code == 200
    assert loaded.json()["output"]["script"] == output["script"]

    exported = client.get("/api/phase1/projects/" + data["id"] + "/export.json")
    assert exported.status_code == 200
    assert exported.json()["output"]["seo"]["title"] == "नमूना शीर्षक"

    markdown = client.get("/api/phase1/projects/" + data["id"] + "/export.md")
    assert markdown.status_code == 200
    assert "# भारत का इतिहास" in markdown.text
    assert "Images, voice, audio and video have not been generated" in markdown.text


def test_projects_are_isolated_by_request_user(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(phase1_studio, "generate_text", lambda *args: {
        "provider": "local", "model": "test", "output": json.dumps(valid_output(), ensure_ascii=False)
    })
    client = make_client()
    created = client.post("/api/phase1/generate", headers={"x-test-user": "alice"}, json={
        "topic": "साझा नहीं", "video_format": "short", "language": "hindi",
        "tone": "engaging", "mode": "CREATE", "provider": "local"
    }).json()
    assert client.get("/api/phase1/projects/" + created["id"], headers={"x-test-user": "bob"}).status_code == 404


def test_hindi_script_requires_english_visual_prompts_and_historical_fact_guard():
    payload = phase1_studio.GenerateInput(
        topic="कुतुब मीनार और दिल्ली का इतिहास", video_format="documentary",
        language="hindi", tone="serious", mode="CREATE", provider="local"
    )
    prompt = phase1_studio._prompt(payload)
    assert "story, script" in prompt
    assert "image_prompt and visual_prompt MUST be detailed, clear" in prompt
    assert "ENGLISH ONLY" in prompt
    assert "historical proper nouns" in prompt
    assert "FACT GUARD" in prompt
    assert '"source_ids":["wiki-123"]' in prompt
    assert "Never rename, corrupt spelling" in prompt


def test_documentary_preset_prompt_has_suspense_history_pratham_and_visual_contract():
    payload = phase1_studio.GenerateInput(
        topic="सिंधु घाटी सभ्यता के पतन का रहस्य", video_format="documentary",
        language="hindi", tone="documentary", mode="CREATE", provider="local"
    )
    prompt = phase1_studio._prompt(payload)
    assert "DOCUMENTARY VIDEO PRESET — ADVANCED MULTI-SCENE STORYBOARD ENGINE (MANDATORY)" in prompt
    assert "15–25 second suspenseful" in prompt
    assert "deep historical/contextual narrative" in prompt
    assert "Pratham's clear Hindi male voice-over" in prompt
    assert "Every scene's image_prompt and visual_prompt must each contain 25–40 or more meaningful English words" in prompt
    assert "never archival evidence" in prompt
    assert "exactly 12 sequential scenes" in prompt
    assert "STRICT VISUAL VARIETY" in prompt
    assert "different camera angle/framing" in prompt
    assert "25–40 or more meaningful English words" in prompt
    assert "hand-crafted 2D cinematic documentary film illustration" in prompt



def test_documentary_research_is_required_before_ai_script(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    calls = []
    monkeypatch.setattr(phase1_studio, "research_topic", lambda topic: {
        "topic": topic, "research_status": "sources_found_secondary_review_required",
        "sources": [{"id": "wiki-1", "title": "Qutb Minar", "url": "https://en.wikipedia.org/wiki/Qutb_Minar",
                     "extract": "Qutb Minar is in Delhi."}],
        "commons_candidates": [],
    })
    monkeypatch.setattr(phase1_studio, "generate_text", lambda prompt, workflow, provider: (
        calls.append(prompt) or {"provider": provider, "model": "test", "output": json.dumps(valid_documentary_output("3d"), ensure_ascii=False)}
    ))
    response = make_client().post("/api/phase1/generate", json={
        "topic": "कुतुब मीनार", "video_format": "documentary",
        "language": "hindi", "tone": "serious", "mode": "CREATE",
        "provider": "local", "visual_style": "3d",
    })
    assert response.status_code == 200
    assert calls and "Qutb Minar" in calls[0]
    assert "fetched BEFORE script generation" in calls[0]
    assert response.json()["live_research_performed"] is True
    assert response.json()["output"]["visual_style"] == "3d"


def test_documentary_generation_fails_closed_when_research_unavailable(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    calls = []
    def unavailable(topic):
        raise phase1_studio.ResearchUnavailable("Wikipedia unreachable")
    monkeypatch.setattr(phase1_studio, "research_topic", unavailable)
    monkeypatch.setattr(phase1_studio, "generate_text", lambda *args: calls.append(args))
    response = make_client().post("/api/phase1/generate", json={
        "topic": "कुतुब मीनार", "video_format": "documentary",
        "language": "hindi", "tone": "serious", "mode": "CREATE", "provider": "local",
    })
    assert response.status_code == 503
    assert "live research जरूरी है" in response.json()["detail"]
    assert not calls


def test_hindi_proofread_repairs_common_documentary_transcription_errors():
    text, changes = phase1_studio.proofread_hindi_text(
        "मानव शरीफ के बारे में, विंम्स उड़ते हैं, मछली तेरती है और यह करवत है।"
    )
    assert "मानव शरीर" in text and "विंग्स" in text
    assert "तैरती" in text and "यह चमत्कार" in text
    assert len(changes) == 4


def test_documentary_style_is_added_before_strict_validation():
    output = valid_documentary_output()
    output["scenes"][0]["image_prompt"] = (
        "Ancient temple exterior in its verified Indian location, wide aerial view at sunrise, detailed stone carvings, period accurate architecture, surrounding hills and trees, warm golden light, atmospheric documentary composition."
    )
    output["scenes"][0]["visual_prompt"] = (
        "Ancient temple courtyard in its verified historical setting, low angle camera framing, warm morning light across carved pillars, realistic stone textures, quiet surrounding landscape, carefully researched architectural details and balanced cinematic composition."
    )
    phase1_studio._enforce_documentary_visual_style(output, "2d")
    phase1_studio._validate_documentary_output(output, {"sources": [{"id": "wiki-1"}]}, "2d")
    assert "hand-crafted 2D cinematic documentary film illustration" in output["scenes"][0]["image_prompt"]
    assert "hand-crafted 2D cinematic documentary film illustration" in output["scenes"][0]["visual_prompt"]


def test_documentary_style_rejects_explicit_opposite_style():
    output = valid_documentary_output()
    output["scenes"][0]["image_prompt"] += " photorealistic 3D CGI documentary render."
    with pytest.raises(Exception, match="विपरीत style"):
        phase1_studio._enforce_documentary_visual_style(output, "2d")


def test_documentary_gate_rejects_non_english_visual_prompt():
    output = valid_documentary_output()
    output["scenes"][0]["image_prompt"] += " मंदिर"
    with pytest.raises(Exception, match="केवल English"):
        phase1_studio._validate_documentary_output(output, {"sources": [{"id": "wiki-1"}]}, "2d")


def test_documentary_gate_requires_outline_source_citations():
    output = valid_documentary_output()
    output["research_outline"][0]["source_ids"] = ["missing-source"]
    with pytest.raises(Exception, match="research outline"):
        phase1_studio._validate_documentary_output(output, {"sources": [{"id": "wiki-1"}]}, "2d")


def test_hindi_proofread_preserves_valid_sharif_word():
    text, changes = phase1_studio.proofread_hindi_text("वह एक शरीफ व्यक्ति है।")
    assert text == "वह एक शरीफ व्यक्ति है।"
    assert changes == []


def test_selected_visual_style_is_enforced_for_non_documentary_formats():
    payload = phase1_studio.GenerateInput(
        topic="काल्पनिक विज्ञान कथा", video_format="film", visual_style="3d"
    )
    prompt = phase1_studio._prompt(payload)
    assert "Visual style: 3D" in prompt
    assert "photorealistic 3D CGI documentary render" in prompt
