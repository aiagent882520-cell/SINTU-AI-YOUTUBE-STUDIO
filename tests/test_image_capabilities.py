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
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "procedural")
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



def test_procedural_capability_does_not_claim_production_ai_readiness(monkeypatch):
    monkeypatch.delenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("MEDIA_GENERATION_TOKEN", raising=False)
    monkeypatch.setenv("ENABLE_PAID_MEDIA_GENERATION", "false")
    monkeypatch.setattr(image_generator, "image_workflow_status", lambda: {
        "available": False, "workflow_configured": False,
        "server_reachable": False, "workflow_valid": False,
        "nodes_verified": False, "missing_nodes": [],
        "missing_models": [], "reason": "ComfyUI is not configured",
    })

    status = image_generator.image_status()

    assert status["procedural_available"] is True
    assert status["local_available"] is True
    assert status["ai_available"] is False
    assert status["production_image_ready"] is False
    assert status["available"] is False


def test_ai_image_generation_persists_checkpoint_seed_and_workflow_provenance(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "ai")
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", lambda: {
        "comfyui_available": True, "local_available": True,
        "enabled_by_admin": False, "provider_configured": False,
        "access_token_configured": False, "model": "unused",
    })

    def generated_image(prompt, width, height, *, seed=None, return_metadata=False):
        buffer = BytesIO()
        Image.new("RGB", (width, height), (48, 80, 112)).save(buffer, format="PNG")
        provenance = {
            "engine": "ComfyUI",
            "workflow": "config/comfyui/sdxl_image_api.json",
            "checkpoint": "chosen-model.safetensors",
            "checkpoint_family_verification": "unknown",
            "seed": 123456789,
            "prompt_id": "job-123",
            "negative_prompt": "text, watermark, low quality",
        }
        assert return_metadata is True
        assert seed == 24680
        provenance["seed"] = seed
        return buffer.getvalue(), provenance

    monkeypatch.setattr(image_generator, "generate_image_bytes", generated_image)

    result = image_generator.generate_image("Photorealistic cinematic fort", "scene", "landscape", seed=24680)
    sidecar = tmp_path / f"{result['image_id']}.source.json"
    metadata = json.loads(sidecar.read_text(encoding="utf-8"))

    assert metadata["prompt"] == "Photorealistic cinematic fort"
    assert metadata["provider"] == "ComfyUI (local AI)"
    assert metadata["generation"]["checkpoint"] == "chosen-model.safetensors"
    assert metadata["generation"]["seed"] == 24680
    assert metadata["generation"]["prompt_id"] == "job-123"
    assert metadata["generation"]["checkpoint_family_verification"] == "unknown"


