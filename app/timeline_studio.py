"""Persistent nine-track editor model and FFmpeg timeline compiler."""
from __future__ import annotations
import json, sqlite3, uuid, math, os, shutil, subprocess
from pathlib import Path
from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from . import phase2_studio
from .render_verifier import verify_render

router=APIRouter(prefix="/api/timeline",tags=["Multitrack Timeline"])
TRACKS=[("V1","Main Video"),("V2","Overlay Video"),("V3","B-Roll"),("V4","Effects Video"),("A1","Narration"),("A2","Dialogue"),("A3","Background Music"),("A4","Sound Effects"),("S1","Subtitles")]
TRANSITIONS={"cut","crossfade","fade_black","fade_in","fade_out","dissolve","wipe"}
def _db(): return phase2_studio._db_path()
def _owner(req): return phase2_studio._owner(req)
def _project(pid,req): return phase2_studio._project(pid,req)
def _now(): return datetime.now(timezone.utc).isoformat()
def _connect():
 c=sqlite3.connect(_db());c.row_factory=sqlite3.Row;return c
def ensure_schema():
 with _connect() as c:
  c.execute("""CREATE TABLE IF NOT EXISTS timeline_tracks(track_id TEXT PRIMARY KEY,project_id TEXT NOT NULL,owner_username TEXT NOT NULL,code TEXT NOT NULL,label TEXT NOT NULL,locked INTEGER NOT NULL DEFAULT 0,visible INTEGER NOT NULL DEFAULT 1,muted INTEGER NOT NULL DEFAULT 0,volume REAL NOT NULL DEFAULT 1,sort_order INTEGER NOT NULL,UNIQUE(project_id,owner_username,code))""")
  c.execute("""CREATE TABLE IF NOT EXISTS timeline_clips(clip_id TEXT PRIMARY KEY,track_id TEXT NOT NULL,project_id TEXT NOT NULL,owner_username TEXT NOT NULL,scene_id TEXT,asset_path TEXT NOT NULL,start_s REAL NOT NULL,duration_s REAL NOT NULL,trim_in_s REAL NOT NULL DEFAULT 0,trim_out_s REAL NOT NULL DEFAULT 0,speed REAL NOT NULL DEFAULT 1,transition TEXT NOT NULL DEFAULT 'cut',volume REAL NOT NULL DEFAULT 1,color_json TEXT NOT NULL DEFAULT '{}',flip INTEGER NOT NULL DEFAULT 0,rotate INTEGER NOT NULL DEFAULT 0,sort_order INTEGER NOT NULL)""")
  c.execute("""CREATE TABLE IF NOT EXISTS timeline_history(id INTEGER PRIMARY KEY AUTOINCREMENT,project_id TEXT NOT NULL,owner_username TEXT NOT NULL,snapshot_json TEXT NOT NULL,created_at TEXT NOT NULL,action TEXT NOT NULL DEFAULT 'edit')""")
  c.execute("CREATE INDEX IF NOT EXISTS idx_timeline_clips_project ON timeline_clips(project_id,owner_username,track_id,sort_order)")
def _snapshot(c,pid,owner,action):
 tracks=[dict(x) for x in c.execute("SELECT * FROM timeline_tracks WHERE project_id=? AND owner_username=? ORDER BY sort_order",(pid,owner))]
 clips=[dict(x) for x in c.execute("SELECT * FROM timeline_clips WHERE project_id=? AND owner_username=? ORDER BY track_id,sort_order",(pid,owner))]
 c.execute("INSERT INTO timeline_history(project_id,owner_username,snapshot_json,created_at,action) VALUES(?,?,?,?,?)",(pid,owner,json.dumps({"tracks":tracks,"clips":clips}),_now(),action))
def _ensure_project_tracks(c,pid,owner):
 for i,(code,label) in enumerate(TRACKS):
  c.execute("INSERT OR IGNORE INTO timeline_tracks(track_id,project_id,owner_username,code,label,sort_order) VALUES(?,?,?,?,?,?)",(uuid.uuid4().hex,pid,owner,code,label,i))
