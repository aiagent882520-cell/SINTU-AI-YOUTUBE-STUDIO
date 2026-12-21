from pathlib import Path

from app.phase1_studio import _enforce_documentary_visual_style
from app.phase2_studio import _ensure_documentary_visual_style, _watermark_filter


def test_watermark_filter_uses_requested_corner_and_opacity():
    value = _watermark_filter("SINTU AI", "top_left", 0.42)
    assert "drawtext=text='SINTU AI'" in value
    assert "fontcolor=white@0.420" in value
    assert ":x=24:y=24" in value


def test_missing_visual_style_is_appended_for_both_stages():
    assert _ensure_documentary_visual_style("Ancient temple at sunrise", "2d").endswith("hand-crafted 2D cinematic documentary film illustration.")
    assert _ensure_documentary_visual_style("Ancient temple at sunrise", "3d").endswith("photorealistic 3D CGI documentary render.")
    output = {"scenes": [{"image_prompt": "A detailed temple scene", "visual_prompt": "A detailed temple scene"}]}
    _enforce_documentary_visual_style(output, "2d")
    assert all("hand-crafted 2D cinematic documentary film illustration" in output["scenes"][0][key] for key in ("image_prompt", "visual_prompt"))


def test_primary_pages_and_filmmaker_script_have_no_google_flow_handoff():
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    for name in ("index.html", "phase2.html", "flow_filmmaker.js"):
        source = (root / name).read_text(encoding="utf-8").casefold()
        assert "google flow" not in source
        assert "opengoogleflow" not in source
