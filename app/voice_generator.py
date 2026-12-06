"""Optional OpenAI text-to-speech integration for SINTU AI STUDIO.

Paid generation is disabled unless ENABLE_PAID_MEDIA_GENERATION=true.
"""
from pathlib import Path
from .policy import paid_upgrades_allowed
import json
import os
import shutil
import subprocess
import uuid

DATA_DIR = Path(os.getenv("SINTU_DATA_DIR", str(Path(__file__).resolve().parent.parent))).expanduser().resolve()
AUDIO_DIR = DATA_DIR / "generated_audio"
ALLOWED_VOICES = {"alloy", "ash", "ballad", "coral", "echo", "fable", "onyx", "nova", "sage", "shimmer", "verse"}


class VoiceUnavailable(Exception):
    pass


class VoiceGenerationFailed(Exception):
    pass


MAX_AUDIO_BYTES = 50 * 1024 * 1024
MAX_AUDIO_SECONDS = 600


def _write_bounded_audio(chunks, output: Path) -> int:
    """Write streamed provider audio without allowing unbounded disk consumption."""
    output.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with output.open("wb") as stream:
            for chunk in chunks:
                if not isinstance(chunk, (bytes, bytearray)):
                    raise VoiceGenerationFailed("Voice provider returned invalid audio chunks.")
                total += len(chunk)
                if total > MAX_AUDIO_BYTES:
                    raise VoiceGenerationFailed("Generated audio exceeded the 50 MB size limit.")
                stream.write(chunk)
        if total == 0:
            raise VoiceGenerationFailed("Voice provider returned an empty audio file.")
        return total
    except VoiceGenerationFailed:
        output.unlink(missing_ok=True)
        raise
    except Exception:
        output.unlink(missing_ok=True)
        raise VoiceGenerationFailed("Voice provider audio stream could not be saved.") from None


def _validate_audio_file(output: Path, expected_format: str) -> dict:
    """Check audio container signature, size, and duration when FFprobe is available."""
    try:
        size = output.stat().st_size
        with output.open("rb") as stream:
            header = stream.read(12)
    except OSError:
        raise VoiceGenerationFailed("Generated audio file could not be read.") from None
    if size < 44 or size > MAX_AUDIO_BYTES:
        raise VoiceGenerationFailed("Generated audio size is outside the safe limits.")
    if expected_format == "wav":
        valid_header = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    elif expected_format == "mp3":
        valid_header = header.startswith(b"ID3") or (
            len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
        )
    else:
        valid_header = False
    if not valid_header:
        raise VoiceGenerationFailed("Generated audio has an invalid file signature.")

    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            probe = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                 "-of", "json", str(output)],
                capture_output=True, text=True, timeout=20, check=False
            )
            metadata = json.loads(probe.stdout) if probe.returncode == 0 else {}
            duration = float(metadata.get("format", {}).get("duration", 0))
            has_audio = any(item.get("codec_type") == "audio" for item in metadata.get("streams", []))
        except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, json.JSONDecodeError):
            raise VoiceGenerationFailed("FFprobe could not verify the generated audio.") from None
        if not has_audio or not 0.1 <= duration <= MAX_AUDIO_SECONDS:
            raise VoiceGenerationFailed("Generated audio duration or audio stream is invalid.")
    return {"size_bytes": size}


def _find_executable(configured: str) -> str | None:
    return shutil.which(configured) or (configured if Path(configured).is_file() else None)


def _normalize_local_voice(voice: str) -> str:
    """Normalize an explicit Hindi speaker choice; legacy 'alloy' remains male."""
    value = str(voice or "male").strip().casefold()
    if value in {"male", "pratham", "alloy", "onyx", "ash", "echo"}:
        return "male"
    if value in {"female", "priyamvada", "nova", "shimmer", "coral", "sage", "ballad", "fable", "verse"}:
        return "female"
    raise ValueError("Hindi local voice must be male/pratham or female/priyamvada.")


