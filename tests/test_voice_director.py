import math
import shutil
import struct
import uuid
import wave
from pathlib import Path

import pytest

from app import voice_director


def _character(character_id="hero", age_group="adult", gender="male", role="lead protagonist"):
    return {
        "character_id": character_id,
        "name": "Hero",
        "age_group": age_group,
        "gender": gender,
        "role": role,
    }


def _segment(segment_id="line-1", character_id="hero", scene_index=1, offset_seconds=0.0,
             emotion="sad", text="आज मैं सच बताऊँगा।"):
    return {
        "segment_id": segment_id,
        "character_id": character_id,
        "scene_index": scene_index,
        "offset_seconds": offset_seconds,
        "emotion": emotion,
        "text": text,
    }


def _write_sine_wav(path: Path, duration=0.35, sample_rate=22050):
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = int(duration * sample_rate)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        samples = [
            struct.pack("<h", int(5000 * math.sin(2 * math.pi * 440 * index / sample_rate)))
            for index in range(frames)
        ]
        output.writeframes(b"".join(samples))


def test_voice_director_keeps_one_profile_per_character_and_reports_emotion_truthfully():
    segments = [
        _segment("line-1", scene_index=1, emotion="sad"),
        _segment("line-2", scene_index=3, emotion="angry"),
    ]
    assigned = voice_director.assign_dialogue_profiles([_character()], segments)

    assert [item["assignment"]["profile_id"] for item in assigned] == [
        "pratham-adult-male", "pratham-adult-male"
    ]
    assert all(item["assignment"]["role"] == "lead protagonist" for item in assigned)
    assert all(item["emotion_requested"] in {"sad", "angry"} for item in assigned)
    assert all(item["emotion_applied"] == "neutral" for item in assigned)
    assert all(item["emotion_status"] == "unsupported_by_verified_piper_profile" for item in assigned)
    assert all(item["assignment"]["identity_level"] == "stable_profile_assignment_only" for item in assigned)
    assert all(item["assignment"]["biometric_voice_verification"] is False for item in assigned)


@pytest.mark.parametrize("age_group", ["child", "adolescent", "elderly"])
def test_unverified_non_adult_voice_profiles_fail_closed(age_group):
    with pytest.raises(voice_director.VoiceDirectorError, match="No verified local Piper profile is compatible"):
        voice_director.assign_dialogue_profiles(
            [_character(age_group=age_group)], [_segment()]
        )


def test_gender_mismatch_and_non_owner_override_are_rejected():
    mismatched = _character(gender="female")
    mismatched["voice_profile_override"] = "pratham-adult-male"
    with pytest.raises(voice_director.VoiceDirectorError, match="incompatible"):
        voice_director.assign_dialogue_profiles(
            [mismatched], [_segment()], owner_is_verified=True
        )

    character = _character()
    character["voice_profile_override"] = "priyamvada-adult-female"
    with pytest.raises(voice_director.VoiceDirectorError, match="authenticated Owner"):
        voice_director.assign_dialogue_profiles([character], [_segment()])


def test_owner_override_does_not_bypass_gender_or_age_compatibility():
    character = _character(gender="male")
    character["voice_profile_override"] = "priyamvada-adult-female"
    with pytest.raises(voice_director.VoiceDirectorError, match="incompatible"):
        voice_director.assign_dialogue_profiles(
            [character], [_segment()], owner_is_verified=True
        )


def test_dialogue_rejects_unknown_character_and_duplicate_segment_ids():
    with pytest.raises(voice_director.VoiceDirectorError, match="unknown character"):
        voice_director.assign_dialogue_profiles(
            [_character()], [_segment(character_id="missing")]
        )
    with pytest.raises(voice_director.VoiceDirectorError, match="Duplicate segment_id"):
        voice_director.assign_dialogue_profiles(
            [_character()], [_segment("same"), _segment("same")]
        )


def test_synthetic_espeak_fallback_is_not_accepted_as_neural_dialogue(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_director.voice_generator, "AUDIO_DIR", tmp_path)
    called = []
    monkeypatch.setattr(
        voice_director.voice_generator, "_local_tts_engines",
        lambda speaker="male": ("eSpeak NG Hindi", "/usr/bin/espeak", None),
    )
    monkeypatch.setattr(
        voice_director.voice_generator, "generate_voiceover",
        lambda *args, **kwargs: called.append(True),
    )
    with pytest.raises(voice_director.VoiceSynthesisUnavailable, match="Piper"):
        voice_director.synthesize_dialogue_track([_character()], [_segment()], [2.0])
    assert called == []


