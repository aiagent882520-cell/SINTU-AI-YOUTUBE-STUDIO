"""Final milestone regression checks for timeline trimming and FFmpeg transitions."""
from app.timeline_studio import _clip_source_duration, _transition_filters


def test_trim_out_reduces_source_duration():
    assert _clip_source_duration({"duration_s": 12, "trim_out_s": 2.5}) == 9.5


def test_trim_out_rejects_empty_clip():
    import pytest
    with pytest.raises(ValueError, match="trim_out_s"):
        _clip_source_duration({"duration_s": 4, "trim_out_s": 4})


def test_dissolve_and_crossfade_use_alpha_fade():
    for transition in ("crossfade", "dissolve"):
        filters = _transition_filters(transition, 4)
        assert len(filters) == 1
        assert "fade=t=in" in filters[0] and "alpha=1" in filters[0]


def test_wipe_uses_real_ffmpeg_wipe_transition():
    filters = _transition_filters("wipe", 4)
    assert len(filters) == 1
    assert "type=wipeleft" in filters[0] and "alpha=1" in filters[0]


def test_fade_modes_and_cut():
    assert _transition_filters("cut", 4) == []
    assert "fade=t=in" in _transition_filters("fade_in", 4)[0]
    assert "fade=t=out" in _transition_filters("fade_out", 4)[0]
    assert len(_transition_filters("fade_black", 4)) == 2
