from __future__ import annotations

import sqlite3

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app import phase3_roles as phase3


def make_request(user=None, client=("127.0.0.1", 12345)):
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "GET", "scheme": "http", "path": "/api/phase3/panel",
        "raw_path": b"/api/phase3/panel", "query_string": b"", "headers": [],
        "server": ("testserver", 80), "client": client,
        "state": {"user": user} if user is not None else {},
    }
    return Request(scope)


def test_phase3_schema_is_idempotent_and_local(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    phase3.ensure_schema()
    phase3.ensure_schema()
    with phase3.connect() as conn:
        names = {row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
    assert {"phase3_request_events", "phase3_owner_settings",
            "phase3_registration_events", "security_audit"} <= names
    assert phase3.database_path().parent == tmp_path


def test_emergency_stop_persists_and_writes_audit(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    assert phase3.is_emergency_stopped() is False
    phase3.set_emergency_stop(True, "sintu-owner")
    assert phase3.is_emergency_stopped() is True
    phase3.set_emergency_stop(False, "sintu-owner")
    assert phase3.is_emergency_stopped() is False
    with phase3.connect() as conn:
        actions = [row["action"] for row in conn.execute(
            "SELECT action FROM security_audit ORDER BY id"
        )]
    assert actions == ["emergency_stop_enabled", "emergency_stop_disabled"]


def test_owner_gate_rejects_admin_and_viewer():
    with pytest.raises(HTTPException) as error:
        phase3._require_owner(make_request({"username": "limited", "role": "admin", "is_owner": 0}))
    assert error.value.status_code == 403


def test_owner_gate_accepts_bootstrap_owner():
    owner = phase3._require_owner(make_request({
        "username": "sintu-owner", "role": "admin", "is_owner": 1
    }))
    assert owner["username"] == "sintu-owner"


def test_user_panel_only_returns_projects_for_authenticated_username(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    phase3.ensure_schema()
    with phase3.connect() as conn:
        conn.execute("""CREATE TABLE phase1_projects(
            id TEXT PRIMARY KEY, owner_username TEXT NOT NULL, topic TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        conn.executemany("INSERT INTO phase1_projects VALUES(?,?,?,?)", [
            ("owned-project", "alice", "Alice project", "2026-12-15T00:00:00Z"),
            ("other-project", "bob", "Bob private project", "2026-12-15T00:00:00Z"),
        ])
    result = phase3.role_panel(make_request({"username": "alice", "role": "viewer", "is_owner": 0}))
    assert result["panel"] == "user"
    assert [project["id"] for project in result["projects"]] == ["owned-project"]


def test_registration_input_requires_strong_password_and_safe_username():
    assert phase3.RegistrationInput(username="new.user", password="long-enough-password").username == "new.user"
    with pytest.raises(Exception):
        phase3.RegistrationInput(username="../admin", password="long-enough-password")
    with pytest.raises(Exception):
        phase3.RegistrationInput(username="valid-user", password="short")



def test_admin_queue_requires_admin_and_returns_only_queue_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    phase3.ensure_schema()
    with phase3.connect() as conn:
        conn.execute("CREATE TABLE tasks(id INTEGER PRIMARY KEY, status TEXT NOT NULL)")
        conn.executemany("INSERT INTO tasks(status) VALUES(?)", [("Pending",), ("Failed",)])
        conn.execute("CREATE TABLE production_projects(id TEXT PRIMARY KEY)")
    with pytest.raises(HTTPException) as error:
        phase3.admin_queue(make_request({"username": "alice", "role": "viewer", "is_owner": 0}))
    assert error.value.status_code == 403
    result = phase3.admin_queue(make_request({"username": "moderator", "role": "admin", "is_owner": 0}))
    assert result["task_counts"] == {"Failed": 1, "Pending": 1}
    assert "private user content" in result["scope"]


def test_owner_overview_reports_local_counts_without_provider_quota_claims(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    phase3.ensure_schema()
    with phase3.connect() as conn:
        conn.execute("""CREATE TABLE admin_users(
            id INTEGER PRIMARY KEY, username TEXT, role TEXT, is_active INTEGER,
            is_owner INTEGER, created_at TEXT
        )""")
        conn.execute("INSERT INTO admin_users VALUES(1,'owner','admin',1,1,'now')")
        phase3.access_control.ensure_schema(conn)
        conn.execute("""CREATE TABLE phase1_projects(
            id TEXT PRIMARY KEY, owner_username TEXT, topic TEXT, updated_at TEXT
        )""")
        conn.execute("INSERT INTO phase1_projects VALUES('p1','owner','Topic','now')")
    result = phase3.owner_overview(make_request({"username": "owner", "role": "admin", "is_owner": 1}))
    assert result["owner"] == "Sintu Kumar"
    assert result["storage"]["phase1_projects"] == 1
    assert "provider dashboard" in result["api_usage"]["quota_note"]
    assert result["security"]["emergency_stop"] is False
