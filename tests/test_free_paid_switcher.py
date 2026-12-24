from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pathlib import Path
import pytest
from app import studio_plan
@pytest.fixture
def client(tmp_path, monkeypatch):
    import sqlite3
    def db():
        c=sqlite3.connect(tmp_path / "plan.db")
        c.row_factory=sqlite3.Row
        return c
    monkeypatch.setattr(studio_plan, "_db", db)
    app=FastAPI()
    @app.middleware("http")
    async def identity(request, call_next):
        request.state.user={"is_owner": request.headers.get("x-test-owner")=="yes"}
        return await call_next(request)
    app.include_router(studio_plan.router)
    return TestClient(app)
def test_owner_only(client):
    assert client.get("/api/studio/plan-settings").status_code==403
    assert client.post("/api/studio/plan-settings",json={"default_mode":"paid","allow_paid_upgrades":True}).status_code==403
def test_no_secret_leak_and_default(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY","secret-test-value")
    r=client.get("/api/studio/plan-settings",headers={"x-test-owner":"yes"})
    assert r.status_code==200 and "secret-test-value" not in r.text
    assert r.json()["default_mode"]=="free" and not r.json()["allow_paid_upgrades"]
    assert next(p for p in r.json()["providers"] if p["id"]=="openai_image")["key_configured"]
def test_paid_blocked(client, monkeypatch):
    monkeypatch.delenv("VEO_API_KEY", raising=False)
    with pytest.raises(HTTPException) as e: studio_plan.require_paid_provider("veo")
    assert e.value.status_code==403
    assert client.post("/api/studio/plan-settings",headers={"x-test-owner":"yes"},json={"default_mode":"paid","allow_paid_upgrades":True}).status_code==200
    with pytest.raises(HTTPException) as e: studio_plan.require_paid_provider("veo")
    assert e.value.status_code==403
def test_selectable_modes():
    html=(Path(__file__).resolve().parents[1]/"app/static/studio_flow.html").read_text()
    assert html.count('data-mode="free"')>=4 and html.count('data-mode="paid"')>=4
    assert 'data-mode="paid" disabled' not in html
