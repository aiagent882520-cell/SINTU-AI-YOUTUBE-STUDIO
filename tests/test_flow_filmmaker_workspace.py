from pathlib import Path
from app.phase2_studio import RenderVideoRequest


def test_flow_filmmaker_workspace_is_loaded_by_phase2_editor():
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (root / "phase2.html").read_text(encoding="utf-8")
    assert "/static/flow_filmmaker.css" in html
    assert "/static/flow_filmmaker.js" in html
    for control in (
        "Ingredients Library", "Start Frame", "End Frame",
        "Save Last Frame", "Camera Controls", "Scenebuilder Timeline",
        "Extend Scene +4s", "Extend Scene +8s", "AI Co-Director",
        "Prompt Gallery", "Text-to-Video", "Frames-to-Video",
        "Ingredients-to-Video", "FFmpeg Motion",
    ):
        assert control in html


def test_render_video_request_accepts_scene_camera_choices():
    payload = RenderVideoRequest(
        aspect="landscape",
        camera_moves=["Static", "Slow Push-In", "Pan Left"],
    )
    assert payload.camera_moves == ["Static", "Slow Push-In", "Pan Left"]


def test_render_video_request_limits_camera_choice_count():
    import pytest
    with pytest.raises(Exception):
        RenderVideoRequest(aspect="landscape", camera_moves=["Static"] * 81)
