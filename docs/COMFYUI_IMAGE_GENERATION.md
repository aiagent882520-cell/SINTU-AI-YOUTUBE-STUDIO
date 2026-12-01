# SINTU local AI image generation (ComfyUI)

SINTU ships a ready-to-run ComfyUI API workflow. No custom workflow export is required for the default image path.

## Included
- Standard ComfyUI nodes: checkpoint loader, positive/negative CLIP encoders, latent canvas, KSampler, VAE decode and SaveImage.
- Portrait, landscape and square dimensions are injected at request time.
- First installed checkpoint is auto-selected. Set `COMFYUI_IMAGE_CHECKPOINT` to pin an exact filename.
- Server, node types and checkpoint availability are checked before AI is advertised as ready.
- AI-only mode fails closed. Procedural fallback is not generative AI; paid APIs remain disabled by default.

## Requirements
1. A computer/server capable of running ComfyUI and a compatible Stable Diffusion checkpoint. Model weights are not committed (large files and model-specific licences).
2. ComfyUI running on the same device as SINTU, or available through the supported local Docker host bridge.
3. A checkpoint installed under ComfyUI's `models/checkpoints`. SD 1.5 is a lighter starting point; SDXL needs substantially more memory.
4. Keep ComfyUI's API private. SINTU rejects arbitrary public URLs.

## Setup
1. Install ComfyUI using its official guide: https://docs.comfy.org/get_started
2. Place a checkpoint you are licensed to use in `ComfyUI/models/checkpoints/`.
3. Start ComfyUI and verify `http://127.0.0.1:8188/system_stats`.
4. In SINTU's private `.env`:
   ```dotenv
   COMFYUI_BASE_URL=http://127.0.0.1:8188
   COMFYUI_IMAGE_WORKFLOW_PATH=
   COMFYUI_IMAGE_CHECKPOINT=
   SINTU_IMAGE_GENERATION_MODE=ai
   ```
   Leave checkpoint blank to auto-select the first installed checkpoint. To pin one, set its exact filename.
5. Restart SINTU. Diagnostics must show ComfyUI reachable, nodes verified, no missing models and a selected checkpoint.
6. Generate a test image and inspect its JPEG and `.source.json` provenance record.

For a custom API-format workflow, set `COMFYUI_IMAGE_WORKFLOW_PATH`. It must contain `__SINTU_PROMPT__`, `__SINTU_WIDTH__` and `__SINTU_HEIGHT__`; optional placeholders are `__SINTU_NEGATIVE__`, `__SINTU_SEED__` and `__SINTU_CHECKPOINT__`.

## Android / Termux reality
Termux can host the SINTU dashboard, but a phone with limited RAM/storage is generally not a practical Stable Diffusion host. This code does not pretend a cloud GPU exists, silently open a public ComfyUI port, or download multi-gigabyte weights onto the phone. Until a compatible local ComfyUI server and model are actually running, diagnostics report AI generation unavailable. The bundled workflow removes manual JSON wiring; it does not remove hardware/model requirements.

## Verification
```bash
python -m pytest -q tests/test_comfyui_client.py
python scripts/live_e2e.py
```
Mocked CI validates workflow wiring/status. Real image generation is proven only after live ComfyUI inference on the target host.
