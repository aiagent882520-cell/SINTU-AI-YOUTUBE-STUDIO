from app.main import _required_ai_media_acceptance_error


def test_accepts_complete_local_ai_images_and_motion_for_every_scene():
    assert _required_ai_media_acceptance_error(
        15,
        ["ComfyUI (local AI)"] * 15,
        ["ComfyUI (local)"] * 15,
    ) is None


def test_rejects_missing_ai_generated_scene_image():
    error = _required_ai_media_acceptance_error(
        15,
        ["ComfyUI (local AI)"] * 14,
        ["ComfyUI (local)"] * 15,
    )
    assert "15/15 scene images" in error


def test_rejects_procedural_or_retrieved_scene_image():
    providers = ["ComfyUI (local AI)"] * 14 + ["SINTU Procedural Art (offline)"]
    error = _required_ai_media_acceptance_error(15, providers, ["ComfyUI (local)"] * 15)
    assert "Every cinematic scene image" in error


def test_rejects_missing_image_to_video_clip():
    error = _required_ai_media_acceptance_error(
        15,
        ["ComfyUI (local AI)"] * 15,
        ["ComfyUI (local)"] * 14,
    )
    assert "15/15 motion clips" in error


def test_rejects_non_local_motion_provider():
    providers = ["ComfyUI (local)"] * 14 + ["FFmpeg still-image camera motion"]
    error = _required_ai_media_acceptance_error(
        15, ["ComfyUI (local AI)"] * 15, providers,
    )
    assert "local ComfyUI image-to-video" in error


def test_rejects_invalid_scene_count():
    for count in (0, -1, True, 1.5):
        assert _required_ai_media_acceptance_error(count, [], []) is not None
