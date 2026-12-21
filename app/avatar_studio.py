"""Avatar jobs: honest phone visual mode and optional owner-configured GPU adapter."""
import base64, io, json, os, re, subprocess, tempfile, uuid, urllib.request
from pathlib import Path
from fastapi import APIRouter, Request, UploadFile, File, Form, HTTPException
from . import phase1_studio as p1, phase2_studio as p
router=APIRouter(prefix="/api/studio-flow/avatar",tags=["Avatar"])
LABEL="Voice-Visual Avatar (Not Lip-Sync)"
VOICES={"hindi":{"pratham":"hi-IN-MadhurNeural","priyamvada":"hi-IN-SwaraNeural"},
        "english":{"pratham":"en-IN-PrabhatNeural","priyamvada":"en-IN-NeerjaNeural"},
        "gujarati":{"pratham":"gu-IN-NiranjanNeural","priyamvada":"gu-IN-DhwaniNeural"}}

def paid_allowed():
    return os.getenv("ALLOW_PAID_UPGRADES","false").lower()=="true" and os.getenv("SINTU_PAID_OWNER_APPROVED","false").lower()=="true" and os.getenv("SINTU_ZERO_COST_MODE","true").lower()!="true"

def validate_photo(raw, mime):
    from PIL import Image
    if mime not in ("image/jpeg","image/png","image/webp") or not raw or len(raw)>10*1024*1024:
        raise HTTPException(415,"JPG/PNG/WEBP photo up to 10 MB required")
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ("JPEG","PNG","WEBP") or im.width*im.height>16000000 or min(im.size)<64:
                raise ValueError()
            im.verify()
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
    except Exception:
        raise HTTPException(415,"Invalid or oversized photo") from None

def engine_check(engine):
    if engine=="pro":
        if not paid_allowed(): raise HTTPException(403,"Pro API locked: owner approval and paid mode required")
        raise HTTPException(503,"Pro avatar adapter not configured")
    if engine=="gpu":
        if not os.getenv("SINTU_AVATAR_GPU_URL","").strip(): raise HTTPException(503,"Self-hosted GPU avatar server not configured")
    elif engine!="phone": raise HTTPException(422,"Unknown engine")

@router.get("/capabilities")
def capabilities():
    return {"phone":LABEL,"gpu_configured":bool(os.getenv("SINTU_AVATAR_GPU_URL","").strip()),
            "pro_locked":not paid_allowed(),"pro_available":False,"voices":VOICES}

def update(j,**kw):
    with p._RENDER_JOBS_LOCK: p._RENDER_JOBS[j].update(kw)

def run(j,pid,owner,raw,mime,script,language,voice,engine,own_audio=None):
    try:
        update(j,status="running",progress=10,message="Generating voice and subtitles")
        p.VIDEO_DIR.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=p.VIDEO_DIR) as tmp:
            d=Path(tmp); photo=d/("portrait"+{"image/jpeg":".jpg","image/png":".png","image/webp":".webp"}[mime])
            photo.write_bytes(raw)
            audio=d/"voice.mp3"
            if own_audio:
                audio.write_bytes(own_audio)
                bounds=[]
            else:
                _,bounds=p._generate_edge_mp3_with_boundaries(script,VOICES[language][voice],"+0%",audio)
            duration,_=p._audio_duration_seconds(audio)
            srt=p._build_audio_synced_srt([{"text":script,"duration_seconds":duration,"word_boundaries":bounds}])
            (d/"captions.srt").write_text(srt,encoding="utf-8")
            update(j,progress=35,message="Rendering avatar")
            out=p.VIDEO_DIR/("avatar-"+uuid.uuid4().hex+".mp4")
            cmd=["ffmpeg","-hide_banner","-loglevel","error","-y"]
            if engine=="gpu":
                # Configured server must implement this JSON contract and return an MP4.
                url=os.environ["SINTU_AVATAR_GPU_URL"].strip()
                body=json.dumps({"image_base64":base64.b64encode(raw).decode(),"image_mime":mime,
                    "audio_base64":base64.b64encode(audio.read_bytes()).decode(),"engine":os.getenv("SINTU_AVATAR_GPU_ENGINE","sadtalker")}).encode()
                req=urllib.request.Request(url,data=body,headers={"Content-Type":"application/json"})
                with urllib.request.urlopen(req,timeout=600) as response:
                    video=response.read(100*1024*1024+1)
                if len(video)>100*1024*1024 or b"ftyp" not in video[:64]: raise ValueError("GPU adapter must return MP4")
                (d/"gpu.mp4").write_bytes(video)
                cmd+=["-i","gpu.mp4","-i","voice.mp3"]
                vf="[0:v]scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1"
            else:
                cmd+=["-loop","1","-i",photo.name,"-i","voice.mp3"]
                vf="[0:v]scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1"
            vf+=",subtitles=captions.srt:force_style='FontName=Noto Sans,FontSize=22,Outline=2,MarginV=60',drawtext=text='SINTU AI':fontcolor=white:fontsize=24:box=1:boxcolor=black@0.5:x=w-tw-20:y=20[v]"
            if engine=="phone":
                vf+=";[1:a]showwaves=s=640x80:mode=line:rate=25:colors=gold,format=rgba[wave];[v][wave]overlay=40:1050[out]"
                label="[out]"
            else: label="[v]"
            cmd+=["-filter_complex",vf,"-map",label,"-map","1:a","-t",str(duration),"-r","25","-c:v","libx264","-preset","veryfast","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart",str(out)]
            proc=subprocess.run(cmd,cwd=d,capture_output=True,text=True,timeout=900)
            if proc.returncode: raise RuntimeError(proc.stderr[-1200:])
            probe=subprocess.run(["ffprobe","-v","error","-show_streams","-show_format","-of","json",str(out)],capture_output=True,text=True,timeout=30,check=True)
            info=json.loads(probe.stdout); streams=info.get("streams",[])
            if not any(x.get("codec_type")=="video" and x.get("codec_name")=="h264" for x in streams) or not any(x.get("codec_type")=="audio" for x in streams):
                raise RuntimeError("FFprobe verification failed")
            aid=p._save_asset(owner,pid,0,"video",out,{"topic":"Avatar: "+script[:80],"renderer":"FFmpeg avatar","duration_seconds":duration,"engine":engine,"label":LABEL if engine=="phone" else "GPU lip-sync"})
            update(j,status="completed",progress=100,message="Avatar verified and saved",result={"asset_id":aid,"url":"/api/phase2/assets/"+aid,"download_url":"/api/phase2/assets/"+aid+"?download=1","label":LABEL if engine=="phone" else "GPU lip-sync"})
    except Exception as e:
        update(j,status="failed",progress=100,message=str(e)[:1200])

