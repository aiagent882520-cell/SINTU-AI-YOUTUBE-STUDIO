"""Audio acting helpers, timed subtitle export and validated track records."""
from __future__ import annotations
import re,uuid,sqlite3,os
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
 text:str=Field(min_length=1,max_length=5000);language:str=Field(pattern="^(Hindi|English|Gujarati)$")
class SubtitleInput(BaseModel):
 cues:list[dict];font:str=Field(default="Noto Sans Devanagari",max_length=100);size:int=Field(default=48,ge=12,le=120)
 color:str=Field(default="white",pattern="^(white|yellow|gold|black)$");position:str=Field(default="bottom",pattern="^(top|middle|bottom)$")
 outline:int=Field(default=2,ge=0,le=8);audio_duration_s:float=Field(gt=0)
@router.post("/projects/{project_id}/dialogue")
def dialogue(project_id:str,p:DialogueInput,request:Request):
 project=phase2_studio._project(project_id,request);owner=phase2_studio._owner(request)
 # Validate the character belongs to this project's saved casting and selected scene.
 with timeline_studio._connect() as c:
  tables={x["name"] for x in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
  if not {"characters","scene_characters"}<=tables:raise HTTPException(409,"Casting schema is unavailable.")
  char=c.execute("SELECT * FROM characters WHERE character_id=? AND project_id=?",(p.character_id,project_id)).fetchone()
  if not char:raise HTTPException(404,"Character not found in this project.")
  cast=c.execute("SELECT 1 FROM scene_characters WHERE character_id=? AND project_id=? AND scene_id=?",(p.character_id,project_id,p.scene_id)).fetchone()
  if not cast:raise HTTPException(422,"Character is not assigned to this scene's cast list.")
  voice=char["voice_identity"] if "voice_identity" in char.keys() else None
  if not voice:raise HTTPException(422,"Character voice_identity is not configured.")
  voice=voice.get(p.language) if isinstance(voice,dict) else str(voice)
  if not voice:voice=LANG_VOICES[p.language]
 try:
  import edge_tts
 except ImportError:raise HTTPException(503,"Free edge-tts is not installed.") from None
 return {"accepted":False,"message":"Dialogue voice identity validated; use the dedicated edge-tts generation worker to create audio.","voice_identity":voice,"language":p.language,"scene_id":p.scene_id}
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
 stem=uuid.uuid4().hex;(root/(stem+".srt")).write_text(srt,encoding="utf-8");(root/(stem+".vtt")).write_text(vtt,encoding="utf-8")
 return {"srt":srt,"vtt":vtt,"srt_path":str(root/(stem+".srt")),"vtt_path":str(root/(stem+".vtt")),"settings":{"font":p.font,"size":p.size,"color":p.color,"position":p.position,"outline":p.outline},"devanagari_utf8":True}
@router.get("/capabilities")
def audio_capabilities():
 return {"languages":LANG_VOICES,"bgm_default_db":-18,"bgm_linear_gain":round(_duck_gain(-18),6),"sound_effects":sorted(SFX),"subtitle_formats":["srt","vtt"]}
