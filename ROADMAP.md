# SINTU AI YOUTUBE STUDIO — ROADMAP

**Owner:** Sintu Kumar  
**Product direction:** Hindi-first AI YouTube, filmmaking, automation and creator-business platform.  
**Repository:** `aiagent882520-cell/SINTU-AI-YOUTUBE-STUDIO`

## Owner-approved implementation choices

- **Zero-cost rule (Owner instruction, 2026-12-13):** no paid API, credit card, paid database, paid hosting, paid GPU or paid cloud service while building/running Phases 1–2. Paid providers stay blocked while `SINTU_ZERO_COST_MODE=true`.
- **AI Brain:** Default `auto` routing tries Google Gemini Free Tier first, Groq Free Tier second, then local inference (Ollama / loopback llama.cpp). The Groq model is pinned to `openai/gpt-oss-20b` and both hosted providers are allowlisted to free-tier model IDs. Free quotas are limited and provider availability can change. Never silently fall back to paid inference.
- **Database:** SQLite local file only for Phases 1–2; no managed/paid database. Back up the SQLite file locally.
- **Hindi voice (Phase 2):** `edge-tts` as a no-key online TTS option; it requires internet and Microsoft's online Edge speech service, so it is not offline or guaranteed unlimited. Keep existing local Piper/eSpeak fallbacks where supported.
- **Hosting/running:** Android Termux/local device is the primary zero-cost target. Free hosting is optional only if current limits fit; ephemeral filesystems are not durable SQLite storage.
- **Language:** Hindi-first UI and default generation. English remains an optional output language.
- **Project storage:** SQLite persistence plus JSON and Markdown export.
- **Development rule:** One phase at a time. Do not begin the next phase until the Owner confirms the current phase works.
- **Truth rule:** UI placeholders, prompts, source code, CI, and provider status are not proof of successful real inference. Report source implementation, automated tests, live provider execution, and Android acceptance separately.
- **Safety:** Never commit API keys, tokens, OTP secrets, private databases, media, or Owner data. Do not merge, deploy, publish, activate paid services, or incur paid costs without explicit Owner approval.

## Simple technology stack

- Backend: existing Python + FastAPI application.
- Frontend: plain HTML, CSS and JavaScript served by FastAPI (no Next.js build step).
- Persistence: SQLite file on local persistent storage; exports: JSON and Markdown.
- AI providers: `AI_PROVIDER=auto` (default: Gemini Free → Groq Free → local), or manually select `gemini`, `groq`, or `local`. `SINTU_ZERO_COST_MODE=true` blocks paid providers.
- Run locally with the repository's existing Python/Termux launcher. This keeps setup lightweight and avoids introducing a second app or frontend toolchain.

## Existing repository baseline

The repository is an established FastAPI/Python application with static HTML/CSS/JavaScript UI, SQLite-backed subsystems, provider adapters, Android/PWA assets, scripts, and tests. Reuse and extend the existing architecture; do not create a duplicate application or replace existing configuration blindly.

## Phase 1 — Core AI Brain, Script & Scene Studio (CURRENT)

### Scope
1. Responsive Hindi-first web interface for a focused project workspace.
2. Inputs: topic, video format (Short, Long, Documentary, Film, Series), language (Hindi-first or English), and tone.
3. PLAN / CREATE / REFINE modes connected to the configured AI Brain.
4. Structured deliverables: research outline, script, scene-by-scene breakdown, character bible, storyboard prompts, camera direction, and YouTube SEO (title, description, tags, chapters, thumbnail prompt).
5. Save and reopen projects using SQLite.
6. Export project output as JSON and Markdown.
7. Support Gemini Free Tier -> Groq Free Tier -> local inference. Show actual provider/model and execution outcome; never expose secrets to the browser. Paid providers remain blocked in zero-cost mode.
8. Unit/API tests for validation, SQLite persistence, export, free-provider routing, zero-cost enforcement, and failure handling.

