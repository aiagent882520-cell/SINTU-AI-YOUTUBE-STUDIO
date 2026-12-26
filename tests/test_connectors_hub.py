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
        conn.execute("INSERT INTO connected_apps(user_id,connector_id,category,status,account_label,updated_at) VALUES(?,?,?,?,?,?)",(101,"youtube","social","approval_required","A channel","now"))
        assert conn.execute("SELECT account_label FROM connected_apps WHERE user_id=101 AND connector_id='youtube'").fetchone()[0]=="A channel"
        assert conn.execute("SELECT account_label FROM connected_apps WHERE user_id=202 AND connector_id='youtube'").fetchone()[0]==""
