"""SQLite-checkpointed <=10s MP4 segment normalizer for Auto Film."""
from __future__ import annotations
import json, os, sqlite3, subprocess, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
ROOT=Path(__file__).resolve().parent.parent
CHUNK_SECONDS=10.0
def _db_path(): return Path(os.getenv("SINTU_DATA_DIR",str(ROOT))).expanduser().resolve()/"sintu_studio.db"
def _connect():
 p=_db_path();p.parent.mkdir(parents=True,exist_ok=True);c=sqlite3.connect(p,timeout=30);c.row_factory=sqlite3.Row;c.execute("PRAGMA busy_timeout=30000");return c
def _now(): return datetime.now(timezone.utc).isoformat()
def ensure_schema():
 with _connect() as c:
  c.execute("""CREATE TABLE IF NOT EXISTS autofilm_chunks(job_id TEXT NOT NULL,owner TEXT NOT NULL,chunk_index INTEGER NOT NULL,duration_s REAL NOT NULL CHECK(duration_s>0 AND duration_s<=10.0),scene_prompt TEXT NOT NULL DEFAULT '',narration_hi TEXT NOT NULL DEFAULT '',image_path TEXT NOT NULL DEFAULT '',audio_path TEXT NOT NULL DEFAULT '',srt_segment TEXT NOT NULL DEFAULT '',clip_path TEXT NOT NULL DEFAULT '',status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','rendering','completed','failed')),error TEXT,updated_at TEXT NOT NULL,PRIMARY KEY(job_id,chunk_index))""")
  c.execute("CREATE INDEX IF NOT EXISTS idx_autofilm_chunks_owner_job ON autofilm_chunks(owner,job_id,chunk_index)")
