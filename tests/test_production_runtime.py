def test_deterministic_strategy_payload_is_explicit_about_unverified_assumptions():
    import app.production_runtime as runtime

    payload = runtime._build_deterministic_strategy_payload(
        {"id": "run-1", "topic": "भारत में अंतरिक्ष अनुसंधान", "format_id": "youtube-shorts"},
        {"name": "YouTube Shorts"},
        {"sha256": "a" * 64},
    )

    assert payload["kind"] == "deterministic_content_strategy"
    assert payload["platform"] == "YouTube"
    assert payload["audience"]["status"] == "UNVALIDATED_HYPOTHESIS"
    assert payload["research_status"] == "SOURCE_LEDGER_PRESENT_REQUIRES_HUMAN_FACT_CHECK"
    assert payload["performance_forecast"] == "NOT_GENERATED_NO_CHANNEL_ANALYTICS"
    assert payload["status"] == "STRATEGY_FRAMEWORK_CREATED_NOT_PERFORMANCE_VALIDATED"
    assert payload["research_evidence_sha256"] == "a" * 64
    assert len(payload["narrative_framework"]) == 4


def test_deterministic_strategy_payload_rejects_missing_run_inputs():
    import pytest
    import app.production_runtime as runtime

    with pytest.raises(ValueError, match="valid topic and format"):
        runtime._build_deterministic_strategy_payload(
            {"id": "run-2", "topic": " ", "format_id": "youtube-shorts"},
            {"name": "YouTube Shorts"},
            None,
        )

def test_preproduction_stage_output_requires_structured_validated_artifacts():
    import json
    import pytest
    import app.production_runtime as runtime

    storyboard = {"scene_prompts": [
        f"Scene {i} shows a distinct cinematic subject in a richly detailed setting with dramatic natural lighting and deliberate camera composition."
        for i in range(1, 7)
    ]}
    validated = runtime.validate_preproduction_stage_output(
        "storyboard", json.dumps(storyboard), documentary=False
    )
    assert validated["scene_count"] == 6
    assert validated["status"] == "STRUCTURE_VALIDATED_NOT_RENDERED"

    character = {
        "characters": [{
            "name": "Narrator", "visual_identity": "Consistent illustrated narrator identity",
            "wardrobe": "Neutral dark jacket and plain shirt", "voice": "Adult Hindi narrator",
        }],
        "continuity_rules": ["Keep facial proportions, wardrobe and lighting consistent across every scene."],
    }
    result = runtime.validate_preproduction_stage_output(
        "character_bible", json.dumps(character), documentary=False
    )
    assert result["character_count"] == 1
    assert result["status"] == "IDENTITY_BRIEF_VALIDATED_NOT_IMAGE_CONSISTENCY_PROVEN"

    visual = {
        "visual_style": "Cinematic documentary realism with restrained saturation and natural textures.",
        "lighting": "Directional motivated lighting with controlled highlights and realistic shadows.",
        "camera_language": "Measured dolly movement, deliberate closeups and wide establishing compositions.",
        "color_palette": ["Muted earth tones and deep neutral shadows"],
        "scene_prompt_guidance": ["Use practical environmental details and realistic atmospheric depth."],
    }
    result = runtime.validate_preproduction_stage_output(
        "visual_development", json.dumps(visual), documentary=False
    )
    assert result["kind"] == "visual_development"
    assert result["status"] == "ART_DIRECTION_BRIEF_VALIDATED_NOT_IMAGE_GENERATED"


def test_preproduction_stage_output_rejects_invalid_or_unsupported_artifacts():
    import json
    import pytest
    import app.production_runtime as runtime

    with pytest.raises(ValueError, match="JSON object"):
        runtime.validate_preproduction_stage_output("character_bible", "not-json", documentary=False)
    with pytest.raises(ValueError, match="exactly 15"):
        runtime.validate_preproduction_stage_output(
            "storyboard",
            json.dumps({"scene_prompts": [
                f"Documentary shot {i} presents a detailed historical setting, subject, motivated lighting and deliberate cinematic camera composition."
                for i in range(1, 15)
            ]}),
            documentary=True,
        )
    with pytest.raises(ValueError, match="continuity rules"):
        runtime.validate_preproduction_stage_output(
            "character_bible",
            json.dumps({"characters": [{
                "name": "Narrator", "visual_identity": "An identity", "wardrobe": "A jacket", "voice": "Hindi"
            }], "continuity_rules": []}),
            documentary=False,
        )
    with pytest.raises(ValueError, match="Unsupported"):
        runtime.validate_preproduction_stage_output("publishing", "{}", documentary=False)

def test_unassigned_preproduction_stages_have_real_executor_and_evidence_gate():
    import inspect
    import app.production_runtime as runtime

    source = inspect.getsource(runtime.execute_run)
    assert "def execute_unassigned_preproduction_stages" in source
    assert 'for stage_id in ("script", "storyboard", "character_bible", "visual_development")' in source
    assert "validate_preproduction_stage_output(" in source
    assert 'verdict["decision"] == "PASS" and final_payload' in source
    assert '"media_generation_performed": False' in source
    assert 'before_sequence=stage_order.get(active_pipeline_stage, 99)' in source
    assert 'if stage["status"] == "skipped"' in source

def test_unassigned_script_stage_requires_hindi_first_narration():
    import json
    import pytest
    import app.production_runtime as runtime

    valid = {
        "title": "भारत की कहानी",
        "narration": ("भारत के इतिहास और समाज में अनेक परिवर्तन हुए। " * 12),
        "dialogue": ["हम इस विषय को प्रमाणों के आधार पर समझेंगे।"],
    }
    result = runtime.validate_preproduction_stage_output(
        "script", json.dumps(valid, ensure_ascii=False), documentary=True
    )
    assert result["devanagari_letter_ratio"] >= 0.90
    assert result["status"] == "SCRIPT_DRAFT_VALIDATED_NOT_FACT_CHECKED"

    invalid = {**valid, "narration": "This is an English narration. " * 20}
    with pytest.raises(ValueError, match="90 percent Devanagari"):
        runtime.validate_preproduction_stage_output(
            "script", json.dumps(invalid), documentary=False
        )
