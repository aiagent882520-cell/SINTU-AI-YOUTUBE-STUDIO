from app.feature_readiness import FEATURES, build_readiness_report


def test_report_never_claims_runtime_or_device_verification(tmp_path):
    report = build_readiness_report(tmp_path, env={})
    assert report["schema_version"] == 3
    assert report["feature_count"] == len(FEATURES)
    assert report["runtime_verified_count"] == 0
    assert report["device_verified_count"] == 0
    assert report["completion_percentage"] is None
    assert all(row["runtime_verified"] is False for row in report["features"])
    assert all(row["device_verified"] is False for row in report["features"])
    assert all(row["completion_claim_allowed"] is False for row in report["features"])


def test_feature_register_is_unique_and_has_acceptance_criteria():
    ids = [feature["id"] for feature in FEATURES]
    assert len(ids) == len(set(ids))
    assert len(FEATURES) >= 30
    assert all(feature["files"] for feature in FEATURES)
    assert all(feature["acceptance_checks"] for feature in FEATURES)
    assert all(feature["area"] for feature in FEATURES)


def test_existing_source_is_not_mistaken_for_working_feature(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "ai_brain.py").write_text("# source exists", encoding="utf-8")
    (tmp_path / "app" / "principal_ai_council.py").write_text("# source exists", encoding="utf-8")
    report = build_readiness_report(tmp_path, env={})
    brain = next(row for row in report["features"] if row["id"] == "master_ai_brain")
    assert brain["source_present"] is True
    assert brain["status"] == "source_present"
    assert brain["runtime_verified"] is False
    assert brain["completion_claim_allowed"] is False


def test_missing_source_paths_are_reported(tmp_path):
    report = build_readiness_report(tmp_path, env={})
    brain = next(row for row in report["features"] if row["id"] == "master_ai_brain")
    assert brain["status"] == "source_missing"
    assert brain["missing_paths"] == ["app/ai_brain.py", "app/principal_ai_council.py"]


def test_device_and_owner_gates_are_explicit():
    by_id = {feature["id"]: feature for feature in FEATURES}
    assert by_id["android_application"]["device_required"] is True
    assert by_id["youtube_upload"]["owner_approval_required"] is True
    assert by_id["youtube_upload"]["external_dependencies"]

def test_registered_source_paths_exist_in_checkout():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    missing = {
        path
        for feature in FEATURES
        for path in feature["files"]
        if not (root / path).exists()
    }
    assert not missing, f"Feature register references missing paths: {sorted(missing)}"


def test_source_inventory_counts_and_declared_paths_are_complete(tmp_path):
    report = build_readiness_report(tmp_path)
    assert report["source_present_count"] + report["source_missing_count"] == report["feature_count"]
    assert report["source_present_count"] == 0
    assert report["source_missing_count"] == report["feature_count"]
    for feature, row in zip(FEATURES, report["features"]):
        assert row["source_paths"] == list(feature["files"])
        assert set(row["missing_paths"]).issubset(set(row["source_paths"]))



def test_project_summary_never_claims_release_or_completion_from_source_paths(tmp_path):
    report = build_readiness_report(tmp_path)
    overall = report["overall"]
    assert overall["release_status"] == "NOT_READY"
    assert overall["readiness_status"] == "SOURCE_INVENTORY_ONLY"
    assert overall["feature_count"] == report["feature_count"]
    assert overall["source_missing_count"] == report["feature_count"]
    assert overall["runtime_verified_count"] == 0
    assert overall["device_verified_count"] == 0
    assert overall["completion_percentage"] is None
    assert overall["completion_claim_allowed"] is False
    assert len(overall["blocking_gates"]) >= 7
    assert len(overall["approval_restrictions"]) >= 2


def test_project_summary_reports_registered_paths_without_runtime_inference():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    report = build_readiness_report(root)
    overall = report["overall"]
    assert overall["source_missing_count"] == 0
    assert overall["feature_source_status"] == "ALL_REGISTERED_PATHS_PRESENT"
    assert overall["source_present_count"] == report["feature_count"]
    assert overall["runtime_verified_count"] == 0
    assert overall["device_verified_count"] == 0
    assert overall["release_status"] == "NOT_READY"
    assert sum(item["feature_count"] for item in report["area_counts"].values()) == report["feature_count"]
    assert sum(item["source_present_count"] for item in report["area_counts"].values()) == report["feature_count"]