def split_duration(duration_s,chunk_seconds=CHUNK_SECONDS):
 d=float(duration_s);s=float(chunk_seconds)
 if d<=0 or d>10800 or s<=0 or s>10: raise ValueError("Duration must be <=10800 seconds and chunks <=10 seconds.")
 n=int(d//s);out=[s]*n;r=d-n*s
 if r>1e-6:out.append(r)
 elif out:out[-1]=min(s,out[-1]+r)
 return [round(x,3) for x in out if x>1e-6]
def create_chunks(job_id,owner,duration_s,*,scenes=None,scene_durations=None,image_paths=None,audio_paths=None,srt_text=""):
 ensure_schema()
 if not job_id or not owner: raise ValueError("job_id and owner are required")
 scenes=[x for x in (scenes or []) if isinstance(x,dict)];durations=[max(0,float(x or 0)) for x in (scene_durations or [])]
 if scenes and not any(durations):durations=[float(duration_s)/len(scenes)]*len(scenes)
 image_paths,audio_paths=image_paths or {},audio_paths or {};lengths=split_duration(duration_s)
 with _connect() as c:
  c.execute("BEGIN IMMEDIATE");offset=0.0
  for i,length in enumerate(lengths,1):
   cursor=0.0;scene_no=0;scene={}
   for j,item in enumerate(scenes,1):
    span=durations[j-1] if j-1<len(durations) else 0
    if offset+length/2<cursor+span or j==len(scenes):scene_no=j;scene=item;break
    cursor+=span
   c.execute("""INSERT OR IGNORE INTO autofilm_chunks(job_id,owner,chunk_index,duration_s,scene_prompt,narration_hi,image_path,audio_path,srt_segment,clip_path,status,error,updated_at) VALUES(?,?,?,?,?,?,?,?,?,'','pending',NULL,?)""",
    (job_id,owner,i,length,str(scene.get("image_prompt") or scene.get("visual_prompt") or scene.get("visual_description") or "")[:5000],str(scene.get("narration_devanagari") or scene.get("narration") or scene.get("voiceover") or "")[:8000],str(image_paths.get(scene_no,"")),str(audio_paths.get(scene_no,"")),str(srt_text)[:12000],_now()))
   offset+=length
 return list_chunks(job_id,owner)
def list_chunks(job_id,owner):
 ensure_schema()
 with _connect() as c:rows=c.execute("SELECT * FROM autofilm_chunks WHERE job_id=? AND owner=? ORDER BY chunk_index",(job_id,owner)).fetchall()
 return [dict(x) for x in rows]
def _update(job,owner,index,**values):
 if set(values)-{"status","error","clip_path"}:raise ValueError("Invalid chunk update.")
 values["updated_at"]=_now()
 with _connect() as c:c.execute("UPDATE autofilm_chunks SET "+",".join(k+"=?" for k in values)+" WHERE job_id=? AND owner=? AND chunk_index=?",(*values.values(),job,owner,index))
def _run_ffmpeg(command,timeout=600):
 r=subprocess.run(command,capture_output=True,text=True,timeout=timeout,check=False)
 if r.returncode:raise RuntimeError((r.stderr or "FFmpeg failed")[-1800:])
def _probe(path,ffprobe):
 r=subprocess.run([ffprobe,"-v","error","-show_entries","format=duration:stream=codec_type,codec_name","-of","json",str(path)],capture_output=True,text=True,timeout=30,check=False)
 if r.returncode:return {}
 try:return json.loads(r.stdout)
 except (ValueError,TypeError):return {}
def _verified(path,expected,ffprobe):
 p=Path(path)
 if p.is_symlink() or not p.is_file() or p.stat().st_size<=0:return False
 data=_probe(p,ffprobe);fmt=data.get("format") or {};streams=data.get("streams") or []
 try:d=float(fmt.get("duration") or 0)
 except (ValueError,TypeError):return False
 v=next((x for x in streams if x.get("codec_type")=="video" and x.get("codec_name")=="h264"),None)
 a=next((x for x in streams if x.get("codec_type")=="audio" and x.get("codec_name")=="aac"),None)
 return bool(v and a and d>0 and abs(d-expected)<=max(.75,expected*.03))
def process_video(job_id,owner,source_path,output_dir,*,duration_s,scenes=None,scene_durations=None,image_paths=None,audio_paths=None,ffmpeg="ffmpeg",ffprobe="ffprobe",progress:Callable|None=None):
 source=Path(source_path)
 if source.is_symlink() or not source.is_file() or source.stat().st_size<=0:raise ValueError("Verified source MP4 is missing or unsafe.")
 out=Path(output_dir).resolve()/job_id;out.mkdir(parents=True,exist_ok=True)
 rows=create_chunks(job_id,owner,duration_s,scenes=scenes,scene_durations=scene_durations,image_paths=image_paths,audio_paths=audio_paths)
 clips=[];offset=0.0
 for row in rows:
  i=int(row["chunk_index"]);length=float(row["duration_s"]);clip=out/f"chunk-{i:05d}.mp4"
  if row["status"]=="completed" and _verified(row["clip_path"],length,ffprobe):clip=Path(row["clip_path"])
  else:
   _update(job_id,owner,i,status="rendering",error=None,clip_path=str(clip))
   try:
    _run_ffmpeg([ffmpeg,"-y","-hide_banner","-loglevel","error","-ss",f"{offset:.3f}","-i",str(source),"-t",f"{length:.3f}","-map","0:v:0","-map","0:a:0?","-vf","fps=24,format=yuv420p","-c:v","libx264","-preset","ultrafast","-crf","23","-c:a","aac","-b:a","128k","-ar","48000","-ac","2","-movflags","+faststart",str(clip)],timeout=max(180,int(length*30)))
    if not _verified(clip,length,ffprobe):raise RuntimeError("Chunk failed FFprobe duration or H.264/AAC verification.")
    _update(job_id,owner,i,status="completed",clip_path=str(clip))
   except Exception as exc:
    _update(job_id,owner,i,status="failed",error=f"{type(exc).__name__}: {str(exc)[:900]}");raise
  clips.append(clip)
  if progress:progress(i,len(rows),f"Chunk {i}/{len(rows)} complete · Auto-editing...")
  offset+=length
 final=out/"sintu-final-chunked.mp4"
 if not _verified(final,float(duration_s),ffprobe):
  concat=out/"concat.txt";concat.write_text("".join("file '"+str(p).replace("'","'\\''")+"'\n" for p in clips),encoding="utf-8")
  temp=out/f"assembled-{uuid.uuid4().hex}.mp4"
  _run_ffmpeg([ffmpeg,"-y","-hide_banner","-loglevel","error","-f","concat","-safe","0","-i",str(concat),"-c","copy","-movflags","+faststart",str(temp)],timeout=max(300,int(duration_s*20)))
  if not _verified(temp,float(duration_s),ffprobe):temp.unlink(missing_ok=True);raise RuntimeError("Final chunk stitch failed FFprobe verification.")
  temp.replace(final)
 return {"path":str(final),"chunk_count":len(rows),"completed_chunks":len(rows),"duration_seconds":round(float(duration_s),3),"codec":"H.264/AAC","ffprobe_verified":True,"transition_note":"Continuous master timeline retained; original scene crossfades, Hindi subtitles, voice mix and watermark are preserved.","chunks":list_chunks(job_id,owner)}
