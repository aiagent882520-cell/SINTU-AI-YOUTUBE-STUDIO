"""Audio acting helpers, timed subtitle export and validated track records."""
from __future__ import annotations
import re,uuid,sqlite3,os,json,subprocess,shutil
from pathlib import Path
from fastapi import APIRouter,HTTPException,Request
from pydantic import BaseModel,Field
from . import phase2_studio,timeline_studio
router=APIRouter(prefix="/api/audio-subtitles",tags=["Audio and Subtitle Studio"])
LANG_VOICES={"Hindi":"hi-IN-MadhurNeural","English":"en-US-GuyNeural","Gujarati":"gu-IN-DhwaniNeural"}
SFX={"wind","rain","water","footsteps","vehicle","crowd","engine"}
def _duck_gain(db=-18.0):
 if not -48<=float(db)<=0:raise ValueError("BGM duck level must be -48 to 0 dB.")
 return 10**(float(db)/20)
def _srt_time(seconds):
 ms=max(0,round(float(seconds)*1000));h,ms=divmod(ms,3600000);m,ms=divmod(ms,60000);s,ms=divmod(ms,1000);return f"{h:02}:{m:02}:{s:02},{ms:03}"
def _vtt_time(seconds):return _srt_time(seconds).replace(",",".")
def export_subtitles(cues,fmt="srt"):
 lines=[]
 for i,c in enumerate(cues,1):
  start=float(c["start_s"]);end=float(c["end_s"])
  if start<0 or end<=start:raise ValueError("Subtitle cue timing invalid.")
  stamp=f"{_vtt_time(start)} --> {_vtt_time(end)}" if fmt=="vtt" else f"{_srt_time(start)} --> {_srt_time(end)}"
  lines += ([str(i)] if fmt=="srt" else [])+[stamp,str(c["text"]).replace("-->","→"),""]
 return ("WEBVTT\n\n" if fmt=="vtt" else "")+"\n".join(lines)
class DialogueInput(BaseModel):
 character_id:str=Field(min_length=8,max_length=64);scene_id:str=Field(min_length=1,max_length=100)
 text:str=Field(min_length=1,max_length=5000);language:str=Field(pattern="^(Hindi|English|Gujarati)$");start_s:float=Field(default=0,ge=0)
class SubtitleInput(BaseModel):
 cues:list[dict];font:str=Field(default="Noto Sans Devanagari",max_length=100);size:int=Field(default=48,ge=12,le=120)
 color:str=Field(default="white",pattern="^(white|yellow|gold|black)$");position:str=Field(default="bottom",pattern="^(top|middle|bottom)$")
 outline:int=Field(default=2,ge=0,le=8);audio_duration_s:float=Field(gt=0)