def _piper_model_for_voice(voice: str) -> str:
    """Resolve only an installed, speaker-matched Hindi Piper model."""
    speaker = _normalize_local_voice(voice)
    filename = f"hi_IN-{'pratham' if speaker == 'male' else 'priyamvada'}-medium.onnx"
    configured = os.getenv("PIPER_MODEL_PATH" if speaker == "male" else "PIPER_FEMALE_MODEL_PATH", "").strip()
    if configured:
        return configured if Path(configured).is_file() else ""
    candidates = [
        DATA_DIR / "models" / "voices" / filename,
        Path(__file__).resolve().parent.parent / "models" / "voices" / filename,
    ]
    return str(next((candidate for candidate in candidates if candidate.is_file()), ""))


def _local_tts_engines(voice: str = "male") -> tuple[str | None, str | None, str | None]:
    """Return (engine, executable, model) for the requested speaker.

    eSpeak is deliberately male-only here: it must never silently replace a requested
    female neural voice with a different synthetic speaker.
    """
    speaker = _normalize_local_voice(voice)
    piper_executable = _find_executable(os.getenv("PIPER_EXECUTABLE") or "piper")
    piper_model = _piper_model_for_voice(speaker)
    if piper_executable and piper_model:
        return "Piper TTS", piper_executable, piper_model
    if speaker == "female":
        return None, None, None

    configured_espeak = os.getenv("ESPEAK_EXECUTABLE")
    espeak_names = [configured_espeak] if configured_espeak else ["espeak-ng", "espeak"]
    for espeak_name in espeak_names:
        espeak_executable = _find_executable(espeak_name)
        if not espeak_executable:
            continue
        try:
            voices = subprocess.run(
                [espeak_executable, "--voices=hi"],
                capture_output=True, text=True, timeout=10, check=False
            )
            if voices.returncode == 0 and any(
                line.split() and line.split()[1].lower() == "hi"
                for line in voices.stdout.splitlines()[1:]
            ):
                return "eSpeak NG Hindi", espeak_executable, None
        except (OSError, subprocess.TimeoutExpired):
            continue
    return None, None, None


def voice_status():
    enabled = os.getenv("ENABLE_PAID_MEDIA_GENERATION", "false").strip().lower() == "true" and paid_upgrades_allowed()
    configured = bool(os.getenv("OPENAI_API_KEY"))
    token_configured = bool(os.getenv("MEDIA_GENERATION_TOKEN"))
    male = _local_tts_engines("male")
    female = _local_tts_engines("female")
    local_available = bool((male[0] and male[1]) or (female[0] and female[1]))
    selected = male if male[0] and male[1] else female
    return {
        "available": local_available or (enabled and configured and token_configured),
        "local_available": local_available,
        "local_engine": selected[0] or "Not installed",
        "local_model_configured": bool(selected[2]),
        "local_voices": {
            "male": {"available": bool(male[0] and male[1]), "engine": male[0] or "Not installed",
                     "model": Path(male[2]).name if male[2] else None},
            "female": {"available": bool(female[0] and female[1]), "engine": female[0] or "Not installed",
                       "model": Path(female[2]).name if female[2] else None},
        },
        "enabled_by_admin": enabled,
        "provider_configured": configured,
        "access_token_required": not local_available,
        "access_token_configured": token_configured,
        "provider": "Piper / eSpeak NG local / optional OpenAI",
        "model": os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts"),
        "format": "WAV or MP3",
        "notice": "Piper Hindi male/female models are selectable when installed. eSpeak NG is synthetic and is never presented as natural human voice. Paid APIs remain locked until revenue is confirmed and the user explicitly approves upgrades.",
    }

def hindi_letter_ratio(text: str) -> float:
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return 0.0
    hindi_letters = sum("\u0900" <= char <= "\u097F" for char in letters)
    return hindi_letters / len(letters)


