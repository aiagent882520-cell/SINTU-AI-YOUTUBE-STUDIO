#!/usr/bin/env python3
"""Safely recover the existing SINTU Owner password without changing accounts.

Run from the repository root on the SINTU host:
    python scripts/reset_owner_password.py
The password is read interactively and is never printed or stored in .env.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env"


def read_env_value(name: str) -> str:
    if not ENV_FILE.is_file():
        return ""
    for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return ""


def database_path() -> Path:
    data_dir = os.environ.get("SINTU_DATA_DIR") or read_env_value("SINTU_DATA_DIR")
    base = Path(data_dir).expanduser() if data_dir else ROOT.parent
    if not base.is_absolute():
        base = Path.cwd() / base
    # Keep the final path unresolved so main() can detect a symlink before opening it.
    return base / "sintu_studio.db"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310000)
    return "pbkdf2_sha256$310000$" + salt.hex() + "$" + digest.hex()


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256" or int(rounds) < 100000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(rounds)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def database_path_is_safe(path: Path) -> bool:
    """Reject missing databases and symlinked files or parent directories."""
    return path.is_file() and not path.is_symlink() and path.parent.is_dir() and not path.parent.is_symlink()


def secure_backup(path: Path) -> Path:
    fd, temp_name = tempfile.mkstemp(prefix=".sintu-owner-recovery-", suffix=".db", dir=str(path.parent))
    os.close(fd)
    backup_path = Path(temp_name)
    try:
        with sqlite3.connect(path) as source, sqlite3.connect(backup_path) as destination:
            source.backup(destination)
        os.chmod(backup_path, 0o600)
        return backup_path
    except Exception:
        backup_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", help="Exact existing Owner username (defaults to SINTU_OWNER_USERNAME)")
    args = parser.parse_args()

    configured = (os.environ.get("SINTU_OWNER_USERNAME") or read_env_value("SINTU_OWNER_USERNAME")
                  or os.environ.get("SINTU_ADMIN_USERNAME") or read_env_value("SINTU_ADMIN_USERNAME") or "admin")
    username = (args.username or configured).strip()
    if not username:
        parser.error("Owner username is empty; pass --username with the exact existing Owner username.")

    db_path = database_path()
    if not database_path_is_safe(db_path):
        parser.error(f"Expected SINTU database was not found or is unsafe: {db_path}")
    try:
        with sqlite3.connect(db_path) as conn:
            conn.row_factory = sqlite3.Row
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(admin_users)")}
            if not {"id", "username", "password_hash", "is_owner", "is_active"}.issubset(columns):
                parser.error("admin_users schema is incomplete; no changes were made.")
            rows = conn.execute(
                "SELECT id, username, password_hash FROM admin_users WHERE username=? AND is_owner=1 AND is_active=1",
                (username,),
            ).fetchall()
            if len(rows) != 1:
                parser.error("Exactly one active Owner account must match that username; no account was created or changed.")

            password = getpass.getpass("New Owner password (minimum 12 characters): ")
            confirm = getpass.getpass("Confirm new Owner password: ")
            if len(password) < 12:
                parser.error("Password must contain at least 12 characters.")
            if not hmac.compare_digest(password, confirm):
                parser.error("Passwords do not match.")
            if verify_password(password, rows[0]["password_hash"]):
                parser.error("New password matches the existing password; no change was made.")

            backup = secure_backup(db_path)
            try:
                conn.execute("UPDATE admin_users SET password_hash=? WHERE id=? AND username=? AND is_owner=1 AND is_active=1",
                             (hash_password(password), rows[0]["id"], username))
                if conn.total_changes != 1:
                    raise RuntimeError("Owner row changed during recovery; transaction aborted.")
                conn.commit()
            except Exception:
                conn.rollback()
                backup.unlink(missing_ok=True)
                raise
        print("Owner password updated successfully.")
        print(f"Protected database backup: {backup}")
        print("No username, OTP secret, session secret, or other account was changed.")
        print("Restart the SINTU API, then sign in with the new password and your current authenticator OTP.")
        return 0
    except sqlite3.Error as exc:
        parser.error(f"Database recovery failed safely: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