@router.post("/projects/{project_id}/dialogue")
async def dialogue(project_id:str,p:DialogueInput,request:Request):
 phase2_studio._project(project_id,request);owner=phase2_studio._owner(request)
 with timeline_studio._connect() as c:
  char=c.execute("SELECT ch.* FROM characters ch WHERE ch.character_id=? AND ch.project_id=?",(p.character_id,project_id)).fetchone()
  if not char:raise HTTPException(404,"Character not found in this project.")
  cast=c.execute("SELECT 1 FROM scene_characters sc JOIN characters ch ON ch.character_id=sc.character_id WHERE sc.character_id=? AND ch.project_id=? AND sc.scene_id=?",(p.character_id,project_id,p.scene_id)).fetchone()
  if not cast:raise HTTPException(422,"Character is not assigned to this scene's cast list.")
  identity=str(char["voice_identity"] or "").strip()
  if not identity:raise HTTPException(422,"Character voice_identity is not configured.")
  try:identity_data=json.loads(identity)
  except Exception:identity_data=None
  voice=identity_data.get(p.language) if isinstance(identity_data,dict) else identity
  aliases={"pratham":"hi-IN-MadhurNeural","priyamvada":"hi-IN-SwaraNeural"}
  voice=aliases.get(str(voice).lower(),voice)
  locale_prefix={"Hindi":"hi-","English":"en-","Gujarati":"gu-IN-"}[p.language]
  if not voice or not str(voice).startswith(locale_prefix):
   raise HTTPException(422,detail=f"Saved voice_identity must specify a {p.language} Edge Neural voice; selected language does not match this character identity.")
 try:import edge_tts
 except ImportError:raise HTTPException(503,"Free edge-tts is not installed.") from None
 root=Path(os.getenv("SINTU_DATA_DIR",str(Path(phase2_studio._db_path()).parent))).resolve()
 outdir=root/"generated_dialogue";outdir.mkdir(parents=True,exist_ok=True);target=outdir/(uuid.uuid4().hex+".mp3")
 try:
  await edge_tts.Communicate(p.text,str(voice)).save(str(target))
 except Exception as exc:
  target.unlink(missing_ok=True);raise HTTPException(502,detail="edge-tts dialogue generation failed: "+str(exc)[:240]) from None
 ffprobe=shutil.which(os.getenv("SINTU_FFPROBE_BIN","ffprobe")) or shutil.which("ffprobe")
 if not ffprobe:target.unlink(missing_ok=True);raise HTTPException(503,"FFprobe is required to measure generated dialogue duration.")
 probe=subprocess.run([ffprobe,"-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(target)],capture_output=True,text=True,timeout=30,check=False)
 try:duration=float(probe.stdout.strip()) if probe.returncode==0 else 0
 except ValueError:duration=0
 if duration<=0:target.unlink(missing_ok=True);raise HTTPException(502,"Generated dialogue duration could not be verified.")
 with timeline_studio._connect() as c:
  timeline_studio._ensure_project_tracks(c,project_id,owner)
  track=c.execute("SELECT track_id,locked FROM timeline_tracks WHERE project_id=? AND owner_username=? AND code='A2'",(project_id,owner)).fetchone()
  if track["locked"]:raise HTTPException(409,"A2 dialogue track is locked.")
  order=c.execute("SELECT COALESCE(MAX(sort_order),-1)+1 AS n FROM timeline_clips WHERE track_id=?",(track["track_id"],)).fetchone()["n"]
  c.execute("INSERT INTO timeline_clips VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(uuid.uuid4().hex,track["track_id"],project_id,owner,p.scene_id,str(target),p.start_s,duration,0,0,1,"cut",1,"{}",0,0,order))
 return {"generated":True,"path":str(target),"duration_s":duration,"voice_identity":voice,"language":p.language,"track":"A2","scene_id":p.scene_id,"original_text":p.text}
@router.post("/projects/{project_id}/subtitles/export")
def subtitles(project_id:str,p:SubtitleInput,request:Request):
 phase2_studio._project(project_id,request)
 cues=[]
 for cue in p.cues:
  start=float(cue.get("start_s",0));end=float(cue.get("end_s",0))
  if end>p.audio_duration_s+0.05:raise HTTPException(422,"Subtitle timing exceeds actual audio duration.")
  cues.append({"start_s":start,"end_s":end,"text":str(cue.get("text",""))})
 try:srt=export_subtitles(cues,"srt");vtt=export_subtitles(cues,"vtt")
 except (ValueError,TypeError) as e:raise HTTPException(422,str(e)) from None
 root=Path(os.getenv("SINTU_DATA_DIR",str(Path(phase2_studio._db_path()).parent))).resolve()/"subtitles";root.mkdir(parents=True,exist_ok=True)
 stem=uuid.uuid4().hex;srt_path=root/(stem+".srt");vtt_path=root/(stem+".vtt")
 srt_path.write_text(srt,encoding="utf-8");vtt_path.write_text(vtt,encoding="utf-8")
 owner=phase2_studio._owner(request)
 with timeline_studio._connect() as conn:
  timeline_studio._ensure_project_tracks(conn,project_id,owner)
  track=conn.execute("SELECT track_id,locked FROM timeline_tracks WHERE project_id=? AND owner_username=? AND code='S1'",(project_id,owner)).fetchone()
  if track["locked"]:raise HTTPException(409,"S1 subtitle track is locked.")
  order=conn.execute("SELECT COALESCE(MAX(sort_order),-1)+1 AS n FROM timeline_clips WHERE track_id=?",(track["track_id"],)).fetchone()["n"]
  conn.execute("INSERT INTO timeline_clips VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(uuid.uuid4().hex,track["track_id"],project_id,owner,None,str(srt_path),0,p.audio_duration_s,0,0,1,"cut",1,json.dumps({"font":p.font,"size":p.size,"color":p.color,"position":p.position,"outline":p.outline}),0,0,order))
 return {"srt":srt,"vtt":vtt,"srt_path":str(srt_path),"vtt_path":str(vtt_path),"settings":{"font":p.font,"size":p.size,"color":p.color,"position":p.position,"outline":p.outline},"timeline_track":"S1","devanagari_utf8":True}
@router.get("/capabilities")
def audio_capabilities():
 return {"languages":LANG_VOICES,"bgm_default_db":-18,"bgm_linear_gain":round(_duck_gain(-18),6),"sound_effects":sorted(SFX),"subtitle_formats":["srt","vtt"]}
