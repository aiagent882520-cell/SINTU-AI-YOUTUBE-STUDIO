import inspect

from app import main


def test_media_pipeline_orders_images_voice_motion_and_final_render():
    source = inspect.getsource(main._produce_approved_run_media)
    image_generation = source.index("generate_image(")
    voice_generation = source.index("generate_voiceover(")
    audio_stage_complete = source.index('run_id, "audio", "completed"')
    editing_stage_start = source.index('transition_owner_media_stage(run_id, "editing", "running"')
    motion_generation = source.index("generate_video(")
    editing_stage_complete = source.index('transition_owner_media_stage(\n            run_id, "editing", "completed"')
    final_clip_render = source.index("render_ai_clips(")
    storyboard_render = source.index("render_storyboard(")

    assert (
        image_generation
        < voice_generation
        < audio_stage_complete
        < editing_stage_start
        < motion_generation
        < editing_stage_complete
        < final_clip_render
        < storyboard_render
    )

def test_production_media_input_exposes_explicit_local_speaker_choice():
    from pydantic import ValidationError

    assert main.ProductionMediaInput(voice="male").voice == "male"
    assert main.ProductionMediaInput(voice="female").voice == "female"
    try:
        main.ProductionMediaInput(voice="child")
    except ValidationError:
        pass
    else:
        raise AssertionError("Unsupported age-specific voice must not be silently accepted.")


def test_production_media_pipeline_uses_selected_speaker_and_binds_cache_to_it():
    source = inspect.getsource(main._produce_approved_run_media)
    assert "generate_voiceover(narration, payload.voice)" in source
    assert 'candidate_audio_checkpoint.get("metadata", {}).get("voice_choice") == payload.voice' in source
    assert '"metadata": {"voice_choice": payload.voice}' in source

def test_selected_female_voice_must_be_available_before_production():
    health = {
        "local_voices": {
            "male": {"available": True, "engine": "Piper TTS"},
            "female": {"available": False, "engine": "Not installed"},
        }
    }
    error = main._documentary_voice_requirement_error("documentary", health, "female")
    assert error and "Priyamvada" in error
    assert "silently switch" in error


def test_documentary_requires_selected_speaker_to_be_piper():
    health = {
        "local_voices": {
            "male": {"available": True, "engine": "eSpeak NG Hindi"},
            "female": {"available": True, "engine": "Piper TTS"},
        }
    }
    error = main._documentary_voice_requirement_error("documentary", health, "male")
    assert error and "selected natural Hindi Piper" in error
    assert main._documentary_voice_requirement_error("documentary", health, "female") is None


def test_non_documentary_male_can_use_explicit_espeak_fallback():
    health = {
        "local_voices": {
            "male": {"available": True, "engine": "eSpeak NG Hindi"},
            "female": {"available": False, "engine": "Not installed"},
        }
    }
    assert main._documentary_voice_requirement_error("story-animation", health, "male") is None

def test_image_to_video_acceptance_requires_local_task_model_and_reference_provenance():
    source = inspect.getsource(main._produce_approved_run_media)
    assert 'clip_result.get("local") is not True' in source
    assert 'clip_result.get("task") != "image_to_video"' in source
    assert 'clip_result.get("reference_image_used") is not True' in source
    assert 'and not video_model' in source
    assert 'cached_video_task == "image_to_video"' in source
    assert 'cached_video_local is True' in source
    assert 'cached_video_reference_used is True' in source
    assert '"model": (cached_video_model if cached_video_valid else video_model)' in source

def test_ai_scene_image_acceptance_requires_local_scene_metadata_and_cache_provenance():
    source = inspect.getsource(main._produce_approved_run_media)
    assert 'image_result.get("local") is not True' in source
    assert 'image_metadata.get("kind") != "scene"' in source
    assert 'image_metadata.get("format") != "JPEG"' in source
    assert 'cached_image_local is True' in source
    assert 'cached_image_kind == "scene"' in source
    assert 'cached_image_format == "JPEG"' in source
    assert '"local": True, "kind": "scene", "format": "JPEG"' in source