@router.post("/jobs",status_code=202)
async def start(request:Request,photo:UploadFile=File(...),script:str=Form(...),language:str=Form("hindi"),voice:str=Form("pratham"),engine:str=Form("phone"), consent:bool=Form(False), own_voice:UploadFile|None=File(None)):
    if not consent:
        raise HTTPException(422,"Explicit face and voice permission required")
    engine_check(engine)
    own_audio=None
    if own_voice:
        name=own_voice.filename or ""
        if "/" in name or chr(92) in name or ".." in name or Path(name).suffix.lower() not in (".mp3",".wav",".m4a"):
            raise HTTPException(415,"Use a safe MP3, WAV or M4A filename")
        own_audio=await own_voice.read(15*1024*1024+1)
        if not own_audio or len(own_audio)>15*1024*1024:
            raise HTTPException(413,"Voice sample must be 1 byte to 15 MB")
        with tempfile.NamedTemporaryFile(suffix=Path(name).suffix) as tmp:
            tmp.write(own_audio); tmp.flush()
            try:
                probe=subprocess.run(["ffprobe","-v","error","-show_streams","-of","json",tmp.name],capture_output=True,text=True,timeout=20,check=True)
                streams=json.loads(probe.stdout).get("streams",[])
                if not any(x.get("codec_type")=="audio" for x in streams) or any(x.get("codec_type")=="video" for x in streams):
                    raise ValueError()
            except (OSError,ValueError,subprocess.SubprocessError):
                raise HTTPException(415,"Invalid audio sample") from None
    if language not in VOICES or voice not in VOICES[language] or not 1<=len(script.strip())<=4000:
        raise HTTPException(422,"Invalid language, voice or script")
    raw=await photo.read(10*1024*1024+1); validate_photo(raw,photo.content_type)
    project=p1.create_project(p1.ProjectInput(topic="Avatar: "+script[:100],video_format="short",language="english" if language=="english" else "hindi"),request)
    pid=project["id"]; owner=p._owner(request); j=uuid.uuid4().hex
    with p._RENDER_JOBS_LOCK: p._RENDER_JOBS[j]={"owner":owner,"project_id":pid,"status":"queued","progress":0,"message":"Avatar queued"}
    p._RENDER_EXECUTOR.submit(run,j,pid,owner,raw,photo.content_type,script,language,voice,engine,own_audio)
    return {"job_id":j,"status":"queued"}

@router.get("/jobs/{job_id}")
def status(job_id:str,request:Request):
    with p._RENDER_JOBS_LOCK:
        job=p._RENDER_JOBS.get(job_id)
        if not job or job.get("owner")!=p._owner(request): raise HTTPException(404,"Job not found")
        return {k:v for k,v in job.items() if k!="owner"}

from . import pro_video_adapters as pro, studio_plan
from pydantic import BaseModel, Field
class AvatarProviderInput(BaseModel):
    provider_id: str
    prompt: str = Field(min_length=1,max_length=4000)
    image_url: str | None = None
@router.post("/generate")
def generate_provider(payload:AvatarProviderInput,request:Request):
    if not getattr(request.state,"user",None): raise HTTPException(401,"Login required")
    if payload.provider_id not in ("heygen","did"): raise HTTPException(400,"Unsupported avatar provider")
    return pro.adapter_for(payload.provider_id,studio_plan.settings()).submit(payload.prompt,payload.image_url)
