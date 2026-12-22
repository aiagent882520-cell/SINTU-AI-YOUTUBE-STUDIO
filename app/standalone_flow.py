"""Standalone project-scoped scene briefs and timeline asset attachment."""
import json, uuid, io
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from . import phase2_studio as p, timeline_studio as t
router = APIRouter(prefix="/api/studio-flow", tags=["Standalone Studio"])

class Scene(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    prompt: str = Field(min_length=1, max_length=4000)
    duration: float = Field(default=4, gt=0, le=120)
    aspect: str = Field(default="16:9", pattern=r"^(16:9|9:16|1:1)$")
    motion: str = Field(default="", max_length=2000)
    start_frame: str = Field(default="", max_length=2000)
    end_frame: str = Field(default="", max_length=2000)
    camera: str = Field(default="", max_length=2000)

class Attach(BaseModel):
    asset_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    track_code: str = Field(default="V1", pattern=r"^(V1|V2|V3|V4|A1|A2|A3|A4|S1)$")
    start_s: float = Field(default=0, ge=0, le=86400)
    duration_s: float = Field(default=4, gt=0, le=120)
    scene_id: str | None = None

@router.get("/projects/{pid}/scenes")
def scenes(pid:str, request:Request):
    p._project(pid,request); p.ensure_schema()
    with p._connect() as c:
        r=c.execute("SELECT workspace_json FROM phase2_flow_workspace WHERE project_id=? AND owner_username=?",(pid,p._owner(request))).fetchone()
    return {"scenes":json.loads(r[0]).get("standalone_scenes",[]) if r else []}

def save(pid, req, scene=None, remove=None):
    p._project(pid,req); p.ensure_schema(); owner=p._owner(req)
    with p._connect() as c:
        c.execute("BEGIN IMMEDIATE")
        r=c.execute("SELECT workspace_json FROM phase2_flow_workspace WHERE project_id=? AND owner_username=?",(pid,owner)).fetchone()
        w=json.loads(r[0]) if r else {}
        items=w.get("standalone_scenes",[])
        if not isinstance(items,list): raise HTTPException(409,"Invalid saved scenes")
        if remove:
            if not any(x["id"]==remove for x in items): raise HTTPException(404,"Scene not found")
            items=[x for x in items if x["id"]!=remove]
        if scene:
            item=scene.model_dump() if hasattr(scene,"model_dump") else scene.dict()
            items=[item if x["id"]==item["id"] else x for x in items] if any(x["id"]==item["id"] for x in items) else items+[item]
        if len(items)>80: raise HTTPException(422,"Maximum 80 scenes")
        w["standalone_scenes"]=items
        encoded=json.dumps(w,ensure_ascii=False)
        if len(encoded.encode())>2000000: raise HTTPException(413,"Workspace too large")
        c.execute("INSERT INTO phase2_flow_workspace(project_id,owner_username,workspace_json,updated_at) VALUES(?,?,?,?) ON CONFLICT(project_id,owner_username) DO UPDATE SET workspace_json=excluded.workspace_json,updated_at=excluded.updated_at",(pid,owner,encoded,p._now()))
    return {"saved":True,"scenes":items}

@router.post("/projects/{pid}/scenes")
def save_scene(pid:str,payload:Scene,request:Request):
    return save(pid,request,scene=payload)

@router.delete("/projects/{pid}/scenes/{sid}")
def delete_scene(pid:str,sid:str,request:Request):
    return save(pid,request,remove=sid)

@router.post("/projects/{pid}/image")
async def image(pid:str,request:Request):
    p._project(pid,request); p.ensure_schema()
    mime=request.headers.get("content-type","").split(";")[0]
    ext={"image/jpeg":".jpg","image/png":".png","image/webp":".webp"}.get(mime)
    if not ext: raise HTTPException(415,"Use JPG, PNG or WEBP")
    raw=bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw)>15*1024*1024: raise HTTPException(413,"Image exceeds 15 MB")
    try:
        from PIL import Image
        im=Image.open(io.BytesIO(raw))
        if im.format not in ("JPEG","PNG","WEBP"): raise ValueError()
        im.verify()
    except Exception: raise HTTPException(415,"Invalid image") from None
    p.image_generator.IMAGE_DIR.mkdir(parents=True,exist_ok=True)
    path=p.image_generator.IMAGE_DIR/(uuid.uuid4().hex+ext)
    path.write_bytes(raw)
    aid=p._save_asset(p._owner(request),pid,0,"image",path,{"provider":"User upload"})
    return {"asset_id":aid,"url":"/api/phase2/assets/"+aid}

class CharacterReferenceInput(BaseModel):
    character_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    reference_id: str = Field(pattern=r"^[a-f0-9]{32}$")


