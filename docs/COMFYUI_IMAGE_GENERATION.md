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

The default SINTU configuration includes bundled `sd15` and `sdxl` API workflows. When `COMFYUI_IMAGE_WORKFLOW_PATH` is blank, SINTU selects `workflows/comfyui/sd15_image_api.json` by default; set `COMFYUI_IMAGE_WORKFLOW_PRESET=sdxl` to select the native SDXL graph with `CLIPTextEncodeSDXL` conditioning. The SDXL graph uses the same prompt, negative-prompt, dimension, seed and checkpoint placeholders. SINTU checks ComfyUI's advertised checkpoint list and selects the first installed checkpoint unless `COMFYUI_IMAGE_CHECKPOINT` pins an exact installed filename. `scripts/setup_comfyui_image.sh` configures the bundled SDXL workflow in AI-only mode.

The bundled default supports prompt, negative prompt, portrait/landscape/square dimensions, random seed, KSampler inference and local SaveImage output. Model weights are deliberately not included because of size and model-specific licensing. A real inference still requires ComfyUI and a compatible checkpoint to be installed and running.

For the bundled default, keep `COMFYUI_IMAGE_WORKFLOW_PATH=` blank and set `COMFYUI_IMAGE_WORKFLOW_PRESET=sd15` or `sdxl`. Set `COMFYUI_IMAGE_CHECKPOINT=` blank for auto-selection, or use the exact model filename. Set `SINTU_IMAGE_GENERATION_MODE=ai` to require generative AI and reject procedural fallback. Diagnostics expose the selected checkpoint and fail closed when no checkpoint is installed.


## Character reference consistency

Character consistency is an optional, separately configured ComfyUI workflow; SINTU does not bundle or download IPAdapter/Redux custom nodes or their model weights. Configure the ordinary image workflow first, then export a ComfyUI **API-format** workflow and set its path in `COMFYUI_IMAGE_CONSISTENCY_WORKFLOW_PATH`.

The reference workflow must:
- contain exactly one `LoadImage` node whose `image` input is `__SINTU_REFERENCE_IMAGE__`;
- connect that node's image output into an installed IPAdapter, Redux, or reference-conditioning node;
- connect the conditioning node's output into a downstream generation node (for example, the sampler's model or conditioning input);
- contain `__SINTU_PROMPT__`, `__SINTU_WIDTH__`, and `__SINTU_HEIGHT__` placeholders, and use model/custom nodes that are installed and advertised by the running ComfyUI server.

SINTU checks the graph connections and installed node/model choices before reporting reference consistency as available. At generation time, it uploads the selected local reference image to ComfyUI, replaces the reference placeholder with the returned input filename, and submits the graph. The resulting image sidecar records the reference image ID and that reference-conditioned workflow was used. The check verifies graph wiring and runtime availability; it cannot guarantee visual identity similarity. Review a multi-scene contact sheet manually before release.

Use the image generation API/UI's `reference_image_id` field to select a previously generated SINTU image as the character reference. Both the base image workflow and the reference-consistency workflow must be ready. A missing or disconnected conditioning graph fails closed; SINTU will not silently substitute an ordinary prompt-only image.


The `POST /api/images` request accepts an optional `reference_image_id` containing a previously generated SINTU image ID (32 lowercase hexadecimal characters). The API forwards this ID into the same fail-closed reference-conditioned generation path; malformed IDs are rejected by request validation.

## Manual character-consistency contact sheet

After generating images with the same reference image ID, create a provenance-filtered
review sheet:

```bash
python scripts/reference_contact_sheet.py \
  --image-dir generated_images \
  --reference-id YOUR_32_CHARACTER_IMAGE_ID \
  --output reports/character-reference-review.jpg
```

The tool includes only decodable images whose `.source.json` sidecar records that
exact `reference_image_id`. The sheet prints each image ID and recorded source.
It deliberately provides no automated identity score: compare face, clothing,
silhouette, age cues, and other character traits manually before approving scenes.


## Separate Linux/NVIDIA host and secure Termux connection

The Android phone audit showed about 1.48 GiB available RAM. Do not download
SDXL weights or attempt a CPU diffusion install on that phone. The supported
path is to run ComfyUI on a separate Linux/NVIDIA host and connect from Termux
through an SSH local-forward. The SSH tunnel makes the remote service appear
at the phone's loopback address, so SINTU's existing local-only URL allowlist
does not need to be weakened.

### 1. Read-only host preflight

On the Linux host, clone/update the SINTU repository and run:

```bash
python scripts/comfyui_host_preflight.py
```

The SDXL host profile requires Linux, 16 GiB currently available system RAM,
40 GiB free disk, a working NVIDIA driver/ `nvidia-smi`, and at least 10 GiB
VRAM on one GPU. These are conservative admission checks, not a guarantee of
speed or quality. The script is read-only: it never installs software,
downloads model weights, or starts ComfyUI.

### 2. Install ComfyUI on the eligible host

