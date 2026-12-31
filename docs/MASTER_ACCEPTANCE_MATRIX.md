# SINTU AI YouTube Studio — Master Acceptance Matrix

**Audit baseline:** 2026-12-07  
**Audited source:** `main` at `57a9c7c159888d657f1fa90e5b5ce88f82e6eb24`  
**Separate feature work:** PR #469, branch `feat/hindi-voice-production-467` (not merged)  
**Purpose:** One stable acceptance standard. This file is an evidence ledger, not a completion claim.

## Status rules

- **PASS** — the exact acceptance test ran successfully on the stated target and evidence is recorded.
- **PARTIAL** — some implementation/tests exist, but at least one required behavior, integration, or target remains unverified.
- **FAIL** — a required test ran and failed, or the implementation demonstrably does not meet the criterion.
- **NOT TESTED** — no reliable execution evidence is available.
- A source file, API route, UI screen, registry entry, mocked unit test, or CI compile alone does not prove a real production feature.
- CI, browser/PWA, Android APK build, physical Android installation, Termux runtime, model inference, and final human media review are separate acceptance targets.

## Current acceptance ledger

| Area | Status | Evidence currently available | Acceptance still required |
|---|---|---|---|
| Web dashboard / PWA | PARTIAL | `app/static/` contains dashboard, login, factory, editor, manifest and service-worker assets; `tests/test_pwa_installability.py` and browser tests exist. README describes text workflows and export. | Install PWA on Android; test all navigation, auth, offline behavior, responsive layouts and real API-backed workflows on device. |
| Native Android app | PARTIAL | `android/` contains a native Compose client; README documents login, conversations, projects, image API and rendered MP4 download flows. | Install APK on target Android device; test login/session persistence, upload/download, rendering, lifecycle recovery, permissions, accessibility and device-size matrix. |
| Android APK compilation | PARTIAL | Latest PR #469 CI run #2485 compiled the debug APK successfully. New run #2486 is compiling again. | Complete exact-head CI, preserve artifact, install and launch on physical device. Build success is not device acceptance. |
| Local AI brain | PARTIAL | `app/ai_brain.py`, provider registry and local-provider status/configuration exist. README and environment docs require local model configuration. | Configure a supported local model on Termux, run real Hindi research/script/storyboard requests, verify grounded outputs and offline behavior. |
| Research and fact checking | PARTIAL | Research/evidence modules and tests exist: `app/documentary_research.py`, `app/research_evidence_store.py`, `tests/test_documentary_research.py`. | Run a real topic through retrieval, source capture, claim/evidence linkage, contradiction handling and human fact-check acceptance. |
| Script / storyboard / character bible | PARTIAL | Production runtime, specialist roles and structured output tests exist. | Verify end-to-end real model outputs, complete scene coverage, dialogue timing and checker rejection of unsupported claims. |
| Real AI image generation | PARTIAL | `app/comfyui_client.py` integrates a local ComfyUI API workflow; `workflows/comfyui/sd15_image_api.json` is present; image generation tests exist. Procedural artwork and Commons sourcing are separate paths. | Start ComfyUI on the actual Termux device, verify required model/node files, generate original images from prompts, inspect provenance and visual quality. SDXL is not accepted as working until separately run. |
| Image editing / outpainting / camera controls | NOT TESTED | No evidence in this audit proves a complete, real editing workflow with these controls. | Demonstrate actual edit, mask/inpaint, outpaint, camera/motion parameters and saved output, not UI-only controls. |
| Character visual consistency | NOT TESTED | No successful multi-scene identity-consistency run is evidenced. | Generate a character reference, reuse it across multiple scenes and verify face/clothing/identity consistency in outputs. |
| AI video generation | PARTIAL | `app/video_generator.py` exposes local ComfyUI and gated paid-provider capability checks. Paid generation remains locked by policy. | Run a real local text/image-to-video model on device and verify playable, non-placeholder motion clips. Do not count paid API capability metadata as local generation. |
| Timeline / cinematic rendering | PARTIAL | `app/video_renderer.py`, timeline and render tests exist; prior output passed basic FFprobe/decode checks but was rejected for realism. | Produce a new documentary with real AI scene assets and visible motion; verify camera movement, scene transitions, A/V sync, no freeze/black frames and human-approved cinematic quality. |
| Hindi narration / TTS | PARTIAL | `app/voice_generator.py` supports local Piper and labels eSpeak fallback separately; Piper model files were previously present in the Termux environment. | Confirm audible natural Hindi output on the physical phone, male/female quality, correct pronunciation, duration and voice identity. |
| Character dialogue / Voice Director | PARTIAL | New implementation and tests are in PR #469 only. PR is draft and unmerged. Current exact-head run #2485 failed 3 assertions; test expectation was corrected in commit `0ff9cfa`; run #2486 is in progress. | Pass all exact-head CI jobs, then run real Piper dialogue synthesis/mixing on Termux and inspect final audio. Child/adolescent/elderly profiles require verified models; emotion acting is not implemented by current Piper profiles. |
| Subtitles and watermark | PARTIAL | Renderer and related QA/tests exist; project requirements specify separate subtitle tracks and SINTU branding. | Inspect final MP4 for correct timing, clipping, readability, watermark visibility and placement on every scene. |
| Music / SFX | PARTIAL | Music and sound-effect modules are present and integrated with renderer paths. | Run with real licensed/local assets; verify levels, ducking, clipping, sync and rights/provenance. |
| Final video QA | PARTIAL | FFprobe/validation and documentary QA modules/tests exist. A prior MP4 had valid stream/decode properties but did not meet user's realism requirement. | Pass codec/resolution/fps/audio checks, black/freeze detection, A/V sync, subtitle/watermark checks and Owner visual/audio approval on a new production output. |
| Owner / Admin / User access | PARTIAL | `app/access_control.py`, `app/management_hierarchy.py`, OTP/security modules and tests exist. | Test all three roles on live app, verify Owner supremacy, Admin/User restrictions, immediate revocation, OTP delivery and Owner recovery. |
| YouTube OAuth / resumable upload | PARTIAL | `app/youtube_upload.py` and OAuth/upload recovery/concurrency tests exist. | Complete real Owner OAuth, consent and test upload to a private/unlisted destination only after explicit upload approval; verify resume/recovery and resulting video metadata. |
| YouTube analytics / earnings | PARTIAL | Earnings and YouTube integration modules exist. | Verify real authorized account data, reconciliation, time ranges and permissions; do not treat sample/test records as earnings. |
| Termux worker / GitHub relay | NOT TESTED | Relay and bridge code/tests exist; historical heartbeat evidence is not a current live-process proof. | Confirm live worker command lines, fresh heartbeat, queue pickup, command execution, result acknowledgement and recovery after network interruption. |
| Data safety / backup / recovery | PARTIAL | Backup/restore, durable queue, database and security modules/tests exist. | Perform non-destructive backup/restore drill on a copy; verify DB, media, credentials and `.env` survive restart/update. |
| Exact-head CI | FAIL (previous run) / IN PROGRESS (new run) | PR #469 run #2485: Android debug APK and dependency audit passed; Python 3.11–3.14 each reported 3 failed, 1301 passed, 1 skipped. Failure was stale expected error text for unsupported age profiles. Commit `0ff9cfa` corrected the test expectation. Run #2486 is now executing. | Record all jobs from run #2486 against exact head `0ff9cfaab7d473ecd577eda05d18c27799c1d918`; any later commit requires a new exact-head CI result. |

## Release gates — all required

1. Exact-head CI is green across supported Python versions, browser checks, security audit, Android debug build and relevant E2E jobs.
2. Android APK is installed and exercised on the target physical device; app does not merely compile.
3. Termux API and worker services start, remain healthy, recover and preserve existing user data.
4. Real local AI image/video models run successfully on the actual hardware; no procedural or placeholder output is represented as AI generation.
5. Real Hindi voice/dialogue is audible and accepted; unsupported ages/emotions are reported honestly.
6. Final MP4 passes automated media checks and Owner visual/audio review.
7. Owner/Admin/User authorization, Owner OTP, YouTube OAuth and upload safety are tested.
8. No secrets, user media or databases are lost; backup/restore is verified.
9. Owner explicitly approves any merge to `main`, paid service, deployment or YouTube publishing.

## Change log

- 2026-12-07: Initial evidence-based baseline created from main commit `57a9c7c`. PR #469 dialogue work is tracked separately and is not counted as merged main functionality.
