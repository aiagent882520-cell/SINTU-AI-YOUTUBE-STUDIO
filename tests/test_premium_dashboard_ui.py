from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "app" / "static"


def test_premium_home_has_reference_actions_and_four_mobile_tabs():
    html = (STATIC / "dashboard.html").read_text(encoding="utf-8")
    for label in ("Research", "Script", "Video Creator", "Editor", "Upload", "Analytics"):
        assert f">{label}</b>" in html
    for tab in ("home", "tools", "projects", "profile"):
        assert f'data-mobile-tab="{tab}"' in html
    assert 'href="/phase1"' in html
    for topic in ("World%20News", "Travel%20%26%20Transport", "Wildlife", "Law%20%26%20Government"):
        assert f"/phase1?topic={topic}" in html
    assert 'id="sintuVideoLibrary"' in html
    assert '/static/sintu_video_library.js?v=1' in html


def test_premium_dashboard_uses_real_status_and_configured_gemini_model():
    js = (STATIC / "premium_dashboard.js").read_text(encoding="utf-8")
    assert 'getJSON("/api/health")' in js
    assert 'getJSON("/api/providers")' in js
    assert 'getJSON("/api/capabilities")' in js
    assert 'gemini.model' in js
    assert 'setRing(Math.round(ready/items.length*100))' in js
    assert 'Status API unavailable' in js
    assert '100% Ready' not in js


def test_premium_dashboard_mobile_layout_is_overflow_safe_and_tab_scoped():
    css = (STATIC / "premium_dashboard.css").read_text(encoding="utf-8")
    assert "max-width:100vw" in css
    assert "overflow-x:hidden" in css
    assert "grid-template-columns:repeat(3,minmax(0,1fr))" in css
    assert "body.mobile-tools-mode" in css
    assert "body.mobile-projects-mode" in css
    assert "body.mobile-projects-mode main>#productionStudio" in css
    assert "body.mobile-projects-mode main>#sintuVideoLibrary" in css


def test_premium_category_visuals_are_bundled_svg_artwork():
    css = (STATIC / "premium_dashboard.css").read_text(encoding="utf-8")
    for category in ("news", "transport", "wildlife", "government"):
        filename = {"news": "world_news", "transport": "travel_transport", "wildlife": "wildlife_env", "government": "law_govt"}[category]
        asset = STATIC / "categories" / f"{filename}.svg"
        assert asset.is_file()
        assert f"/static/categories/{filename}.svg" in (STATIC / "dashboard.html").read_text(encoding="utf-8")



def test_android_touch_phone_uses_reference_mobile_shell_even_in_desktop_site_mode():
    css = (STATIC / "premium_dashboard.css").read_text(encoding="utf-8")
    html = (STATIC / "dashboard.html").read_text(encoding="utf-8")
    assert "@media(max-width:767px)" in css
    assert "grid-template-columns:repeat(4,minmax(0,1fr))" in css
    assert "main> :not(.premium-dashboard):not(.premium-bottom-nav){display:none!important}" in css
    assert "/static/premium_dashboard.css?v=9" in html
    assert "/static/agent_catalog.css?v=2" in html
