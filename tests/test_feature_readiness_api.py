from fastapi import HTTPException
from starlette.requests import Request

from app.main import admin_feature_readiness


def _request_with_user(user):
    request = Request({"type": "http", "headers": [], "method": "GET", "path": "/"})
    request.scope.setdefault("state", {})["user"] = user
    return request


def test_feature_readiness_endpoint_is_owner_only():
    try:
        admin_feature_readiness(_request_with_user({"is_owner": False}))
    except HTTPException as exc:
        assert exc.status_code == 403
        assert exc.detail == "Owner access required."
    else:
        raise AssertionError("Non-owner unexpectedly accessed project readiness.")


def test_feature_readiness_endpoint_returns_safe_project_summary():
    report = admin_feature_readiness(_request_with_user({"is_owner": True}))
    assert report["overall"]["project"] == "SINTU AI YOUTUBE STUDIO"
    assert report["overall"]["release_status"] == "NOT_READY"
    assert report["overall"]["completion_claim_allowed"] is False
    assert report["runtime_verified_count"] == 0
    assert report["device_verified_count"] == 0
    assert "repository_root" not in report
    assert report["generated_at"].endswith("+00:00")
