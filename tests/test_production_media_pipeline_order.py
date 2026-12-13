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
