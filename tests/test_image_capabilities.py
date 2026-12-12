from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image

from app import main, image_generator


def test_image_capabilities_reports_production_safety_gate(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "false")
    response = TestClient(main.app).get("/api/images/capabilities")
    assert response.status_code == 200
    assert response.json()["production_enabled"] is False


def test_image_generation_post_is_blocked_when_production_is_paused(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "false")
    monkeypatch.setattr(
        main,
        "generate_image",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("generation must not run")),
    )
    response = TestClient(main.app).post(
        "/api/images",
        json={"prompt": "A fort at sunrise", "kind": "scene", "aspect": "portrait"},
    )
    assert response.status_code == 503
    assert "production is paused" in response.json()["detail"].lower()


def test_android_image_api_returns_validated_procedural_jpeg(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(main, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(
        image_generator,
        "image_workflow_status",
        lambda: {
            "available": False, "workflow_configured": False,
            "server_reachable": False, "workflow_valid": False,
            "nodes_verified": False, "missing_nodes": [],
            "missing_models": [], "reason": "ComfyUI not configured",
        },
    )

    def procedural_jpeg(prompt, width, height):
        buffer = BytesIO()
        Image.new("RGB", (width, height), (32, 64, 96)).save(buffer, format="JPEG")
        return buffer.getvalue()

    monkeypatch.setattr(image_generator, "generate_procedural_scene_bytes", procedural_jpeg)
    client = TestClient(main.app)
    response = client.post(
        "/api/images",
        json={"prompt": "A sunrise over an Indian fort", "kind": "scene", "aspect": "portrait"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "SINTU Procedural Art (offline)"
    assert data["format"] == "JPEG"
    assert data["width"] == 768 and data["height"] == 1360
    assert "not a generative-AI image" in data["notice"]
    image_response = client.get(data["url"])
    assert image_response.status_code == 200
    assert image_response.headers["content-type"] == "image/jpeg"
    assert image_response.content[:3] == b"\xff\xd8\xff"


def test_image_generation_writes_complete_provenance_sidecar(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(
        image_generator, "image_status",
        lambda: {
            "comfyui_available": False, "local_available": True,
            "enabled_by_admin": False, "provider_configured": False,
            "access_token_configured": False, "model": "unused",
        },
    )

    def procedural_jpeg(prompt, width, height):
        buffer = BytesIO()
        Image.new("RGB", (width, height), (32, 64, 96)).save(buffer, format="JPEG")
        return buffer.getvalue()

    monkeypatch.setattr(image_generator, "generate_procedural_scene_bytes", procedural_jpeg)
    result = image_generator.generate_image("A sunrise over an Indian fort")
    image_path = tmp_path / f"{result['image_id']}.jpg"
    sidecar_path = image_path.with_suffix(".source.json")

    assert image_path.is_file()
    assert sidecar_path.is_file()
    import json
    metadata = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert metadata["image_id"] == result["image_id"]
    assert metadata["provider"] == "SINTU Procedural Art (offline)"
    assert metadata["prompt"] == "A sunrise over an Indian fort"


def test_image_generation_removes_asset_when_provenance_write_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(
        image_generator, "image_status",
        lambda: {
            "comfyui_available": False, "local_available": True,
            "enabled_by_admin": False, "provider_configured": False,
            "access_token_configured": False, "model": "unused",
        },
    )

    def procedural_jpeg(prompt, width, height):
        buffer = BytesIO()
        Image.new("RGB", (width, height), (32, 64, 96)).save(buffer, format="JPEG")
        return buffer.getvalue()

    monkeypatch.setattr(image_generator, "generate_procedural_scene_bytes", procedural_jpeg)

    def fail_replace(source, destination):
        raise OSError("simulated atomic sidecar failure")

    monkeypatch.setattr(image_generator.os, "replace", fail_replace)
    import pytest
    with pytest.raises(image_generator.ImageGenerationFailed, match="provenance"):
        image_generator.generate_image("A sunrise over an Indian fort")

    assert list(tmp_path.glob("*.jpg")) == []
    assert list(tmp_path.glob("*.source.json")) == []
    assert list(tmp_path.glob("*.tmp")) == []


def test_image_api_forwards_valid_character_reference_id(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    monkeypatch.setattr(main, "image_status", lambda: {
        "local_available": True, "enabled_by_admin": False,
        "provider_configured": False, "comfyui_available": True,
        "image_consistency_available": True,
    })
    captured = {}
    def fake_generate(prompt, kind, aspect, reference_image_id=None):
        captured.update(prompt=prompt, kind=kind, aspect=aspect,
                        reference_image_id=reference_image_id)
        return {"image_id": "b" * 32, "provider": "ComfyUI (local AI)"}
    monkeypatch.setattr(main, "generate_image", fake_generate)
    reference_id = "a" * 32
    response = TestClient(main.app).post("/api/images", json={
        "prompt": "same character at a railway station",
        "kind": "scene", "aspect": "portrait",
        "reference_image_id": reference_id,
    })
    assert response.status_code == 200
    assert captured == {
        "prompt": "same character at a railway station",
        "kind": "scene", "aspect": "portrait",
        "reference_image_id": reference_id,
    }


def test_image_api_rejects_malformed_character_reference_id(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    response = TestClient(main.app).post("/api/images", json={
        "prompt": "character portrait", "reference_image_id": "../outside",
    })
    assert response.status_code == 422


def test_image_studio_exposes_verified_character_reference_control():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    html = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    script = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="imageReferenceId"' in html
    assert 'id="imageReferenceNotice"' in html
    assert "SINTU_IMAGE_CONSISTENCY_AVAILABLE" in script
    assert "reference_image_id: referenceImageId" in script
    assert "Procedural illustration is a separate fallback, not generative AI;" in script
