# SINTU local AI image generation

SINTU supports real local generative image creation through ComfyUI. The bundled
workflow uses ComfyUI's standard checkpoint, text-encoding, sampler, latent,
VAE-decode and save nodes. It is checkpoint-agnostic at configuration time:
SINTU selects an installed checkpoint or uses the exact filename pinned in
`COMFYUI_IMAGE_CHECKPOINT`. Not every checkpoint family is compatible with
every resolution or has the same memory requirements; choose a model suitable
for the configured portrait, landscape and square dimensions. The separate
`scripts/setup_comfyui_image.sh` path configures the SDXL workflow and its
documented SDXL checkpoint. The bundled workflow accepts SINTU prompt, width,
height and seed placeholders and saves generated images through ComfyUI's API.

## Configure

1. Install and run ComfyUI on the same computer/device as SINTU at
   `http://127.0.0.1:8188`.
2. Install a checkpoint compatible with the dimensions and memory available on
   your ComfyUI host in `models/checkpoints`. The bundled workflow automatically
   selects the first checkpoint advertised by ComfyUI unless
   `COMFYUI_IMAGE_CHECKPOINT` pins an exact installed filename. For an SDXL
   setup, use the separate `scripts/setup_comfyui_image.sh` workflow and its
   documented SDXL checkpoint.
3. From the SINTU repository run `bash scripts/setup_comfyui_image.sh`.
4. Restart SINTU and inspect `GET /api/media/image/status` (or the image
   status endpoint exposed by the installed app) for ComfyUI availability.
5. Generate a scene with the image-generation API/UI. SINTU validates and
   stores the returned image locally.

## Device constraints

ComfyUI model requirements vary: SDXL is resource-intensive, while smaller
checkpoints may run on more modest hosts. Android/Termux phones usually cannot
run large diffusion models reliably. Use a capable host running ComfyUI alongside SINTU or through
the supported local Docker host bridge. The current ComfyUI client intentionally
rejects arbitrary LAN/public IPs and permits loopback/Docker-host endpoints only;
do not expose ComfyUI's unauthenticated port to the public internet.

The app's procedural renderer is an illustration fallback, not generative AI.
A Wikimedia Commons photograph is a real source photograph, not AI generation.
SINTU reports the provider so these outputs are not confused. Paid APIs remain
disabled by default and are not required for the local ComfyUI path.


## Optional native stable-diffusion.cpp backend

SINTU can also use an owner-installed `sd-cli` executable as a second local
SD 1.x image backend when ComfyUI is not ready. This path avoids PyTorch and
ComfyUI's Python runtime, but it is experimental on Android/Termux until a
real image has been generated and inspected on the target phone.

Build stable-diffusion.cpp for the target Android/Termux environment using its
official upstream build guide, then configure:

```bash
export SINTU_SD_CPP_BIN="$HOME/stable-diffusion.cpp/build/bin/sd-cli"
export SINTU_SD_CPP_MODEL="$HOME/ComfyUI/models/checkpoints/v1-5-pruned-emaonly-fp16.safetensors"
export SINTU_SD_CPP_MIN_AVAILABLE_MB=2048
export SINTU_IMAGE_GENERATION_MODE=ai
```

The adapter invokes the binary without a shell, uses the CPU backend, Q4_0
weight conversion, Flash Attention and VAE tiling, and limits the inference
base image to at most 512 pixels on its longest edge before resizing to the
requested canvas. Optional TAESD may be configured with
`SINTU_SD_CPP_TAESD=/path/to/diffusion_pytorch_model.safetensors`. The memory safety floor is **2048 MiB of `MemAvailable` and cannot be lowered
through environment settings**; the setting may only raise it. If the kernel
memory reading is missing or below the floor, SINTU refuses to start inference.
This gate is a safety floor, not a guarantee that the model will fit or finish.

This backend is not installed automatically and does not download model
weights. The existing ComfyUI path remains preferred when it is healthy.
The Production Factory documentary route still has its ComfyUI-specific
readiness gate; the native sd.cpp path currently serves the image-generation
API and strict offline storyboard acceptance only. Do not mark phone AI-image
acceptance as passed until the strict 15-scene run completes with
`stable-diffusion.cpp (local AI)` provenance and the actual output images have
been reviewed.

## Strict documentary media acceptance

The normal offline E2E can use explicitly labelled local fallbacks so CI remains
fully offline. That is not proof of generative-AI imagery or natural narration.
After configuring ComfyUI and a Piper Hindi voice model, run:

```bash
python scripts/live_e2e.py --offline-video --require-ai-images --require-piper-voice
```

This strict mode fails unless **all 15 scene images** report either
`ComfyUI (local AI)` or `stable-diffusion.cpp (local AI)`, and the narration
engine reports `Piper TTS`. It rejects procedural illustrations, Wikimedia
photographs, and eSpeak as substitutes for those two acceptance requirements. The JSON result records
per-scene providers and the selected voice engine. The command renders a
local test video; it does not publish or upload anything.