def generate_voiceover(text: str, voice: str = "alloy") -> dict:
    status = voice_status()
    if not text.strip() or len(text) > 4000:
        raise ValueError("Voiceover text must contain 1 to 4000 characters.")
    if status["local_available"]:
        if hindi_letter_ratio(text) < 0.95:
            raise ValueError("Video voiceover must be at least 95% Hindi in Devanagari. Rewrite the narration in Hindi.")
        speaker = _normalize_local_voice(voice)
        engine, executable, model = _local_tts_engines(speaker)
        if not executable or not engine:
            requested = "female (Priyamvada)" if speaker == "female" else "male (Pratham)"
            raise VoiceUnavailable(f"Hindi {requested} Piper model is not installed. Run scripts/setup_hindi_voice.sh and verify the model paths.")
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        audio_id = uuid.uuid4().hex
        output = AUDIO_DIR / f"{audio_id}.wav"
        try:
            if engine == "Piper TTS":
                completed = subprocess.run(
                    [executable, "--model", model, "--output_file", str(output)],
                    input=text.strip(), text=True, capture_output=True, timeout=180, check=False
                )
            else:
                speed = os.getenv("ESPEAK_SPEED", "135")
                try:
                    speed_value = max(80, min(250, int(speed)))
                except ValueError:
                    speed_value = 135
                completed = subprocess.run(
                    [executable, "-v", "hi", "-s", str(speed_value), "-w", str(output), "--stdin"],
                    input=text.strip(), text=True, capture_output=True, timeout=180, check=False
                )
        except (OSError, subprocess.TimeoutExpired):
            output.unlink(missing_ok=True)
            raise VoiceGenerationFailed(f"{engine} could not start or timed out.") from None
        if completed.returncode != 0 or not output.is_file():
            output.unlink(missing_ok=True)
            raise VoiceGenerationFailed(f"{engine} failed to generate Hindi speech.")
        try:
            audio_info = _validate_audio_file(output, "wav")
        except VoiceGenerationFailed:
            output.unlink(missing_ok=True)
            raise
        return {
            "audio_id": audio_id, "filename": output.name,
            "url": f"/api/audio/{audio_id}", "format": "WAV",
            "voice": engine, "speaker": "female" if speaker == "female" else "male",
            "voice_name": "Priyamvada" if speaker == "female" and engine == "Piper TTS" else
                          "Pratham" if speaker == "male" and engine == "Piper TTS" else "eSpeak NG Hindi (synthetic)",
            "provider": "Local TTS", "model": model and Path(model).name or "Hindi",
            "size_bytes": audio_info["size_bytes"], "local": True,
            "notice": ("Piper neural Hindi voice. Review pronunciation and listen to the result before publishing."
                       if engine == "Piper TTS" else
                       "eSpeak NG is synthetic speech, not a natural human voice. Review pronunciation; it is a fallback only.")
        }
    if not status["enabled_by_admin"]:
        raise VoiceUnavailable("Paid media generation is disabled by server administrator.")
    if not status["provider_configured"]:
        raise VoiceUnavailable("OpenAI API key is not configured on the server.")
    if hindi_letter_ratio(text) < 0.95:
        raise ValueError("Video voiceover must be at least 95% Hindi in Devanagari. Rewrite the narration in Hindi.")
    if voice not in ALLOWED_VOICES:
        raise ValueError("Unsupported voice selection.")
    try:
        from openai import OpenAI
        client = OpenAI(api_key=os.environ["OPENAI_API_KEY"], timeout=90.0, max_retries=1)
        response = client.audio.speech.create(
            model=status["model"],
            voice=voice,
            input=text.strip(),
            response_format="mp3",
        )
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        audio_id = uuid.uuid4().hex
        output = AUDIO_DIR / f"{audio_id}.mp3"
        _write_bounded_audio(response.iter_bytes(chunk_size=64 * 1024), output)
        audio_info = _validate_audio_file(output, "mp3")
        return {
            "audio_id": audio_id,
            "filename": output.name,
            "url": f"/api/audio/{audio_id}",
            "format": "MP3",
            "voice": voice,
            "model": status["model"],
            "size_bytes": audio_info["size_bytes"],
            "notice": "AI-generated voiceover. Review pronunciation and rights before publishing.",
        }
    except (VoiceUnavailable, VoiceGenerationFailed, ValueError):
        raise
    except Exception as exc:
        if "output" in locals():
            output.unlink(missing_ok=True)
        raise VoiceGenerationFailed(f"Voice generation failed ({type(exc).__name__}). Check API quota and model access.") from None