def test_dialogue_audio_cannot_cross_scene_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_director.voice_generator, "AUDIO_DIR", tmp_path)
    audio_id = uuid.uuid4().hex
    audio_path = tmp_path / f"{audio_id}.wav"
    _write_sine_wav(audio_path, duration=0.35)
    model_path = tmp_path / "pratham.onnx"
    model_path.write_bytes(b"verified-model-fixture")
    monkeypatch.setattr(
        voice_director.voice_generator, "_local_tts_engines",
        lambda speaker="male": ("Piper TTS", "/usr/bin/piper", str(model_path)),
    )
    monkeypatch.setattr(
        voice_director.voice_generator,
        "generate_voiceover",
        lambda text, voice: {
            "audio_id": audio_id, "filename": audio_path.name,
            "voice": "Piper TTS", "provider": "Local TTS",
            "voice_name": "Pratham", "speaker": "male",
        },
    )
    monkeypatch.setattr(
        voice_director, "_probe_audio",
        lambda path: {"duration_seconds": 1.2, "sample_rate": 22050, "channels": 1},
    )
    with pytest.raises(voice_director.VoiceDirectorError, match="crosses its scene boundary"):
        voice_director.synthesize_dialogue_track(
            [_character()], [_segment()], [1.0]
        )
    assert not audio_path.exists()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="FFmpeg and FFprobe are required for the real audio-mix integration test")
def test_dialogue_track_is_mixed_to_verified_48khz_stereo_timeline(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_director.voice_generator, "AUDIO_DIR", tmp_path)

    def fake_piper(text, voice):
        audio_id = uuid.uuid4().hex
        path = tmp_path / f"{audio_id}.wav"
        _write_sine_wav(path, duration=0.35)
        return {
            "audio_id": audio_id, "filename": path.name,
            "voice": "Piper TTS", "provider": "Local TTS",
            "voice_name": "Pratham", "speaker": "male",
        }

    model_path = tmp_path / "pratham.onnx"
    model_path.write_bytes(b"verified-model-fixture")
    monkeypatch.setattr(
        voice_director.voice_generator, "_local_tts_engines",
        lambda speaker="male": ("Piper TTS", "/usr/bin/piper", str(model_path)),
    )
    monkeypatch.setattr(voice_director.voice_generator, "generate_voiceover", fake_piper)
    result = voice_director.synthesize_dialogue_track(
        [_character()],
        [_segment(offset_seconds=0.25, emotion="neutral")],
        [2.0],
    )
    try:
        assert result["provider"] == "Local Piper TTS"
        assert result["format"] == "WAV / PCM s16le / 48 kHz stereo"
        assert result["duration_seconds"] == pytest.approx(2.0, abs=0.15)
        assert result["segments"][0]["absolute_start_seconds"] == pytest.approx(0.25)
        assert result["identity_level"] == "stable_profile_assignment_only"
        assert result["biometric_voice_verification"] is False
        probe = voice_director._probe_audio(result["audio_path"])
        assert probe["sample_rate"] == 48000
        assert probe["channels"] == 2
    finally:
        for path in result["temporary_paths"]:
            Path(path).unlink(missing_ok=True)


def test_owner_verified_hash_pinned_profile_enables_child_voice(tmp_path, monkeypatch):
    import hashlib
    import json

    model_path = tmp_path / "child-hi.onnx"
    model_path.write_bytes(b"owner-verified-child-piper-model")
    config_path = tmp_path / "voice-profiles.json"
    config_path.write_text(json.dumps({
        "profiles": [{
            "profile_id": "hindi-child-male",
            "display_name": "Child Hindi Male",
            "speaker": "male",
            "gender": "male",
            "age_groups": ["child"],
            "roles": ["child protagonist"],
            "model_path_env": "SINTU_CHILD_PIPER_MODEL",
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
            "capabilities_verified": True,
            "enabled": True,
            "supported_emotions": [],
        }],
    }), encoding="utf-8")
    monkeypatch.setenv("SINTU_VOICE_PROFILES_FILE", str(config_path))
    monkeypatch.setenv("SINTU_CHILD_PIPER_MODEL", str(model_path))

    assigned = voice_director.assign_dialogue_profiles(
        [_character(age_group="child", role="child protagonist")],
        [_segment()],
    )
    assert assigned[0]["assignment"]["profile_id"] == "hindi-child-male"
    assert assigned[0]["assignment"]["capability_source"] == "owner_verified_hash_pinned_profile_config"


