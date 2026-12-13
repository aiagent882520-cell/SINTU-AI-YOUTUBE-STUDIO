import io

import pytest
from PIL import Image

from app import image_generator


def png_bytes(size=(128, 128)):
    buffer = io.BytesIO()
    Image.new("RGB", size, "navy").save(buffer, format="PNG")
    return buffer.getvalue()


def test_save_generated_image_normalizes_valid_png(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    image_id, image, output = image_generator._save_generated_image(png_bytes())
    assert len(image_id) == 32
    assert image.size == (128, 128)
    assert output.is_file()
    with Image.open(output) as saved:
        assert saved.format == "JPEG"
        assert saved.size == (128, 128)


def test_save_generated_image_rejects_oversized_payload():
    with pytest.raises(image_generator.ImageGenerationFailed, match="allowed size"):
        image_generator._save_generated_image(b"x" * (image_generator.MAX_IMAGE_BYTES + 1))


def test_save_generated_image_rejects_invalid_payload():
    with pytest.raises(image_generator.ImageGenerationFailed, match="invalid or unsafe"):
        image_generator._save_generated_image(b"not an image")


@pytest.mark.parametrize("size", [(32, 32), (4097, 128), (4096, 4097)])
def test_save_generated_image_rejects_unsafe_dimensions(size):
    with pytest.raises(image_generator.ImageGenerationFailed, match="dimensions"):
        image_generator._save_generated_image(png_bytes(size))

def test_reference_conditioning_is_recorded_in_generated_image_provenance(tmp_path, monkeypatch):
    reference_id = "a" * 32
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    reference_path = tmp_path / f"{reference_id}.jpg"
    Image.new("RGB", (128, 128), "navy").save(reference_path, format="JPEG")
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "ai")
    monkeypatch.setattr(image_generator, "generate_image_bytes", lambda *args, **kwargs: png_bytes())
    status = {
        "comfyui_available": True,
        "image_consistency_available": True,
        "image_consistency_diagnostics": {},
        "local_diagnostics": {},
        "local_available": True,
        "enabled_by_admin": False,
        "provider_configured": False,
        "access_token_configured": False,
    }
    result = image_generator.generate_image(
        "consistent documentary character", reference_image_id=reference_id, _status=status
    )
    assert result["metadata"]["reference_image_id"] == reference_id
    assert result["metadata"]["reference_conditioning"] == "ComfyUI reference-conditioned workflow"
    sidecar = tmp_path / f"{result['image_id']}.source.json"
    assert sidecar.is_file()
    assert f'"reference_image_id": "{reference_id}"' in sidecar.read_text(encoding="utf-8")


def test_production_can_require_real_ai_and_never_fall_back_to_procedural(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "auto")
    monkeypatch.setattr(image_generator, "generate_procedural_scene_bytes", lambda *args: (
        (_ for _ in ()).throw(AssertionError("procedural fallback must not run"))
    ))
    status = {
        "comfyui_available": False,
        "local_available": True,
        "local_diagnostics": {"reason": "ComfyUI is offline"},
        "enabled_by_admin": False,
        "provider_configured": False,
        "access_token_configured": False,
    }
    with pytest.raises(image_generator.ImageUnavailable, match="AI-only mode"):
        image_generator.generate_image(
            "cinematic scene", _status=status, require_ai=True,
        )
