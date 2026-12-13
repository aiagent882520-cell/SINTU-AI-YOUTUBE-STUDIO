# SINTU AI YOUTUBE STUDIO — ROADMAP

**Owner:** Sintu Kumar  
**Product direction:** Hindi-first AI YouTube, filmmaking, automation and creator-business platform.  
**Repository:** `aiagent882520-cell/SINTU-AI-YOUTUBE-STUDIO`

## Owner-approved implementation choices

- **AI Brain:** Both OpenAI and local AI. Local-first/fallback behavior must be explicit; paid OpenAI usage is never silently enabled.
- **Language:** Hindi-first UI and default generation. English remains an optional output language.
- **Project storage:** SQLite persistence plus JSON and Markdown export.
- **Development rule:** One phase at a time. Do not begin the next phase until the Owner confirms the current phase works.
- **Truth rule:** UI placeholders, prompts, source code, CI, and provider status are not proof of successful real inference. Report source implementation, automated tests, live provider execution, and Android acceptance separately.
- **Safety:** Never commit API keys, tokens, OTP secrets, private databases, media, or Owner data. Do not merge, deploy, publish, activate paid services, or incur paid costs without explicit Owner approval.

## Simple technology stack

- Backend: existing Python + FastAPI application.
- Frontend: plain HTML, CSS and JavaScript served by FastAPI (no Next.js build step).
- Persistence: SQLite; exports: JSON and Markdown.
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
7. Support OpenAI and local inference without silently switching to paid inference. Provider/model and execution outcome must be visible; secrets must never be returned to the browser.
8. Unit/API tests for validation, persistence, export, provider routing, and failure handling.

### Phase 1 completion gates
- [ ] All requested inputs and modes are available and validated.
- [ ] Structured output contract is enforced; invalid/incomplete model output is handled honestly.
- [ ] OpenAI and local provider paths have automated tests.
- [ ] A real successful generation is verified against at least one configured provider; the other provider's real execution is reported separately if unavailable.
- [ ] SQLite save/reopen and JSON/Markdown export work.
- [ ] Existing tests pass; no secrets or runtime user data are committed.
- [ ] Owner tests the workflow and explicitly confirms Phase 1 before Phase 2 starts.

### Out of scope in Phase 1
No AI image/video generation, TTS, subtitle/audio production, authentication redesign, role-panel expansion, YouTube publishing, earnings automation, or mobile APK work. Existing features are not to be misrepresented as newly accepted Phase 1 functionality.

## Phase 2 — Visuals, Voice & Audio Studio (NOT STARTED)
- Real AI image generation integration with provenance/verification metadata.
- Character/face consistency prompt pipeline.
- Hindi neural TTS, speaker/character voice selection, dialogue timing, SRT subtitle generation.
- Music/SFX preparation; no fake generation claims.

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
- 2026-12-13: Owner selected both OpenAI and local AI, Hindi-first language, and SQLite plus JSON/Markdown export. Phase 1 designated current; Phases 2–5 remain not started.