def test_custom_voice_profile_model_hash_mismatch_fails_closed(tmp_path, monkeypatch):
    import json

    model_path = tmp_path / "child-hi.onnx"
    model_path.write_bytes(b"not-the-configured-model")
    config_path = tmp_path / "voice-profiles.json"
    config_path.write_text(json.dumps({
        "profiles": [{
            "profile_id": "hindi-child-male",
            "display_name": "Child Hindi Male",
            "speaker": "male",
            "gender": "male",
            "age_groups": ["child"],
            "roles": None,
            "model_path_env": "SINTU_CHILD_PIPER_MODEL",
            "model_sha256": "0" * 64,
            "capabilities_verified": True,
            "enabled": True,
            "supported_emotions": [],
        }],
    }), encoding="utf-8")
    monkeypatch.setenv("SINTU_VOICE_PROFILES_FILE", str(config_path))
    monkeypatch.setenv("SINTU_CHILD_PIPER_MODEL", str(model_path))

    with pytest.raises(voice_director.VoiceDirectorError, match="SHA-256"):
        voice_director.assign_dialogue_profiles(
            [_character(age_group="child")], [_segment()]
        )


def test_owner_can_disable_a_builtin_profile_without_fallback(tmp_path, monkeypatch):
    import json

    config_path = tmp_path / "voice-profiles.json"
    config_path.write_text(json.dumps({
        "disabled_profile_ids": ["pratham-adult-male"],
        "profiles": [],
    }), encoding="utf-8")
    monkeypatch.setenv("SINTU_VOICE_PROFILES_FILE", str(config_path))

    with pytest.raises(voice_director.VoiceDirectorError, match="No verified local Piper profile"):
        voice_director.assign_dialogue_profiles([_character()], [_segment()])


def test_role_verified_profile_takes_precedence_over_generic_adult_voice(tmp_path, monkeypatch):
    import hashlib
    import json

    model_path = tmp_path / "narrator-hi.onnx"
    model_path.write_bytes(b"owner-verified-narrator-piper-model")
    config_path = tmp_path / "voice-profiles.json"
    config_path.write_text(json.dumps({
        "profiles": [{
            "profile_id": "adult-male-documentary-narrator",
            "display_name": "Documentary Narrator",
            "speaker": "male",
            "gender": "male",
            "age_groups": ["adult"],
            "roles": ["documentary narrator"],
            "model_path_env": "SINTU_NARRATOR_PIPER_MODEL",
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
            "capabilities_verified": True,
            "enabled": True,
            "supported_emotions": [],
        }],
    }), encoding="utf-8")
    monkeypatch.setenv("SINTU_VOICE_PROFILES_FILE", str(config_path))
    monkeypatch.setenv("SINTU_NARRATOR_PIPER_MODEL", str(model_path))

    assigned = voice_director.assign_dialogue_profiles(
        [_character(role="documentary narrator")], [_segment()]
    )
    assert assigned[0]["assignment"]["profile_id"] == "adult-male-documentary-narrator"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="FFmpeg and FFprobe are required for audio silence validation")
