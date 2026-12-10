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


## Android Termux CPU launcher

For an existing Termux ComfyUI checkout, SINTU now provides
`scripts/start_comfyui_termux.py`. Run it from the SINTU repository with the
same Python environment that has ComfyUI's dependencies:

```bash
COMFYUI_ROOT="$HOME/ComfyUI" python scripts/start_comfyui_termux.py
```

The launcher applies the Android tokenizers compatibility aliases used by the
Termux setup, binds only to loopback, disables custom nodes and async/pinned
memory paths, requests FP16 model weights with an FP32 VAE, and refuses to
start when `MemAvailable` is below 2048 MiB by default. The threshold can be
raised with `SINTU_COMFYUI_MIN_AVAILABLE_MB`; it cannot be lowered below
512 MiB. It does not install dependencies, change the ComfyUI checkout, or
download weights.

**Important:** this is a guarded startup helper, not a low-memory inference
engine. ComfyUI CPU mode disables its VRAM offload state, and its CPU dtype
policy may cast FP16 weights to FP32 for computation. Passing the memory gate
does not prove that the checkpoint will load or that an image can be rendered.
A successful image-generation acceptance still requires a real output file
and SINTU provenance record on the target Android device.


## Experimental ARM64 CPU FP16 mode

The Termux launcher has an opt-in diagnostic path:

```bash
SINTU_TERMUX_EXPERIMENTAL_CPU_FP16=1 python scripts/start_comfyui_termux.py
```

It patches only ComfyUI's CPU `should_use_fp16` policy after importing
`comfy.model_management`, and only on ARM64. The default remains unchanged.
This is an experimental attempt to avoid the CPU policy's FP32 UNet cast; it
is **not** proof that full SD1.5 inference fits, is numerically stable, or
produces a valid image. Keep the FP32 VAE. Do not lower the launcher's memory
gate to force startup. Acceptance still requires a real saved SD1.5 image,
valid image decoding, and recorded ComfyUI/checkpoint provenance on the phone.
