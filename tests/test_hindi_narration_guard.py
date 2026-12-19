import pytest

from app import phase1_studio, phase2_studio
from app.video_connectors import veo_i2v


def test_phase1_hindi_narration_rejects_roman_hinglish():
    output = {
        "script": "यह हिंदी कथन है।",
        "scenes": [{"dialogue_or_narration": "जहाज़ आगे बढ़ रहा है।"}],
    }
    phase1_studio._validate_hindi_narration(output)
    output["scenes"][0]["dialogue_or_narration"] = "जहाज़ आगे बढ़ रहा है, captain."
    with pytest.raises(Exception, match="Roman/English"):
        phase1_studio._validate_hindi_narration(output)


def test_phase1_hindi_narration_rejects_roman_script_in_script():
    output = {"script": "यह script Hinglish है।", "scenes": [{"dialogue_or_narration": "ठीक है।"}]}
    with pytest.raises(Exception, match="Roman/English"):
        phase1_studio._validate_hindi_narration(output)


def test_phase2_edge_tts_guard_blocks_old_saved_roman_narration():
    with pytest.raises(Exception, match="Roman Hinglish"):
        phase2_studio._scene_text({"dialogue_or_narration": "rudder is under the ship"}, require_devanagari=True)
    assert phase2_studio._scene_text({"dialogue_or_narration": "जहाज़ का रडर पानी के नीचे है।"}, require_devanagari=True)


def test_veo_i2v_scaffold_builds_payload_without_sending_request(monkeypatch):
    monkeypatch.setenv("SINTU_VEO_OUTPUT_GCS_URI", "gs://sintu-test/output")
    payload = veo_i2v.build_request(
        "Animate the same cargo ship with natural water movement.",
        b"fake-image-bytes", "image/png", "16:9", "720p", 4,
    )
    assert payload["instances"][0]["image"]["mimeType"] == "image/png"
    assert payload["parameters"]["storageUri"] == "gs://sintu-test/output"
    assert veo_i2v.connector_status()["active"] is False


def test_veo_i2v_scaffold_rejects_unsupported_duration():
    with pytest.raises(ValueError, match="4, 6 or 8"):
        veo_i2v.build_request("prompt", b"image", "image/png", "16:9", "720p", 5)
