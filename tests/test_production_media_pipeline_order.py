import inspect

from app import main


def test_media_pipeline_orders_images_voice_motion_and_final_render():
    source = inspect.getsource(main._produce_approved_run_media)
    image_generation = source.index("generate_image(")
    voice_generation = source.index("generate_voiceover(")
    audio_stage_complete = source.index('transition_owner_media_stage(run_id, "audio", "completed"')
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
