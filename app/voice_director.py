"""Character-stable, capability-honest Hindi dialogue production.

The built-in profiles describe only the two adult Hindi Piper voices currently
supported by voice_generator. Other age groups fail closed until a compatible
local model is installed and explicitly added to the verified profile registry.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Any

from . import voice_generator

EMOTIONS = frozenset({
    "happy", "sad", "angry", "fearful", "curious", "surprised",
    "calm", "hopeful", "serious", "whispering", "neutral",
})

# Do not infer child/teen/elderly suitability from an adult model's gender.
# Add a profile only after its model and age/gender capabilities are verified.
VOICE_PROFILES: dict[str, dict[str, Any]] = {
    "pratham-adult-male": {
        "profile_id": "pratham-adult-male",
        "display_name": "Pratham",
        "speaker": "male",
        "gender": "male",
        "age_groups": frozenset({"adult"}),
        "roles": None,
        "supported_emotions": frozenset(),
        "engine": "Piper TTS",
    },
    "priyamvada-adult-female": {
        "profile_id": "priyamvada-adult-female",
        "display_name": "Priyamvada",
        "speaker": "female",
        "gender": "female",
        "age_groups": frozenset({"adult"}),
        "roles": None,
        "supported_emotions": frozenset(),
        "engine": "Piper TTS",
    },
}


def _load_voice_profiles() -> dict[str, dict[str, Any]]:
    """Load only Owner-verified, hash-pinned local Piper profile extensions."""
    profiles = {key: dict(value) for key, value in VOICE_PROFILES.items()}
    config_value = os.getenv("SINTU_VOICE_PROFILES_FILE", "").strip()
    if not config_value:
        return profiles
    config_path = Path(config_value).expanduser()
    if config_path.is_symlink() or not config_path.is_file() or config_path.stat().st_size > 65536:
        raise VoiceDirectorError("Voice profile configuration must be a regular file no larger than 64 KiB.")
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise VoiceDirectorError("Voice profile configuration is not valid readable JSON.") from None
    if not isinstance(config, dict) or set(config) - {"profiles", "disabled_profile_ids"}:
        raise VoiceDirectorError("Voice profile configuration has unsupported top-level fields.")
    disabled = config.get("disabled_profile_ids", [])
    if not isinstance(disabled, list) or any(not isinstance(item, str) for item in disabled):
        raise VoiceDirectorError("disabled_profile_ids must be a list of profile IDs.")
    for profile_id in disabled:
        profiles.pop(profile_id, None)
    entries = config.get("profiles", [])
    if not isinstance(entries, list) or len(entries) > 50:
        raise VoiceDirectorError("Voice profile configuration may contain at most 50 profiles.")
    for raw in entries:
        if not isinstance(raw, dict):
            raise VoiceDirectorError("Each configured voice profile must be an object.")
        profile_id = str(raw.get("profile_id") or "").strip()
        if not profile_id or len(profile_id) > 80 or any(ch.isspace() for ch in profile_id):
            raise VoiceDirectorError("Configured profile_id is invalid.")
        if raw.get("enabled") is False:
            profiles.pop(profile_id, None)
            continue
        if raw.get("enabled") is not True or raw.get("capabilities_verified") is not True:
            raise VoiceDirectorError(f"Profile {profile_id} must be enabled and explicitly capability-verified.")
        display_name = str(raw.get("display_name") or "").strip()
        speaker = str(raw.get("speaker") or "").strip().lower()
        gender = str(raw.get("gender") or "").strip().lower()
        age_groups = raw.get("age_groups")
        roles = raw.get("roles")
        model_env = str(raw.get("model_path_env") or "").strip()
        expected_sha = str(raw.get("model_sha256") or "").strip().lower()
        if (not display_name or len(display_name) > 80 or speaker not in {"male", "female"}
                or gender != speaker or not isinstance(age_groups, list) or not age_groups
                or any(item not in {"child", "adolescent", "adult", "elderly"} for item in age_groups)
                or not model_env or not re.fullmatch(r"[A-Z_][A-Z0-9_]{1,79}", model_env)
                or not re.fullmatch(r"[0-9a-f]{64}", expected_sha)):
            raise VoiceDirectorError(f"Profile {profile_id} has invalid capability or model metadata.")
        if roles is not None and (
            not isinstance(roles, list) or not roles
            or any(not isinstance(role, str) or not role.strip() or len(role) > 120 for role in roles)
        ):
            raise VoiceDirectorError(f"Profile {profile_id} has invalid role compatibility metadata.")
        if raw.get("supported_emotions", []) != []:
            raise VoiceDirectorError("Configured Piper profiles cannot claim unsupported emotion controls.")
        model_value = os.getenv(model_env, "").strip()
        model_path = Path(model_value).expanduser() if model_value else None
        if (model_path is None or model_path.is_symlink() or not model_path.is_file()
                or model_path.stat().st_size <= 0 or model_path.stat().st_size > 2_000_000_000):
            raise VoiceDirectorError(f"Profile {profile_id} model path is missing or unsafe.")
        digest = hashlib.sha256()
        try:
            with model_path.open("rb") as model_file:
                for chunk in iter(lambda: model_file.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError:
            raise VoiceDirectorError(f"Profile {profile_id} model could not be hashed.") from None
        if digest.hexdigest() != expected_sha:
            raise VoiceDirectorError(f"Profile {profile_id} model SHA-256 does not match its verified configuration.")
        profiles[profile_id] = {
            "profile_id": profile_id,
            "display_name": display_name,
            "speaker": speaker,
            "gender": gender,
            "age_groups": frozenset(age_groups),
            "roles": frozenset(roles) if roles is not None else None,
            "supported_emotions": frozenset(),
            "engine": "Piper TTS",
            "model_path": str(model_path),
            "model_sha256": expected_sha,
            "capability_source": "owner_verified_hash_pinned_profile_config",
        }
    return profiles


class VoiceDirectorError(ValueError):
    """Invalid dialogue, character metadata, or incompatible voice assignment."""


class VoiceSynthesisUnavailable(RuntimeError):
    """A compatible, real local neural Hindi voice is not available."""


def _clean_id(value: Any, label: str) -> str:
    text = str(value or "").strip()
    if not text or len(text) > 80 or any(ch.isspace() for ch in text):
        raise VoiceDirectorError(f"{label} must be a non-empty ID of at most 80 characters.")
    return text


def assign_dialogue_profiles(
    characters: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    *,
    owner_is_verified: bool = False,
) -> list[dict[str, Any]]:
    """Assign one compatible, stable profile per character without fake capabilities."""
    if not isinstance(characters, list) or not characters or len(characters) > 50:
        raise VoiceDirectorError("Provide 1 to 50 character records for dialogue.")
    if not isinstance(segments, list) or not segments or len(segments) > 50:
        raise VoiceDirectorError("Provide 1 to 50 dialogue segments.")

    profiles = _load_voice_profiles()
    assignments: dict[str, dict[str, Any]] = {}
    for raw in characters:
        if not isinstance(raw, dict):
            raise VoiceDirectorError("Each character must be an object.")
        character_id = _clean_id(raw.get("character_id"), "character_id")
        if character_id in assignments:
            raise VoiceDirectorError(f"Duplicate character_id: {character_id}.")
        age_group = str(raw.get("age_group") or "").strip().lower()
        gender = str(raw.get("gender") or "").strip().lower()
        role = str(raw.get("role") or "").strip()
        if age_group not in {"child", "adolescent", "adult", "elderly"}:
            raise VoiceDirectorError(f"Character {character_id} has an unsupported age_group.")
        if gender not in {"male", "female"}:
            raise VoiceDirectorError(f"Character {character_id} must specify male or female gender.")
        if not role or len(role) > 120:
            raise VoiceDirectorError(f"Character {character_id} must include its actual project role metadata.")
        override = raw.get("voice_profile_override")
        if override and not owner_is_verified:
            raise VoiceDirectorError("Voice profile overrides are restricted to an authenticated Owner.")
        if override:
            profile_id = str(override).strip()
            profile = profiles.get(profile_id)
            if not profile:
                raise VoiceDirectorError(f"Voice profile {profile_id!r} is not installed in the verified profile registry.")
        else:
            candidates = [
                item for item in profiles.values()
                if item["gender"] == gender and age_group in item["age_groups"]
                and (item.get("roles") is None or role in item["roles"])
            ]
            preferred = "pratham-adult-male" if gender == "male" else "priyamvada-adult-female"
            role_specific = [item for item in candidates if item.get("roles") is not None]
            if len(role_specific) == 1:
                profile = role_specific[0]
            elif len(role_specific) > 1:
                raise VoiceDirectorError(
                    f"Multiple role-specific voice profiles match character {character_id}; an Owner must select one."
                )
            elif preferred in {item["profile_id"] for item in candidates}:
                profile = profiles[preferred]
            elif len(candidates) == 1:
                profile = candidates[0]
            elif not candidates:
                raise VoiceDirectorError(
                    f"No verified local Piper profile is compatible with character {character_id} "
                    f"({age_group}/{gender}); install and verify a matching Hindi Piper model."
                )
            else:
                raise VoiceDirectorError(
                    f"Multiple verified voice profiles match character {character_id}; an Owner must select one."
                )
            profile_id = profile["profile_id"]
        if profile["gender"] != gender or age_group not in profile["age_groups"]:
            raise VoiceDirectorError(
                f"Voice profile {profile_id} is incompatible with character {character_id} "
                f"({age_group}/{gender}); no adult/other-age substitution is allowed."
            )
        allowed_roles = profile.get("roles")
        if allowed_roles is not None and role not in allowed_roles:
            raise VoiceDirectorError(f"Voice profile {profile_id} is not verified for role {role!r}.")
        assignments[character_id] = {
            "character_id": character_id,
            "character_name": str(raw.get("name") or character_id)[:120],
            "role": role,
            "age_group": age_group,
            "gender": gender,
            "profile_id": profile_id,
            "profile_name": profile["display_name"],
            "engine": profile["engine"],
            "capability_source": profile.get("capability_source", "built_in_profile"),
            "identity_level": "stable_profile_assignment_only",
            "biometric_voice_verification": False,
        }
    planned: list[dict[str, Any]] = []
    seen_segment_ids: set[str] = set()
    for raw in segments:
        if not isinstance(raw, dict):
            raise VoiceDirectorError("Each dialogue segment must be an object.")
        segment_id = _clean_id(raw.get("segment_id"), "segment_id")
        if segment_id in seen_segment_ids:
            raise VoiceDirectorError(f"Duplicate segment_id: {segment_id}.")
        seen_segment_ids.add(segment_id)
        character_id = _clean_id(raw.get("character_id"), "character_id")
        if character_id not in assignments:
            raise VoiceDirectorError(f"Dialogue segment {segment_id} references an unknown character.")
        text = str(raw.get("text") or "").strip()
        if not text or len(text) > 1000:
            raise VoiceDirectorError(f"Dialogue segment {segment_id} must contain 1 to 1000 characters.")
        try:
            scene_index = int(raw.get("scene_index"))
            offset = float(raw.get("offset_seconds", 0))
        except (TypeError, ValueError):
            raise VoiceDirectorError(f"Dialogue segment {segment_id} has invalid scene timing.") from None
        if scene_index < 1 or scene_index > 25 or not math.isfinite(offset) or offset < 0 or offset > 600:
            raise VoiceDirectorError(f"Dialogue segment {segment_id} has invalid scene timing.")
        emotion = str(raw.get("emotion") or "neutral").strip().lower()
        if emotion not in EMOTIONS:
            raise VoiceDirectorError(f"Dialogue segment {segment_id} has an unsupported requested emotion.")
        profile = profiles[assignments[character_id]["profile_id"]]
        emotion_supported = emotion in profile["supported_emotions"]
        planned.append({
            "segment_id": segment_id,
            "character_id": character_id,
            "scene_index": scene_index,
            "text": text,
            "offset_seconds": offset,
            "emotion_requested": emotion,
            "emotion_applied": emotion if emotion_supported else "neutral",
            "emotion_status": "supported" if emotion_supported else "unsupported_by_verified_piper_profile",
            "assignment": assignments[character_id],
        })
    return planned



DIALOGUE_CONTRACT_MARKER = "SINTU_DIALOGUE_JSON"


def extract_structured_dialogue(
    deliverables: dict[str, str],
    *,
    owner_is_verified: bool = False,
) -> dict[str, Any]:
    """Extract explicitly marked dialogue JSON; never infer character metadata from prose."""
    if not isinstance(deliverables, dict):
        raise VoiceDirectorError("Approved specialist deliverables must be an object.")
    decoder = json.JSONDecoder()
    character_by_id: dict[str, dict[str, Any]] = {}
    segments_by_id: dict[str, dict[str, Any]] = {}
    source_roles: list[str] = []
    block_count = 0
    for role, output in deliverables.items():
        if not isinstance(role, str) or not isinstance(output, str):
            continue
        cursor = 0
        while True:
            marker_at = output.find(DIALOGUE_CONTRACT_MARKER, cursor)
            if marker_at < 0:
                break
            object_at = output.find("{", marker_at + len(DIALOGUE_CONTRACT_MARKER))
            if object_at < 0:
                raise VoiceDirectorError(f"{role} dialogue contract marker has no JSON object.")
            try:
                payload, consumed = decoder.raw_decode(output[object_at:])
            except json.JSONDecodeError as exc:
                raise VoiceDirectorError(f"{role} dialogue JSON is invalid at character {exc.pos}.") from None
            cursor = object_at + consumed
            if not isinstance(payload, dict) or set(payload) != {"characters", "segments"}:
                raise VoiceDirectorError(f"{role} dialogue JSON must contain only characters and segments.")
            characters, segments = payload["characters"], payload["segments"]
            if (not isinstance(characters, list) or not isinstance(segments, list)
                    or len(characters) > 50 or len(segments) > 50):
                raise VoiceDirectorError(f"{role} dialogue characters/segments must be bounded arrays.")
            for character in characters:
                if not isinstance(character, dict):
                    raise VoiceDirectorError(f"{role} contains a non-object character record.")
                character_id = _clean_id(character.get("character_id"), "character_id")
                previous = character_by_id.get(character_id)
                if previous is not None and previous != character:
                    raise VoiceDirectorError(f"Conflicting character metadata for {character_id}.")
                character_by_id[character_id] = character
            for segment in segments:
                if not isinstance(segment, dict):
                    raise VoiceDirectorError(f"{role} contains a non-object dialogue segment.")
                segment_id = _clean_id(segment.get("segment_id"), "segment_id")
                previous = segments_by_id.get(segment_id)
                if previous is not None and previous != segment:
                    raise VoiceDirectorError(f"Conflicting dialogue metadata for {segment_id}.")
                segments_by_id[segment_id] = segment
            source_roles.append(role)
            block_count += 1
    if not block_count:
        return {
            "status": "not_provided_by_specialists",
            "contract_marker": DIALOGUE_CONTRACT_MARKER,
            "source_roles": [], "characters": [], "segments": [],
            "assignments": [], "synthesis_performed": False,
        }
    characters, segments = list(character_by_id.values()), list(segments_by_id.values())
    planned = assign_dialogue_profiles(characters, segments, owner_is_verified=owner_is_verified)
    assignments = {item["assignment"]["character_id"]: item["assignment"] for item in planned}
    return {
        "status": "ready_for_media_timeline_synthesis",
        "contract_marker": DIALOGUE_CONTRACT_MARKER,
        "source_roles": list(dict.fromkeys(source_roles)),
        "characters": characters, "segments": planned,
        "assignments": list(assignments.values()),
        "synthesis_performed": False,
        "synthesis_note": "Dialogue extracted and voice profiles assigned. Actual Piper synthesis requires approved scene media and verified scene durations.",
        "identity_level": "stable_profile_assignment_only",
        "biometric_voice_verification": False,
        "emotion_controls_available": False,
    }


def list_voice_profile_capabilities() -> dict[str, Any]:
    """Expose installed, verified profile capability without leaking model paths."""
    profiles = _load_voice_profiles()
    entries = []
    available_age_groups: set[str] = set()
    for profile in profiles.values():
        model = profile.get("model_path")
        if model:
            model_path = Path(model)
            executable = voice_generator._find_executable(os.getenv("PIPER_EXECUTABLE") or "piper")
            installed = bool(executable and model_path.is_file() and not model_path.is_symlink())
        else:
            engine, executable, model = voice_generator._local_tts_engines(profile["speaker"])
            installed = bool(engine == "Piper TTS" and executable and model
                             and Path(model).is_file() and not Path(model).is_symlink())
        if installed:
            available_age_groups.update(profile["age_groups"])
        entries.append({
            "profile_id": profile["profile_id"],
            "display_name": profile["display_name"],
            "gender": profile["gender"],
            "age_groups": sorted(profile["age_groups"]),
            "roles": sorted(profile["roles"]) if profile.get("roles") is not None else None,
            "engine": profile["engine"],
            "installed": installed,
            "capability_source": profile.get("capability_source", "built_in_profile"),
            "supported_emotions": [],
        })
    all_age_groups = {"child", "adolescent", "adult", "elderly"}
    return {
        "profiles": entries,
        "profile_count": len(entries),
        "available_age_groups": sorted(available_age_groups),
        "unsupported_age_groups": sorted(all_age_groups - available_age_groups),
        "emotion_controls_available": False,
        "identity_level": "stable_profile_assignment_only",
        "biometric_voice_verification": False,
        "dialogue_provider_policy": "local Piper only; no eSpeak or paid/cloud fallback",
    }


def probe_media_duration(path: Path) -> float:
    """Read a bounded, positive media duration without following symlinks."""
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise VoiceDirectorError("Dialogue timeline source must be an existing regular file.")
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise VoiceSynthesisUnavailable("FFprobe is required to validate dialogue scene timing.")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(source)],
            capture_output=True, text=True, timeout=20, check=False,
        )
        duration = float(result.stdout.strip()) if result.returncode == 0 else 0.0
    except (OSError, subprocess.TimeoutExpired, ValueError):
        raise VoiceDirectorError("Could not verify source scene duration.") from None
    if not math.isfinite(duration) or duration <= 0:
        raise VoiceDirectorError("Source scene duration must be finite and positive.")
    return duration


def _probe_audio(path: Path) -> dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise VoiceSynthesisUnavailable("FFprobe is required to validate generated dialogue audio.")
    try:
        result = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,sample_rate,channels",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=20, check=False,
        )
        metadata = json.loads(result.stdout) if result.returncode == 0 else {}
        duration = float(metadata.get("format", {}).get("duration", 0))
        audio = next((item for item in metadata.get("streams", [])
                      if item.get("codec_type") == "audio"), None)
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, json.JSONDecodeError):
        raise VoiceSynthesisUnavailable("FFprobe could not decode/verify generated Hindi audio.") from None
    try:
        sample_rate = int(audio.get("sample_rate") or 0) if audio else 0
        channels = int(audio.get("channels") or 0) if audio else 0
    except (TypeError, ValueError):
        sample_rate, channels = 0, 0
    if (not audio or not math.isfinite(duration) or duration < 0.1
            or not 8000 <= sample_rate <= 192000 or channels not in {1, 2}):
        raise VoiceSynthesisUnavailable("Generated Hindi audio failed duration/stream validation.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise VoiceSynthesisUnavailable("FFmpeg is required for dialogue silence validation.")
    try:
        levels = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", str(path),
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise VoiceSynthesisUnavailable("FFmpeg could not inspect dialogue audio levels.") from None
    level_text = (levels.stderr or "") + (levels.stdout or "")
    match = re.search(r"max_volume:\s*(-?inf|[-+]?\d+(?:\.\d+)?)\s*dB", level_text)
    if levels.returncode != 0 or not match:
        raise VoiceSynthesisUnavailable("FFmpeg could not verify dialogue audio is non-silent.")
    maximum = match.group(1)
    if maximum in {"-inf", "inf"} or float(maximum) <= -60.0:
        raise VoiceSynthesisUnavailable("Generated dialogue audio is silent or below the minimum audible threshold.")
    return {"duration_seconds": duration, "sample_rate": sample_rate,
            "channels": channels, "max_volume_db": float(maximum)}


def synthesize_dialogue_track(
    characters: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    scene_durations: list[float],
    *,
    narration_path: Path | None = None,
    owner_is_verified: bool = False,
) -> dict[str, Any]:
    """Synthesize real Piper dialogue and mix it with narration into one timeline track."""
    if not isinstance(scene_durations, list) or not scene_durations or len(scene_durations) > 25:
        raise VoiceDirectorError("Dialogue requires 1 to 25 verified scene durations.")
    durations = []
    for value in scene_durations:
        try:
            duration = float(value)
        except (TypeError, ValueError):
            raise VoiceDirectorError("Every scene duration must be numeric.") from None
        if not math.isfinite(duration) or duration <= 0 or duration > 600:
            raise VoiceDirectorError("Every scene duration must be finite and between 0 and 600 seconds.")
        durations.append(duration)
    total_duration = sum(durations)
    if total_duration > 600:
        raise VoiceDirectorError("Dialogue timeline exceeds the 600-second production limit.")

    planned = assign_dialogue_profiles(characters, segments, owner_is_verified=owner_is_verified)
    profiles = _load_voice_profiles()
    audio_dir = voice_generator.AUDIO_DIR
    audio_dir.mkdir(parents=True, exist_ok=True)
    generated_paths: list[Path] = []
    mixed_path: Path | None = None
    try:
        total_text_chars = sum(len(item["text"]) for item in planned)
        if total_text_chars > 20000:
            raise VoiceDirectorError("Dialogue text exceeds the 20,000-character Termux production limit.")
        prepared = []
        for segment in planned:
            scene_index = segment["scene_index"]
            if scene_index > len(durations):
                raise VoiceDirectorError(f"Dialogue segment {segment['segment_id']} references a missing scene.")
            scene_duration = durations[scene_index - 1]
            profile = profiles[segment["assignment"]["profile_id"]]
            model = profile.get("model_path")
            if model:
                model_path = Path(model)
                if model_path.is_symlink() or not model_path.is_file():
                    raise VoiceSynthesisUnavailable("The configured Piper model is not a safe regular file.")
                executable = voice_generator._find_executable(os.getenv("PIPER_EXECUTABLE") or "piper")
                if not executable:
                    raise VoiceSynthesisUnavailable("The Piper executable is not installed.")
            else:
                engine, executable, model = voice_generator._local_tts_engines(profile["speaker"])
                if engine != "Piper TTS" or not executable or not model:
                    raise VoiceSynthesisUnavailable(
                        f"Verified local Piper profile {profile['profile_id']} is not installed; paid/cloud and synthetic fallbacks are not used."
                    )
                model_path = Path(model)
                if model_path.is_symlink() or not model_path.is_file():
                    raise VoiceSynthesisUnavailable("The configured Piper model is not a safe regular file.")
            try:
                if profile.get("model_path"):
                    result = voice_generator.generate_voiceover(
                        segment["text"], segment["assignment"]["gender"],
                        model_path_override=model, voice_name_override=profile["display_name"],
                    )
                else:
                    result = voice_generator.generate_voiceover(
                        segment["text"], segment["assignment"]["gender"]
                    )
            except (voice_generator.VoiceUnavailable, voice_generator.VoiceGenerationFailed, ValueError) as exc:
                raise VoiceSynthesisUnavailable(f"Local Piper dialogue synthesis failed: {exc}") from None
            audio_id = str(result.get("audio_id") or "")
            filename = str(result.get("filename") or "")
            if not (len(audio_id) == 32 and all(ch in "0123456789abcdef" for ch in audio_id)
                    and filename in {audio_id + ".wav", audio_id + ".mp3"}):
                raise VoiceSynthesisUnavailable("Voice generator returned an invalid audio asset reference.")
            generated = audio_dir / filename
            if generated.is_symlink() or not generated.is_file():
                raise VoiceSynthesisUnavailable("Voice generator did not create a safe regular audio file.")
            generated_paths.append(generated)
            if result.get("voice") != "Piper TTS" or result.get("provider") != "Local TTS":
                raise VoiceSynthesisUnavailable(
                    "Natural Hindi dialogue requires the verified local Piper engine; synthetic eSpeak fallback is not accepted."
                )
            if result.get("voice_name") != segment["assignment"]["profile_name"]:
                raise VoiceSynthesisUnavailable("Synthesized voice does not match the assigned character profile.")
            audio_info = _probe_audio(generated)
            if segment["offset_seconds"] + audio_info["duration_seconds"] > scene_duration + 0.05:
                raise VoiceDirectorError(
                    f"Dialogue segment {segment['segment_id']} crosses its scene boundary; shorten or retime it."
                )
            absolute_start = sum(durations[:scene_index - 1]) + segment["offset_seconds"]
            prepared.append({**segment, "audio_path": generated,
                             "duration_seconds": audio_info["duration_seconds"],
                             "absolute_start_seconds": absolute_start})

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise VoiceSynthesisUnavailable("FFmpeg is required to mix verified dialogue segments.")
        command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
        input_index = 0
        if narration_path is not None:
            narration = Path(narration_path)
            if narration.is_symlink() or not narration.is_file() or narration.stat().st_size <= 0:
                raise VoiceDirectorError("Existing narration must be a safe, non-empty regular audio file.")
            _probe_audio(narration)
            command += ["-i", str(narration)]
            narration_index = input_index
            input_index += 1
        else:
            narration_index = None
        dialogue_indexes = []
        for item in prepared:
            command += ["-i", str(item["audio_path"])]
            dialogue_indexes.append(input_index)
            input_index += 1

        filters = []
        labels = []
        if narration_index is not None:
            filters.append(
                f"[{narration_index}:a]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"volume=0.85,apad,atrim=duration={total_duration:.6f}[narration]"
            )
            labels.append("[narration]")
        for index, (input_no, item) in enumerate(zip(dialogue_indexes, prepared)):
            delay_ms = max(0, int(round(item["absolute_start_seconds"] * 1000)))
            filters.append(
                f"[{input_no}:a]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"volume=0.9,adelay={delay_ms}|{delay_ms},apad,atrim=duration={total_duration:.6f}[dialogue{index}]"
            )
            labels.append(f"[dialogue{index}]")
        if not labels:
            raise VoiceDirectorError("No dialogue or narration tracks were available to mix.")
        filters.append(
            "".join(labels) + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0,"
            f"apad,atrim=duration={total_duration:.6f},alimiter=limit=0.95[mixed]"
        )
        mixed_path = audio_dir / f"{uuid.uuid4().hex}.wav"
        command += [
            "-filter_complex_threads", "1",
            "-filter_complex", ";".join(filters), "-map", "[mixed]",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", "-threads", "1",
            "-t", f"{total_duration:.6f}", str(mixed_path),
        ]
        timeout = max(30, min(300, int(total_duration * 5) + 30))
        try:
            completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired):
            raise VoiceSynthesisUnavailable("FFmpeg dialogue mixing failed or exceeded its bounded timeout.") from None
        if completed.returncode != 0 or not mixed_path.is_file() or mixed_path.stat().st_size <= 44:
            raise VoiceSynthesisUnavailable("FFmpeg could not create the final dialogue mix.")
        mixed_info = _probe_audio(mixed_path)
        if mixed_info["sample_rate"] != 48000 or mixed_info["channels"] != 2:
            raise VoiceSynthesisUnavailable("Final dialogue mix must be 48 kHz stereo.")
        if abs(mixed_info["duration_seconds"] - total_duration) > 0.15:
            raise VoiceSynthesisUnavailable("Final dialogue mix duration does not match the scene timeline.")
        return {
            "audio_path": mixed_path,
            "temporary_paths": [*generated_paths, mixed_path],
            "duration_seconds": mixed_info["duration_seconds"],
            "scene_durations": durations,
            "identity_level": "stable_profile_assignment_only",
            "biometric_voice_verification": False,
            "assignments": list({item["character_id"]: item["assignment"] for item in prepared}.values()),
            "segments": [
                {key: value for key, value in item.items() if key not in {"audio_path", "text"}}
                | {"text_sha256": __import__("hashlib").sha256(item["text"].encode("utf-8")).hexdigest()}
                for item in prepared
            ],
            "emotion_capability_notice": "Current Piper profiles expose no verified emotion controls; requested emotions are recorded and delivered as neutral/default speech.",
            "provider": "Local Piper TTS",
            "format": "WAV / PCM s16le / 48 kHz stereo",
        }
    except Exception:
        if mixed_path is not None:
            mixed_path.unlink(missing_ok=True)
        for path in generated_paths:
            path.unlink(missing_ok=True)
        raise
