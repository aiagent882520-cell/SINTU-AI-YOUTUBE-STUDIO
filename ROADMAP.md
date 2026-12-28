# SINTU AI YOUTUBE STUDIO — ROADMAP

**Owner:** Sintu Kumar  
**Product direction:** Hindi-first AI YouTube, filmmaking, automation and creator-business platform.  
**Repository:** `aiagent882520-cell/SINTU-AI-YOUTUBE-STUDIO`

## Owner-approved implementation choices

- Zero-cost only: no paid API, credit card, paid database, paid hosting, paid GPU or paid cloud. Paid providers remain blocked by `SINTU_ZERO_COST_MODE=true`.
- AI Brain: Gemini Free -> Groq Free -> ready local inference. Free quotas and model availability can change; never silently fall back to paid inference.
- Database: SQLite local file only. Generated media stays on the Owner's phone.
- Hindi TTS: Edge TTS requires internet and Microsoft's online service; no API key, but not offline or guaranteed unlimited. Keep local Piper/eSpeak fallbacks.
- Images: Phase 2 currently uses only a ready local ComfyUI workflow for genuine generative AI. No paid/external image API fallback. If ComfyUI is unavailable, fail clearly rather than mislabel procedural art as AI.
- Termux/Android is the primary runtime. Never commit keys, runtime DBs, media or Owner data.
- One phase at a time. CI is not proof of real provider execution or Android acceptance.
- Do not merge, deploy, publish or activate paid services without explicit Owner approval.

## Phase 1 — Core AI Brain, Script & Scene Studio
- Hindi-first PLAN / CREATE / REFINE.
- Structured research outline, script, scenes, character bible, storyboard prompts, camera directions and SEO.
- SQLite save/reopen and JSON/Markdown export.
- Gemini Free -> Groq Free -> ready local; paid providers blocked.
- Owner reports successful first Hindi project on Termux with Groq Free Tier. Physical workflow is user-confirmed; automated CI and other provider live paths remain separately reported.

## Phase 2 — Visuals, Voice & Audio Studio (IN PROGRESS)

### Free image-provider eligibility audit (2026-12-13)
- Google Gemini Developer API pricing currently lists no Free Tier for the image-generation models checked; Gemini text Free Tier does not imply free image generation.
- Hugging Face Inference Providers currently list no included monthly credits for Free users; pay-as-you-go may charge.
- Pollinations' current API docs direct developers to obtain a secret key; a dependable no-billing daily quota was not verified.
- Therefore none of these external API adapters are called automatically. ChatGPT/Gemini mobile-app generation plus per-scene upload is the default zero-cost workflow; ComfyUI is optional and only available when a local server/model is ready. The provider selector lists Pollinations, Hugging Face and paid OpenAI image API as locked until verified no-billing entitlement or Owner approval exists.

1. Polish Phase 1 research outline into readable Hindi cards/bullets.
2. Import saved Phase 1 projects directly into Phase 2.
3. Hindi Edge TTS: Pratham alias -> `hi-IN-MadhurNeural`; Priyamvada alias -> `hi-IN-SwaraNeural`. Scene-wise MP3 generation, audio playback/download.
4. Auto SRT generation from scene dialogue and planned scene durations. Timing is scene-level approximation, not forced-alignment/word-level synchronization.
5. Character/style consistency prompt lock. ChatGPT/Gemini mobile-app image generation and per-scene upload is the default manual workflow; optional local ComfyUI AI generation is available only when its server/model/workflow is ready. No paid or metered API fallback.
6. Per-scene "Copy Prompt for ChatGPT/Gemini App" and safe JPG/PNG/WEBP manual image upload (15 MB cap), owner-scoped SQLite asset record and provenance. Manual app images are not labelled as SINTU-generated.
7. Image provider selector defaults to ChatGPT/Gemini app manual upload; optional ComfyUI can be explicitly selected when ready. Gemini API image, Hugging Face Inference Providers and Pollinations remain locked until a verifiable no-billing free entitlement exists. OpenAI paid image API remains locked in Zero-Cost Mode. No billable provider probing or hidden fallback.
8. SQLite asset metadata, owner-scoped media access, bounded output and file validation.
9. Unit/API tests, GitHub CI, then Owner's real Termux voice/image acceptance.

## Phase 3 — Database, Auth, Security & Role Panels (IN PROGRESS)
- Reuse the existing local SQLite database and project/asset owner scoping; add role-panel request telemetry and Owner emergency-stop settings.
- Keep existing PBKDF2 password hashes, signed HttpOnly sessions, Owner TOTP, role/feature grants, CSRF/origin checks, security headers and audit events.
- Add public self-registration as least-privilege Viewer only; new accounts receive no feature grants until Owner approval. Registration is rate-limited and can be disabled with SINTU_ALLOW_REGISTRATION=false.
- Add Owner/Admin/User panel view, Owner overview, local request monitoring, persistent Emergency Stop, Admin queue metadata and private per-user project listing.
- Add Privacy Policy, Terms and AI Disclosure pages.
- Remaining acceptance: verify all API routes against each role, real Owner OTP login on Termux, file upload/path access isolation, full pytest and Android browser/PWA test. Provider quota numbers are not fabricated; actual Gemini/Groq quota remains provider-dashboard-only.
- No paid services, cloud database, paid OTP, paid hosting or credit card.

## Phase 4 — AI Video Generation, Editing & YouTube Automation (NOT STARTED)
Genuine image-to-video/text-to-video integrations, timeline, rendering, YouTube OAuth and Owner-approved publishing.

## Phase 5 — Full Automation, Mobile App & Acceptance QA (NOT STARTED)
End-to-end automation, Android/PWA acceptance, recovery and full QA.
