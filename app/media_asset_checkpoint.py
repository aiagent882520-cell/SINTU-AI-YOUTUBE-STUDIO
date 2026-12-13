"""Integrity-checked checkpoints for generated media assets."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Iterable


_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
_METADATA_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")


def _checkpoint_metadata(value: Any) -> dict[str, str] | None:
    if value is None:
        return {}
    if not isinstance(value, dict) or len(value) > 12:
        return None
    normalized = {}
    for key, item in value.items():
        if (not isinstance(key, str) or not _METADATA_KEY_RE.fullmatch(key)
                or not isinstance(item, str) or not item or len(item) > 256):
            return None
        normalized[key] = item
    return normalized


def verify_media_asset_checkpoint(
    root: str | Path,
    checkpoint: Any,
    *,
    id_field: str,
    allowed_extensions: Iterable[str],
) -> tuple[dict[str, Any], Path] | None:
    """Return a checkpoint and safe path only when file identity and bytes match."""
    if not isinstance(checkpoint, dict):
        return None
    asset_id = checkpoint.get(id_field)
    filename = checkpoint.get("filename")
    provider = checkpoint.get("provider")
    digest = checkpoint.get("sha256")
    size = checkpoint.get("size_bytes")
    extensions = {str(item).lower() for item in allowed_extensions}
    metadata = _checkpoint_metadata(checkpoint.get("metadata"))
    if (metadata is None
            or not isinstance(asset_id, str) or not _ID_RE.fullmatch(asset_id)
            or not isinstance(filename, str) or Path(filename).name != filename
            or Path(filename).suffix.lower() not in extensions
            or filename != asset_id + Path(filename).suffix
            or not isinstance(provider, str) or not provider.strip()
            or not isinstance(digest, str) or not _SHA256_RE.fullmatch(digest)
            or isinstance(size, bool) or not isinstance(size, int) or size <= 0):
        return None
    base = Path(root)
    try:
        if base.is_symlink() or not base.is_dir():
            return None
        base_resolved = base.resolve(strict=True)
        candidate = base / filename
        if candidate.is_symlink() or not candidate.is_file():
            return None
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(base_resolved):
            return None
        stat = candidate.stat()
        if stat.st_size != size:
            return None
        hasher = hashlib.sha256()
        with candidate.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
        if hasher.hexdigest() != digest:
            return None
    except OSError:
        return None
    normalized = {
        id_field: asset_id,
        "filename": filename,
        "provider": provider.strip(),
        "sha256": digest,
        "size_bytes": size,
    }
    if metadata:
        normalized["metadata"] = metadata
    return normalized, candidate


def create_media_asset_checkpoint(
    root: str | Path,
    asset: Any,
    *,
    id_field: str,
    allowed_extensions: Iterable[str],
) -> tuple[dict[str, Any], Path]:
    """Create a content-addressed checkpoint from a newly generated safe asset."""
    if not isinstance(asset, dict):
        raise ValueError("Media generator returned an invalid asset record.")
    asset_id = asset.get(id_field)
    filename = asset.get("filename")
    provider = asset.get("provider")
    extensions = {str(item).lower() for item in allowed_extensions}
    metadata = _checkpoint_metadata(asset.get("metadata"))
    if (metadata is None
            or not isinstance(asset_id, str) or not _ID_RE.fullmatch(asset_id)
            or not isinstance(filename, str) or Path(filename).name != filename
            or Path(filename).suffix.lower() not in extensions
            or filename != asset_id + Path(filename).suffix
            or not isinstance(provider, str) or not provider.strip()):
        raise ValueError("Media generator returned an unsafe asset reference.")
    base = Path(root)
    if base.is_symlink() or not base.is_dir():
        raise ValueError("Media asset directory is unavailable or unsafe.")
    candidate = base / filename
    if candidate.is_symlink() or not candidate.is_file():
        raise ValueError("Generated media asset is missing or unsafe.")
    try:
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(base.resolve(strict=True)):
            raise ValueError("Generated media asset escaped its storage directory.")
        stat = candidate.stat()
        if stat.st_size <= 0:
            raise ValueError("Generated media asset is empty.")
        hasher = hashlib.sha256()
        with candidate.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(chunk)
    except OSError as exc:
        raise ValueError("Generated media asset could not be verified.") from exc
    checkpoint = {
        id_field: asset_id,
        "filename": filename,
        "provider": provider.strip(),
        "sha256": hasher.hexdigest(),
        "size_bytes": stat.st_size,
    }
    if metadata:
        checkpoint["metadata"] = metadata
    verified = verify_media_asset_checkpoint(
        base, checkpoint, id_field=id_field, allowed_extensions=extensions,
    )
    if verified is None:
        raise ValueError("Generated media asset failed checkpoint integrity validation.")
    return verified