def _state(c,pid,owner):
 tracks=[dict(x) for x in c.execute("SELECT * FROM timeline_tracks WHERE project_id=? AND owner_username=? ORDER BY sort_order",(pid,owner))]
 clips=[dict(x) for x in c.execute("SELECT * FROM timeline_clips WHERE project_id=? AND owner_username=? ORDER BY track_id,sort_order",(pid,owner))]
 return {"tracks":tracks,"clips":clips}
def _load(c,pid,owner,snapshot):
 c.execute("DELETE FROM timeline_clips WHERE project_id=? AND owner_username=?",(pid,owner));c.execute("DELETE FROM timeline_tracks WHERE project_id=? AND owner_username=?",(pid,owner))
 for x in snapshot["tracks"]: c.execute("INSERT INTO timeline_tracks VALUES(?,?,?,?,?,?,?,?,?,?)",tuple(x[k] for k in ("track_id","project_id","owner_username","code","label","locked","visible","muted","volume","sort_order")))
 for x in snapshot["clips"]: c.execute("INSERT INTO timeline_clips VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",tuple(x[k] for k in ("clip_id","track_id","project_id","owner_username","scene_id","asset_path","start_s","duration_s","trim_in_s","trim_out_s","speed","transition","volume","color_json","flip","rotate","sort_order")))
def _ctx(pid,req):
 _project(pid,req);ensure_schema();return _owner(req)
class ClipInput(BaseModel):
 track_code:str=Field(pattern="^(V1|V2|V3|V4|A1|A2|A3|A4|S1)$")
 scene_id:str|None=None;asset_path:str=Field(min_length=1,max_length=2000)
 start_s:float=Field(ge=0);duration_s:float=Field(gt=0,le=86400)
 trim_in_s:float=Field(default=0,ge=0);trim_out_s:float=Field(default=0,ge=0)
 speed:float=Field(default=1,gt=0.1,le=8);transition:str=Field(default="cut")
 volume:float=Field(default=1,ge=0,le=4);color_json:dict=Field(default_factory=dict)
 flip:bool=False;rotate:int=Field(default=0);sort_order:int=Field(default=0)
def _clip_validate(p):
 if p.transition not in TRANSITIONS:raise HTTPException(422,"Unsupported transition.")
 if p.trim_out_s>=p.duration_s:raise HTTPException(422,"Trim-out must be shorter than source clip duration.")
 if set(p.color_json)-{"brightness","contrast","saturation","sharpness"}:raise HTTPException(422,"Unsupported color parameter.")
 for k,v in p.color_json.items():
  if not isinstance(v,(int,float)) or not math.isfinite(v):raise HTTPException(422,"Color values must be finite numbers.")
 path=Path(p.asset_path).expanduser().resolve()
 root=Path(os.getenv("SINTU_DATA_DIR",str(Path(_db()).parent))).resolve()
 if not path.is_file() or not path.is_relative_to(root):raise HTTPException(422,"Clip asset must be an existing file inside SINTU data directory.")
 return str(path)
@router.post("/projects/{project_id}/initialize")
def initialize(project_id:str,request:Request):
 owner=_ctx(project_id,request)
 with _connect() as c:_ensure_project_tracks(c,project_id,owner)
 return get_timeline(project_id,request)
@router.get("/projects/{project_id}")
def get_timeline(project_id:str,request:Request):
 owner=_ctx(project_id,request)
 with _connect() as c:_ensure_project_tracks(c,project_id,owner);return _state(c,project_id,owner)
