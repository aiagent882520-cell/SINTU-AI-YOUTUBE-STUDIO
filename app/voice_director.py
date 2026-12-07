"""Character-stable, capability-honest Hindi dialogue production.

The built-in profiles describe only the two adult Hindi Piper voices currently
supported by voice_generator. Other age groups fail closed until a compatible
local model is installed and explicitly added to the verified profile registry.
"""
from __future__ import annotations

import json
import math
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
    if not isinstance(segments, list) or not segments or len(segments) > 200:
        raise VoiceDirectorError("Provide 1 to 200 dialogue segments.")

    assignments: dict[str, dict[str, Any]] = {}
    for raw in characters:
        if not isinstance(raw, dict):
            raise VoiceDirectorError("Each character must be an object.")
        character_id = _clean_id(raw.get("character_id"), "character_id")
        if character_id in character_map:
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
        profile_id = str(override).strip() if override else (
            "pratham-adult-male" if gender == "male" else "priyamvada-adult-female"
        )
        profile = VOICE_PROFILES.get(profile_id)
        if not profile:
            raise VoiceDirectorError(f"Voice profile {profile_id!r} is not installed in the verified profile registry.")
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
        profile = VOICE_PROFILES[assignments[character_id]["profile_id"]]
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
    if (not audio or not math.isfinite(duration) or duration < 0.1
            or audio.get("sample_rate") not in {"48000", "44100", "24000", "22050"}
            or int(audio.get("channels") or 0) not in {1, 2}):
        raise VoiceSynthesisUnavailable("Generated Hindi audio failed duration/stream validation.")
    return {"duration_seconds": duration, "sample_rate": int(audio["sample_rate"]),
            "channels": int(audio["channels"])}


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
    audio_dir = voice_generator.AUDIO_DIR
    audio_dir.mkdir(parents=True, exist_ok=True)
    generated_paths: list[Path] = []
    mixed_path: Path | None = None
    try:
        prepared = []
        for segment in planned:
            scene_index = segment["scene_index"]
            if scene_index > len(durations):
                raise VoiceDirectorError(f"Dialogue segment {segment['segment_id']} references a missing scene.")
            scene_duration = durations[scene_index - 1]
            profile = VOICE_PROFILES[segment["assignment"]["profile_id"]]
            engine, executable, model = voice_generator._local_tts_engines(profile["speaker"])
            if engine != "Piper TTS" or not executable or not model:
                raise VoiceSynthesisUnavailable(
                    f"Verified local Piper profile {profile['profile_id']} is not installed; paid/cloud and synthetic fallbacks are not used."
                )
            model_path = Path(model)
            if model_path.is_symlink() or not model_path.is_file():
                raise VoiceSynthesisUnavailable("The configured Piper model is not a safe regular file.")
            try:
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
            "-filter_complex", ";".join(filters), "-map", "[mixed]",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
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