def test_image_api_accepts_and_forwards_reproducible_seed(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    captured = {}
    def fake_generate(prompt, kind, aspect, seed, reference_image_id=None):
        captured.update(prompt=prompt, kind=kind, aspect=aspect, seed=seed, reference_image_id=reference_image_id)
        return {"image_id": "a" * 32, "provider": "ComfyUI (local AI)"}
    monkeypatch.setattr(main, "generate_image", fake_generate)

    response = TestClient(main.app).post(
        "/api/images",
        json={"prompt": "Cinematic fort at dawn", "kind": "scene",
              "aspect": "landscape", "seed": 24680},
    )

    assert response.status_code == 200
    assert captured == {
        "prompt": "Cinematic fort at dawn",
        "kind": "scene",
        "aspect": "landscape",
        "seed": 24680,
        "reference_image_id": None,
    }


def test_image_api_rejects_boolean_seed_as_non_integer(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    response = TestClient(main.app).post(
        "/api/images",
        json={"prompt": "Cinematic fort at dawn", "kind": "scene",
              "aspect": "landscape", "seed": True},
    )
    assert response.status_code == 422


def test_image_provenance_endpoint_returns_saved_sidecar(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setattr(main, "IMAGE_DIR", tmp_path)
    image_id = "b" * 32
    expected = {
        "image_id": image_id,
        "provider": "ComfyUI (local AI)",
        "generation": {"seed": 24680, "checkpoint_family_verification": "unknown"},
    }
    (tmp_path / f"{image_id}.source.json").write_text(
        json.dumps(expected), encoding="utf-8"
    )

    response = TestClient(main.app).get(f"/api/images/{image_id}/metadata")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == expected


def test_image_provenance_endpoint_blocks_symlink_and_sets_private_cache(tmp_path, monkeypatch):
    import json
    import pytest

    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setattr(main, "IMAGE_DIR", tmp_path)
    image_id = "c" * 32
    sidecar = tmp_path / f"{image_id}.source.json"
    sidecar.write_text(json.dumps({"image_id": image_id}), encoding="utf-8")
    client = TestClient(main.app)

    response = client.get(f"/api/images/{image_id}/metadata")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"

    sidecar.unlink()
    outside = tmp_path.parent / f"{image_id}-outside.json"
    outside.write_text('{"private": true}', encoding="utf-8")
    try:
        sidecar.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform")

    blocked = client.get(f"/api/images/{image_id}/metadata")
    assert blocked.status_code == 404


def test_image_api_accepts_managed_reference_image_id(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    captured = {}

    def fake_generate(prompt, kind, aspect, seed, reference_image_id=None):
        captured["reference_image_id"] = reference_image_id
        return {"image_id": "d" * 32, "provider": "ComfyUI (local AI)"}

    monkeypatch.setattr(main, "generate_image", fake_generate)
    reference_id = "e" * 32
    response = TestClient(main.app).post(
        "/api/images",
        json={"prompt": "Same character, cinematic close-up", "aspect": "portrait",
              "reference_image_id": reference_id},
    )
    assert response.status_code == 200
    assert captured["reference_image_id"] == reference_id


def test_image_api_rejects_malformed_reference_image_id(monkeypatch):
    monkeypatch.setenv("SINTU_AUTH_REQUIRED", "false")
    monkeypatch.setenv("SINTU_PRODUCTION_ENABLED", "true")
    response = TestClient(main.app).post(
        "/api/images",
        json={"prompt": "Cinematic scene", "reference_image_id": "../../private.jpg"},
    )
    assert response.status_code == 422


def test_image_generation_passes_managed_reference_to_comfyui_and_records_it(tmp_path, monkeypatch):
    import json

    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "ai")
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", lambda: {
        "comfyui_available": True, "local_available": True,
        "enabled_by_admin": False, "provider_configured": False,
        "access_token_configured": False, "model": "unused",
    })
    reference_id = "7" * 32
    reference_buffer = BytesIO()
    Image.new("RGB", (128, 128), (20, 40, 60)).save(reference_buffer, format="JPEG")
    (tmp_path / f"{reference_id}.jpg").write_bytes(reference_buffer.getvalue())
    captured = {}

    def generated_image(prompt, width, height, *, seed=None, return_metadata=False,
                        reference_image=None):
        captured["reference_image"] = reference_image
        output = BytesIO()
        Image.new("RGB", (width, height), (80, 90, 100)).save(output, format="PNG")
        return output.getvalue(), {
            "engine": "ComfyUI", "workflow": "custom", "checkpoint": "test.safetensors",
            "checkpoint_family_verification": "unknown", "seed": 123,
            "prompt_id": "reference-job", "negative_prompt": "low quality",
            "reference_image": True,
        }

    monkeypatch.setattr(image_generator, "generate_image_bytes", generated_image)
    result = image_generator.generate_image(
        "Same character in a new cinematic scene", "scene", "landscape",
        reference_image_id=reference_id,
    )
    assert captured["reference_image"] == reference_buffer.getvalue()
    metadata = json.loads((tmp_path / f"{result['image_id']}.source.json").read_text())
    assert metadata["reference_image_id"] == reference_id
    assert metadata["generation"]["reference_image"] is True
