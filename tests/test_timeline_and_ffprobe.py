import sqlite3
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from app import timeline_studio, audio_subtitle_studio, phase2_studio, render_verifier

def _client(monkeypatch,tmp_path):
    db=tmp_path/"timeline.sqlite3"
    monkeypatch.setattr(phase2_studio,"_db_path",lambda:db)
    monkeypatch.setattr(phase2_studio,"_project",lambda project_id,request:{"id":project_id,"output":{"scenes":[{"scene":1}]}})
    monkeypatch.setattr(phase2_studio,"_owner",lambda request:"test-owner")
    app=FastAPI();app.include_router(timeline_studio.router);app.include_router(audio_subtitle_studio.router)
    return TestClient(app),db

def test_initialize_creates_nine_default_tracks(monkeypatch,tmp_path):
    c,db=_client(monkeypatch,tmp_path);pid="a"*32
    r=c.post(f"/api/timeline/projects/{pid}/initialize",json={})
    assert r.status_code==200,r.text
    assert [x["code"] for x in r.json()["tracks"]]==["V1","V2","V3","V4","A1","A2","A3","A4","S1"]
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM timeline_tracks").fetchone()[0]==9

def test_clip_split_trim_undo_redo_persists(monkeypatch,tmp_path):
    c,db=_client(monkeypatch,tmp_path);pid="b"*32
    c.post(f"/api/timeline/projects/{pid}/initialize",json={})
    asset=tmp_path/"source.mp4";asset.write_bytes(b"test media placeholder")
    made=c.post(f"/api/timeline/projects/{pid}/clips",json={"track_code":"V1","asset_path":str(asset),"start_s":0,"duration_s":8})
    assert made.status_code==200,made.text
    cid=made.json()["clip_id"]
    split=c.post(f"/api/timeline/projects/{pid}/clips/{cid}/split?at_s=3",json={})
    assert split.status_code==200,split.text
    assert len(c.get(f"/api/timeline/projects/{pid}").json()["clips"])==2
    trim=c.patch(f"/api/timeline/projects/{pid}/clips/{cid}",json={"trim_in_s":0.5,"duration_s":2.5})
    assert trim.status_code==200,trim.text
    assert c.post(f"/api/timeline/projects/{pid}/undo",json={}).status_code==200
    undone=c.get(f"/api/timeline/projects/{pid}").json()["clips"]
    assert len(undone)==2 and undone[0]["duration_s"]==3
    assert c.post(f"/api/timeline/projects/{pid}/redo",json={}).status_code==200
    redone=c.get(f"/api/timeline/projects/{pid}").json()["clips"]
    assert len(redone)==2 and redone[0]["duration_s"]==2.5
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM timeline_clips").fetchone()[0]==2
        assert conn.execute("SELECT count(*) FROM timeline_history").fetchone()[0]>=4

def test_audio_ducking_filter_uses_minus_18_db():
    graph=timeline_studio.compile_audio_duck_filter()
    assert "volume=0.126" in graph
    assert "sidechaincompress" in graph and "amix=inputs=2" in graph

def test_subtitle_srt_vtt_exports_utf8_devanagari():
    cues=[{"start_s":0,"end_s":2.25,"text":"नमस्ते भारत"}]
    srt=audio_subtitle_studio.export_subtitles(cues,"srt")
    vtt=audio_subtitle_studio.export_subtitles(cues,"vtt")
    assert "00:00:00,000 --> 00:00:02,250" in srt and "नमस्ते भारत" in srt
    assert vtt.startswith("WEBVTT") and "00:00:00.000 --> 00:00:02.250" in vtt

def test_ffprobe_verification_rejects_missing_empty_and_invalid_files(tmp_path):
    missing=render_verifier.verify_render(tmp_path/"missing.mp4")
    assert not missing["verified"] and "missing" in missing["failure_reason"].lower()
    empty=tmp_path/"empty.mp4";empty.write_bytes(b"")
    result=render_verifier.verify_render(empty)
    assert not result["verified"] and "empty" in result["failure_reason"].lower()
    invalid=tmp_path/"invalid.mp4";invalid.write_bytes(b"not an mp4")
    bad=render_verifier.verify_render(invalid)
    assert not bad["verified"] and bad["failure_reason"]

    
def test_configurable_duck_gain_is_minus_18_db():
    assert abs(audio_subtitle_studio._duck_gain(-18) - 0.1258925) < 0.00001
    assert audio_subtitle_studio._duck_gain(0) == 1.0
    try:
        audio_subtitle_studio._duck_gain(3)
    except ValueError:
        pass
    else:
        raise AssertionError("Positive duck gain must be rejected.")
