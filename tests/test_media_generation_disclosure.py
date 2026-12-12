from app.main import _media_generation_disclosure, _media_render_mode


def test_ai_cinematic_claim_requires_ai_images_and_i2v_for_every_scene():
    report = _media_generation_disclosure(
        ["ComfyUI (local AI)"] * 15,
        ["ComfyUI (local)"] * 15,
        15,
    )
    assert report == {
        "scene_image_mode": "local_comfyui_generative_ai",
        "motion_generation_mode": "local_comfyui_image_to_video",
        "ai_cinematic_video_claim_allowed": True,
    }


def test_procedural_backplates_never_qualify_as_ai_cinematic_images():
    report = _media_generation_disclosure(
        ["SINTU Procedural Art (offline)"] * 15,
        ["ComfyUI (local)"] * 15,
        15,
    )
    assert report["scene_image_mode"] == "procedural_or_retrieved_or_mixed"
    assert report["motion_generation_mode"] == "local_comfyui_image_to_video"
    assert report["ai_cinematic_video_claim_allowed"] is False


def test_still_image_camera_motion_never_qualifies_as_ai_video():
    report = _media_generation_disclosure(
        ["ComfyUI (local AI)"] * 15,
        [],
        15,
    )
    assert report["scene_image_mode"] == "local_comfyui_generative_ai"
    assert report["motion_generation_mode"] == "ffmpeg_still_image_camera_motion"
    assert report["ai_cinematic_video_claim_allowed"] is False


def test_procedural_animation_is_disclosed_without_ai_claim():
    report = _media_generation_disclosure(
        ["SINTU Procedural Art (offline)"] * 15,
        [],
        15,
        procedural_animation=True,
    )
    assert report["motion_generation_mode"] == "scene_aware_procedural_2d_animation"
    assert report["ai_cinematic_video_claim_allowed"] is False


def test_mixed_or_incomplete_scene_providers_fail_closed():
    report = _media_generation_disclosure(
        ["ComfyUI (local AI)"] * 14 + ["Wikimedia Commons (licensed real photograph)"],
        ["ComfyUI (local)"] * 14,
        15,
    )
    assert report["scene_image_mode"] == "procedural_or_retrieved_or_mixed"
    assert report["motion_generation_mode"] == "ffmpeg_still_image_camera_motion"
    assert report["ai_cinematic_video_claim_allowed"] is False


def test_empty_scene_list_never_allows_ai_cinematic_claim():
    report = _media_generation_disclosure([], [], 0)
    assert report["scene_image_mode"] == "not_generated"
    assert report["ai_cinematic_video_claim_allowed"] is False


def test_complete_ai_motion_clips_take_precedence_over_documentary_2d_backplates():
    assert _media_render_mode(
        15, 15, procedural_animation=True,
    ) == "local_ai_image_to_video"


def test_documentary_without_complete_ai_motion_does_not_claim_ai_render():
    assert _media_render_mode(
        15, 14, procedural_animation=True,
    ) == "scene_aware_procedural_2d_animation"


def test_cinematic_without_ai_motion_uses_still_image_mode():
    assert _media_render_mode(
        15, 0, procedural_animation=False,
    ) == "still_image_camera_motion"


def test_partial_ai_motion_set_cannot_be_selected_as_complete_timeline():
    assert _media_render_mode(
        15, 14, procedural_animation=False,
    ) == "still_image_camera_motion"
