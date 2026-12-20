# SINTU AI YouTube Studio — Integrated Filmmaking Build Plan

## Product direction

Build one mobile-first, Hindi-first creator workspace in the existing repository. The visual direction is a premium dark navy / gold studio interface. Existing Phase 1, Phase 2, account roles, production factory, video library, earnings, and security features must remain intact.

## Product principles

- Free-first: no paid API calls or paid-provider flags without confirmed revenue and explicit Owner approval.
- Truthful provider labels: distinguish real AI-generated media, licensed source media, manual uploads, procedural art, and FFmpeg camera motion.
- Every production action must have a real backend route, persistent state, progress, error detail, and retry behavior.
- Owner approval is required before external publishing or any paid action.
- Mobile-first controls must work on Android Chrome and Termux-hosted FastAPI.
- Do not present registered agent roles as continuously running autonomous agents.

## Integrated workspace map

1. Home dashboard: project overview, recent work, live service readiness, queue, failures, quick actions.
2. Research & Script: source-backed research, fact checks, Hindi narration, scene plan, English visual prompts, character bible.
3. Flow Filmmaker: text-to-video planning, frames-to-video, ingredients/references, scene prompt editor, camera controls, shot continuity, scene ordering, timeline, preview.
4. Visual Studio: image provider status, generation, upload, reference assets, provenance and per-scene retry.
5. Voice & Sound: Hindi TTS, scene audio, subtitle timing, generated ambient score, sound effects and mixing.
6. Timeline & Render: clip import, reorder, trim, duration, transitions, aspect ratio, render queue, FFprobe validation and MP4 library.
7. Thumbnail & SEO: thumbnail concepts/assets, title, description, tags and export package.
8. Publish & Analytics: OAuth connection status, upload draft, Owner approval, scheduling, analytics and revenue reporting.
9. Agent Operations: registered role catalog, actual invocation history, task owner, provider, output, error, retry; clearly label on-demand roles.
10. Settings & Security: provider readiness, free/paid policy, account roles, backup, audit and emergency stop.

## Google Flow compatibility boundary

SINTU can provide a Flow-inspired scene-building experience and import user-downloaded Flow clips into its own timeline. Do not claim direct Google Flow generation or account access unless a documented, authorized Google integration is actually available. Flow-created media must be imported by the user or through a supported official integration. Never ask for Google passwords or session cookies.

## Build sequence

### Stage A — architecture and integration audit
- Inventory current pages, routes, schemas, providers, background workers, and tests.
- Map every visible control to a real endpoint and persistence model.
- Identify duplicate modules and broken or placeholder actions.
- Preserve existing features and zero-cost policy.

### Stage B — unified dashboard shell
- One navigation system, consistent navy/gold tokens, responsive mobile layout.
- Project cards, task queue, provider readiness, error/retry surface.
- Feature routes remain backward compatible.

### Stage C — filmmaker workspace
- Persist scene order, trim, duration, camera, start/end frame and ingredients.
- Keep browser drafts recoverable and synchronize approved edits to project storage.
- Preview and final renderer must consume the same canonical timeline.

### Stage D — media pipeline
- Real provider adapters with preflight capability checks and honest provenance.
- Hindi voice, timed subtitles, sound/BGM, transitions and final MP4.
- No silent paid fallback; fail closed when an engine is unavailable.

### Stage E — publishing and operations
- Thumbnail/SEO package, Owner-reviewed publishing, analytics.
- Agent task history and operations view based on actual invocations, not simulated activity.

### Stage F — full verification
- Unit, API, integration, security and JavaScript tests.
- End-to-end production test with a real project and actual output inspection.
- Android/Termux verification only after implementation is complete.
- Report CI, server health, media render and phone test separately.

## Completion criteria

A module is complete only when its user action is wired to a real backend operation, state survives reload, errors are visible and actionable, access policy is enforced, tests cover success and failure, and the mobile UI is usable. A visual mockup or catalog entry alone is not completion.
