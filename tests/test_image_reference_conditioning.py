from io import BytesIO
import json

from PIL import Image
import pytest

from app import image_generator


def _png_bytes():
    buffer = BytesIO()
    Image.new("RGB", (128, 128), (20, 80, 120)).save(buffer, format="PNG")
    return buffer.getvalue()


def _status(comfy=True):
    return {
        "comfyui_available": comfy,
        "local_available": True,
        "enabled_by_admin": False,
        "provider_configured": False,
        "access_token_configured": False,
        "model": "unused",
        "local_diagnostics": {"reason": "ComfyUI is not configured"},
    }


def test_saved_reference_image_is_passed_to_local_comfyui_and_recorded(tmp_path, monkeypatch):
    reference_id = "a" * 32
    reference_path = tmp_path / f"{reference_id}.jpg"
    reference_path.write_bytes(_png_bytes())
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", lambda: _status(True))
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "ai")
    captured = {}

    def generate(prompt, width, height, *, reference_image=None):
        captured.update(prompt=prompt, width=width, height=height, reference_image=reference_image)
        return _png_bytes()

    monkeypatch.setattr(image_generator, "generate_image_bytes", generate)
    result = image_generator.generate_image(
        "A consistent documentary character", reference_image_id=reference_id
    )

    assert captured["reference_image"] == reference_path.read_bytes()
    assert captured["width"] == 768 and captured["height"] == 1360
    metadata = json.loads((tmp_path / f"{result['image_id']}.source.json").read_text(encoding="utf-8"))
    assert metadata["reference_image_id"] == reference_id
    assert metadata["reference_conditioning"] == "workflow_placeholder_submitted"
    assert result["provider"] == "ComfyUI (local AI)"


def test_reference_conditioning_never_falls_back_to_procedural_art(tmp_path, monkeypatch):
    reference_id = "b" * 32
    (tmp_path / f"{reference_id}.jpg").write_bytes(_png_bytes())
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", lambda: _status(False))
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "auto")
    monkeypatch.setattr(
        image_generator, "generate_procedural_scene_bytes",
        lambda *_args: pytest.fail("reference-conditioned request must not use procedural art"),
    )
    with pytest.raises(image_generator.ImageUnavailable, match="requires a ready local ComfyUI"):
        image_generator.generate_image("A character", reference_image_id=reference_id)


@pytest.mark.parametrize("reference_id", ["../outside", "not-a-valid-id", ""])
def test_reference_image_id_rejects_invalid_values(tmp_path, monkeypatch, reference_id):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", lambda: _status(True))
    with pytest.raises(ValueError, match="Reference image ID is invalid"):
        image_generator.generate_image("A character", reference_image_id=reference_id)


def test_reference_image_id_rejects_missing_and_symlinked_assets(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", lambda: _status(True))
    missing_id = "c" * 32
    with pytest.raises(image_generator.ImageUnavailable, match="not found"):
        image_generator.generate_image("A character", reference_image_id=missing_id)

    outside = tmp_path.parent / "outside-reference.jpg"
    outside.write_bytes(_png_bytes())
    link_id = "d" * 32
    (tmp_path / f"{link_id}.jpg").symlink_to(outside)
    with pytest.raises(image_generator.ImageUnavailable, match="not found"):
        image_generator.generate_image("A character", reference_image_id=link_id)


def test_user_reference_upload_normalizes_and_records_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    result = image_generator.save_reference_image(_png_bytes())
    assert result["reference_conditioning"] == "stored_only_not_yet_conditioned"
    assert result["format"] == "JPEG"
    saved = tmp_path / f"{result['image_id']}.jpg"
    assert saved.is_file()
    metadata = json.loads((tmp_path / f"{result['image_id']}.source.json").read_text(encoding="utf-8"))
    assert metadata["source_type"] == "user_upload"
    assert metadata["provider"] == "User-supplied local reference image"


def test_user_reference_upload_rejects_invalid_or_oversized_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    with pytest.raises(image_generator.ImageGenerationFailed, match="invalid or unsafe"):
        image_generator.save_reference_image(b"not an image")
    with pytest.raises(image_generator.ImageGenerationFailed, match="15 MiB"):
        image_generator.save_reference_image(b"x" * (15 * 1024 * 1024 + 1))
    assert not list(tmp_path.glob("*.jpg"))