For an image-only acceptance run, omit `--require-piper-voice`; for a voice-only
acceptance run, omit `--require-ai-images`. Real pronunciation and overall
voice naturalness still require listening review by the owner before release.

## Production Factory documentary route

The approved Production Factory `/api/production/runs/{run_id}/produce-media`
route requires exactly **15 unique scene prompts** for documentary formats.
Missing, duplicate, or incorrectly counted scenes are rejected before media
generation starts. The API integration test exercises all 15 scenes rather
than a shortened fixture.

The route also applies the same real-image requirement to documentary formats:
ComfyUI must be healthy before rendering starts, and SINTU generates one
ComfyUI image for every scene prompt. A procedural or Wikimedia result cannot
satisfy this gate. The scene-specific images are passed into the animation
renderer as full-frame visual plates, with the local motion layers rendered
over them. The animation report records the image count, provider for each
scene, and whether the images were used as full-frame plates.

Documentary narration has a separate neural-voice gate: local Piper TTS with
the Hindi voice model is required. eSpeak remains available only as a clearly
synthetic fallback for non-documentary workflows. These production gates do
not install models automatically; configure ComfyUI with a compatible checkpoint
and configure Piper first.

## Bundled no-export workflow

The default SINTU configuration includes `workflows/comfyui/sd15_image_api.json`. When `COMFYUI_IMAGE_WORKFLOW_PATH` is blank, SINTU loads this standard-node workflow automatically; no custom JSON export is needed. It checks ComfyUI's advertised checkpoint list and selects the first installed checkpoint. Set `COMFYUI_IMAGE_CHECKPOINT` to pin an exact installed filename. The existing `scripts/setup_comfyui_image.sh` remains available for users who explicitly want the separate SDXL workflow at `config/comfyui/sdxl_image_api.json`.

The bundled default supports prompt, negative prompt, portrait/landscape/square dimensions, random seed, KSampler inference and local SaveImage output. Model weights are deliberately not included because of size and model-specific licensing. A real inference still requires ComfyUI and a compatible checkpoint to be installed and running.

For the bundled workflow, keep `COMFYUI_IMAGE_WORKFLOW_PATH=` blank and set `COMFYUI_IMAGE_CHECKPOINT=` blank for auto-selection, or use the exact model filename. Set `SINTU_IMAGE_GENERATION_MODE=ai` to require generative AI and reject procedural fallback. Diagnostics expose the selected checkpoint and fail closed when no checkpoint is installed.


## Reference-image workflow contract

The local ComfyUI client can upload a bounded PNG, JPEG or WebP reference image
to ComfyUI's input area and replace the `__SINTU_REFERENCE_IMAGE__` placeholder
in an API-format image workflow. A reference request is rejected before upload unless the selected workflow places that placeholder on a ComfyUI `LoadImage` node, routes the loaded image into an IP-Adapter image input, and connects the IP-Adapter output downstream to a `KSampler`. SINTU validates this graph path; placeholder presence in an unrelated field is not accepted. Uploads are
limited to 15 MiB and the returned ComfyUI identifier is validated before it
is inserted into the workflow.

This is an integration primitive, not a claim of character consistency by
itself. The owner-configured workflow must connect the loaded reference to a
real conditioning path (for example, a compatible IP-Adapter or other
reference-conditioning graph), with its model files and custom nodes installed.
A workflow that merely loads an image but does not condition generation will
not preserve identity. Validate identity across a multi-scene test set before
marking character consistency as accepted. The default text-to-image workflow
does not automatically gain IP-Adapter behavior from this placeholder.

The authenticated local reference upload endpoint is `POST /api/images/reference`.
It accepts one multipart field named `file`, enforces the 15 MiB limit while
reading, validates PNG/JPEG/WebP bytes and safe dimensions, normalizes the image
to JPEG, and writes a provenance sidecar. The returned ID can be supplied as
`reference_image_id` to image generation. Uploading only stores the reference;
it does not mean a model has been conditioned on it. The response explicitly
returns `reference_conditioning: stored_only_not_yet_conditioned`. Real identity
conditioning still requires the configured ComfyUI workflow to consume the
`__SINTU_REFERENCE_IMAGE__` placeholder and subsequent visual consistency QA.

The image-generation API accepts an optional `reference_image_id` that must
identify an existing SINTU-generated image in the private local image library.
The API rejects malformed IDs, missing assets, symlinks, oversized files, and
reference requests when local ComfyUI is not ready; it never silently falls back
to procedural art for a reference-conditioned request. The image provenance
sidecar records the source image ID and that the reference placeholder was
submitted. This records the handoff, not a perceptual identity score.

