from app.feature_readiness import FEATURES, build_readiness_report


def test_report_never_claims_runtime_or_device_verification(tmp_path):
    report = build_readiness_report(tmp_path, env={})
    assert report["feature_count"] == len(FEATURES)
    assert report["runtime_verified_count"] == 0
    assert report["device_verified_count"] == 0
    assert report["completion_percentage"] is None
    assert all(row["runtime_verified"] is False for row in report["features"])
    assert all(row["completion_claim_allowed"] is False for row in report["features"])


def test_existing_source_is_not_mistaken_for_working_feature(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "ai_brain.py").write_text("# source exists", encoding="utf-8")
    report = build_readiness_report(tmp_path, env={})
    brain = next(row for row in report["features"] if row["id"] == "master_ai_brain")
    assert brain["source_present"] is True
    assert brain["status"] == "configuration_missing"
    assert brain["runtime_verified"] is False
    assert brain["missing_environment"] == ["OPENAI_API_KEY"]


def test_missing_source_paths_are_reported(tmp_path):
    report = build_readiness_report(tmp_path, env={"OPENAI_API_KEY": "configured"})
    brain = next(row for row in report["features"] if row["id"] == "master_ai_brain")
    assert brain["status"] == "source_missing"
    assert brain["missing_paths"] == ["app/ai_brain.py"]
