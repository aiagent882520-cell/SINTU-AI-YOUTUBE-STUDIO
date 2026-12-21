import io
from html.parser import HTMLParser
from pathlib import Path
import pytest
from fastapi import HTTPException
from PIL import Image
from app import photo_studio as p


def test_safe_name():
    for name in ("../a.png", "a/b.png", "a" + chr(92) + "b.png"):
        with pytest.raises(HTTPException):
            p.safe_name(name)


def test_login_redirect():
    from starlette.requests import Request
    req = Request({"type": "http", "headers": []})
    assert p.page(req).status_code == 303


def test_copy_preserves_original(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    buf = io.BytesIO()
    Image.new("RGB", (80, 80)).save(buf, "PNG")
    raw = buf.getvalue()
    first = p.save_photo("test", raw, "image/png", "original")
    second = p.save_photo("test", raw, "image/png", "copy", parent=first)
    assert first != second
    with p.db._connect() as c:
        row = p.photo_row(c, "test", first)
        assert (p.root() / row["path"]).read_bytes() == raw
        assert p.photo_row(c, "test", second)["parent"] == first


def test_unique_ids():
    class IDs(HTMLParser):
        def __init__(self):
            super().__init__()
            self.ids = set()

        def handle_starttag(self, tag, attrs):
            for key, value in attrs:
                if key == "id":
                    assert value not in self.ids
                    self.ids.add(value)
    root = Path(__file__).resolve().parents[1] / "app/static"
    for name in ("photo_studio.html", "studio_flow.html"):
        IDs().feed((root / name).read_text(encoding="utf-8"))


def test_album_favorite_trash_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    buf = io.BytesIO()
    Image.new("RGB", (80, 80)).save(buf, "PNG")
    ident = p.save_photo("owner", buf.getvalue(), "image/png", "Photo")
    p.schema()
    with p.db._connect() as conn:
        conn.execute("INSERT INTO photo_albums VALUES(?,?,?)", ("album", "owner", "Trip"))
        conn.execute("UPDATE photo_assets SET album=?, favorite=1, trash=1 WHERE id=?",
                     ("album", ident))
    with p.db._connect() as conn:
        row = p.photo_row(conn, "owner", ident)
        assert row["album"] == "album"
        assert row["favorite"] == 1 and row["trash"] == 1
        assert conn.execute("SELECT name FROM photo_albums WHERE id=?", ("album",)).fetchone()[0] == "Trip"
        with pytest.raises(HTTPException):
            p.photo_row(conn, "other", ident)