@router.post("/projects/{pid}/character-reference")
def attach_character_reference(pid: str, payload: CharacterReferenceInput, request: Request):
    """Import an authorized saved character reference by its persistent ID."""
    from pathlib import Path
    from . import studio_casting as casting

    p._project(pid, request)
    casting.ensure_schema()
    with casting._connect() as conn:
        character = conn.execute(
            "SELECT project_id FROM characters WHERE character_id=?",
            (payload.character_id,),
        ).fetchone()
        reference = conn.execute(
            "SELECT asset_path,view_type FROM character_references WHERE character_id=? AND ref_id=?",
            (payload.character_id, payload.reference_id),
        ).fetchone()
    if not character or character["project_id"] != pid or not reference:
        raise HTTPException(404, "Saved character reference not found in this project")
    data_root = Path(casting._db_path()).parent.resolve()
    source = Path(reference["asset_path"]).resolve()
    allowed_root = (data_root / "studio_assets").resolve()
    if not source.is_relative_to(allowed_root) or source.is_symlink() or not source.is_file():
        raise HTTPException(404, "Saved reference file is unavailable")
    raw = source.read_bytes()
    from .avatar_studio import validate_photo
    mime = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
    }.get(source.suffix.lower())
    if not mime:
        raise HTTPException(415, "Saved reference is not a supported image")
    validate_photo(raw, mime)
    p.image_generator.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    destination = p.image_generator.IMAGE_DIR / (uuid.uuid4().hex + source.suffix.lower())
    with destination.open("xb") as output:
        output.write(raw)
    try:
        asset_id = p._save_asset(
            p._owner(request), pid, 0, "image", destination,
            {
                "provider": "Saved character reference",
                "character_id": payload.character_id,
                "source_reference_id": payload.reference_id,
                "reference_view": reference["view_type"],
            },
        )
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return {
        "asset_id": asset_id,
        "url": "/api/phase2/assets/" + asset_id,
        "source_reference_id": payload.reference_id,
        "character_id": payload.character_id,
    }


@router.post("/projects/{pid}/attach")
def attach(pid:str,payload:Attach,request:Request):
    p._project(pid,request); p.ensure_schema()
    with p._connect() as c:
        row=c.execute("SELECT path,asset_type FROM phase2_assets WHERE id=? AND project_id=? AND owner_username=?",(payload.asset_id,pid,p._owner(request))).fetchone()
    if not row: raise HTTPException(404,"Asset not found")
    kind=row["asset_type"]; track=payload.track_code
    if not ((kind in ("image","video") and track.startswith("V")) or (kind in ("audio","custom_audio") and track.startswith("A")) or (kind=="subtitle" and track=="S1")):
        raise HTTPException(422,"Asset type does not match track")
    return t.create_clip(pid,t.ClipInput(track_code=track,asset_path=row["path"],scene_id=payload.scene_id,start_s=payload.start_s,duration_s=payload.duration_s),request)

@router.post("/projects/{pid}/export")
def export(pid:str,request:Request,aspect:str="16:9",quality:str="720p"):
    from fastapi.responses import FileResponse
    result=t.render_timeline(pid,request,aspect=aspect,quality=quality)
    if result.get("status")!="verified": raise HTTPException(502,"Render verification failed")
    return FileResponse(result["output_path"],media_type="video/mp4",filename="sintu-studio-"+pid+".mp4")

from . import pro_video_adapters as pro, studio_plan
class ProVideoInput(BaseModel):
    provider_id: str
    prompt: str = Field(min_length=1,max_length=4000)
    image_url: str | None = None
def _provider(provider_id,request):
    if not getattr(request.state,"user",None): raise HTTPException(401,"Login required")
    if provider_id not in ("veo","kling","runway","comfyui_wan"): raise HTTPException(400,"Unsupported video provider")
    return pro.adapter_for(provider_id,studio_plan.settings())
@router.post("/generate")
def generate(payload:ProVideoInput,request:Request):
    return _provider(payload.provider_id,request).submit(payload.prompt,payload.image_url)
@router.get("/provider-jobs/{provider_id}/{job_id:path}")
def provider_job(provider_id:str,job_id:str,request:Request):
    return _provider(provider_id,request).poll(job_id)

@router.post("/projects/{pid}/media")
async def upload_media(pid: str, request: Request):
    """Store a validated user clip or narration in the project, never a paid call."""
    import subprocess
    from pathlib import Path
    p._project(pid, request)
    mime = request.headers.get("content-type", "").split(";")[0]
    types = {"video/mp4": ("video", ".mp4"), "audio/mpeg": ("audio", ".mp3"),
             "audio/wav": ("audio", ".wav"), "audio/x-wav": ("audio", ".wav"),
             "audio/mp4": ("audio", ".m4a"), "audio/x-m4a": ("audio", ".m4a")}
    if mime not in types:
        raise HTTPException(415, "Unsupported media type")
    kind, ext = types[mime]
    if kind == "audio" and request.headers.get("x-voice-consent") != "true":
        raise HTTPException(422, "Explicit voice permission required / आवाज की अनुमति जरूरी है।")
    limit = 50 * 1024 * 1024 if kind == "video" else 15 * 1024 * 1024
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > limit:
            raise HTTPException(413, "Media too large")
    p.image_generator.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    path = p.image_generator.IMAGE_DIR / (uuid.uuid4().hex + ext)
    try:
        with path.open("xb") as out:
            out.write(raw)
        result = subprocess.run(["ffprobe", "-v", "error", "-show_streams",
                                 "-of", "json", str(path)], capture_output=True,
                                text=True, timeout=20, check=True)
        streams = json.loads(result.stdout).get("streams", [])
        if not any(x.get("codec_type") == kind for x in streams):
            raise ValueError("Missing media stream")
        if kind == "audio" and any(x.get("codec_type") == "video" for x in streams):
            raise ValueError("Unexpected video stream")
        aid = p._save_asset(p._owner(request), pid, 0, kind, path, {"provider": "User upload"})
    except (OSError, ValueError, subprocess.SubprocessError):
        path.unlink(missing_ok=True)
        raise HTTPException(415, "Invalid media or ffprobe unavailable") from None
    return {"asset_id": aid, "url": "/api/phase2/assets/" + aid}
