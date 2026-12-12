import json
from pathlib import Path

import pytest
from PIL import Image

from scripts.reference_contact_sheet import (
    build_contact_sheet,
    collect_reference_images,
)

REFERENCE_ID = "a" * 32


def _asset(root: Path, image_id: str, reference_id=REFERENCE_ID):
    path = root / f"{image_id}.jpg"
    Image.new("RGB", (120, 80), "navy").save(path, format="JPEG")
    path.with_suffix(".source.json").write_text(json.dumps({
        "image_id": image_id,
        "reference_image_id": reference_id,
        "source": "ComfyUI reference-conditioned workflow",
    }), encoding="utf-8")
    return path


def test_contact_sheet_groups_only_images_with_matching_reference(tmp_path):
    first = _asset(tmp_path, "1" * 32)
    second = _asset(tmp_path, "2" * 32)
    _asset(tmp_path, "3" * 32, "b" * 32)
    found = collect_reference_images(tmp_path, REFERENCE_ID)
    assert [item[0] for item in found] == [first, second]


def test_contact_sheet_writes_review_artifact_and_disclaims_similarity(tmp_path):
    _asset(tmp_path, "4" * 32)
    output = tmp_path / "review" / "contact.jpg"
    result = build_contact_sheet(tmp_path, REFERENCE_ID, output)
    assert output.is_file()
    with Image.open(output) as image:
        assert image.format == "JPEG"
        assert image.width > 0 and image.height > 0
    assert result["image_count"] == 1
    assert result["manual_review_required"] is True
    assert result["similarity_score"] is None


def test_contact_sheet_rejects_invalid_reference_id(tmp_path):
    with pytest.raises(ValueError, match="32 lowercase hexadecimal"):
        collect_reference_images(tmp_path, "not-an-id")


def test_contact_sheet_rejects_empty_reference_group(tmp_path):
    with pytest.raises(ValueError, match="No valid generated images"):
        build_contact_sheet(tmp_path, REFERENCE_ID, tmp_path / "empty.jpg")
