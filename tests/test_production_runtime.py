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


