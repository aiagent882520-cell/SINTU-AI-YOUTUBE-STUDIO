import json

from app import guide_memory


def test_guide_message_attachments_persist_across_reload(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    attachments = [{
        "name": "demo.mp4",
        "mime_type": "video/mp4",
        "url": "/api/library/assets/" + ("a" * 64) + "/download",
        "ffprobe_verified": True,
    }]
    guide_memory.save_turn(
        "owner-9", "make video", "Video ready", intent="GENERAL_CHAT",
        provider="groq", attachments=attachments,
    )
    loaded = guide_memory.load_session("owner-9")
    assert loaded["history"][-1]["role"] == "assistant"
    assert loaded["history"][-1]["attachments"] == attachments


def test_guide_message_attachments_schema_migrates_existing_db(monkeypatch, tmp_path):
    import sqlite3
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    db = tmp_path / "sintu_studio.db"
    with sqlite3.connect(db) as conn:
        conn.execute("""CREATE TABLE guide_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner_key TEXT NOT NULL,
            role TEXT NOT NULL, content TEXT NOT NULL, intent TEXT, provider TEXT,
            created_at TEXT NOT NULL)""")
    guide_memory.ensure_schema()
    with sqlite3.connect(db) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(guide_messages)")}
    assert "attachments_json" in cols
