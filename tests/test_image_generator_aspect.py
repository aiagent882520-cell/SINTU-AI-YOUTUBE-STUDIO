from io import BytesIO

from PIL import Image

from app import image_generator


def _offline_status():
    # Deliberately omit comfyui_available: absence must never be interpreted
    # as proof that a ComfyUI server is reachable.
    return {"local_available": True, "model": "unused-paid-model"}


def _forbid_comfyui(*args, **kwargs):
    raise AssertionError("Offline fallback must not call the ComfyUI client")


def test_local_scene_generation_uses_short_video_aspect_ratio(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", _offline_status)
    monkeypatch.setattr(image_generator, "generate_image_bytes", _forbid_comfyui)

    result = image_generator.generate_image(
        "A cinematic mountain scene", "scene", "portrait"
    )

    assert result["width"] == 768
    assert result["height"] == 1360
    assert result["provider"] == "SINTU Procedural Art (offline)"
    assert result["local"] is True
    assert "not a generative-AI image" in result["notice"]
    with Image.open(tmp_path / f"{result['image_id']}.jpg") as generated:
        assert generated.size == (768, 1360)


def test_local_landscape_generation_uses_widescreen_aspect_ratio(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", _offline_status)
    monkeypatch.setattr(image_generator, "generate_image_bytes", _forbid_comfyui)

    result = image_generator.generate_image(
        "A cinematic landscape", "scene", "landscape"
    )

    assert result["width"] == 1360
    assert result["height"] == 768
    assert result["provider"] == "SINTU Procedural Art (offline)"
    assert "not a generative-AI image" in result["notice"]


def test_explicit_wikimedia_documentary_source_uses_commons_and_writes_provenance(tmp_path, monkeypatch):
    monkeypatch.setattr(image_generator, "IMAGE_DIR", tmp_path)
    monkeypatch.setattr(image_generator, "image_status", _offline_status)
    monkeypatch.setattr(image_generator, "generate_image_bytes", _forbid_comfyui)
    monkeypatch.setenv("SINTU_IMAGE_GENERATION_MODE", "auto")
    monkeypatch.setenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", "wikimedia")

    source = {
        "provider": "Wikimedia Commons",
        "title": "File:Historic Fort.jpg",
        "source_url": "https://commons.wikimedia.org/wiki/File:Historic_Fort.jpg",
        "license": "CC BY-SA 4.0",
        "license_url": "https://creativecommons.org/licenses/by-sa/4.0/",
        "artist": "Photographer",
        "credit": "Wikimedia Commons",
        "attribution_required": True,
        "search_query": "historic Indian fort",
    }
    raw = BytesIO()
    Image.new("RGB", (768, 1360), "navy").save(raw, format="PNG")
    monkeypatch.setattr(
        image_generator, "fetch_documentary_image", lambda prompt: (raw.getvalue(), source)
    )

    result = image_generator.generate_image("A historic Indian fort", "scene", "portrait")

    assert result["provider"] == "Wikimedia Commons (licensed real photograph)"
    assert result["source"] == source
    assert result["metadata"]["source"] == source
    assert (result["width"], result["height"]) == (768, 1360)
    assert (tmp_path / f"{result['image_id']}.source.json").is_file()


def test_procedural_image_generation_is_deterministic_and_offline():
    from app.procedural_art import generate_procedural_scene_bytes

    prompt = "A quiet forest at sunrise"
    first = generate_procedural_scene_bytes(prompt, 320, 480)
    second = generate_procedural_scene_bytes(prompt, 320, 480)
    different = generate_procedural_scene_bytes("A busy city at night", 320, 480)

    assert first == second
    assert first != different
    with Image.open(BytesIO(first)) as generated:
        assert generated.size == (320, 480)
        assert generated.format == "PNG"
