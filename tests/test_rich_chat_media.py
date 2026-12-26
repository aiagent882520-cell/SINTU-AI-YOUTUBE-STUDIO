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
    assert "sintu_home.js?v=20261226-10" in page
    assert "sintu-studio-shell-v22" in worker
    assert "sintu_home.css?v=20261226-10" in worker



def test_public_home_hides_provider_picker_and_owner_diagnostics_are_gated():
    root=Path(__file__).resolve().parents[1]
    page=(root/"app"/"static"/"index.html").read_text(encoding="utf-8")
    script=(root/"app"/"static"/"sintu_home.js").read_text(encoding="utf-8")
    main=(root/"app"/"main.py").read_text(encoding="utf-8")
    assert 'id="providerButton"' not in page and "Groq ₹0" not in page
    assert 'id="ownerDiagnostics" hidden' in page
    assert 'if user.get("is_owner") or str(user.get("role", "")).lower() == "owner":' in main
    assert 'const isOwner = !!session.is_owner' in script
    assert "20261226-11" in page


def test_mobile_hero_and_service_worker_cache_are_bumped():
    root=Path(__file__).resolve().parents[1]
    css=(root/"app"/"static"/"sintu_home.css").read_text(encoding="utf-8")
    sw=(root/"app"/"static"/"sw.js").read_text(encoding="utf-8")
    assert "font-size:clamp(26px,7vw,30px)" in css
    assert "sintu-studio-shell-v23" in sw

// test additions complete
