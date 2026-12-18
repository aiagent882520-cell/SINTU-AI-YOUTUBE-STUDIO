#!/usr/bin/env python3
"""Run the real Phase 1 -> Phase 2 Auto Film pipeline locally, without publishing."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env", override=False)

from app import phase1_studio, phase2_studio


def _fail(message: str, report: dict) -> int:
    report["status"] = "FAIL"
    report["failure"] = message
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--topic", default="भारत के 5 सबसे रहस्यमय प्राचीन मंदिर")
    parser.add_argument("--visual-style", choices=("2d", "3d"), default="2d")
    args = parser.parse_args()

    report = {
        "topic": args.topic,
        "mode": "local Phase 1 -> Phase 2 Auto Film; no YouTube upload or publishing",
        "zero_cost_mode": os.getenv("SINTU_ZERO_COST_MODE", "true").strip().lower() in {"1", "true", "yes", "on"},
    }
    if not report["zero_cost_mode"]:
        return _fail("SINTU_ZERO_COST_MODE must be true; paid provider fallback is not allowed.", report)
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        return _fail("ffmpeg and ffprobe must both be installed in Termux.", report)

    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return _fail("edge-tts is not installed in the SINTU Python environment.", report)

    owner = "sintu-local-e2e"
    fake_request = SimpleNamespace(state=SimpleNamespace(user={"username": owner}))
    job_id = uuid.uuid4().hex
    payload = phase2_studio.AutoFilmRequest(
        topic=args.topic,
        language="hindi",
        tone="documentary",
        provider="auto",
        visual_style=args.visual_style,
        voice="pratham",
        rate="+0%",
        aspect="landscape",
    )
    with phase2_studio._RENDER_JOBS_LOCK:
        phase2_studio._RENDER_JOBS[job_id] = {
            "job_id": job_id, "project_id": None, "owner": owner,
            "status": "queued", "progress": 0, "message": "Local E2E accepted.",
        }

    try:
        phase2_studio._run_auto_film_job(job_id, payload, owner)
        job = phase2_studio._RENDER_JOBS.get(job_id) or {}
        report["auto_film_job"] = {
            "status": job.get("status"),
            "progress": job.get("progress"),
            "message": job.get("message"),
        }
        if job.get("status") != "completed":
            return _fail(str(job.get("error") or job.get("message") or "Auto Film job did not complete."), report)

        result = job["result"]
        project_id = result["project_id"]
        project = phase1_studio.get_project(project_id, fake_request)
        output = project["output"]
        scenes = output.get("scenes") or []
        research = output.get("research") or {}
        sources = research.get("sources") or []
        if len(scenes) != 12:
            return _fail(f"Phase 1 returned {len(scenes)} scenes; exactly 12 are required.", report)
        if not output.get("research_performed_before_script", True) or len(sources) < 5:
            return _fail("Phase 1 did not retain at least five live research sources.", report)
        if "official_heritage_sources_fetched" not in str(research.get("research_status", "")):
            return _fail("Research did not use the live official heritage-source preset.", report)

        prompts = []
        for index, scene in enumerate(scenes, 1):
            prompt = str(scene.get("image_prompt") or scene.get("visual_prompt") or "").strip()
            if not prompt or re.search(r"[\u0900-\u097F]", prompt):
                return _fail(f"Scene {index} is missing an English-only image prompt.", report)
            prompts.append(prompt)
        if len(prompts) != 12:
            return _fail("Twelve English image prompts were not retained.", report)

        auto = result["auto_produce"]
        images = auto.get("images") or []
        audio = auto.get("audio") or []
        if len(images) != 12 or len(audio) != 12 or not auto.get("subtitle", {}).get("asset_id"):
            return _fail("Phase 2 must create 12 images, 12 voice tracks and one SRT subtitle asset.", report)
        if any(item.get("voice_alias") != "Pratham" or item.get("provider") != "Microsoft Edge TTS online" for item in audio):
            return _fail("Every scene must use Pratham through Microsoft Edge TTS.", report)
        if any(item.get("source") not in {"cloudflare_workers_ai_flux_schnell", "wikimedia"} for item in images):
            return _fail("A scene used an unapproved procedural/unknown image fallback.", report)
        for item in images:
            if item.get("source") == "wikimedia":
                provenance = item.get("license_provenance") or {}
                if not all(provenance.get(k) for k in ("license", "source_url", "file_url")):
                    return _fail(f"Wikimedia image scene {item.get('scene')} lacks license provenance.", report)

        with phase2_studio._connect() as conn:
            rows = conn.execute(
                "SELECT asset_type,scene_number,path,metadata_json FROM phase2_assets "
                "WHERE project_id=? AND owner_username=? ORDER BY asset_type,scene_number",
                (project_id, owner),
            ).fetchall()
        video_rows = [row for row in rows if row["asset_type"] == "video"]
        subtitle_rows = [row for row in rows if row["asset_type"] == "subtitle"]
        if len(video_rows) != 1 or len(subtitle_rows) != 1:
            return _fail("Expected exactly one final MP4 and one SRT asset in the project database.", report)

        srt_path = Path(subtitle_rows[0]["path"])
        if not srt_path.is_file():
            return _fail("SRT asset path is missing on disk.", report)
        srt_text = srt_path.read_text(encoding="utf-8")
        if "-->" not in srt_text or not re.search(r"[\u0900-\u097F]", srt_text):
            return _fail("SRT is missing timestamps or Devanagari subtitle text.", report)

        video_path = Path(video_rows[0]["path"])
        if not video_path.is_file() or video_path.stat().st_size <= 1024:
            return _fail("Final MP4 is missing or too small.", report)
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "stream=codec_type,codec_name,width,height,pix_fmt,sample_rate,channels",
                "-show_entries", "format=duration,size,format_name",
                "-of", "json", str(video_path),
            ],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if probe.returncode != 0:
            return _fail("ffprobe failed: " + (probe.stderr or "no diagnostic output")[-800:], report)
        info = json.loads(probe.stdout or "{}")
        streams = info.get("streams") or []
        video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
        audio_stream = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
        duration = float((info.get("format") or {}).get("duration") or 0)
        if not video_stream or not audio_stream or duration <= 0:
            return _fail("Final MP4 does not contain valid video + audio streams and duration.", report)
        if video_stream.get("codec_name") != "h264" or video_stream.get("pix_fmt") != "yuv420p":
            return _fail("Final video stream is not H.264 yuv420p.", report)
        if audio_stream.get("codec_name") != "aac" or audio_stream.get("sample_rate") != "48000":
            return _fail("Final audio stream is not AAC at 48 kHz.", report)

        video_metadata = json.loads(video_rows[0]["metadata_json"] or "{}")
        report.update({
            "status": "PASS",
            "phase1": {
                "status": "PASS", "research_status": research.get("research_status"),
                "official_source_count": len(sources),
                "source_publishers": sorted({str(source.get("publisher")) for source in sources}),
                "scene_count": len(scenes), "english_image_prompt_count": len(prompts),
                "visual_style": args.visual_style,
            },
            "phase2": {
                "status": "PASS", "voice": "Pratham / hi-IN-MadhurNeural",
                "voice_provider": "Microsoft Edge TTS online",
                "audio_scene_count": len(audio), "image_scene_count": len(images),
                "image_providers": sorted({str(item.get("provider")) for item in images}),
                "srt_path": str(srt_path), "srt_devanagari": True,
            },
            "render": {
                "status": "PASS", "renderer": "FFmpeg",
                "motion": result["video"].get("motion"),
                "transitions": video_metadata.get("transitions"),
                "ambience": video_metadata.get("ambience"),
                "ffprobe": info,
                "video_path": str(video_path),
                "file_size_bytes": video_path.stat().st_size,
                "duration_seconds": duration,
            },
            "published": False,
        })
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        return _fail(f"{type(exc).__name__}: {str(exc)[:900]}", report)


if __name__ == "__main__":
    raise SystemExit(main())