@router.post("/projects/{project_id}/clips")
def create_clip(project_id:str,p:ClipInput,request:Request):
 owner=_ctx(project_id,request);path=_clip_validate(p)
 with _connect() as c:
  _ensure_project_tracks(c,project_id,owner)
  tr=c.execute("SELECT * FROM timeline_tracks WHERE project_id=? AND owner_username=? AND code=?",(project_id,owner,p.track_code)).fetchone()
  if not tr:raise HTTPException(404,"Track missing.")
  if tr["locked"]:raise HTTPException(409,"Track is locked.")
  _snapshot(c,project_id,owner,"create_clip");cid=uuid.uuid4().hex
  c.execute("INSERT INTO timeline_clips VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(cid,tr["track_id"],project_id,owner,p.scene_id,path,p.start_s,p.duration_s,p.trim_in_s,p.trim_out_s,p.speed,p.transition,p.volume,json.dumps(p.color_json),int(p.flip),p.rotate%360,p.sort_order))
 return {"clip_id":cid,"saved":True}
@router.patch("/projects/{project_id}/clips/{clip_id}")
def update_clip(project_id:str,clip_id:str,patch:dict,request:Request):
 owner=_ctx(project_id,request);allowed={"start_s","duration_s","trim_in_s","trim_out_s","speed","transition","volume","color_json","flip","rotate","sort_order","asset_path"}
 if not patch or set(patch)-allowed:raise HTTPException(422,"Unsupported or empty clip patch.")
 with _connect() as c:
  row=c.execute("SELECT cl.*,t.locked FROM timeline_clips cl JOIN timeline_tracks t ON t.track_id=cl.track_id WHERE cl.clip_id=? AND cl.project_id=? AND cl.owner_username=?",(clip_id,project_id,owner)).fetchone()
  if not row:raise HTTPException(404,"Clip not found.")
  if row["locked"]:raise HTTPException(409,"Track is locked.")
  values=dict(row)
  values.update(patch)
  if values["duration_s"]<=0 or values["start_s"]<0 or values["speed"]<=0 or not 0<=values["volume"]<=4 or values["trim_in_s"]<0 or values["trim_out_s"]<0 or values["trim_out_s"]>=values["duration_s"]:raise HTTPException(422,"Invalid clip timing/speed/volume/trim.")
  if values["transition"] not in TRANSITIONS:raise HTTPException(422,"Unsupported transition.")
  if "color_json" in patch:
   colors=values["color_json"]
   if not isinstance(colors,dict) or set(colors)-{"brightness","contrast","saturation","sharpness","font","size","color","position","outline"}:raise HTTPException(422,"Unsupported clip color or subtitle style field.")
   for key,value in colors.items():
    if key in {"brightness","contrast","saturation","sharpness"} and (not isinstance(value,(int,float)) or not math.isfinite(value)):raise HTTPException(422,"Color values must be finite numbers.")
  if "rotate" in patch:values["rotate"]=int(values["rotate"])%360
  if "asset_path" in patch:
   path=Path(patch["asset_path"]).resolve();root=Path(os.getenv("SINTU_DATA_DIR",str(Path(_db()).parent))).resolve()
   if not path.is_file() or not path.is_relative_to(root):raise HTTPException(422,"Asset path is outside data directory.")
   values["asset_path"]=str(path)
  _snapshot(c,project_id,owner,"update_clip")
  cols=[];args=[]
  for k,v in patch.items():cols.append(k+"=?");args.append(json.dumps(v) if k=="color_json" else int(v) if k=="flip" else v)
  args.extend([clip_id,project_id,owner]);c.execute("UPDATE timeline_clips SET "+",".join(cols)+" WHERE clip_id=? AND project_id=? AND owner_username=?",args)
 return {"saved":True}
@router.post("/projects/{project_id}/clips/{clip_id}/split")
def split_clip(project_id:str,clip_id:str,at_s:float,request:Request):
 owner=_ctx(project_id,request)
 with _connect() as c:
  r=c.execute("SELECT cl.*,t.locked FROM timeline_clips cl JOIN timeline_tracks t ON t.track_id=cl.track_id WHERE cl.clip_id=? AND cl.project_id=? AND cl.owner_username=?",(clip_id,project_id,owner)).fetchone()
  if not r:raise HTTPException(404,"Clip not found.")
  if r["locked"]:raise HTTPException(409,"Track locked.")
  if at_s<=0 or at_s>=r["duration_s"]:raise HTTPException(422,"Split point must be inside clip duration.")
  _snapshot(c,project_id,owner,"split_clip");c.execute("UPDATE timeline_clips SET duration_s=? WHERE clip_id=?",(at_s,clip_id))
  second=uuid.uuid4().hex;c.execute("INSERT INTO timeline_clips VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(second,r["track_id"],project_id,owner,r["scene_id"],r["asset_path"],r["start_s"]+at_s,r["duration_s"]-at_s,r["trim_in_s"]+at_s*r["speed"],r["trim_out_s"],r["speed"],r["transition"],r["volume"],r["color_json"],r["flip"],r["rotate"],r["sort_order"]+1))
 return {"first_clip_id":clip_id,"second_clip_id":second}
@router.post("/projects/{project_id}/clips/{clip_id}/duplicate")
def duplicate_clip(project_id:str,clip_id:str,request:Request):
 owner=_ctx(project_id,request)
 with _connect() as c:
  r=c.execute("SELECT cl.*,t.locked FROM timeline_clips cl JOIN timeline_tracks t ON t.track_id=cl.track_id WHERE cl.clip_id=? AND cl.project_id=? AND cl.owner_username=?",(clip_id,project_id,owner)).fetchone()
  if not r:raise HTTPException(404,"Clip not found.")
  if r["locked"]:raise HTTPException(409,"Track locked.")
  _snapshot(c,project_id,owner,"duplicate_clip");cid=uuid.uuid4().hex
  c.execute("INSERT INTO timeline_clips VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(cid,r["track_id"],project_id,owner,r["scene_id"],r["asset_path"],r["start_s"]+r["duration_s"],r["duration_s"],r["trim_in_s"],r["trim_out_s"],r["speed"],r["transition"],r["volume"],r["color_json"],r["flip"],r["rotate"],r["sort_order"]+1))
 return {"clip_id":cid}
@router.delete("/projects/{project_id}/clips/{clip_id}")
def delete_clip(project_id:str,clip_id:str,request:Request):
 owner=_ctx(project_id,request)
 with _connect() as c:
  r=c.execute("SELECT cl.clip_id,t.locked FROM timeline_clips cl JOIN timeline_tracks t ON t.track_id=cl.track_id WHERE cl.clip_id=? AND cl.project_id=? AND cl.owner_username=?",(clip_id,project_id,owner)).fetchone()
  if not r:raise HTTPException(404,"Clip not found.")
  if r["locked"]:raise HTTPException(409,"Track locked.")
  _snapshot(c,project_id,owner,"delete_clip");c.execute("DELETE FROM timeline_clips WHERE clip_id=?",(clip_id,))
 return {"deleted":True}
@router.patch("/projects/{project_id}/tracks/{code}")
def update_track(project_id:str,code:str,patch:dict,request:Request):
 owner=_ctx(project_id,request);allowed={"locked","visible","muted","volume","label"}
 if code not in {x[0] for x in TRACKS}:raise HTTPException(404,"Unknown timeline track code.")
 if set(patch)-allowed or not patch:raise HTTPException(422,"Invalid track update.")
 if "volume" in patch and not 0<=float(patch["volume"])<=4:raise HTTPException(422,"Track volume out of range.")
 with _connect() as c:
  _ensure_project_tracks(c,project_id,owner);_snapshot(c,project_id,owner,"track_update")
  cols=[];args=[]
  for k,v in patch.items():cols.append(k+"=?");args.append(int(v) if k in {"locked","visible","muted"} else v)
  args.extend([project_id,owner,code]);cur=c.execute("UPDATE timeline_tracks SET "+",".join(cols)+" WHERE project_id=? AND owner_username=? AND code=?",args)
  if not cur.rowcount:raise HTTPException(404,"Track not found.")
 return {"saved":True}
def _restore(project_id,request,direction):
 owner=_ctx(project_id,request)
 with _connect() as c:
  current=_state(c,project_id,owner);rows=c.execute("SELECT * FROM timeline_history WHERE project_id=? AND owner_username=? ORDER BY id DESC LIMIT 1",(project_id,owner)).fetchone()
  if not rows:raise HTTPException(409,"No history available.")
  _snapshot(c,project_id,owner,direction+"_inverse");snap=json.loads(rows["snapshot_json"]);_load(c,project_id,owner,snap)
 return {"restored":True,"direction":direction}
@router.post("/projects/{project_id}/undo")
def undo(project_id:str,request:Request):return _restore(project_id,request,"undo")
@router.post("/projects/{project_id}/redo")
def redo(project_id:str,request:Request):return _restore(project_id,request,"redo")
def compile_audio_duck_filter(narration_index:int=0,bgm_index:int=1,duck_db:float=-18.0):
 gain=10**(duck_db/20)
 return f"[{bgm_index}:a]volume={gain:.3f}[bgm];[bgm][{narration_index}:a]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[ducked];[{narration_index}:a][ducked]amix=inputs=2:duration=longest:normalize=0[aout]"
def _clip_source_duration(clip):
 source_duration=float(clip["duration_s"])-float(clip.get("trim_out_s",0) or 0)
 if source_duration<=0: raise ValueError("trim_out_s must be shorter than duration_s")
 return source_duration

def _transition_filters(transition, source_duration):
 """Return actual FFmpeg fades; alpha fades reveal the preceding timeline layer."""
 if transition not in TRANSITIONS: raise ValueError("Unsupported transition")
 d=max(0.05,min(1.0,float(source_duration)/2))
 if transition=="cut": return []
 if transition in {"crossfade","dissolve"}: return [f"fade=t=in:st=0:d={d:.4f}:alpha=1"]
 if transition=="wipe": return [f"fade=t=in:st=0:d={d:.4f}:alpha=1:type=wipeleft"]
 if transition=="fade_in": return [f"fade=t=in:st=0:d={d:.4f}"]
 if transition=="fade_out": return [f"fade=t=out:st={max(0,float(source_duration)-d):.4f}:d={d:.4f}"]
 if transition=="fade_black": return [f"fade=t=in:st=0:d={d:.4f}",f"fade=t=out:st={max(0,float(source_duration)-d):.4f}:d={d:.4f}"]
 return []

def _drawtext_escape(value):
 return str(value).replace("\\","\\\\").replace(":","\\:").replace("'","\\'").replace("%","\\%").replace(",","\\,")

@router.post("/projects/{project_id}/render")
def render_timeline(project_id:str,request:Request,aspect:str="16:9",quality:str="720p",
                    title_text:str="",credits_text:str="",watermark_text:str="SINTU AI",
                    watermark_corner:str="bottom_right",watermark_opacity:float=0.75,duck_db:float=-18.0):
 owner=_ctx(project_id,request)
 if aspect not in {"16:9","9:16","1:1"} or quality not in {"720p","1080p"}:raise HTTPException(422,"Unsupported output format.")
 if watermark_corner not in {"top_left","top_right","bottom_left","bottom_right"} or not 0<=watermark_opacity<=1:raise HTTPException(422,"Invalid watermark placement or opacity.")
 if not -48<=duck_db<=0:raise HTTPException(422,"BGM duck level must be between -48 and 0 dB.")
 duck_gain=10**(duck_db/20)
 with _connect() as c: tracks=_state(c,project_id,owner)["tracks"];clips=_state(c,project_id,owner)["clips"]
 track_by_id={t["track_id"]:t for t in tracks}
 active=[x for x in clips if x["track_id"] in track_by_id and track_by_id[x["track_id"]]["visible"] and not track_by_id[x["track_id"]]["muted"]]
 videos=sorted([x for x in active if track_by_id[x["track_id"]]["code"].startswith("V")],key=lambda x:(track_by_id[x["track_id"]]["sort_order"],x["start_s"],x["sort_order"]))
 if not videos:raise HTTPException(409,"At least one visible video-track clip is required.")
 for clip in active:
  asset=Path(clip["asset_path"]).resolve();root=Path(os.getenv("SINTU_DATA_DIR",str(Path(_db()).parent))).resolve()
  if not asset.is_file() or not asset.is_relative_to(root):raise HTTPException(422,"A timeline asset is missing or outside the SINTU data directory.")
 root=Path(os.getenv("SINTU_DATA_DIR",str(Path(_db()).parent))).resolve();outdir=root/"timeline_renders";outdir.mkdir(exist_ok=True)
 output=outdir/(uuid.uuid4().hex+".mp4")
 w,h=(1920,1080) if aspect=="16:9" else (1080,1920) if aspect=="9:16" else (1080,1080)
 if quality=="720p":w,h=tuple(int(v*2/3) for v in (w,h))
 total=max(float(x["start_s"])+_clip_source_duration(x)/float(x["speed"]) for x in videos)
 audio_tracks={t["track_id"]:t for t in tracks if t["code"].startswith("A") and t["visible"] and not t["muted"]}
 audio_clips=[x for x in active if x["track_id"] in audio_tracks]
 cmd=[os.getenv("SINTU_FFMPEG_BIN","ffmpeg"),"-y","-f","lavfi","-i",f"color=c=black:s={w}x{h}:r=30:d={total:.4f}"]
 for x in videos:
  if Path(x["asset_path"]).suffix.lower() in {".jpg",".jpeg",".png",".webp",".bmp"}: cmd += ["-loop","1","-framerate","30"]
  cmd += ["-ss",str(x["trim_in_s"]),"-t",str(_clip_source_duration(x)),"-i",x["asset_path"]]
 video_count=len(videos)
 for x in audio_clips:cmd += ["-ss",str(x["trim_in_s"]),"-t",str(_clip_source_duration(x)),"-i",x["asset_path"]]
 filters=[];base="[0:v]"
 for i,x in enumerate(videos,1):
  code=track_by_id[x["track_id"]]["code"]
  color=json.loads(x["color_json"] or "{}")
  brightness=float(color.get("brightness",0));contrast=float(color.get("contrast",1));saturation=float(color.get("saturation",1));sharpness=float(color.get("sharpness",0))
  vf=f"[{i}:v]trim=duration={_clip_source_duration(x):.4f},setpts=PTS/{x['speed']}+{x['start_s']}/TB,scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"
  if x["flip"]:vf+=",hflip"
  rotation=int(x["rotate"])%360
  if rotation==90:vf+=",transpose=1"
  elif rotation==180:vf+=",hflip,vflip"
  elif rotation==270:vf+=",transpose=2"
  vf+=f",eq=brightness={brightness}:contrast={contrast}:saturation={saturation}"
  if sharpness>0:vf+=f",unsharp=5:5:{min(sharpness,5):.3f}:5:5:0"
  transitions=_transition_filters(x["transition"],_clip_source_duration(x))
  if transitions: vf+=","+",".join(transitions)
  vf+=f",fps=30[vid{i}]"
  filters.append(vf)
  out=f"[mix{i}]";filters.append(f"{base}[vid{i}]overlay=0:0:eof_action=pass:enable='between(t,{x['start_s']},{x['start_s']+_clip_source_duration(x)/x['speed']})'{out}")
  base=out
 subtitle_clips=[x for x in active if track_by_id[x["track_id"]]["code"]=="S1" and Path(x["asset_path"]).suffix.lower()==".srt"]
 for sub_index,sub in enumerate(subtitle_clips):
  subpath=str(Path(sub["asset_path"]).resolve()).replace("\\\\","\\\\\\\\").replace(":","\\\\:").replace("'","\\\\'")
  style=json.loads(sub["color_json"] or "{}")
  font=str(style.get("font","Noto Sans Devanagari")).replace("'","")
  size=max(12,min(120,int(style.get("size",48))))
  outline=max(0,min(8,int(style.get("outline",2))))
  position={"bottom":2,"middle":5,"top":8}.get(style.get("position","bottom"),2)
  color={"white":"&H00FFFFFF","yellow":"&H0000FFFF","gold":"&H0000D7FF","black":"&H00000000"}.get(style.get("color","white"),"&H00FFFFFF")
  filters.append(f"{base}subtitles=filename='{subpath}':force_style='FontName={font},FontSize={size},PrimaryColour={color},Outline={outline},Alignment={position}'[subbed{sub_index}]")
  base=f"[subbed{sub_index}]"
 audio_expected=bool(audio_clips)
 if audio_clips:
  labels=[]
  for j,x in enumerate(audio_clips):
   idx=1+video_count+j;label=f"aud{j}";track=audio_tracks[x["track_id"]]
   delay=max(0,round(x["start_s"]*1000));gain=max(0.0,min(4.0,float(x["volume"])*float(track["volume"])))
   filters.append(f"[{idx}:a]atempo={max(.5,min(2.0,float(x['speed']))):.4f},volume={gain:.4f},adelay={delay}|{delay},aresample=48000[{label}]");labels.append((label,track["code"]))
  narration=next((n for n,(label,code) in enumerate(labels) if code=="A1"),None);bgm=next((n for n,(label,code) in enumerate(labels) if code=="A3"),None)
  if narration is not None and bgm is not None:
   filters.append(f"[aud{narration}]asplit=2[narr][side];[aud{bgm}]volume={duck_gain:.4f}[bgmduck];[bgmduck][side]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=300[ducked];[narr][ducked]amix=inputs=2:duration=longest:normalize=0[aout]")
   remaining=[f"[aud{n}]" for n,(label,code) in enumerate(labels) if n not in {narration,bgm}]
   if remaining:filters.append("[aout]"+"".join(remaining)+f"amix=inputs={len(remaining)+1}:duration=longest:normalize=0[aall]")
   else:filters.append("[aout]anull[aall]")
  else:filters.append("".join(f"[{label}]" for label,code in labels)+f"amix=inputs={len(labels)}:duration=longest:normalize=0[aall]")
 watermark=_drawtext_escape(watermark_text)
 xexpr="24" if watermark_corner.endswith("left") else "w-tw-24"
 yexpr="24" if watermark_corner.startswith("top") else "h-th-24"
 filters.append(f"{base}drawtext=text='{watermark}':fontcolor=white@{watermark_opacity:.3f}:fontsize=24:x={xexpr}:y={yexpr}[vmark]")
 vbase="[vmark]"
 if title_text:
  filters.append(f"{vbase}drawbox=x=0:y=0:w=iw:h=ih:color=black@0.82:t=fill:enable='between(t,0,3)'[titlebg]")
  filters.append(f"[titlebg]drawtext=text='{_drawtext_escape(title_text)}':fontcolor=white:fontsize=48:x=(w-tw)/2:y=(h-th)/2:enable='between(t,0,3)'[vtitle]");vbase="[vtitle]"
 if credits_text:
  filters.append(f"{vbase}drawbox=x=0:y=0:w=iw:h=ih:color=black@0.82:t=fill:enable='gte(t,{max(0,total-4):.3f})'[creditsbg]")
  filters.append(f"[creditsbg]drawtext=text='{_drawtext_escape(credits_text)}':fontcolor=white:fontsize=28:x=(w-tw)/2:y=(h-th)/2:enable='gte(t,{max(0,total-4):.3f})'[vcredits]");vbase="[vcredits]"
 cmd += ["-filter_complex",";".join(filters),"-map",vbase]
 if audio_expected:cmd += ["-map","[aall]","-c:a","aac","-b:a","160k"]
 cmd += ["-t",f"{total:.4f}","-c:v","libx264","-pix_fmt","yuv420p","-movflags","+faststart",str(output)]
 run=subprocess.run(cmd,capture_output=True,text=True,timeout=1800,check=False)
 if run.returncode:raise HTTPException(502,detail="FFmpeg timeline render failed: "+(run.stderr or "")[-1200:])
 result=verify_render(output,expected_duration=total,resolution=(w,h),audio_expected=audio_expected,tolerance_s=2.0)
 if not result["verified"]:
  with _connect() as c:c.execute("INSERT INTO timeline_history(project_id,owner_username,snapshot_json,created_at,action) VALUES(?,?,?,?,?)",(project_id,owner,json.dumps({"render_failure":result}),_now(),"render_failed"))
  raise HTTPException(502,detail={"render_verified":False,"failure_reason":result["failure_reason"]})
 return {"status":"verified","progress":100,"output_path":str(output),"verification":result}
