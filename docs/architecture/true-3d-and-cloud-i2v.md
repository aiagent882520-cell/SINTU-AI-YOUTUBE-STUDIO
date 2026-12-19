# True 3D and cloud image-to-video architecture

## Current phone boundary

The Android/Termux device is the controller and lightweight FFmpeg compositor. It is
not the Blender ocean-simulation or local video-diffusion worker: the measured device
has about 1.37 GB available RAM, which is below a practical desktop Blender/video-model
rendering target. Do not attempt a heavy local ocean simulation on the phone.

## Blender worker (optional PC)

- Blender remains optional and local/free on a separate PC worker.
- The worker owns Blender executable, vessel mesh assets, rigging, propeller rotation,
  ocean simulation, lighting and spline camera flythrough.
- Termux may submit a job and retrieve a finished MP4 only after a future authenticated
  worker transport is implemented. The existing local Blender endpoint is not a
  remote PC-worker integration and does not yet create a detailed cargo vessel/ocean.

## Veo 3.1 Lite I2V connector boundary

- Module: `app/video_connectors/veo_i2v.py`.
- Model ID: `veo-3.1-lite-generate-001`; image-to-video supports 4/6/8-second clips,
  16:9 or 9:16, and 720p/1080p according to current Google model documentation.
- The module currently validates and builds a Vertex AI request payload only. It
  deliberately sends no request, uploads no image, and incurs no charge.
- Execution is disabled until all of the following are true: Owner explicitly approves
  paid media, the existing SINTU paid-upgrade policy permits it, `ENABLE_PAID_MEDIA_GENERATION=true`,
  `ENABLE_VEO_I2V=true`, Google Cloud project/location and credentials are configured,
  and a Cloud Storage output URI is provided. A separately tested long-running
  Vertex AI submit/poll/download adapter is still required.
- Do not treat Cloudflare FLUX image generation or FFmpeg Ken Burns as generative video.

## Delivery composition

The current Phase 2 final renderer remains the zero-cost compositor: every still image
is given a per-scene Ken Burns transform; narration is mixed with an FFmpeg-generated
harmonic ambient drone at -18 dB; SRT captions are burned in; and FFprobe must confirm
both audio and video streams. This is camera motion over still images, not true 3D or
AI-generated motion.
