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
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "procedural")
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
        json={"prompt": "A sunrise over an Indian fort", "kind": "scene", "aspect": "portrait", "engine": "illustration"},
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
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "procedural")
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
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "procedural")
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



def test_image_status_exposes_only_comfyui_hardware_summary(monkeypatch):
    hardware = {
        "host_ram_total_bytes": 16_000_000_000,
        "host_ram_free_bytes": 8_000_000_000,
        "devices": [{"name": "GPU", "type": "cuda", "vram_free_bytes": 4_000_000_000}],
    }
    monkeypatch.setattr(image_generator, "image_workflow_status", lambda: {
        "available": True, "workflow_configured": True, "server_reachable": True,
        "workflow_valid": True, "nodes_verified": True, "missing_nodes": [],
        "missing_models": [], "selected_checkpoint": "local.safetensors",
        "system_info": hardware, "reason": None,
    })
    status = image_generator.image_status()
    assert status["comfyui_available"] is True
    assert status["local_diagnostics"]["system_info"] == hardware



def test_image_status_exposes_reference_conditioning_preflight(monkeypatch):
    reference = {
        "configured": True, "supported": False,
        "reason": "Reference LoadImage output is not wired to an IPAdapter/FaceID image input.",
    }
    monkeypatch.setattr(image_generator, "image_workflow_status", lambda: {
        "available": True, "workflow_configured": True, "server_reachable": True,
        "workflow_valid": True, "nodes_verified": True, "missing_nodes": [],
        "missing_models": [], "selected_checkpoint": "local.safetensors",
        "system_info": {}, "reference_conditioning": reference, "reason": None,
    })
    status = image_generator.image_status()
    assert status["local_diagnostics"]["reference_conditioning"] == reference


def test_default_image_generation_is_ai_only_and_never_substitutes_procedural(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    # Even a stale procedural setting cannot change the Studio Generate AI action.
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "procedural")
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(main, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_workflow_status", lambda: {
        "available": False, "workflow_configured": False,
        "server_reachable": False, "workflow_valid": False,
        "nodes_verified": False, "missing_nodes": [],
        "missing_models": [], "reason": "ComfyUI not configured",
    })
    monkeypatch.setattr(
        image_generator, "generate_procedural_scene_bytes",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("AI-only mode must not use procedural art")),
    )
    response = TestClient(main.app).post(
        "/api/images",
        json={"prompt": "A photorealistic Indian fort at sunrise", "kind": "scene", "aspect": "portrait"},
    )
    assert response.status_code == 503
    assert "AI-only mode" in response.json()["detail"]
    assert list(tmp_path.iterdir()) == []
