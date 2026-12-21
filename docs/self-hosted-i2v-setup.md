# Self-hosted image-to-video (free mode)

I2V Studio uses an owner-operated ComfyUI GPU server. No paid API is required by this adapter. GPU hardware, electricity and hosting may still cost money. A GPU and compatible model/workflow must be installed separately; the Android phone alone is not a GPU server.

1. On your own GPU machine install ComfyUI and a compatible image-to-video model and nodes. Export a working **API-format** workflow (not the editor canvas JSON).
2. In the exported node inputs replace the source image filename with `{{IMAGE}}` and the positive motion prompt with `{{PROMPT}}`. The workflow must save an MP4 in ComfyUI output. Use only workflows and custom nodes you trust.
3. Put that JSON on the SINTU server and configure its environment:
```env
SINTU_ZERO_COST_MODE=true
ALLOW_PAID_UPGRADES=false
COMFYUI_BASE_URL=http://127.0.0.1:8188
SINTU_I2V_WORKFLOW=/absolute/path/to/i2v-api.json
```
Use the actual private GPU address instead of localhost if on a separate machine. Public hosts require HTTPS. Do not expose an unauthenticated ComfyUI port to the internet. Restart SINTU after changing environment variables.
4. Open /studio-flow, I2V, upload an image, enter motion instructions, create a motion plan, then generate. The text planner does not inspect image pixels. The image is uploaded to the configured GPU server when generation is requested. Poll for completion and preview the returned MP4.

A motion plan is not a generated video. FFmpeg timeline motion is not AI I2V. A working GPU workflow is required; no video is guaranteed without one. Paid providers remain separately locked.
