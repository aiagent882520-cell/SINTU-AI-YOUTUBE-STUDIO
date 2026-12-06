# Local ComfyUI workflows for SINTU

The bundled SDXL image API workflow is
`config/comfyui/sdxl_image_api.json`. It uses the SDXL-specific `CLIPTextEncodeSDXL` nodes for positive and negative
conditioning and requires an explicitly selected installed checkpoint through
`COMFYUI_IMAGE_CHECKPOINT`. The setup script pins
`sd_xl_base_1.0.safetensors`; model weights are not included. ComfyUI's installed-model list confirms only the filename, not the
checkpoint architecture. Do not treat that name as proof of SDXL: verify the
checkpoint's trusted source/metadata and complete a real inference with this
graph before production use. CI and readiness probes do not prove inference.

Place custom ComfyUI **API-format** workflow exports here only when deliberately
overriding the bundled workflow. The video graph is model/node specific; SINTU
does not invent a generic ComfyUI video graph. Validate a custom graph in
ComfyUI before configuring it in SINTU.

Do not install ComfyUI, PyTorch, custom nodes, or diffusion weights inside the
current Android/Termux phone environment. SINTU's read-only engine probe blocks
Termux. Use a separately managed host with compatible hardware, drivers, RAM,
disk and model licensing. A CPU-only host may be extremely slow and memory
intensive; probe eligibility is not proof that inference will succeed.

The ComfyUI listener should remain loopback-only. Never expose the unauthenticated
ComfyUI port to the public internet. Do not commit model weights, private
workflows, tokens, or generated media.


## Reference-image character conditioning

SINTU can pass a previously generated, managed image to a custom ComfyUI image
workflow through the optional `reference_image_id` field on `POST /api/images`.
The bundled SDXL text-to-image graph does **not** include reference conditioning,
so the default capability is reported as unavailable.

To enable it, export a ComfyUI API-format workflow that:
- has a `LoadImage` node whose `inputs.image` value is exactly
  `__SINTU_REFERENCE_IMAGE__`;
- connects that LoadImage output through the chosen reference-conditioning
  graph (for example, a locally installed IP-Adapter or ControlNet workflow)
  to a `KSampler` or `KSamplerAdvanced` node;
- retains SINTU's normal prompt, dimensions, seed, and checkpoint placeholders;
- uses only locally installed nodes and licensed model files.

Configure the custom workflow with `COMFYUI_IMAGE_WORKFLOW_PATH`. SINTU checks
that every node type exists in ComfyUI's `/object_info`, verifies the reference
LoadImage-to-sampler connection, uploads only a validated SINTU-managed JPEG to
ComfyUI's local `/upload/image` endpoint, and records the reference asset ID
with the generated image provenance. Unsupported or incomplete graphs fail
closed; no text-only or procedural fallback is substituted.

This verifies graph structure and installed node names, not visual identity
similarity. Character/wardrobe consistency still requires real multi-scene
inference and owner review. The phone-only Termux environment is not the
ComfyUI inference host.
