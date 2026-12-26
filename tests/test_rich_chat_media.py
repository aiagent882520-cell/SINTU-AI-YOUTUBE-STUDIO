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
