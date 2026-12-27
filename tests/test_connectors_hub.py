import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import connectors_hub


def test_connector_registry_seeds_honest_india_tiktok_and_no_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    monkeypatch.setenv("GROQ_API_KEY", "must-not-leak")
    connectors_hub.ensure_schema()
    with connectors_hub._db() as conn:
        items = connectors_hub._connector_snapshot(conn, {"id": 7, "role": "owner", "is_owner": True}, include_infra=True)
    by_id = {item["connector_id"]: item for item in items}
    assert by_id["tiktok"]["status"] == "region_restricted"
    assert by_id["groq_free"]["status"] == "approval_required"
    serialized = json.dumps(items)
    assert "must-not-leak" not in serialized
    assert "GROQ_API_KEY" not in serialized


def test_connector_owner_guard_rejects_non_owner():
    request = SimpleNamespace(state=SimpleNamespace(user={"id": 8, "is_owner": False}))
    with pytest.raises(HTTPException) as error:
        connectors_hub._owner(request)
    assert error.value.status_code == 403


def test_publish_mp4_rejects_missing_and_outside_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    with pytest.raises(HTTPException) as missing:
        connectors_hub._mp4_info(str(tmp_path / "missing.mp4"))
    assert missing.value.status_code == 400
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"x" * 2048)
    with pytest.raises(HTTPException) as invalid:
        connectors_hub._mp4_info(str(outside))
    assert invalid.value.status_code == 400