def mix_dialogue_segments(
    narration_path: Path | None,
    segments: list[dict],
    scene_durations: list[float],
) -> dict:
    """Mix validated character dialogue into one scene-aligned narration track.

    Segment offsets are relative to their scene. Files must be generated audio
    inside AUDIO_DIR; character/profile identity is checked before FFmpeg runs.
    """
    if not isinstance(segments, list) or not segments or len(segments) > 100:
        raise ValueError("Between 1 and 100 dialogue segments are required.")
    if not isinstance(scene_durations, list) or not scene_durations:
        raise ValueError("Scene durations are required for dialogue timing.")
    durations = []
    for value in scene_durations:
        try:
            duration = float(value)
        except (TypeError, ValueError):
            raise ValueError("Scene durations must be finite positive numbers.") from None
        if not 0 < duration <= 600:
            raise ValueError("Scene durations must be between 0 and 600 seconds.")
        durations.append(duration)
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise VoiceUnavailable("FFmpeg and FFprobe are required to mix timed character dialogue.")
    if narration_path is not None:
        narration_path = Path(narration_path)
        if narration_path.is_symlink() or not narration_path.is_file():
            raise VoiceGenerationFailed("Narration audio is missing or unsafe.")
        _validate_audio_file(narration_path, narration_path.suffix.lstrip(".").lower())
    profile_by_character = {}
    model_by_character = {}
    prepared = []
    total_segment_bytes = 0
    scene_offsets = [0.0]
    for duration in durations:
        scene_offsets.append(scene_offsets[-1] + duration)
    for index, item in enumerate(segments):
        if not isinstance(item, dict):
            raise ValueError("Dialogue segment metadata must be an object.")
        try:
            scene_index = int(item["scene_index"])
            start = float(item["start_seconds"])
            volume = float(item.get("volume", 1.0))
            character_id = str(item["character_id"]).strip()
            profile_id = str(item["profile_id"]).strip()
            path = Path(item["audio_path"])
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Dialogue segment {index} has incomplete metadata.") from None
        if (scene_index < 0 or scene_index >= len(durations)
                or not character_id or not profile_id
                or not 0 <= start < durations[scene_index]
                or not 0 < volume <= 1
                or not path.is_file() or path.is_symlink()):
            raise ValueError(f"Dialogue segment {index} has invalid scene, timing, volume, or audio file.")
        try:
            path.resolve().relative_to(AUDIO_DIR.resolve())
        except ValueError:
            raise ValueError(f"Dialogue segment {index} audio must remain inside generated_audio.") from None
        if (item.get("assignment_provenance") != "profile_metadata_compatibility"
                or str(item.get("engine", "")).casefold() != "piper tts"
                or str(item.get("quality", "")).casefold() != "neural"):
            raise ValueError(f"Dialogue segment {index} is missing verified Piper neural profile provenance.")
        if item.get("identity_verification") != "assignment_consistency_only_not_biometric":
            raise ValueError(f"Dialogue segment {index} has an invalid identity-verification claim.")
        model_path = Path(str(item.get("model_path") or ""))
        if model_path.is_symlink() or not model_path.is_file() or model_path.stat().st_size <= 0:
            raise ValueError(f"Dialogue segment {index} assigned model file is missing or unsafe.")
        previous = profile_by_character.setdefault(character_id, profile_id)
        previous_model = model_by_character.setdefault(character_id, str(model_path.resolve()))
        if previous != profile_id or previous_model != str(model_path.resolve()):
            raise ValueError(f"Character {character_id!r} was assigned conflicting voice profiles or models.")
        requested_emotion = str(item.get("requested_emotion", "neutral")).casefold()
        achieved_emotion = str(item.get("achieved_emotion", "neutral")).casefold()
        supported_emotions = [str(value).casefold() for value in item.get("supports_emotions", [])]
        if requested_emotion not in {
            "happy", "sad", "angry", "fearful", "curious", "surprised",
            "calm", "hopeful", "serious", "whispering", "neutral",
        }:
            raise ValueError(f"Dialogue segment {index} has an invalid requested emotion.")
        if item.get("emotion_supported") is True:
            if requested_emotion not in supported_emotions or achieved_emotion != requested_emotion:
                raise ValueError(f"Dialogue segment {index} claims an unverified emotion capability.")
        elif achieved_emotion != "neutral":
            raise ValueError(f"Dialogue segment {index} claims unsupported emotional delivery.")
        segment_info = _validate_audio_file(path, path.suffix.lstrip(".").lower())
        total_segment_bytes += int(segment_info["size_bytes"])
        if total_segment_bytes > 250 * 1024 * 1024:
            raise ValueError("Dialogue source audio exceeds the 250 MB aggregate safety limit.")
        try:
            probe = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                 "-of", "json", str(path)],
                capture_output=True, text=True, timeout=20, check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise VoiceGenerationFailed(f"Dialogue segment {index} FFprobe validation failed or timed out.") from None
        try:
            metadata = json.loads(probe.stdout) if probe.returncode == 0 else {}
            segment_duration = float(metadata.get("format", {}).get("duration", 0))
            has_audio = any(stream.get("codec_type") == "audio" for stream in metadata.get("streams", []))
        except (ValueError, TypeError, json.JSONDecodeError):
            raise VoiceGenerationFailed(f"Dialogue segment {index} could not be decoded by FFprobe.") from None
        if not has_audio or not 0.1 <= segment_duration <= MAX_AUDIO_SECONDS:
            raise VoiceGenerationFailed(f"Dialogue segment {index} has invalid decoded audio duration.")
        if start + segment_duration > durations[scene_index] + 0.02:
            raise ValueError(f"Dialogue segment {index} crosses its scene boundary.")
        prepared.append({
            "path": path,
            "offset": scene_offsets[scene_index] + start,
            "volume": volume,
            "duration": segment_duration,
            "scene_index": scene_index,
            "character_id": character_id,
            "profile_id": profile_id,
            "model_path": model_path.name,
            "engine": item.get("engine"),
            "quality": item.get("quality"),
            "requested_emotion": item.get("requested_emotion", "neutral"),
            "achieved_emotion": item.get("achieved_emotion", "neutral"),
        })
    total_duration = scene_offsets[-1]
    if total_duration > 1800:
        raise ValueError("Dialogue timeline cannot exceed 30 minutes.")
    output_id = uuid.uuid4().hex
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    output = AUDIO_DIR / f"{output_id}.mp3"
    command = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", "1"]
    input_count = 0
    if narration_path is not None:
        command += ["-i", str(narration_path)]
        input_count += 1
    for item in prepared:
        command += ["-i", str(item["path"])]
    filters = []
    labels = []
    next_input = 0
    if narration_path is not None:
        filters.append(f"[{next_input}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,volume=1[narration]")
        labels.append("[narration]")
        next_input += 1
    for index, item in enumerate(prepared):
        delay_ms = round(item["offset"] * 1000)
        label = f"dialogue{index}"
        filters.append(
            f"[{next_input}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,"
            f"volume={item['volume']:.4f},adelay={delay_ms}|{delay_ms},"
            f"apad,atrim=duration={total_duration:.3f}[{label}]"
        )
        labels.append(f"[{label}]")
        next_input += 1
    filters.append(
        "".join(labels) +
        f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,"
        f"alimiter=limit=0.95,atrim=duration={total_duration:.3f}[mixed]"
    )
    command += [
        "-filter_complex", ";".join(filters), "-map", "[mixed]",
        "-c:a", "libmp3lame", "-b:a", "160k", "-ar", "48000", "-ac", "2",
        "-t", f"{total_duration:.3f}", str(output),
    ]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=180, check=False)
        if completed.returncode != 0 or not output.is_file():
            raise VoiceGenerationFailed("FFmpeg could not mix the scene-aligned dialogue track.")
        audio_info = _validate_audio_file(output, "mp3")
    except (OSError, subprocess.TimeoutExpired):
        output.unlink(missing_ok=True)
        raise VoiceGenerationFailed("Timed dialogue mixing failed or timed out.") from None
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return {
        "audio_id": output_id,
        "path": output,
        "filename": output.name,
        "duration_seconds": total_duration,
        "size_bytes": audio_info["size_bytes"],
        "segment_count": len(prepared),
        "segments": prepared,
        "character_profiles": profile_by_character,
        "character_models": {character_id: Path(model_path).name
                             for character_id, model_path in model_by_character.items()},
        "mixing": "FFmpeg MP3 160kbps, 48kHz stereo, scene-relative offsets, bounded limiter",
    }
