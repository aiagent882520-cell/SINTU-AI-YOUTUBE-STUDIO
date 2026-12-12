from __future__ import annotations

import importlib.util
import sqlite3
import stat
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "reset_owner_password.py"
SPEC = importlib.util.spec_from_file_location("sintu_owner_recovery", SCRIPT)
RECOVERY = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(RECOVERY)


def test_password_hash_matches_sintu_login_format():
    encoded = RECOVERY.hash_password("Sintu-Recovery-Password-2026!")
    assert encoded.startswith("pbkdf2_sha256$310000$")
    assert RECOVERY.verify_password("Sintu-Recovery-Password-2026!", encoded)
    assert not RECOVERY.verify_password("wrong-password", encoded)


def test_database_path_preserves_symlink_for_fail_closed_check(tmp_path, monkeypatch):
    target = tmp_path / "actual"
    target.mkdir()
    link = tmp_path / "linked"
    link.symlink_to(target, target_is_directory=True)
    monkeypatch.setattr(RECOVERY, "ROOT", tmp_path / "repo")
    monkeypatch.setattr(RECOVERY, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setenv("SINTU_DATA_DIR", str(link))
    path = RECOVERY.database_path()
    assert path.parent == link
    assert path.parent.is_symlink()


def test_secure_backup_is_sqlite_consistent_and_private(tmp_path):
    source = tmp_path / "sintu_studio.db"
    with sqlite3.connect(source) as conn:
        conn.execute("CREATE TABLE admin_users (id INTEGER PRIMARY KEY, username TEXT)")
        conn.execute("INSERT INTO admin_users(username) VALUES ('owner')")
    backup = RECOVERY.secure_backup(source)
    try:
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        with sqlite3.connect(backup) as conn:
            assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert conn.execute("SELECT username FROM admin_users").fetchone()[0] == "owner"
    finally:
        backup.unlink(missing_ok=True)


def test_database_path_safety_rejects_symlinked_parent(tmp_path):
    target = tmp_path / "actual"
    target.mkdir()
    database = target / "sintu_studio.db"
    with sqlite3.connect(database) as conn:
        conn.execute("CREATE TABLE admin_users (id INTEGER PRIMARY KEY)")
    assert RECOVERY.database_path_is_safe(database)

    linked = tmp_path / "linked"
    linked.symlink_to(target, target_is_directory=True)
    assert not RECOVERY.database_path_is_safe(linked / "sintu_studio.db")


def test_database_path_safety_rejects_symlinked_database_file(tmp_path):
    real = tmp_path / "real.db"
    with sqlite3.connect(real) as conn:
        conn.execute("CREATE TABLE admin_users (id INTEGER PRIMARY KEY)")
    link = tmp_path / "sintu_studio.db"
    link.symlink_to(real)
    assert not RECOVERY.database_path_is_safe(link)
