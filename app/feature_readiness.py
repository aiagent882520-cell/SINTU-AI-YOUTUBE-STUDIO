"""Evidence-based SINTU feature readiness inventory.

Source presence is not proof that a provider, device workflow, or feature works.
"""
from __future__ import annotations
import os
from pathlib import Path
from typing import Mapping

FEATURES: tuple[dict, ...] = (
    {"id":"master_ai_brain","name":"ChatGPT/OpenAI Master AI Brain","files":("app/ai_brain.py",),"env":("OPENAI_API_KEY",)},
    {"id":"ai_agents","name":"AI Agent System","files":("app/agent_orchestrator.py","app/agents.py")},
    {"id":"task_planning","name":"Automatic Task Planning","files":("app/agent_orchestrator.py",)},
    {"id":"research_factcheck","name":"Automatic Research and Fact Checking","files":("app/documentary_research.py","app/research_evidence_store.py")},
    {"id":"script_scene_planning","name":"Automatic Script and Scene Planning","files":("app/ai_brain.py","app/agent_orchestrator.py")},
    {"id":"image_generation","name":"AI Image Generation","files":("app/image_generator.py","app/comfyui_client.py")},
    {"id":"video_generation","name":"AI Video Generation","files":("app/video_generator.py","app/comfyui_client.py")},
    {"id":"video_rendering","name":"Video Editing and Rendering","files":("app/video_renderer.py",)},
    {"id":"voice_generation","name":"Voice Director and TTS","files":("app/voice_generator.py","app/voice_director.py")},
    {"id":"youtube_upload","name":"YouTube OAuth and Upload","files":("app/youtube_upload.py","app/youtube_oauth.py")},
    {"id":"earnings","name":"Earning System and Financial Ledger","files":("app/earning_system.py",)},
    {"id":"analytics","name":"YouTube and Business Analytics","files":("app/youtube_analytics.py",)},
    {"id":"role_access","name":"Owner/Admin/User Access Control","files":("app/access_control.py","app/management_hierarchy.py")},
    {"id":"security_backup","name":"Security, Backup and Restore","files":("app/security.py","app/backup_restore.py")},
    {"id":"mobile_pwa","name":"Mobile App and PWA","files":("web/manifest.webmanifest","web/service-worker.js")},
    {"id":"termux_automation","name":"Termux Automation and Workers","files":("scripts/start_services.sh","scripts/restart_termux_workers.sh")},
    {"id":"ci_tests","name":"Automated Tests and CI","files":(".github/workflows","tests")},
)

def build_readiness_report(root: str | Path, env: Mapping[str, str] | None = None) -> dict:
    """Report source/configuration presence without claiming runtime completion."""
    base = Path(root).expanduser().resolve()
    environment = os.environ if env is None else env
    rows = []
    for feature in FEATURES:
        missing = [p for p in feature["files"] if not (base / p).exists()]
        missing_env = [key for key in feature.get("env", ()) if not environment.get(key)]
        source_present = not missing
        config_present = not missing_env
        status = ("source_missing" if not source_present else
                  "configuration_missing" if not config_present else
                  "source_and_configuration_present")
        rows.append({
            "id":feature["id"],"name":feature["name"],"status":status,
            "source_present":source_present,"missing_paths":missing,
            "missing_environment":missing_env,"runtime_verified":False,
            "device_verified":False,"completion_claim_allowed":False,
            "evidence_required":[
                "targeted automated tests pass",
                "real provider or local engine execution succeeds",
                "output is validated and provenance is recorded",
                "Android/Termux verification where applicable",
            ],
        })
    return {
        "schema_version":1,"repository_root":str(base),"feature_count":len(rows),
        "runtime_verified_count":0,"device_verified_count":0,
        "completion_percentage":None,
        "completion_note":"Not calculated: source presence is not feature completion.",
        "features":rows,
    }
