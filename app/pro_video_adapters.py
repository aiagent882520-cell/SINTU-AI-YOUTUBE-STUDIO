"""Gated provider hooks; never expose credentials in results."""
import os, json, urllib.request, urllib.error, urllib.parse
from fastapi import HTTPException
KEYS={"veo":("VEO_API_KEY","GEMINI_API_KEY"),"kling":("KLING_API_KEY",),"runway":("RUNWAY_API_KEY",),"heygen":("HEYGEN_API_KEY",),"did":("DID_API_KEY",)}
def key(p):
    return next((os.getenv(k,"").strip() for k in KEYS.get(p,()) if os.getenv(k,"").strip()),"")
def ensure_paid_execution_allowed(provider_id, settings):
    if provider_id not in KEYS: raise HTTPException(400,"Unknown provider")
    if not key(provider_id): raise HTTPException(403,"API key missing / API key nahi hai")
    if not settings.get("allow_paid_upgrades") or settings.get("global_locked",True) or settings.get("zero_cost_mode",True):
        raise HTTPException(403,"Owner approval required / Paid mode locked")
class Adapter:
    provider_id=""
    def __init__(self,settings=None,timeout=30):
        self.settings=settings or {}; self.timeout=min(max(timeout,1),120)
    def guard(self):
        ensure_paid_execution_allowed(self.provider_id,self.settings)
    def request(self,method,url,body=None,headers=None):
        self.guard()
        req=urllib.request.Request(url,data=json.dumps(body).encode() if body is not None else None,headers={"Content-Type":"application/json",**(headers or {})},method=method)
        try:
            with urllib.request.urlopen(req,timeout=self.timeout) as res: return json.loads(res.read(2000000))
        except urllib.error.HTTPError as e: raise HTTPException(502,f"{self.provider_id}: HTTP {e.code}") from None
        except (OSError,ValueError): raise HTTPException(502,f"{self.provider_id}: request failed or timed out") from None
    def result(self,job):
        if not job: raise HTTPException(502,f"{self.provider_id}: missing job ID")
        return {"provider_id":self.provider_id,"status":"submitted","job_id":job}
    def submit(self,prompt,image_url=None):
        self.guard()
        raise HTTPException(501,f"{self.provider_id}: provider-specific configuration required")
    def poll(self,job):
        self.guard()
        raise HTTPException(501,f"{self.provider_id}: polling not implemented")
    def status(self,state):
        s=str(state).lower()
        return {"provider_id":self.provider_id,"status":"completed" if s in ("completed","succeeded","success","done") else "failed" if s in ("failed","error","cancelled") else "processing"}
class VeoAdapter(Adapter):
    provider_id="veo"
    def submit(self,prompt,image_url=None):
        self.guard()
        if image_url: raise HTTPException(422,"Veo image bytes required; URL input unsupported")
        d=self.request("POST","https://generativelanguage.googleapis.com/v1beta/models/veo-3.1-generate-preview:predictLongRunning",{"instances":[{"prompt":prompt}],"parameters":{"aspectRatio":"16:9"}},{"x-goog-api-key":key(self.provider_id)})
        return self.result(d.get("name"))
    def poll(self,job):
        self.guard()
        if not job.startswith("models/") or ".." in job: raise HTTPException(400,"Invalid operation")
        d=self.request("GET","https://generativelanguage.googleapis.com/v1beta/"+urllib.parse.quote(job,safe="/"),headers={"x-goog-api-key":key(self.provider_id)})
        return self.status("failed" if d.get("error") else "completed" if d.get("done") else "processing")
class KlingAdapter(Adapter): provider_id="kling"
class HeyGenAdapter(Adapter): provider_id="heygen"
class DIDAdapter(Adapter): provider_id="did"
class RunwayAdapter(Adapter):
    provider_id="runway"
    def submit(self,prompt,image_url=None):
        self.guard()
        if not image_url: raise HTTPException(422,"Runway requires provider-accessible image URL")
        d=self.request("POST","https://api.dev.runwayml.com/v1/image_to_video",{"model":"gen4_turbo","promptText":prompt,"promptImage":image_url,"ratio":"1280:720","duration":5},{"Authorization":"Bearer "+key(self.provider_id),"X-Runway-Version":"2024-11-06"})
        return self.result(d.get("id"))
    def poll(self,job):
        self.guard()
        d=self.request("GET","https://api.dev.runwayml.com/v1/tasks/"+urllib.parse.quote(job,safe=""),headers={"Authorization":"Bearer "+key(self.provider_id),"X-Runway-Version":"2024-11-06"})
        return self.status(d.get("status"))