Use a dedicated account and Python virtual environment. Install a PyTorch build
whose CUDA runtime matches the installed NVIDIA driver using the official
PyTorch install selector, then install ComfyUI's pinned requirements. Verify
`python -c "import torch; print(torch.cuda.is_available())"` returns `True`
before proceeding. Follow the current ComfyUI installation instructions for
the host's supported Python version; do not copy a random CUDA wheel command
from an unrelated machine.

Start ComfyUI bound to loopback only:

```bash
cd ~/ComfyUI
. .venv/bin/activate
python main.py --listen 127.0.0.1 --port 8188
```

Do not bind to `0.0.0.0`, create a public port-forward, or expose the
unauthenticated ComfyUI API to the internet. Place a legally obtained,
license-reviewed `sd_xl_base_1.0.safetensors` checkpoint in
`~/ComfyUI/models/checkpoints/`. Model weights are intentionally not bundled
or silently downloaded by SINTU.

### 3. Connect from Termux without opening a public port

Install OpenSSH in Termux if needed, then run from the SINTU repository:

```bash
bash scripts/comfyui_ssh_tunnel.sh <linux-host-or-vpn-ip> <ssh-user>
```

Use SSH key authentication and a trusted private network/VPN. Keep the tunnel
process running. It binds only `127.0.0.1:8188` on the phone and forwards to
`127.0.0.1:8188` on the Linux host. Do not paste SSH passwords or private
keys into chat.

In a second Termux session, configure SINTU's existing SDXL workflow:

```bash
bash scripts/setup_comfyui_image.sh
```

The setup script preserves unrelated `.env` entries and sets mode 0600.
Restart SINTU, then verify the image status endpoint reports ComfyUI reachable,
the SDXL workflow valid, required nodes verified, and an installed checkpoint.
If any check fails, image generation remains unavailable rather than silently
falling back to procedural art.

### 4. Real acceptance

Run the strict documentary acceptance command only after the live host and
Piper Hindi voice are configured:

```bash
python scripts/live_e2e.py --offline-video --require-ai-images --require-piper-voice
```

All 15 scenes must report the ComfyUI local-AI provider and Piper TTS. This
does not prove visual identity consistency; use the reference workflow and
manual contact-sheet review for that. It also does not publish to YouTube.


### Guarded Linux installer (manual Owner-run action)

After `python scripts/comfyui_host_preflight.py` reports
`eligible_for_manual_install`, the host owner may run:

```bash
bash scripts/install_comfyui_linux.sh
```

The script is intentionally interactive: it requires typing `INSTALL`, refuses
Termux/root/unsupported hosts, refuses to overwrite an existing ComfyUI folder,
creates an isolated Python 3.13 (or 3.12) environment, installs the official
ComfyUI source and CUDA 13.0 PyTorch wheels, installs ComfyUI requirements,
and verifies that PyTorch can actually see the NVIDIA GPU. It does not upgrade
the NVIDIA driver or download any model weights. If the installed driver is
not compatible with CUDA 13.0, the CUDA verification fails; use the official
ComfyUI/PyTorch instructions to choose a compatible driver and wheel before
retrying.

Start the already-installed server with:

```bash
bash scripts/run_comfyui_linux.sh
```

The launcher refuses CPU fallback and binds only to `127.0.0.1:8188`.
Use the SSH tunnel from the Termux phone to connect. The installer is a
manual host-side action; GitHub CI does not run it and cannot prove GPU
inference on the Owner's hardware.

Official upstream installation instructions:
https://github.com/Comfy-Org/ComfyUI/blob/master/docs/installation.md


## Optional tiny local text model on Android/Termux

The device's measured available RAM is far below what this project requires
for diffusion, but a small 0.6B GGUF text model can be attempted separately.
It is not the SINTU master reasoning brain, cannot generate images/video, and
may be slow or be stopped by Android memory management.

The optional Qwen3-0.6B Q4_K_M file is approximately 484 MB. Its published
SHA-256 is pinned in the setup script and checked before the model is installed.
The upstream Qwen3 model is Apache-2.0 licensed; the quantized file is hosted by
the LM Studio Community repository. Review the upstream model card and hosting
repository before use.

In Termux, from the SINTU repository:

```bash
bash scripts/setup_llama_termux.sh
bash scripts/test_llama_termux.sh
```

The installer checks live available RAM and free storage, requires typing
`DOWNLOAD`, verifies GGUF magic and SHA-256, and stores the model under
`~/.sintu/models`. It requires an already installed `llama-server`; it does
not compile llama.cpp or install packages. The smoke test starts its own
loopback-only server, requests one real chat completion, then stops only that
process. For manual use, run `bash scripts/start_llama_termux.sh`; the server
binds to `127.0.0.1:8080`, never to a public interface.

This tiny model is suitable only for lightweight local experiments. Keep
research, fact-checking, production decisions and Owner approvals in SINTU's
governed workflow; do not trust this small model as the final source of truth.