def test_publish_approval_schema_is_owner_scoped(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    connectors_hub.ensure_schema()
    with connectors_hub._db() as conn:
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(publish_approval_queue)")}
    assert {"user_id", "status", "media_sha256", "approved_at", "approved_by"} <= columns


def test_publish_approval_requires_explicit_confirmation():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        connectors_hub.PublishApproveInput(
            queue_id="a" * 32, platform="youtube", account="My channel",
            title="A video", caption="Review me", privacy="private"
        )


def test_publish_prepare_rejects_unverified_file_before_queue(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    outside = tmp_path / "not-a-generated-video.mp4"
    outside.write_bytes(b"x" * 2048)
    with pytest.raises(HTTPException) as error:
        connectors_hub._mp4_info(str(outside))
    assert error.value.status_code == 400



def test_social_connectors_are_isolated_by_authenticated_user(monkeypatch,tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR",str(tmp_path));connectors_hub.ensure_schema()
    ua={"id":101,"role":"user","is_owner":False};ub={"id":202,"role":"admin","is_owner":False}
    with connectors_hub._db() as conn:
        aa=connectors_hub._connector_snapshot(conn,ua);bb=connectors_hub._connector_snapshot(conn,ub)
        assert [x["connector_id"] for x in aa]==["youtube","facebook","instagram","tiktok"]
        assert all(x["category"]=="social" for x in bb)
        conn.execute("UPDATE connected_apps SET status=?,account_label=?,updated_at=? WHERE user_id=? AND connector_id=?",("approval_required","A channel","now",101,"youtube"))
        assert conn.execute("SELECT account_label FROM connected_apps WHERE user_id=101 AND connector_id='youtube'").fetchone()[0]=="A channel"
        assert conn.execute("SELECT account_label FROM connected_apps WHERE user_id=202 AND connector_id='youtube'").fetchone()[0]==""



def test_social_connector_routes_scope_each_platform_to_authenticated_user(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    connectors_hub.ensure_schema()
    for user_id, role in ((11, "owner"), (22, "admin"), (33, "user")):
        request = SimpleNamespace(state=SimpleNamespace(user={"id": user_id, "role": role, "is_owner": role == "owner"}))
        for platform in ("youtube", "facebook", "instagram", "tiktok"):
            connectors_hub.configure_social_connector(platform, connectors_hub.SocialConnectorConfig(account_label=f"{role}-{platform}"), request)
        listed = connectors_hub.list_connectors(request)["connectors"]
        social = {item["connector_id"]: item for item in listed if item["category"] == "social"}
        assert set(social) == {"youtube", "facebook", "instagram", "tiktok"}
        assert social["youtube"]["account_label"] == f"{role}-youtube"
        assert social["tiktok"]["status"] == "region_restricted"
    with connectors_hub._db() as conn:
        for user_id, role in ((11, "owner"), (22, "admin"), (33, "user")):
            row = conn.execute("SELECT account_label FROM connected_apps WHERE user_id=? AND connector_id='instagram'", (user_id,)).fetchone()
            assert row["account_label"] == f"{role}-instagram"
        assert conn.execute("SELECT COUNT(*) FROM connected_apps").fetchone()[0] == 12


def test_owner_diagnostics_requires_exact_owner_role():
    for role in ("admin", "user", ""):
        request = SimpleNamespace(state=SimpleNamespace(user={"id": 9, "role": role, "is_owner": True}))
        with pytest.raises(HTTPException) as error:
            connectors_hub._owner(request)
        assert error.value.status_code == 403
    owner_request = SimpleNamespace(state=SimpleNamespace(user={"id": 1, "role": "owner", "is_owner": False}))
    assert connectors_hub._owner(owner_request)["id"] == 1


def test_public_white_label_sanitizes_all_configured_vendor_names():
    from app.main import brand_provider_label, sanitize_public_message, _sanitize_public_payload
    vendors = ("Groq", "Cloudflare", "FLUX", "edge-tts", "Piper", "eSpeak", "FFmpeg",
               "Gemini", "ComfyUI", "Ollama", "Wikimedia", "OpenAI", "ChatGPT", "Veo",
               "Kling", "Runway", "HeyGen", "D-ID", "Google Flow", "Google AI Studio")
    for vendor in vendors:
        safe = sanitize_public_message("Provider " + vendor + " failed")
        assert vendor.lower() not in safe.lower()
        assert brand_provider_label(vendor) == "SINTU AI service"
    payload = _sanitize_public_payload({"detail": "Cloudflare failed", "nested": ["Groq", "ready"]})
    assert payload == {"detail": "SINTU AI service failed", "nested": ["SINTU AI service", "ready"]}
    assert sanitize_public_message("Publish to YouTube, Facebook, Instagram and TikTok") == "Publish to YouTube, Facebook, Instagram and TikTok"


def test_health_raw_diagnostics_are_exact_owner_only():
    from app.main import health
    admin = SimpleNamespace(state=SimpleNamespace(user={"id": 2, "role": "admin", "is_owner": False}))
    user = SimpleNamespace(state=SimpleNamespace(user={"id": 3, "role": "user", "is_owner": False}))
    flagged_owner = SimpleNamespace(state=SimpleNamespace(user={"id": 4, "role": "admin", "is_owner": True}))
    owner = SimpleNamespace(state=SimpleNamespace(user={"id": 1, "role": "owner", "is_owner": False}))
    assert "providers" not in health(admin)
    assert "providers" not in health(user)
    assert "providers" in health(flagged_owner)
    assert "providers" in health(owner)



def test_public_payload_sanitizer_removes_vendor_names_from_object_keys():
    from app.main import _sanitize_public_payload
    safe = _sanitize_public_payload({
        "providers": {"groq": {"name": "Groq"}, "cloudflare_workers_ai": {"name": "Cloudflare"}},
        "message": "eSpeak and Gemini-omni-1.1-flash are unavailable",
    })
    serialized = json.dumps(safe).lower()
    for vendor in ("groq", "cloudflare", "espeak", "gemini"):
        assert vendor not in serialized


def test_social_connector_list_keeps_zero_cost_paid_lock(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    request = SimpleNamespace(state=SimpleNamespace(user={"id": 44, "role": "user"}))
    response = connectors_hub.list_connectors(request)
    assert response["zero_cost_mode"] is True
    assert response["paid_upgrades_allowed"] is False
