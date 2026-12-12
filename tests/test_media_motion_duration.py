import pytest

from app.documentary_research import DOCUMENTARY_FORMAT_IDS
from app.main import _required_image_to_video_duration_error


@pytest.mark.parametrize("seconds", [3, 4, 8, 10])
def test_cinematic_motion_accepts_supported_clip_durations(seconds):
    assert _required_image_to_video_duration_error("cinematic", seconds) is None


@pytest.mark.parametrize("seconds", [2, 11, 12])
def test_cinematic_motion_rejects_unsupported_durations(seconds):
    error = _required_image_to_video_duration_error("cinematic", seconds)
    assert error and "3–10 seconds" in error


@pytest.mark.parametrize("format_id", sorted(DOCUMENTARY_FORMAT_IDS))
def test_documentary_motion_never_downgrades_for_unsupported_duration(format_id):
    assert _required_image_to_video_duration_error(format_id, 2)
    assert _required_image_to_video_duration_error(format_id, 12)
    assert _required_image_to_video_duration_error(format_id, 6) is None


@pytest.mark.parametrize("format_id", ["2d-cartoon", "story-animation"])
def test_explicit_procedural_animation_formats_keep_their_own_duration_range(format_id):
    assert _required_image_to_video_duration_error(format_id, 2) is None
    assert _required_image_to_video_duration_error(format_id, 12) is None


def test_boolean_duration_is_not_accepted_as_an_integer_clip_length():
    assert _required_image_to_video_duration_error("cinematic", True)
