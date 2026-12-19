"""Veo 3.1 Lite image-to-video connector contract (scaffold only).

This module deliberately performs no network calls. The API adapter is not activated
until SINTU owner approval, paid-upgrade policy, project/location, OAuth credentials,
and a Cloud Storage output URI are configured and separately tested.
"""
from __future__ import annotations

import base64
import os

from ..policy import paid_upgrades_allowed

MODEL_ID = "veo-3.1-lite-generate-001"
SUPPORTED_DURATIONS = {4, 6, 8}
SUPPORTED_ASPECTS = {"16:9", "9:16"}
SUPPORTED_RESOLUTIONS = {"720p", "1080p"}


def connector_status() -> dict:
    approved = (
        os.getenv("ENABLE_PAID_MEDIA_GENERATION", "").strip().lower() == "true"
        and os.getenv("ENABLE_VEO_I2V", "").strip().lower() == "true"
        and paid_upgrades_allowed()
    )
    configured = all(os.getenv(key, "").strip() for key in (
        "GOOGLE_CLOUD_PROJECT", "GOOGLE_CLOUD_LOCATION",
        "GOOGLE_APPLICATION_CREDENTIALS", "SINTU_VEO_OUTPUT_GCS_URI",
    ))
    return {
        "provider": "Google Vertex AI Veo 3.1 Lite",
        "model": MODEL_ID,
        "task": "image-to-video",
        "approved": approved,
        "credentials_configured": configured,
        "ready_for_submission": False,
        "active": False,
        "zero_cost": False,
        "note": "Connector contract scaffold only. No API request is sent; paid execution remains locked pending Owner approval and a separately validated Vertex AI adapter.",
    }


def build_request(prompt: str, image_bytes: bytes, mime_type: str,
                  aspect_ratio: str, resolution: str, duration_seconds: int) -> dict:
    """Build the documented Veo I2V payload without sending or billing a request."""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 3000:
        raise ValueError("Veo prompt must contain 1 to 3000 characters.")
    if not isinstance(image_bytes, bytes) or not image_bytes or len(image_bytes) > 20 * 1024 * 1024:
        raise ValueError("Veo input image must be 1 byte to 20 MB.")
    if mime_type not in {"image/png", "image/jpeg"}:
        raise ValueError("Veo image MIME type must be image/png or image/jpeg.")
    if aspect_ratio not in SUPPORTED_ASPECTS or resolution not in SUPPORTED_RESOLUTIONS:
        raise ValueError("Unsupported Veo aspect ratio or resolution.")
    if duration_seconds not in SUPPORTED_DURATIONS:
        raise ValueError("Veo 3.1 Lite duration must be 4, 6 or 8 seconds.")
    return {
        "instances": [{
            "prompt": prompt.strip(),
            "image": {
                "bytesBase64Encoded": base64.b64encode(image_bytes).decode("ascii"),
                "mimeType": mime_type,
            },
        }],
        "parameters": {
            "storageUri": os.getenv("SINTU_VEO_OUTPUT_GCS_URI", "").strip(),
            "sampleCount": 1,
            "aspectRatio": aspect_ratio,
            "durationSeconds": duration_seconds,
            "resolution": resolution,
        },
    }


def submit(*_args, **_kwargs):
    """Fail closed until the separately reviewed Vertex AI operation adapter exists."""
    status = connector_status()
    if not status["approved"]:
        raise PermissionError("Veo I2V is locked: Owner approval and paid-upgrade policy are required.")
    raise RuntimeError("Veo I2V request adapter is intentionally not implemented yet; no paid request was sent.")