### Phase 1 completion gates
- [ ] All requested inputs and modes are available and validated.
- [ ] Structured output contract is enforced; invalid/incomplete model output is handled honestly.
- [ ] Local, Gemini Free Tier and Groq Free Tier provider paths have automated tests.
- [ ] Automatic failover order is Gemini → Groq → local; no paid provider is in the fallback chain.
- [ ] Zero-cost mode blocks all paid providers even if their API keys/paid flags are set.
- [ ] A real successful generation is verified against at least one configured free provider; the other provider's real execution is reported separately if unavailable.
- [ ] SQLite save/reopen and JSON/Markdown export work.
- [ ] Existing tests pass; no secrets or runtime user data are committed.
- [ ] Owner tests the workflow and explicitly confirms Phase 1 before Phase 2 starts.

### Out of scope in Phase 1
No AI image/video generation, TTS, subtitle/audio production, authentication redesign, role-panel expansion, YouTube publishing, earnings automation, or mobile APK work. Existing features are not to be misrepresented as newly accepted Phase 1 functionality.

## Phase 2 — Visuals, Voice & Audio Studio (NOT STARTED)
- Real AI image generation integration with provenance/verification metadata, prioritizing local/open-source workflows.
- Character/face consistency prompt pipeline.
- Hindi neural TTS via `edge-tts` (no API key/subscription; online service and subject to availability/terms); voice selection, dialogue timing, SRT subtitle generation.
- Keep local Piper/eSpeak as offline/low-connectivity fallback where supported.
- Music/SFX preparation using local/free assets only; no paid generation API or fake generation claims.
- SQLite metadata/job tracking on local persistent storage; generated media stays on the local device unless Owner chooses otherwise.

## Phase 3 — Database, Auth, Security & Role Panels (NOT STARTED)
- Registration/login, email/mobile OTP and MFA/2FA.
- Private storage and strict user-data isolation.
- Owner (highest authority), restricted Admin, and isolated User panels.
- Rate limiting, validation, RBAC, encrypted tokens, audit logs, Privacy/Terms/Copyright/DMCA/AI Disclosure pages.

## Phase 4 — AI Video Generation, Editing & YouTube Automation (NOT STARTED)
- Genuine Image-to-Video and Text-to-Video provider integration, first/last frame controls and camera motion.
- Multi-track timeline and rendering queue; format/resolution profiles, watermark and recovery.
- YouTube OAuth, private/unlisted uploads, Owner-approved public publishing.
- Analytics, SEO experiments, Shorts repurposing and creator-business/earnings ledger.

## Phase 5 — Full Automation, Mobile App & Acceptance QA (NOT STARTED)
- 21-stage end-to-end pipeline with human/Owner approval gates.
- Mobile-first PWA and Android wrapper; optional local AI/Termux sync.
- Unit, integration, security, Hindi, media sync, Android install/launch, and end-to-end acceptance tests.

## Change log
- 2026-12-13: Phase 1 designated current; Phases 2–5 remain not started. Owner subsequently superseded the provider choice with the zero-cost-only rule recorded above.


## Zero-cost hosting and storage constraints
- **Termux:** preferred primary runtime; FastAPI + SQLite stay on the phone and incur no hosting bill. Internet is still required for Gemini and edge-tts.
- **Render free web service:** optional demo only; free compute has limits and local files can be ephemeral unless separately provisioned persistent storage. Do not rely on it for durable SQLite/media.
- **Vercel:** not the primary target for this FastAPI + SQLite application because serverless filesystems are not durable local database storage.
- Free-tier quotas, service terms, sleep/availability, and model access can change. Never enter a credit card or enable billing for this zero-cost setup.

- 2026-12-13: Owner mandated zero-cost Phases 1–2. Gemini Free Tier is allowed, paid providers are blocked by `SINTU_ZERO_COST_MODE`, SQLite is the only database, and Phase 2 voice is planned around edge-tts.

- 2026-12-13: AI Brain default route updated to Gemini Free Tier -> Groq Free Tier -> local; Groq model pinned to `openai/gpt-oss-20b`; paid providers remain hard-blocked by zero-cost mode.
