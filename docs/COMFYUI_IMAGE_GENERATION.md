# SINTU local AI image generation

SINTU's bundled image workflow is an SDXL checkpoint-based ComfyUI graph at
`config/comfyui/sdxl_image_api.json`. It uses ComfyUI `CLIPTextEncodeSDXL` nodes for both positive and negative
conditioning, with the requested image dimensions passed as SDXL original and
target dimensions. The graph also performs checkpoint loading, latent creation,
sampling, VAE decoding and image saving. This is an SDXL-specific conditioning
graph; the configured checkpoint must still be an actual compatible SDXL model. Model weights are not included in this repository.

**Important verification boundary:** ComfyUI's `/object_info` endpoint exposes the
installed checkpoint filename, not the checkpoint architecture. Matching the
configured filename (including `sd_xl_base_1.0.safetensors`) is therefore only an
installation/name check; it is not proof that the file contains SDXL weights.
SINTU does not infer model family from a filename. Before production use, verify
the checkpoint's trusted source and model metadata, then run a real image
inference with this exact SDXL graph and inspect the resulting image and
ComfyUI execution history. A workflow readiness probe or passing CI test alone
must never be reported as successful SDXL inference.

Production image generation defaults to real local AI. Procedural illustrations
are not AI and are available only through an explicit offline/test opt-in.
Wikimedia Commons images are real photographs, not generated images.

## Configure SDXL

1. Use a separately managed, supported Linux host with sufficient RAM, disk,
   and compatible GPU/driver or a deliberately accepted CPU-only setup.
2. Install ComfyUI and the licensed SDXL checkpoint
   `sd_xl_base_1.0.safetensors` in ComfyUI's `models/checkpoints` directory.
3. From the SINTU repository run:

   ```bash
   bash scripts/setup_comfyui_image.sh
   ```

   The script pins the SDXL workflow, local ComfyUI URL, AI-only generation
   mode and exact checkpoint filename in `.env`; it does not download model
   weights or install ComfyUI.
4. Start ComfyUI separately, restart SINTU, then inspect the image capability
   endpoint. It must report ComfyUI available and the exact selected checkpoint.
5. Generate a test image and inspect it before using it in production.

The bundled default workflow also uses this SDXL graph when
`COMFYUI_IMAGE_WORKFLOW_PATH` is blank. SINTU never chooses the first installed
checkpoint automatically. Set `COMFYUI_IMAGE_CHECKPOINT` to an exact filename
advertised by the local ComfyUI server. A missing or uninstalled checkpoint
makes the AI engine unavailable.

## Device constraints

ComfyUI and SDXL are not supported on the current Android/Termux phone setup.
The existing phone has limited available RAM and no CUDA; do not attempt to
install large diffusion weights there. Use a suitable separately managed host.
SINTU's ComfyUI client accepts loopback and the Docker host bridge only; do not
expose ComfyUI's unauthenticated port to the public internet. The read-only
engine probe blocks Termux and does not install software or download models.

## Strict documentary acceptance

The normal offline E2E can use explicitly labelled procedural output so CI
remains offline. That is not proof of generative-AI imagery. After configuring
ComfyUI and a Piper Hindi voice model, run:

```bash
python scripts/live_e2e.py --offline-video --require-ai-images --require-piper-voice
```

Strict mode fails unless all 15 scene images report the
`ComfyUI (local AI)` provider and narration reports `Piper TTS`. It rejects
procedural illustrations, Wikimedia photographs and eSpeak as substitutes.
The command renders locally; it does not publish or upload.

## Production documentary gate

The Production Factory documentary route requires exactly 15 unique scene
prompts and one ComfyUI image per scene. It rejects procedural and Wikimedia
substitutes. Scene images are passed to the animation renderer as full-frame
visual plates. Documentary narration separately requires the configured Hindi
Piper model. These gates do not install models automatically.

Real generated-image quality, character consistency, natural voice quality,
and actual inference performance still require a real host run and owner review.
CI mocks and offline procedural tests do not establish those properties.


## Reference-image consistency workflow

The optional `reference_image_id` field on `POST /api/images` accepts the ID of
an existing SINTU-managed JPEG image. The image is validated inside the managed
image directory, uploaded to ComfyUI's local `/upload/image` endpoint, and
passed into an owner-configured API workflow.

The bundled SDXL text-to-image workflow does not provide reference conditioning.
To enable this capability, configure a custom API workflow with a
`LoadImage.inputs.image` value of `__SINTU_REFERENCE_IMAGE__` and a connected
reference-conditioning path to `KSampler` or `KSamplerAdvanced`. The graph
must preserve the standard SINTU prompt, width, height, seed and checkpoint
inputs. ComfyUI's `/object_info` must advertise every node in the graph. The
image capabilities response exposes `reference_image_supported`; it remains
false until the custom graph is both available and structurally verified.

SINTU does not bundle or assume an IP-Adapter/ControlNet custom-node version or
model file. Use the exact nodes and licensed model files installed on the
ComfyUI host. A valid graph and successful upload are not proof of visual
identity consistency: generate several scenes and inspect character face,
wardrobe, age, and appearance before production approval. This API support does
not yet claim a finished UI character-library workflow.
