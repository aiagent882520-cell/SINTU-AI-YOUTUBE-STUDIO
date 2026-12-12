#!/usr/bin/env python3
"""Build a provenance-labelled contact sheet for manual character-consistency review.

This tool does not score or claim identity similarity. It groups generated assets
by their recorded reference_image_id so an owner can inspect visual drift.
"""
import argparse
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

SUPPORTED = {".jpg", ".jpeg", ".png", ".webp"}
THUMB = (320, 300)
CARD = (360, 390)
COLUMNS = 3
GAP = 18


def _metadata(image_path):
    sidecar = image_path.with_suffix(".source.json")
    try:
        value = json.loads(sidecar.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def collect_reference_images(image_dir, reference_id):
    """Return only decodable images whose provenance explicitly matches reference_id."""
    root = Path(image_dir).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Image directory does not exist.")
    if len(reference_id) != 32 or any(c not in "0123456789abcdef" for c in reference_id):
        raise ValueError("Reference ID must be 32 lowercase hexadecimal characters.")
    matches = []
    for path in sorted(root.iterdir()):
        if path.suffix.lower() not in SUPPORTED or path.is_symlink() or not path.is_file():
            continue
        metadata = _metadata(path)
        if metadata.get("reference_image_id") != reference_id:
            continue
        try:
            with Image.open(path) as image:
                image.verify()
            with Image.open(path) as image:
                image.load()
                matches.append((path, metadata, image.convert("RGB").copy()))
        except (OSError, ValueError, Image.DecompressionBombError):
            continue
    return matches


def build_contact_sheet(image_dir, reference_id, output):
    matches = collect_reference_images(image_dir, reference_id)
    if not matches:
        raise ValueError("No valid generated images with this reference ID were found.")
    rows = (len(matches) + COLUMNS - 1) // COLUMNS
    sheet = Image.new("RGB", (GAP + COLUMNS * (CARD[0] + GAP),
                              GAP + rows * (CARD[1] + GAP)), "white")
    draw = ImageDraw.Draw(sheet)
    for index, (path, metadata, image) in enumerate(matches):
        x = GAP + (index % COLUMNS) * (CARD[0] + GAP)
        y = GAP + (index // COLUMNS) * (CARD[1] + GAP)
        fitted = ImageOps.contain(image, THUMB)
        preview = Image.new("RGB", THUMB, "#eeeeee")
        preview.paste(fitted, ((THUMB[0] - fitted.width) // 2,
                               (THUMB[1] - fitted.height) // 2))
        sheet.paste(preview, (x + (CARD[0] - THUMB[0]) // 2, y + 12))
        source = str(metadata.get("source") or metadata.get("provider") or "unknown")
        draw.text((x + 10, y + 325), f"Image: {path.stem[:32]}", fill="black")
        draw.text((x + 10, y + 345), f"Source: {source[:44]}", fill="black")
        draw.text((x + 10, y + 365), f"Reference: {reference_id}", fill="black")
    destination = Path(output).expanduser().resolve()
    if destination == Path(image_dir).expanduser().resolve():
        raise ValueError("Output must be a file path, not the image directory.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(destination, format="JPEG", quality=92, optimize=True)
    return {"output": str(destination), "reference_image_id": reference_id,
            "image_count": len(matches),
            "image_ids": [path.stem for path, _, _ in matches],
            "manual_review_required": True,
            "similarity_score": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image-dir", default="generated_images")
    parser.add_argument("--reference-id", required=True)
    parser.add_argument("--output", default="reference_contact_sheet.jpg")
    args = parser.parse_args()
    try:
        result = build_contact_sheet(args.image_dir, args.reference_id, args.output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
