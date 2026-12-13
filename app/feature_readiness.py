"""Evidence-based, source-aware SINTU feature readiness inventory.

This module deliberately distinguishes repository source presence from working
features. Runtime, provider, output-quality, and physical-device verification
must be supplied by separate test/evidence systems; this inventory never
promotes source presence into a completion claim.
"""
from __future__ import annotations

from pathlib import Path
from typing import Mapping
import os


def _feature(
    feature_id: str,
    name: str,
    area: str,
    files: tuple[str, ...],
    checks: tuple[str, ...],
    *,
    device_required: bool = False,
    owner_approval_required: bool = False,
    external_dependencies: tuple[str, ...] = (),
) -> dict:
    return {
        "id": feature_id,
        "name": name,
        "area": area,
        "files": files,
        "acceptance_checks": checks,
        "device_required": device_required,
        "owner_approval_required": owner_approval_required,
        "external_dependencies": external_dependencies,
    }


# Paths below were checked against the repository tree for this branch.
# This is an implementation inventory, not a claim that the modules work.
FEATURES: tuple[dict, ...] = (
    _feature("master_ai_brain", "Master AI Brain and principal AI council", "ai_orchestration",
             ("app/ai_brain.py", "app/principal_ai_council.py"),
             ("provider selection and local-first fallback", "loopback-only local model endpoints", "real model response with provenance", "timeouts and provider errors")),
    _feature("ai_agents", "AI agent catalog and orchestration", "ai_orchestration",
             ("app/agent_orchestrator.py", "app/agents.py"),
             ("agent input/output contracts", "task failure and retry behavior", "end-to-end delegated task")),
    _feature("knowledge_graph", "Principal knowledge graph", "ai_orchestration",
             ("app/principal_knowledge_graph.py",),
             ("entity and relation persistence", "retrieval correctness", "owner-scoped data isolation")),
    _feature("production_pipeline", "Production factory orchestration and worker", "automation",
             ("app/production_factory_orchestrator.py", "app/production_factory_worker.py"),
             ("full job state transitions", "worker restart recovery", "human approval gate", "bounded local-AI script, storyboard, character-bible and visual-development executors when no specialist is assigned", "Hindi-first script validation requires at least 90 percent Devanagari letters", "independent checker and structured evidence required before preproduction completion", "preproduction briefs never count as generated media")),
    _feature("research_factcheck", "Documentary research and evidence store", "research",
             ("app/documentary_research.py", "app/research_evidence_store.py"),
             ("source URL and retrieval timestamp", "claim-to-source traceability", "unverified claim handling"),
             external_dependencies=("live research provider or configured source adapter",)),
    _feature("documentary_routing", "Documentary planning and routing", "research",
             ("app/documentary_routing.py", "app/documentary_qa.py"),
             ("route and scene plan validation", "quality gate rejects incomplete evidence")),
    _feature("image_generation", "Image generation adapters", "image_video",
             ("app/image_generator.py", "app/comfyui_client.py"),
             ("real local generative-AI inference for every production scene", "image dimensions and file validation", "generation provenance", "local=true and metadata provider/kind/format/dimensions validation", "checkpoint reuse requires matching prompt/reference identity and SHA-256", "15/15 AI-generated scene images for a 15-scene documentary"),
             external_dependencies=("compatible model checkpoint and configured inference backend",)),
    _feature("comfyui_runtime", "ComfyUI workflow and CPU launcher integration", "image_video",
             ("app/comfyui_client.py", "scripts/start_comfyui_cpu.sh", "scripts/setup_comfyui_image.sh"),
             ("ComfyUI health check", "workflow schema validation", "real queued prompt and output retrieval"),
             device_required=True, external_dependencies=("ComfyUI runtime, model weights, and compatible memory capacity",)),
    _feature("image_provenance", "Media provenance and image source tracking", "image_video",
             ("app/media_provenance.py", "app/commons_image_source.py", "app/media_asset_checkpoint.py"),
             ("source attribution", "generated-versus-retrieved labeling", "metadata persistence")),
    _feature("video_generation", "AI video generation adapter", "image_video",
             ("app/video_generator.py", "app/comfyui_client.py"),
             ("real local image-to-video inference conditioned on each generated scene image", "connected LoadImage-to-SVD/Wan conditioning graph validation", "five decoded temporal samples per clip", "require measurable motion in at least two of four consecutive sample intervals", "reject static or single-frame-glitch clips", "15/15 AI motion clips for a 15-scene documentary", "explicit local=true, task=image_to_video, model identity and reference_image_used provenance", "checkpoint reuse requires the same provenance and matching SHA-256", "job polling and cancellation", "output provenance"),
             external_dependencies=("compatible video model/backend; may be hardware intensive",)),
    _feature("video_rendering", "FFmpeg video rendering and process control", "image_video",
             ("app/video_renderer.py", "app/render_process.py"),
             ("MP4 metadata validation", "audio/video synchronization", "render failure cleanup")),
    _feature("render_queue", "Durable render queue and worker", "automation",
             ("app/durable_render_queue.py", "scripts/render_queue_worker.py"),
             ("lease and retry semantics", "worker crash recovery", "duplicate execution protection")),
    _feature("animation_2d", "2D and documentary animation", "image_video",
             ("app/animation_2d.py", "app/documentary_animation.py"),
             ("frame sequence validation", "camera motion validation", "explicit procedural labeling")),
    _feature("animation_3d", "Blender and immersive rendering", "image_video",
             ("app/blender_renderer.py", "app/immersive_renderer.py"),
             ("engine capability detection", "render output validation", "unsupported feature fail-closed"),
             external_dependencies=("Blender or compatible 3D runtime for actual rendering",)),
    _feature("format_profiles", "Video format catalog and render profiles", "image_video",
             ("app/production_catalog.py", "app/format_rendering.py"),
             ("profile dimensions and frame-rate validation", "per-format acceptance render", "unsupported profile rejection")),
    _feature("voice_generation", "Voice generation and Hindi TTS", "audio",
             ("app/voice_generator.py", "scripts/setup_hindi_voice.sh"),
             ("real voice output", "male/female speaker selection and cache identity", "audio metadata and duration", "Hindi pronunciation review", "unsupported age/emotion profiles are not misrepresented"),
             device_required=True, external_dependencies=("configured local TTS executable and voice model",)),
    _feature("music_sfx", "Music and sound-effects generation", "audio",
             ("app/music_generator.py", "app/sound_effects.py"),
             ("valid audio output", "mix clipping and duration checks", "human listening acceptance")),
    _feature("publishing_quality", "Documentary and publishing quality gates", "quality",
             ("app/publishing_quality_gate.py", "app/documentary_qa.py"),
             ("blocking failures prevent publish", "evidence and subtitle checks", "approval state enforcement")),
    _feature("youtube_upload", "YouTube OAuth-backed upload workflow", "youtube",
             ("app/youtube_upload.py", "tests/test_youtube_oauth_flow.py"),
             ("real owner OAuth consent", "private/unlisted draft upload test", "upload retry and history"),
             owner_approval_required=True, external_dependencies=("Owner-managed Google OAuth client and consent",)),
    _feature("earnings_ledger", "Creator earnings ledger", "business",
             ("app/earning_system.py", "app/static/earnings.html", "app/static/earnings.js"),
             ("ledger arithmetic and reconciliation", "estimated versus confirmed revenue labeling", "export integrity")),
    _feature("access_control", "Owner/Admin/User access control", "security",
             ("app/access_control.py", "app/management_hierarchy.py"),
             ("role boundary tests", "Owner-only action enforcement", "unauthorized request denial")),
    _feature("security_controls", "Application security and policy controls", "security",
             ("app/security.py", "app/policy.py"),
             ("secret redaction", "authentication and authorization tests", "fail-closed sensitive operations")),
    _feature("backup_restore", "Backup and restore", "security",
             ("app/backup_restore.py", "scripts/restore_backup.py"),
             ("backup integrity", "restore into isolated target", "rollback and recovery evidence")),
    _feature("web_application", "Responsive website and application shell", "web",
             ("app/main.py", "app/static/index.html", "app/static/app.js"),
             ("browser end-to-end flow", "API integration", "responsive and accessibility checks")),
    _feature("pwa_offline", "Progressive Web App and offline support", "web",
             ("app/static/manifest.json", "app/static/sw.js", "app/static/register-sw.js"),
             ("manifest installability", "service-worker cache behavior", "offline recovery")),
    _feature("android_application", "Native Android application", "android",
             ("android/app/src/main/AndroidManifest.xml", "android/app/src/main/java/com/sintu/studio/MainActivity.kt"),
             ("APK build", "install and launch on physical device", "login and backend connectivity"),
             device_required=True),
    _feature("android_secure_session", "Android secure session storage", "android",
             ("android/app/src/main/java/com/sintu/studio/SecureSessionStore.kt", "android/app/src/main/java/com/sintu/studio/SintuApi.kt"),
             ("token storage security review", "session expiry behavior", "logout clears credentials"),
             device_required=True),
    _feature("android_media_workers", "Android resumable media transfer workers", "android",
             ("android/app/src/main/java/com/sintu/studio/OfflineMediaUploadWorker.kt",
              "android/app/src/main/java/com/sintu/studio/VideoDownloadWorker.kt"),
             ("interrupted transfer recovery", "network constraint handling", "checksum and destination validation"),
             device_required=True),
    _feature("termux_automation", "Termux service and bridge automation", "automation",
             ("scripts/start_services.sh", "scripts/restart_termux_workers.sh",
              "scripts/termux_bridge_worker.py", "scripts/github_termux_relay.py"),
             ("service health and singleton checks", "restart recovery", "bridge authentication"),
             device_required=True),
    _feature("operational_diagnostics", "Operational readiness and engine diagnostics", "operations",
             ("scripts/operational_readiness.py", "scripts/engine_probe.py", "scripts/sintu_self_test.py"),
             ("diagnostic output redacts secrets", "offline checks work", "real engine state is not inferred")),
    _feature("media_forensics", "Media forensics and safe repair workflow", "quality",
             ("scripts/media_forensics.py", "scripts/media_quarantine.py", "scripts/repair_media.py"),
             ("original media preserved", "repair output written separately", "black-frame and checksum evidence")),
    _feature("owner_otp", "Owner OTP enrollment and verification tooling", "security",
             ("scripts/setup_owner_otp.py", "tests/test_owner_otp.py"),
             ("OTP secret remains private", "enrollment and recovery checks", "rate limits and replay rejection"),
             device_required=True),
    _feature("source_deliverables", "Source PDF, ZIP, manifest and checksum exporter", "delivery",
             ("scripts/build_sintu_deliverables.py", "scripts/export_source_pdf.py"),
             ("source file inventory", "archive integrity and PDF readability", "secrets and runtime data excluded")),
    _feature("continuous_integration", "GitHub Actions test and build workflows", "delivery",
             (".github/workflows/tests.yml", ".github/workflows/android-app.yml",
              ".github/workflows/source-codebook.yml"),
             ("workflow run passes on exact commit", "test output retained", "APK build distinguished from device test")),
)