class ComfyUIWanAdapter(Adapter):
    provider_id="comfyui_wan"
    def guard(self): pass
    def submit_image(self, prompt, path):
        import uuid
        from pathlib import Path
        from .comfyui_client import _base_url, ComfyUIUnavailable
        try:
            base = _base_url()
        except ComfyUIUnavailable:
            raise HTTPException(503, "Invalid self-hosted ComfyUI URL") from None
        if not os.getenv("SINTU_I2V_WORKFLOW"):
            raise HTTPException(503, "Self-hosted ComfyUI and API workflow required")
        boundary = "sintu" + uuid.uuid4().hex
        path = Path(path)
        name = uuid.uuid4().hex + path.suffix.lower()
        body = (("--" + boundary + "\r\nContent-Disposition: form-data; name=\"image\"; filename=\"" + name + "\"\r\nContent-Type: application/octet-stream\r\n\r\n").encode()
                + path.read_bytes() + ("\r\n--" + boundary + "--\r\n").encode())
        req = urllib.request.Request(base + "/upload/image", data=body,
            headers={"Content-Type": "multipart/form-data; boundary=" + boundary}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                uploaded = json.loads(response.read(2000000))
            filename = uploaded["name"]
            folder = uploaded.get("subfolder", "")
            if not isinstance(filename, str) or not filename or ".." in filename or "/" in filename or ".." in folder:
                raise ValueError("Invalid upload response")
        except (OSError, ValueError, KeyError):
            raise HTTPException(502, "ComfyUI image upload failed") from None
        return self.submit(prompt, (folder + "/" if folder else "") + filename)

    def video_history(self, job):
        base = os.getenv("COMFYUI_BASE_URL", "").rstrip("/")
        if not base:
            raise HTTPException(503, "ComfyUI URL missing")
        history = self.request("GET", base + "/history/" + urllib.parse.quote(job, safe="")).get(job, {})
        state = history.get("status", {})
        if state.get("status_str") == "error":
            return {"provider_id": self.provider_id, "status": "failed", "message": "ComfyUI workflow failed"}
        if not state.get("completed"):
            return {"provider_id": self.provider_id, "status": "processing"}
        for output in history.get("outputs", {}).values():
            for item in output.get("videos", []) + output.get("gifs", []):
                if item.get("filename", "").lower().endswith(".mp4"):
                    return {"provider_id": self.provider_id, "status": "completed",
                            "filename": item["filename"], "subfolder": item.get("subfolder", ""),
                            "type": item.get("type", "output")}
        return {"provider_id": self.provider_id, "status": "failed", "message": "Workflow produced no MP4"}

    def video_bytes(self, result):
        base = os.getenv("COMFYUI_BASE_URL", "").rstrip("/")
        query = urllib.parse.urlencode({k: result[k] for k in ("filename", "subfolder", "type")})
        try:
            with urllib.request.urlopen(base + "/view?" + query, timeout=self.timeout) as response:
                data = response.read(100 * 1024 * 1024 + 1)
            if len(data) > 100 * 1024 * 1024:
                raise ValueError("Video too large")
            return data
        except (OSError, ValueError):
            raise HTTPException(502, "ComfyUI video retrieval failed") from None

    def submit(self,prompt,image_url=None):
        from .comfyui_client import _base_url, ComfyUIUnavailable, _load_api_workflow
        try: base=_base_url()
        except ComfyUIUnavailable: raise HTTPException(503,"Invalid self-hosted ComfyUI URL") from None
        path=os.getenv("SINTU_I2V_WORKFLOW","")
        if not base or not path or not image_url: raise HTTPException(503,"ComfyUI URL, API workflow and server image filename required")
        try:
            data, valid, reason = _load_api_workflow("SINTU_I2V_WORKFLOW", ("{{PROMPT}}", "{{IMAGE}}"))
            if not valid: raise HTTPException(503, reason or "Invalid I2V workflow")
            def sub(v):
                if isinstance(v,str): return v.replace("{{PROMPT}}",prompt).replace("{{IMAGE}}",image_url)
                if isinstance(v,list): return [sub(x) for x in v]
                if isinstance(v,dict): return {k:sub(x) for k,x in v.items()}
                return v
            data=sub(data)
        except (OSError,ValueError): raise HTTPException(503,"Invalid workflow") from None
        return self.result(self.request("POST",base+"/prompt",{"prompt":data}).get("prompt_id"))
    def poll(self,job):
        base=os.getenv("COMFYUI_BASE_URL","").rstrip("/")
        if not base: raise HTTPException(503,"ComfyUI URL missing")
        d=self.request("GET",base+"/history/"+urllib.parse.quote(job,safe="")).get(job,{})
        s=d.get("status",{})
        return self.status("failed" if s.get("status_str")=="error" else "completed" if s.get("completed") else "processing")
ADAPTERS={"veo":VeoAdapter,"kling":KlingAdapter,"runway":RunwayAdapter,"heygen":HeyGenAdapter,"did":DIDAdapter,"comfyui_wan":ComfyUIWanAdapter}
def adapter_for(provider,settings):
    if provider not in ADAPTERS: raise HTTPException(400,"Unknown provider")
    return ADAPTERS[provider](settings)