def test_silent_dialogue_audio_is_rejected(tmp_path):
    silent_path = tmp_path / "silent.wav"
    with wave.open(str(silent_path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(22050)
        output.writeframes(b"\x00\x00" * 22050)
    with pytest.raises(voice_director.VoiceSynthesisUnavailable, match="silent"):
        voice_director._probe_audio(silent_path)


def test_custom_profile_synthesis_uses_its_hash_pinned_model(tmp_path, monkeypatch):
    import hashlib
    import json
    from types import SimpleNamespace

    model_path = tmp_path / "child-hi.onnx"
    model_path.write_bytes(b"owner-verified-child-piper-model")
    config_path = tmp_path / "voice-profiles.json"
    config_path.write_text(json.dumps({
        "profiles": [{
            "profile_id": "hindi-child-male",
            "display_name": "Child Hindi Male",
            "speaker": "male",
            "gender": "male",
            "age_groups": ["child"],
            "roles": None,
            "model_path_env": "SINTU_CHILD_PIPER_MODEL",
            "model_sha256": hashlib.sha256(model_path.read_bytes()).hexdigest(),
            "capabilities_verified": True,
            "enabled": True,
            "supported_emotions": [],
        }],
    }), encoding="utf-8")
    monkeypatch.setenv("SINTU_VOICE_PROFILES_FILE", str(config_path))
    monkeypatch.setenv("SINTU_CHILD_PIPER_MODEL", str(model_path))
    monkeypatch.setattr(voice_director.voice_generator, "AUDIO_DIR", tmp_path)
    monkeypatch.setattr(voice_director.voice_generator, "_find_executable", lambda value: "/usr/bin/piper")
    monkeypatch.setattr(voice_director.shutil, "which", lambda name: f"/usr/bin/{name}")

    generated_names = set()
    called = {}

    def fake_generate(text, voice, model_path_override=None, voice_name_override=None):
        audio_id = uuid.uuid4().hex
        path = tmp_path / f"{audio_id}.wav"
        path.write_bytes(b"RIFF" + b"\x00" * 80)
        generated_names.add(path.name)
        called.update({
            "model_path_override": model_path_override,
            "voice_name_override": voice_name_override,
            "voice": voice,
        })
        return {
            "audio_id": audio_id, "filename": path.name,
            "voice": "Piper TTS", "provider": "Local TTS",
            "voice_name": voice_name_override, "speaker": voice,
            "model": Path(model_path_override).name,
        }

    def fake_probe(path):
        if path.name in generated_names:
            return {"duration_seconds": 0.25, "sample_rate": 22050, "channels": 1}
        return {"duration_seconds": 2.0, "sample_rate": 48000, "channels": 2}

    def fake_ffmpeg(command, **kwargs):
        Path(command[-1]).write_bytes(b"RIFF" + b"\x00" * 80)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(voice_director.voice_generator, "generate_voiceover", fake_generate)
    monkeypatch.setattr(voice_director, "_probe_audio", fake_probe)
    monkeypatch.setattr(voice_director.subprocess, "run", fake_ffmpeg)

    result = voice_director.synthesize_dialogue_track(
        [_character(age_group="child")], [_segment()], [2.0]
    )
    try:
        assert called["model_path_override"] == str(model_path)
        assert called["voice_name_override"] == "Child Hindi Male"
        assert called["voice"] == "male"
        assert result["assignments"][0]["profile_id"] == "hindi-child-male"
    finally:
        for path in result["temporary_paths"]:
            Path(path).unlink(missing_ok=True)


def test_structured_dialogue_is_extracted_from_approved_specialist_deliverables():
    output = """SINTU_DIALOGUE_JSON
{"characters":[{"character_id":"hero","name":"नायक","age_group":"adult","gender":"male","role":"lead protagonist"}],
 "segments":[{"segment_id":"line-1","character_id":"hero","scene_index":1,"offset_seconds":0.2,"text":"मैं सच बताऊँगा।","emotion":"serious"}]}"""
    result = voice_director.extract_structured_dialogue({"Script Writer": output})
    assert result["status"] == "ready_for_media_timeline_synthesis"
    assert result["source_roles"] == ["Script Writer"]
    assert result["segments"][0]["assignment"]["profile_id"] == "pratham-adult-male"
    assert result["synthesis_performed"] is False
    assert result["biometric_voice_verification"] is False


def test_structured_dialogue_merges_character_bible_and_script_outputs():
    bible = """SINTU_DIALOGUE_JSON
{"characters":[{"character_id":"hero","name":"नायक","age_group":"adult","gender":"male","role":"lead protagonist"}],"segments":[]}"""
    script = """SINTU_DIALOGUE_JSON
{"characters":[],"segments":[{"segment_id":"line-1","character_id":"hero","scene_index":1,"offset_seconds":0,"text":"नमस्ते।","emotion":"neutral"}]}"""
    result = voice_director.extract_structured_dialogue({"Character Bible": bible, "Script Writer": script})
    assert result["status"] == "ready_for_media_timeline_synthesis"
    assert result["source_roles"] == ["Character Bible", "Script Writer"]
    assert result["assignments"][0]["character_id"] == "hero"


def test_structured_dialogue_never_infers_missing_age_or_gender():
    output = """SINTU_DIALOGUE_JSON
{"characters":[{"character_id":"hero","name":"नायक","role":"lead protagonist"}],
 "segments":[{"segment_id":"line-1","character_id":"hero","scene_index":1,"offset_seconds":0,"text":"नमस्ते।"}]}"""
    with pytest.raises(voice_director.VoiceDirectorError):
        voice_director.extract_structured_dialogue({"Script Writer": output})


def test_structured_dialogue_conflicting_character_bible_and_script_fails_closed():
    bible = """SINTU_DIALOGUE_JSON
{"characters":[{"character_id":"hero","name":"नायक","age_group":"adult","gender":"male","role":"lead"}],"segments":[]}"""
    script = """SINTU_DIALOGUE_JSON
{"characters":[{"character_id":"hero","name":"नायक","age_group":"child","gender":"male","role":"lead"}],"segments":[]}"""
    with pytest.raises(voice_director.VoiceDirectorError, match="Conflicting character metadata"):
        voice_director.extract_structured_dialogue({"Character Bible": bible, "Script Writer": script})


def test_no_structured_dialogue_contract_is_reported_without_guessing():
    result = voice_director.extract_structured_dialogue({"Script Writer": "साधारण स्क्रिप्ट।"})
    assert result["status"] == "not_provided_by_specialists"
    assert result["segments"] == []
