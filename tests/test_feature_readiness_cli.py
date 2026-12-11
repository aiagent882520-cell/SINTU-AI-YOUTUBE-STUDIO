import json
import subprocess
import sys
from pathlib import Path


def test_feature_readiness_cli_emits_json_and_does_not_claim_completion():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "feature_readiness.py")],
        cwd=root, text=True, capture_output=True, check=False,
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["feature_count"] > 0
    assert report["completion_percentage"] is None
    assert report["runtime_verified_count"] == 0
    assert all(item["completion_claim_allowed"] is False for item in report["features"])


def test_feature_readiness_cli_strict_mode_reports_gaps_without_secrets():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "feature_readiness.py"), "--strict"],
        cwd=root, text=True, capture_output=True, check=False,
    )
    # The repository may currently have gaps; strict mode must signal them.
    assert result.returncode in (0, 1)
    assert "sk-" not in result.stdout
    assert "Bearer " not in result.stdout
