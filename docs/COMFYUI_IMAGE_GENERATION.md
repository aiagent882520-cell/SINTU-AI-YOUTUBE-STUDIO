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

## AI-first generation policy

SINTU defaults `SINTU_IMAGE_GENERATION_MODE` to `ai`. The Studio's **Generate AI Image**
action is enabled only when the local ComfyUI workflow and required checkpoint are
verified. If ComfyUI is unavailable, the API returns an explicit unavailable error;
it does not silently substitute procedural illustrations or Wikimedia photographs.
Set `SINTU_IMAGE_GENERATION_MODE=procedural` only when the Owner deliberately
wants an offline illustration for a non-AI test. Procedural output remains labelled
as illustration and never counts toward AI image acceptance.

The `/api/images` request defaults to `engine: "ai"` and the Studio always forces
that mode for its Generate AI action, even if an old environment setting selected
procedural art. A caller must explicitly request `engine: "illustration"` to use
the offline procedural renderer; character-reference batches are always AI-only.

The Owner can inspect `GET /api/images/capabilities`: `ai_available` is the
generation readiness signal; `local_available` only means the offline illustration
fallback exists and must not be interpreted as AI readiness.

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


## Strict documentary media acceptance

The normal offline E2E can use explicitly labelled local fallbacks so CI remains
fully offline. That is not proof of generative-AI imagery or natural narration.
After configuring ComfyUI and a Piper Hindi voice model, run:

```bash
python scripts/live_e2e.py --offline-video --require-ai-images --require-piper-voice
```

This strict mode fails unless **all 15 scene images** report the
`ComfyUI (local AI)` provider and the narration engine reports `Piper TTS`.
It rejects procedural illustrations, Wikimedia photographs, and eSpeak as
substitutes for those two acceptance requirements. The JSON result records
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


## Direct live ComfyUI image acceptance

After the local ComfyUI server and checkpoint are configured, run one isolated
real inference before attempting a full documentary:

```bash
python scripts/live_e2e.py --generate-image --topic "प्राचीन भारतीय किले का सिनेमाई दृश्य"
```

This is an explicit live operation, not part of ordinary offline CI. It first
requires the ComfyUI workflow to be reachable and valid, then generates one
scene image and independently decodes the saved JPEG. Acceptance requires
the exact `ComfyUI (local AI)` provider, 1360x768 dimensions, a non-empty
image file, and a matching provenance sidecar. Procedural art and Wikimedia
photographs are rejected. The report includes the local file path and byte
count. No upload, publication, paid provider, or remote ComfyUI endpoint is
used.


## Character Bible continuity (current capability boundary)

The approved Production Factory media request accepts an optional
character_bible text field. If omitted, it looks for an approved deliverable
whose title contains "Character Bible". The same bounded identity description
is added to every scene image prompt, and the selected description plus the
final scene prompts are retained in the local media-generation delivery metadata.

This is **prompt-level continuity guidance only**. It can help keep recurring
character descriptions consistent, but it does not guarantee matching faces or
pixel-level identity across independently generated images. Reference-image
conditioning (for example, a validated IP-Adapter/FaceID workflow with uploaded
reference assets) is not yet integrated or accepted. Do not mark character visual
consistency as complete until that workflow is implemented and real multi-scene
inference is reviewed by the Owner.



## Reference-image conditioning preflight

The ComfyUI health response now includes a fail-closed
`reference_conditioning` diagnostic. It reports support only when the selected
API workflow contains a `LoadImage` node using the
`__SINTU_REFERENCE_IMAGE__` placeholder, an IPAdapter/FaceID node wired to
that loader's image output, and both node types are present in ComfyUI's live
`/object_info` inventory. The inventory must also advertise the `LoadImage`
`image` input and an `image` or `reference_image` socket on each conditioning
node; a workflow link to an unsupported socket is rejected.

This is a structural preflight, **not yet reference-image upload or inference**.
It does not guarantee character identity consistency and does not change the
image generation request. Until a reference asset is safely uploaded, injected
into the validated workflow, generated across multiple scenes, and reviewed,
the product must continue to report character consistency as PARTIAL.


## Safe local reference image upload

`upload_reference_image()` now provides a bounded backend primitive for PNG, JPEG and WebP reference assets. It rejects empty, oversized, mismatched-signature and unsupported files before network access, posts multipart data only to the configured loopback ComfyUI endpoint, and validates the returned filename/subfolder/type metadata. The upload helper is not yet exposed as an authenticated Owner API or wired into a generation workflow; reference conditioning and identity consistency remain unaccepted until those steps and real multi-scene inference are tested.


When a caller supplies reference-image bytes to `generate_image_bytes(..., reference_image_bytes=...)`, the client now requires a passing installed-node reference-conditioning preflight, uploads the asset through the bounded local upload helper, and replaces exactly one `LoadImage.inputs.image` sentinel with the returned safe input filename/subfolder. It rejects absent/duplicate sentinels and unsafe metadata. This is a backend integration seam only: no public Owner upload endpoint, UI workflow, installed IPAdapter/FaceID model, or real reference-conditioned multi-scene inference is claimed.


### Owner reference-image API

The backend now exposes `POST /api/images/reference` for an authenticated Owner to upload one JPEG as a reusable reference. The streaming endpoint caps uploads at 10 MB, checks the JPEG signature and decoded format, limits decoded dimensions to 40 megapixels, and writes atomically into the managed image directory. It returns an opaque `image_id`; pass that ID as `reference_image_id` to `POST /api/images`. Non-Owners are rejected. This API path is covered by mocked/local endpoint tests; a live Android upload and ComfyUI IPAdapter/FaceID inference remain unverified.


### Sequential multi-scene character batch

`POST /api/images/character-scenes` accepts an Owner-approved `reference_image_id`, 1–6 scene prompts, and an aspect ratio. It runs scenes sequentially through local ComfyUI, reuses the same saved JPEG bytes for each scene, and refuses procedural or paid fallback when ComfyUI is unavailable. The response labels identity consistency as `reference_conditioning_requested_not_visually_verified`; prompt/reference wiring is not proof that the model preserves the same identity. Endpoint tests cover sequential reuse, unavailable-ComfyUI fail-closed behavior, and the six-scene cap. Actual installed IPAdapter/FaceID inference and human visual review are still required.
