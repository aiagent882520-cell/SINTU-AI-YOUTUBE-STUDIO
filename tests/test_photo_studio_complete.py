"""End-to-end persistence and safety tests for the authenticated Photo Studio."""
import io
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from PIL import Image

from app import photo_studio as photos


def image_bytes(color=(20, 80, 140)):
    stream = io.BytesIO()
    Image.new("RGB", (96, 72), color).save(stream, format="PNG")
    return stream.getvalue()


def make_client():
    app = FastAPI()
    app.include_router(photos.router)

    @app.middleware("http")
    async def test_identity(request: Request, call_next):
        username = request.headers.get("x-test-user")
        request.state.user = {"username": username} if username else None
        return await call_next(request)

    return TestClient(app)


def test_photos_redirects_to_login_when_logged_out():
    response = make_client().get("/photos", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_album_favorite_trash_restore_and_rename_persist(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    client = make_client()
    headers = {"x-test-user": "photo-owner"}
    uploaded = client.post(
        "/api/photos", headers=headers,
        files={"photo": ("temple.png", image_bytes(), "image/png")},
        data={"title": "Temple", "category": "Locations"},
    )
    assert uploaded.status_code == 200, uploaded.text
    photo_id = uploaded.json()["id"]

    created = client.post("/api/photos/albums", headers=headers, json={"name": "Travel"})
    assert created.status_code == 200, created.text
    album_id = created.json()["id"]
    assert client.post(
        f"/api/photos/{photo_id}/update", headers=headers,
        json={"album": album_id, "favorite": True},
    ).status_code == 200

    saved = next(
        item for item in client.get("/api/photos", headers=headers).json()["photos"]
        if item["id"] == photo_id
    )
    assert saved["album"] == album_id and saved["favorite"] == 1
    assert client.post(
        f"/api/photos/{photo_id}/update", headers=headers, json={"trash": True}
    ).status_code == 200
    trashed = client.get("/api/photos", headers=headers).json()["photos"]
    assert next(item for item in trashed if item["id"] == photo_id)["trash"] == 1
    assert client.post(
        f"/api/photos/{photo_id}/update", headers=headers, json={"trash": False}
    ).status_code == 200
    restored = client.get("/api/photos", headers=headers).json()["photos"]
    assert next(item for item in restored if item["id"] == photo_id)["trash"] == 0
    assert client.post(
        "/api/photos/albums", headers=headers, json={"id": album_id, "name": "Renamed"}
    ).status_code == 200
    assert client.get("/api/photos", headers=headers).json()["albums"][0]["name"] == "Renamed"


def test_save_as_new_version_keeps_original_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    original = image_bytes((10, 20, 30))
    original_id = photos.save_photo("owner", original, "image/png", "Original")
    copy_id = photos.save_photo(
        "owner", image_bytes((200, 100, 50)), "image/png",
        "Edited copy", parent=original_id,
    )
    assert original_id != copy_id
    photos.schema()
    with photos.db._connect() as conn:
        source = photos.photo_row(conn, "owner", original_id)
        derived = photos.photo_row(conn, "owner", copy_id)
        assert (photos.root() / source["path"]).read_bytes() == original
        assert derived["parent"] == original_id
        assert (photos.root() / derived["path"]).read_bytes() != original


@pytest.mark.parametrize("filename", ["../escape.png", "folder/photo.png", "folder\\\\photo.png"])
def test_upload_rejects_path_traversal(tmp_path, monkeypatch, filename):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    response = make_client().post(
        "/api/photos", headers={"x-test-user": "owner"},
        files={"photo": (filename, image_bytes(), "image/png")},
    )
    assert response.status_code == 415, response.text


def test_photo_files_are_owner_scoped(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    ident = photos.save_photo("owner", image_bytes(), "image/png", "Private")
    response = make_client().get(
        f"/api/photos/{ident}/file", headers={"x-test-user": "other"}
    )
    assert response.status_code == 404


def test_permanent_delete_requires_trash_and_removes_file(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    ident = photos.save_photo("owner", image_bytes(), "image/png", "Disposable")
    photos.schema()
    with photos.db._connect() as conn:
        row = photos.photo_row(conn, "owner", ident)
        path = photos.root() / row["path"]
    client = make_client()
    headers = {"x-test-user": "owner"}
    blocked = client.post(f"/api/photos/{ident}/update", headers=headers, json={"permanent": True})
    assert blocked.status_code == 409
    assert path.is_file()
    client.post(f"/api/photos/{ident}/update", headers=headers, json={"trash": True})
    deleted = client.post(f"/api/photos/{ident}/update", headers=headers, json={"permanent": True})
    assert deleted.status_code == 200
    assert not path.exists()


def test_no_duplicate_dom_ids_in_photo_and_studio_flow_pages():
    class IDCollector(HTMLParser):
        def __init__(self):
            super().__init__()
            self.seen = set()

        def handle_starttag(self, tag, attrs):
            for key, value in attrs:
                if key == "id":
                    assert value not in self.seen, f"duplicate id={value!r}"
                    self.seen.add(value)

    static = Path(__file__).resolve().parents[1] / "app" / "static"
    for filename in ("photo_studio.html", "studio_flow.html"):
        parser = IDCollector()
        parser.feed((static / filename).read_text(encoding="utf-8"))
        parser.close()
