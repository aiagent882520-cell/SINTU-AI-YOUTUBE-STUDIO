import sqlite3
from pathlib import Path
from PIL import Image
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app import provider_registry, i2v_studio, studio_casting

def test_paid_provider_ids_are_always_locked():
    for providers in provider_registry.capability_registry().values():
        for provider in providers:
            if provider["provider_id"] in provider_registry.PAID_LOCKED:
                assert provider["tier"] == "paid_locked"
                assert provider["ready"] is False

def test_i2v_unconfigured_returns_exact_honest_message(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    i2v_studio.ensure_schema()
    image = tmp_path / "source.png"
    Image.new("RGB", (8, 8)).save(image)
    asset_id = "a" * 32
    with sqlite3.connect(i2v_studio._db()) as conn:
        conn.execute("INSERT INTO i2v_assets VALUES(?,?,?,?,?)", (asset_id, str(image), "image/png", "sha", "now"))
    monkeypatch.delenv("COMFYUI_URL", raising=False)
    monkeypatch.delenv("SINTU_I2V_WORKFLOW", raising=False)
    app = FastAPI()
    app.include_router(i2v_studio.router)
    response = TestClient(app).post(f"/api/i2v/{asset_id}/generate")
    assert response.status_code == 422
    assert response.json()["detail"] == "Create a motion plan first"

def test_scene_location_table_is_created(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    studio_casting.ensure_schema()
    with sqlite3.connect(studio_casting._db_path()) as conn:
        assert conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scene_locations'").fetchone()

def test_missing_consistency_image_returns_null():
    data = i2v_studio.measurable_consistency("/missing/reference.png", "/missing/generated.png")
    assert data["score"] is None
    assert data["note"] == "measurable_comparison_unavailable"

def test_scene_location_validation_is_project_scoped():
    assert studio_casting.validate_scene_location("project-a", "project-a") is True
    assert studio_casting.validate_scene_location("project-b", "project-a") is False
    assert studio_casting.validate_scene_location(None, "project-a") is False