def build_readiness_report(root: str | Path, env: Mapping[str, str] | None = None) -> dict:
    """Report source presence only; never infer runtime or device readiness."""
    del env  # Runtime credentials are optional and must not be required for local-first source inventory.
    base = Path(root).expanduser().resolve()
    rows = []
    for feature in FEATURES:
        missing = [path for path in feature["files"] if not (base / path).exists()]
        source_present = not missing
        rows.append({
            "id": feature["id"],
            "name": feature["name"],
            "area": feature["area"],
            "status": "source_present" if source_present else "source_missing",
            "source_present": source_present,
            "source_paths": list(feature["files"]),
            "missing_paths": missing,
            "runtime_verified": False,
            "device_verified": False,
            "completion_claim_allowed": False,
            "device_required": feature["device_required"],
            "owner_approval_required": feature["owner_approval_required"],
            "external_dependencies": list(feature["external_dependencies"]),
            "acceptance_checks": list(feature["acceptance_checks"]),
            "evidence_required": [
                "targeted automated tests pass on the exact source revision",
                "real provider or local engine execution succeeds where applicable",
                "output is validated and provenance is recorded",
                "physical Android/Termux verification where device_required is true",
            ],
        })
    source_present_count = sum(1 for row in rows if row["source_present"])
    source_missing_count = len(rows) - source_present_count
    areas = sorted({row["area"] for row in rows})
    area_counts = {
        area: {
            "feature_count": sum(1 for row in rows if row["area"] == area),
            "source_present_count": sum(
                1 for row in rows if row["area"] == area and row["source_present"]
            ),
            "source_missing_count": sum(
                1 for row in rows if row["area"] == area and not row["source_present"]
            ),
        }
        for area in areas
    }
    overall = {
        "project": "SINTU AI YOUTUBE STUDIO",
        "release_status": "NOT_READY",
        "readiness_status": "SOURCE_INVENTORY_ONLY",
        "feature_source_status": (
            "ALL_REGISTERED_PATHS_PRESENT"
            if source_missing_count == 0
            else "REGISTERED_PATHS_MISSING"
        ),
        "feature_count": len(rows),
        "source_present_count": source_present_count,
        "source_missing_count": source_missing_count,
        "runtime_verified_count": 0,
        "device_verified_count": 0,
        "completion_percentage": None,
        "completion_claim_allowed": False,
        "blocking_gates": [
            "real local AI image inference and output provenance",
            "real reference-conditioned AI image-to-video inference and motion acceptance",
            "complete 21-stage production execution with persisted evidence",
            "Hindi neural voice generation and listening acceptance on target device",
            "physical Android install, launch, login, playback and transfer recovery",
            "Termux service restart and device reboot recovery",
            "Owner-approved live YouTube OAuth and private/unlisted upload acceptance",
            "production security, deployment and operational acceptance",
        ],
        "approval_restrictions": [
            "no paid API, GPU, hosting or model download without explicit Owner approval",
            "no merge, deployment or public YouTube publishing without explicit Owner approval",
        ],
    }
    return {
        "schema_version": 3,
        "repository_root": str(base),
        "overall": overall,
        "area_counts": area_counts,
        "feature_count": len(rows),
        "source_present_count": source_present_count,
        "source_missing_count": source_missing_count,
        "runtime_verified_count": 0,
        "device_verified_count": 0,
        "completion_percentage": None,
        "completion_note": "Not calculated: source presence is not feature completion.",
        "features": rows,
    }
