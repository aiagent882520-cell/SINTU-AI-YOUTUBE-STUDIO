import hashlib
from pathlib import Path

import pytest

from app.media_asset_checkpoint import (
    create_media_asset_checkpoint,
    verify_media_asset_checkpoint,
)


def _asset(tmp_path: Path, *, extension: str = ".wav") -> dict:
    asset_id = "a" * 32
    filename = asset_id + extension
    (tmp_path / filename).write_bytes(b"verified-media-bytes")
    return {
        "audio_id": asset_id,
        "filename": filename,
        "provider": "local-test-engine",
    }


def test_new_media_asset_checkpoint_records_size_and_sha256(tmp_path):
    asset = _asset(tmp_path)
    checkpoint, path = create_media_asset_checkpoint(
        tmp_path, asset, id_field="audio_id", allowed_extensions={".wav", ".mp3"},
    )
    assert checkpoint["size_bytes"] == path.stat().st_size
    assert checkpoint["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    verified = verify_media_asset_checkpoint(
        tmp_path, checkpoint, id_field="audio_id", allowed_extensions={".wav", ".mp3"},
    )
    assert verified is not None
    assert verified[0] == checkpoint
    assert verified[1] == path


def test_cached_checkpoint_rejects_modified_bytes_and_size(tmp_path):
    asset = _asset(tmp_path)
    checkpoint, path = create_media_asset_checkpoint(
        tmp_path, asset, id_field="audio_id", allowed_extensions={".wav"},
    )
    path.write_bytes(b"tampered-media")
    assert verify_media_asset_checkpoint(
        tmp_path, checkpoint, id_field="audio_id", allowed_extensions={".wav"},
    ) is None


@pytest.mark.parametrize("field,value", [
    ("sha256", "0" * 64),
    ("size_bytes", True),
    ("size_bytes", 0),
    ("filename", "../" + "a" * 32 + ".wav"),
    ("provider", ""),
])
def test_cached_checkpoint_rejects_invalid_metadata(tmp_path, field, value):
    asset = _asset(tmp_path)
    checkpoint, _ = create_media_asset_checkpoint(
        tmp_path, asset, id_field="audio_id", allowed_extensions={".wav"},
    )
    checkpoint[field] = value
    assert verify_media_asset_checkpoint(
        tmp_path, checkpoint, id_field="audio_id", allowed_extensions={".wav"},
    ) is None


def test_checkpoint_rejects_symlinked_asset(tmp_path):
    asset = _asset(tmp_path)
    checkpoint, path = create_media_asset_checkpoint(
        tmp_path, asset, id_field="audio_id", allowed_extensions={".wav"},
    )
    target = tmp_path / "outside.wav"
    target.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(target)
    assert verify_media_asset_checkpoint(
        tmp_path, checkpoint, id_field="audio_id", allowed_extensions={".wav"},
    ) is None


def test_music_checkpoint_supports_wav_and_mp3(tmp_path):
    for extension in (".wav", ".mp3"):
        asset_id = ("b" if extension == ".wav" else "c") * 32
        filename = asset_id + extension
        (tmp_path / filename).write_bytes(b"music-bytes")
        checkpoint, _ = create_media_asset_checkpoint(
            tmp_path,
            {"music_id": asset_id, "filename": filename, "provider": "local-music"},
            id_field="music_id",
            allowed_extensions={".wav", ".mp3"},
        )
        assert verify_media_asset_checkpoint(
            tmp_path, checkpoint, id_field="music_id",
            allowed_extensions={".wav", ".mp3"},
        ) is not None

def test_media_checkpoint_preserves_safe_speaker_metadata(tmp_path):
    asset = _asset(tmp_path)
    asset["metadata"] = {"voice_choice": "female"}
    checkpoint, _ = create_media_asset_checkpoint(
        tmp_path, asset, id_field="audio_id", allowed_extensions={".wav"},
    )
    assert checkpoint["metadata"] == {"voice_choice": "female"}
    verified = verify_media_asset_checkpoint(
        tmp_path, checkpoint, id_field="audio_id", allowed_extensions={".wav"},
    )
    assert verified is not None
    assert verified[0]["metadata"]["voice_choice"] == "female"


def test_media_checkpoint_rejects_invalid_metadata(tmp_path):
    asset = _asset(tmp_path)
    asset["metadata"] = {"voice_choice": ["female"]}
    with pytest.raises(ValueError, match="unsafe asset reference"):
        create_media_asset_checkpoint(
            tmp_path, asset, id_field="audio_id", allowed_extensions={".wav"},
        )
