"""Fail-closed FFprobe and decode verification for final MP4 exports."""
from __future__ import annotations
import json, subprocess, shutil
from pathlib import Path

def verify_render(path,expected_duration=None,resolution=None,audio_expected=True,tolerance_s=1.5):
 p=Path(path);errors=[]
 if p.is_symlink() or not p.is_file():return {"verified":False,"failure_reason":"MP4 missing or unsafe path.","exists":False}
 if p.stat().st_size<=0:return {"verified":False,"failure_reason":"MP4 file is empty.","exists":True,"size_bytes":0}
 ffprobe=shutil.which("ffprobe")
 ffmpeg=shutil.which("ffmpeg")
 if not ffprobe or not ffmpeg:return {"verified":False,"failure_reason":"FFprobe or FFmpeg executable unavailable.","exists":True}
 probe=subprocess.run([ffprobe,"-v","error","-show_streams","-show_format","-of","json",str(p)],capture_output=True,text=True,timeout=60,check=False)
 if probe.returncode: return {"verified":False,"failure_reason":"FFprobe rejected file: "+(probe.stderr or probe.stdout)[-1000:],"exists":True}
 try:data=json.loads(probe.stdout)
 except Exception:return {"verified":False,"failure_reason":"FFprobe returned invalid JSON.","exists":True}
 format_data=data.get("format") or {};format_name=str(format_data.get("format_name") or "")
 if "mp4" not in format_name:errors.append("Container is not MP4: "+(format_name or "unknown"))
 streams=data.get("streams",[]);video=next((x for x in streams if x.get("codec_type")=="video"),None);audio=next((x for x in streams if x.get("codec_type")=="audio"),None)
 if not video:errors.append("Valid video stream missing.")
 elif video.get("codec_name")!="h264":errors.append("Video codec must be h264; found "+str(video.get("codec_name")))
 if audio_expected and not audio:errors.append("Expected audio stream missing.")
 if audio_expected and audio and audio.get("codec_name")!="aac":errors.append("Audio codec must be aac; found "+str(audio.get("codec_name")))
 duration=float(format_data.get("duration") or 0)
 if duration<=0:errors.append("Invalid duration.")
 if expected_duration is not None and abs(duration-float(expected_duration))>tolerance_s:errors.append(f"Duration mismatch: expected {expected_duration:.3f}s, got {duration:.3f}s.")
 if resolution and video and (int(video.get("width",0)),int(video.get("height",0)))!=tuple(resolution):errors.append(f"Resolution mismatch: expected {resolution}, got {(video.get('width'),video.get('height'))}.")
 decode=subprocess.run([ffmpeg,"-v","error","-i",str(p),"-f","null","-"],capture_output=True,text=True,timeout=600,check=False)
 if decode.returncode:errors.append("Decode check failed: "+(decode.stderr or decode.stdout)[-1000:])
 return {"verified":not errors,"failure_reason":"; ".join(errors) if errors else None,"exists":True,"size_bytes":p.stat().st_size,"duration_s":duration,"video_codec":video.get("codec_name") if video else None,"audio_codec":audio.get("codec_name") if audio else None,"resolution":[video.get("width"),video.get("height")] if video else None,"decode_ok":decode.returncode==0}
