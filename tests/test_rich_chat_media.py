from pathlib import Path


def test_rich_media_cards_use_safe_dom_text_and_owner_media_routes():
    root = Path(__file__).resolve().parents[1]
    script = (root / "app" / "static" / "sintu_home.js").read_text(encoding="utf-8")
    assert "node.textContent" in script
    assert "title.textContent" in script
    assert "video.controls = true" in script
    backend = (root / "app" / "connectors_hub.py").read_text(encoding="utf-8")
    assert "/api/media/download/" in backend
    assert "/api/library/save" in script
    assert "Approve & Queue" in script
    assert "I APPROVE THIS PUBLISH QUEUE" in script
    assert "innerHTML" not in script


def test_connected_apps_entry_and_cache_buster_are_present():
    root = Path(__file__).resolve().parents[1]
    page = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    worker = (root / "app" / "static" / "sw.js").read_text(encoding="utf-8")
    assert 'id="menuConnectedApps"' in page
    import re
    assert re.search(r"sintu_home\.js\?v=\d{8}-\d+", page)
    assert re.search(r"sintu-studio-shell-v\d+", worker)
    assert re.search(r"sintu_home\.css\?v=\d{8}-\d+", worker)



def test_public_home_hides_provider_picker_and_owner_diagnostics_are_gated():
    root=Path(__file__).resolve().parents[1]
    page=(root/"app"/"static"/"index.html").read_text(encoding="utf-8")
    script=(root/"app"/"static"/"sintu_home.js").read_text(encoding="utf-8")
    main=(root/"app"/"main.py").read_text(encoding="utf-8")
    assert 'id="providerButton"' not in page and "Groq ₹0" not in page
    assert 'id="ownerDiagnostics" hidden' in page
    assert 'if _is_owner_role(user):' in main
    assert 'const isOwner = String(session.role || "").toLowerCase() === "owner"' in script
    import re
    assert re.search(r"20261226-\d+", page)


def test_mobile_hero_and_service_worker_cache_are_bumped():
    root=Path(__file__).resolve().parents[1]
    css=(root/"app"/"static"/"sintu_home.css").read_text(encoding="utf-8")
    sw=(root/"app"/"static"/"sw.js").read_text(encoding="utf-8")
    assert "font-size:clamp(26px,7vw,30px)" in css
    import re
    assert re.search(r"sintu-studio-shell-v\d+", sw)