## Strict Production Factory AI storyboard generation

The Production Factory generation stage is stricter than the general image API.
It requires a completed, validated storyboard containing 6–12 standalone scene
prompts. Each shot is sent to the local ComfyUI image generator with the
AI-only requirement enabled. If ComfyUI is unavailable, the workflow is not
ready, or an image is returned by a non-ComfyUI provider, the generation stage
fails closed; procedural and Wikimedia fallbacks are not accepted.

The first generated frame is retained as the continuity anchor. For each later
frame, SINTU submits that saved image as the reference input and records the
reference image ID plus the workflow-placeholder handoff in provenance. The
configured API workflow must actually connect the placeholder to a compatible
reference-conditioning graph. A successful upload/submission record is not
proof that the generated face or costume visually matches the anchor. Human
visual review across the complete storyboard remains required.

The executor currently generates storyboard still images only. It does not
claim cinematic motion, SDXL model compatibility, video rendering, voice/audio
production, or full 21-stage autonomous execution. The current Android/Termux
ComfyUI inference path has not passed on-device acceptance; do not treat CI or
an APK build as evidence of a real phone inference.


## Production-stage execution truthfulness

The Production Factory records a 21-stage ledger, but a specialist's passing
text response is not an audio file, edited timeline, subtitle asset, or branded
media package. Until verified local media executors are integrated, the runtime
fails closed rather than marking the `audio`, `editing`, `localization`, or
`branding` stages complete from text-only handoffs. These stages remain pending
or the run pauses for implementation/review; they must not be reported as
executed. The current AI storyboard image executor is separate and requires
real local ComfyUI inference. A successful reference upload/placeholder handoff
still does not prove visual identity consistency.


## Local Hindi narration executor

The production runtime now has a strict narration sub-executor that extracts only an explicitly headed `HINDI NARRATION`, `NARRATION SCRIPT`, or `VOICEOVER SCRIPT` section from an approved script. It enforces the existing 95% Devanagari threshold, invokes the local voice generator, and accepts only a saved, validated WAV whose reported engine is `Piper TTS`. An eSpeak fallback, remote/paid voice, missing file, symlink, or invalid WAV is rejected and any rejected local artifact is cleaned up.

This is **narration-only evidence**, not completion of the full 21-stage audio department. Background music, sound effects, dialogue alignment, mixing/loudness QA, and a verified final audio mix remain separate requirements. The executor must not be used to mark the complete audio stage as done until those requirements have real executors and evidence.


## Verified local audio assembly

The Owner-approved production media route now extracts only the explicit `HINDI NARRATION` block from the approved script when narration is not manually supplied. It uses the strict local Piper executor and rejects eSpeak/remote fallback. Background music is deliberately generated through the free SINTU Procedural Composer regardless of optional paid-provider environment settings; it is original procedural synthesis, **not an AI music model**.

Before video rendering, `app/audio_pipeline.py` creates an independent audio master from Piper narration, the procedural score, and original scene-triggered procedural sound effects. FFmpeg normalizes the mix to a -16 LUFS target / -1.5 dBTP ceiling and writes PCM 16-bit, 48 kHz, stereo WAV. FFprobe must verify the output codec, sample rate, channels and exact scene-timeline duration. A second FFmpeg EBU R128 analysis pass independently measures integrated loudness and true peak; output is rejected outside -18 to -14 LUFS or above -1.0 dBTP (target -16 LUFS / -1.5 dBTP). Narration longer than the timeline is rejected rather than silently truncated. The final video renderer receives this verified mix as one audio master, avoiding duplicate music/SFX generation.

The authenticated Owner media action can now complete the `audio` pipeline stage only after this mix has passed independent FFprobe checks. The MP4 render and delivery package remain separate stages. This is local narration + procedural score/SFX, not a trained AI music generator or a fully automated 21-stage audio department.


## Owner-verified post-production stage evidence

The Owner media action advances post-production checkpoints only after actual artifacts exist:

- **Editing:** the FFmpeg timeline render must return a verified MP4 and quality report.
- **Localization:** the delivery ZIP must contain the timed Hindi SRT; the checkpoint records cue count, timing, and whether captions were burned into the MP4. No translation languages are claimed unless separately present.
- **Branding:** the renderer must report the mandatory `SINTU AI YOUTUBE STUDIO` watermark and the verified delivery ZIP must contain the representative thumbnail.

The generic specialist run leaves audio, editing, localization and branding pending. A text-only specialist/checker handoff cannot mark those media stages complete. The authenticated Owner media action is the only path that advances them, and each completed transition requires evidence. This does not mean that full multitrack editing, translation, or autonomous thumbnail design is implemented; the current localization executor produces Hindi timed captions, and branding verification covers the existing watermark plus thumbnail artifact.
