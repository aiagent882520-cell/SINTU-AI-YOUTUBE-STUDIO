"""Final milestone regression checks for timeline trimming and FFmpeg transitions."""
from app.timeline_studio import _clip_source_duration, _transition_filters


def test_trim_out_reduces_source_duration():
    assert _clip_source_duration({"duration_s": 12, "trim_out_s": 2.5}) == 9.5


def test_trim_out_rejects_empty_clip():
    import pytest
    with pytest.raises(ValueError, match="trim_out_s"):
        _clip_source_duration({"duration_s": 4, "trim_out_s": 4})


def test_dissolve_and_crossfade_use_alpha_fade():
    for transition in ("crossfade", "dissolve"):
        filters = _transition_filters(transition, 4)
        assert len(filters) == 1
        assert "fade=t=in" in filters[0] and "alpha=1" in filters[0]


def test_wipe_uses_real_ffmpeg_wipe_transition():
    filters = _transition_filters("wipe", 4)
    assert len(filters) == 1
    assert "type=wipeleft" in filters[0] and "alpha=1" in filters[0]


def test_fade_modes_and_cut():
    assert _transition_filters("cut", 4) == []
    assert "fade=t=in" in _transition_filters("fade_in", 4)[0]
    assert "fade=t=out" in _transition_filters("fade_out", 4)[0]
    assert len(_transition_filters("fade_black", 4)) == 2


def _studio_request():
    from types import SimpleNamespace
    return SimpleNamespace(state=SimpleNamespace(user={"username": "owner", "is_owner": True}))


def _insert_job(studio_casting, status, job_id):
    now = studio_casting._now()
    with studio_casting._connect() as conn:
        conn.execute("""INSERT INTO studio_jobs(job_id,project_id,job_type,status,payload_json,max_retries,available_at,created_at,updated_at)
            VALUES(?,?,?,?,?,3,?,?,?)""", (job_id, "a" * 32, "render", status, "{}", now, now, now))


def test_studio_job_cancel_and_retry_transitions(monkeypatch, tmp_path):
    from app import studio_casting
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    studio_casting.ensure_schema()
    monkeypatch.setattr(studio_casting, "_project", lambda project_id, request: {"id": project_id})
    _insert_job(studio_casting, "queued", "cancel-job")
    cancelled = studio_casting.cancel_studio_job("cancel-job", _studio_request())
    assert cancelled["status"] == "cancelled"
    retried = studio_casting.retry_studio_job("cancel-job", _studio_request())
    assert retried["transitions"] == ["retrying", "queued"]
    with studio_casting._connect() as conn:
        row = conn.execute("SELECT status,retries FROM studio_jobs WHERE job_id='cancel-job'").fetchone()
        events = conn.execute("SELECT from_status,to_status FROM studio_job_events WHERE job_id=? ORDER BY event_id", ("cancel-job",)).fetchall()
    assert row["status"] == "queued" and row["retries"] == 1
    assert [(event["from_status"], event["to_status"]) for event in events] == [("queued", "cancelled"), ("cancelled", "retrying"), ("retrying", "queued")]


def test_recover_interrupted_jobs_preserves_result_payload(monkeypatch, tmp_path):
    from app import studio_casting
    import json
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    studio_casting.ensure_schema()
    _insert_job(studio_casting, "processing", "recover-job")
    with studio_casting._connect() as conn:
        conn.execute("UPDATE studio_jobs SET result_json=? WHERE job_id=?", (json.dumps({"completed_scenes": [1, 2]}), "recover-job"))
    assert studio_casting.recover_interrupted_jobs() == 1
    with studio_casting._connect() as conn:
        row = conn.execute("SELECT status,result_json,error_log FROM studio_jobs WHERE job_id='recover-job'").fetchone()
    assert row["status"] == "retrying"
    assert json.loads(row["result_json"])["completed_scenes"] == [1, 2]
    assert "Recovered after process restart" in row["error_log"]


def test_scene_fact_check_fields_persist(monkeypatch, tmp_path):
    from app import studio_casting
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    studio_casting.ensure_schema()
    project = {"id": "a" * 32, "output": {"scenes": [{"scene": 1}]}}
    monkeypatch.setattr(studio_casting, "_project", lambda project_id, request: project)
    payload = studio_casting.SceneFactCheckInput(source_urls=["https://example.org/source"],
        verification_status="verified", archival_disclaimer="Generated visuals are illustrative, not archival footage.")
    saved = studio_casting.save_scene_fact_check("a" * 32, "1", payload, _studio_request())
    assert saved["verification_status"] == "verified"
    loaded = studio_casting.get_scene_fact_checks("a" * 32, _studio_request())
    assert loaded["scenes"]["1"]["source_urls"] == ["https://example.org/source"]


def test_upload_rejects_traversal_and_executable_names():
    from app.studio_casting import safe_upload_filename
    assert not safe_upload_filename("../evil.png")
    assert not safe_upload_filename("images/../../evil.png")
    assert not safe_upload_filename("payload.exe")
    assert not safe_upload_filename("script.py")
    assert safe_upload_filename("reference-image.webp")


def test_owner_emergency_stop_cancels_queued_and_processing_jobs(monkeypatch, tmp_path):
    from app import studio_casting, phase3_roles
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    studio_casting.ensure_schema()
    phase3_roles.ensure_schema()
    _insert_job(studio_casting, "queued", "stop-queued")
    _insert_job(studio_casting, "processing", "stop-processing")
    phase3_roles.set_emergency_stop(True, "Sintu Kumar")
    with studio_casting._connect() as conn:
        rows = conn.execute("SELECT status FROM studio_jobs WHERE job_id IN ('stop-queued','stop-processing')").fetchall()
    assert [row["status"] for row in rows] == ["cancelled", "cancelled"]
