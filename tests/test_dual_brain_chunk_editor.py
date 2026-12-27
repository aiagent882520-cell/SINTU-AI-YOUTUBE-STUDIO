import sqlite3
from app import chunk_auto_editor, guide_memory, sintu_dual_brain

def test_dual_brain_routes_text_plan_edit_status_and_visual_review():
 assert sintu_dual_brain.route_turn("Explain inflation")["lane"]=="planner"
 assert sintu_dual_brain.route_turn("Make a documentary","NEW_VIDEO_PLAN")["task"]=="video_plan"
 assert sintu_dual_brain.route_turn("Trim clip","MODIFY_PLAN")["task"]=="edit"
 assert sintu_dual_brain.route_turn("Check progress","STATUS_CHECK")["lane"]=="local"
 assert sintu_dual_brain.route_turn("Review continuity",has_video=True)["lane"]=="multimodal"

def test_chunk_split_and_sqlite_rows(tmp_path,monkeypatch):
 monkeypatch.setenv("SINTU_DATA_DIR",str(tmp_path))
 assert chunk_auto_editor.split_duration(60)==[10.0]*6
 assert chunk_auto_editor.split_duration(180)==[10.0]*18
 assert chunk_auto_editor.split_duration(25)==[10.0,10.0,5.0]
 rows=chunk_auto_editor.create_chunks("j1","owner",25,scenes=[{"narration_devanagari":"भारत","image_prompt":"प्राचीन नगर"}])
 assert len(rows)==3 and max(x["duration_s"] for x in rows)<=10
 assert rows[0]["narration_hi"]=="भारत" and rows[0]["scene_prompt"]=="प्राचीन नगर"
 assert chunk_auto_editor.list_chunks("j1","other")==[]

def test_interrupted_chunk_resume_reuses_completed_segments(tmp_path,monkeypatch):
 monkeypatch.setenv("SINTU_DATA_DIR",str(tmp_path/"db"));source=tmp_path/"master.mp4";source.write_bytes(b"master");out=tmp_path/"chunks";calls=[]
 def probe(path,ffprobe):
  name=Path(path).name
  return {"format":{"duration":"25" if name.startswith("assembled-") or name=="sintu-final-chunked.mp4" else ("5" if name=="chunk-00003.mp4" else "10")},"streams":[{"codec_type":"video","codec_name":"h264"},{"codec_type":"audio","codec_name":"aac"}]}
 from pathlib import Path
 def first(command,timeout=600):
  p=Path(command[-1]);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"clip");calls.append(p.name)
  if p.name=="chunk-00002.mp4":raise RuntimeError("simulated crash")
 monkeypatch.setattr(chunk_auto_editor,"_probe",probe);monkeypatch.setattr(chunk_auto_editor,"_run_ffmpeg",first)
 try:chunk_auto_editor.process_video("j2","owner",source,out,duration_s=25)
 except RuntimeError:pass
 else:raise AssertionError("crash simulation did not interrupt")
 assert [x["status"] for x in chunk_auto_editor.list_chunks("j2","owner")]==["completed","failed","pending"]
 calls.clear()
 def resume(command,timeout=600):
  p=Path(command[-1]);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b"clip");calls.append(p.name)
 monkeypatch.setattr(chunk_auto_editor,"_run_ffmpeg",resume)
 result=chunk_auto_editor.process_video("j2","owner",source,out,duration_s=25)
 assert calls[:2]==["chunk-00002.mp4","chunk-00003.mp4"]
 assert result["completed_chunks"]==3


def test_guide_memory_migrates_legacy_session_columns(tmp_path, monkeypatch):
 monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
 db = tmp_path / "sintu_studio.db"
 with sqlite3.connect(db) as conn:
  conn.execute("CREATE TABLE guide_sessions (owner_key TEXT PRIMARY KEY, active_plan_json TEXT NOT NULL DEFAULT '{}', last_job_id TEXT, updated_at TEXT NOT NULL)")
  conn.execute("CREATE TABLE guide_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, owner_key TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL)")
 guide_memory.ensure_schema()
 with sqlite3.connect(db) as conn:
  session_columns = {row[1] for row in conn.execute("PRAGMA table_info(guide_sessions)")}
  message_columns = {row[1] for row in conn.execute("PRAGMA table_info(guide_messages)")}
 assert {"preferences_json", "last_job_id", "updated_at"}.issubset(session_columns)
 assert {"intent", "provider", "attachments_json"}.issubset(message_columns)
 guide_memory.save_turn("owner", "hello", "नमस्ते", intent="GENERAL_CHAT", preferences={"language": "Hindi"})
 assert guide_memory.load_session("owner")["history"][-1]["content"] == "नमस्ते"
