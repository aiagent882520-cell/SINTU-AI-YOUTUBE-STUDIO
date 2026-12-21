import json
import sqlite3

from app import studio_casting


def test_schema_is_idempotent_and_preserves_existing_table(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    db = tmp_path / "sintu_studio.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE phase1_projects (id TEXT PRIMARY KEY, owner_username TEXT NOT NULL)")
        conn.execute("INSERT INTO phase1_projects VALUES ('existing-project','local')")
    studio_casting.ensure_schema()
    studio_casting.ensure_schema()
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT owner_username FROM phase1_projects WHERE id='existing-project'").fetchone() == ("local",)
        names = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"characters", "character_references", "locations", "scene_characters", "studio_versions", "studio_jobs"} <= names


def test_cast_list_rejects_unknown_and_duplicate_characters():
    valid = {"character-a", "character-b"}
    assert len(studio_casting.validate_cast_list("scene-1", [{"character_id": "character-a"}], valid)) == 1
    try:
        studio_casting.validate_cast_list("scene-1", [{"character_id": "not-in-project"}], valid)
    except ValueError as exc:
        assert "does not belong" in str(exc)
    else:
        raise AssertionError("Unknown character must be rejected")
    try:
        studio_casting.validate_cast_list("scene-1", [{"character_id": "character-a"}, {"character_id": "character-a"}], valid)
    except ValueError as exc:
        assert "more than once" in str(exc)
    else:
        raise AssertionError("Duplicate character must be rejected")


def test_scene_id_validation():
    try:
        studio_casting.validate_cast_list("../outside", [], set())
    except ValueError as exc:
        assert "Invalid scene ID" in str(exc)
    else:
        raise AssertionError("Unsafe scene ID must be rejected")


def test_job_state_contract():
    assert studio_casting.JOB_STATES == {"pending", "queued", "processing", "completed", "failed", "cancelled", "retrying"}


def test_processing_job_is_recovered_after_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    studio_casting.ensure_schema()
    with sqlite3.connect(tmp_path / "sintu_studio.db") as conn:
        conn.execute("""INSERT INTO studio_jobs(job_id,project_id,job_type,status,payload_json,result_json,
            retries,max_retries,available_at,backoff_seconds,error_log,created_at,updated_at)
            VALUES('job-1','project-1','cast','processing','{}','{}',0,3,'2000-01-01T00:00:00+00:00',5,'','now','now')""")
    studio_casting.ensure_schema()
    studio_casting.recover_interrupted_jobs()
    with sqlite3.connect(tmp_path / "sintu_studio.db") as conn:
        row = conn.execute("SELECT status,error_log FROM studio_jobs WHERE job_id='job-1'").fetchone()
    assert row[0] == "retrying"
    assert "Recovered after process restart" in row[1]
