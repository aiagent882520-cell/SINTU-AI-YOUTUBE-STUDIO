from pathlib import Path
from types import SimpleNamespace

import pytest

from app.voice_director import VoiceAssignmentError, assign_character_voices, load_voice_profiles


def make_profiles(tmp_path):
    male = tmp_path / "pratham.onnx"
    female = tmp_path / "priyamvada.onnx"
    male.write_bytes(b"model")
    female.write_bytes(b"model")
    return [
        {"profile_id": "pratham", "gender": "male", "age_groups": ["adult"],
         "roles": ["*"], "engine": "Piper TTS", "model_path": str(male),
         "quality": "neural", "supports_emotions": [], "enabled": True},
        {"profile_id": "priyamvada", "gender": "female", "age_groups": ["adult"],
         "roles": ["*"], "engine": "Piper TTS", "model_path": str(female),
         "quality": "neural", "supports_emotions": [], "enabled": True},
    ]


def test_assignments_are_stable_and_preserve_actual_role(tmp_path):
    assignments = assign_character_voices(
        [{"character_id": "c1", "age_group": "adult", "gender": "male",
          "role": "Documentary Producer", "emotion": "serious"}],
        profiles=make_profiles(tmp_path),
    )
    item = assignments["assignments"]["c1"]
    assert item["profile_id"] == "pratham"
    assert item["role"] == "Documentary Producer"
    assert item["requested_emotion"] == "serious"
    assert item["achieved_emotion"] == "neutral"
    assert item["emotion_supported"] is False
    assert item["identity_verification"] == "assignment_consistency_only_not_biometric"


@pytest.mark.parametrize("age", ["child", "adolescent", "elderly"])
def test_adult_piper_profile_never_substitutes_for_other_age_groups(tmp_path, age):
    with pytest.raises(VoiceAssignmentError, match="no verified compatible profile"):
        assign_character_voices(
            [{"character_id": "c1", "age_group": age, "gender": "male", "role": "Narrator"}],
            profiles=make_profiles(tmp_path),
        )


def test_gender_mismatch_is_rejected(tmp_path):
    with pytest.raises(VoiceAssignmentError, match="override"):
        assign_character_voices(
            [{"character_id": "c1", "age_group": "adult", "gender": "female", "role": "Narrator",
              "voice_profile_id": "pratham"}],
            profiles=make_profiles(tmp_path),
        )


def test_owner_override_must_remain_compatible(tmp_path):
    with pytest.raises(VoiceAssignmentError, match="override"):
        assign_character_voices(
            [{"character_id": "c1", "age_group": "adult", "gender": "male", "role": "Narrator"}],
            profiles=make_profiles(tmp_path),
            overrides={"c1": "priyamvada"},
        )


def test_role_tags_match_existing_role_exactly(tmp_path):
    profiles = make_profiles(tmp_path)
    profiles[0]["roles"] = ["Narrator"]
    with pytest.raises(VoiceAssignmentError, match="no verified compatible profile"):
        assign_character_voices(
            [{"character_id": "c1", "age_group": "adult", "gender": "male", "role": "Documentary Producer"}],
            profiles=profiles,
        )


def test_symlinked_model_is_not_eligible(tmp_path):
    profiles = make_profiles(tmp_path)
    link = tmp_path / "linked.onnx"
    link.symlink_to(profiles[0]["model_path"])
    profiles[0]["model_path"] = str(link)
    with pytest.raises(VoiceAssignmentError, match="no verified compatible profile"):
        assign_character_voices(
            [{"character_id": "c1", "age_group": "adult", "gender": "male", "role": "Narrator"}],
            profiles=profiles,
        )


def test_invalid_profile_json_is_rejected():
    with pytest.raises(VoiceAssignmentError, match="valid JSON"):
        load_voice_profiles("{")



def test_timed_dialogue_mixer_applies_scene_relative_offsets(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app import voice_generator

    audio_dir = tmp_path / "generated_audio"
    audio_dir.mkdir()
    segment_path = audio_dir / "dialogue.wav"
    segment_path.write_bytes(b"RIFF" + b"\x00" * 40)
    model_path = audio_dir / "pratham.onnx"
    model_path.write_bytes(b"model")
    monkeypatch.setattr(voice_generator, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(voice_generator.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(voice_generator, "_validate_audio_file", lambda path, expected: {"size_bytes": path.stat().st_size})
    commands = []

    def fake_run(command, **kwargs):
        commands.append(command)
        if command[0].endswith("ffprobe"):
            return SimpleNamespace(returncode=0, stdout='{"format":{"duration":"0.75"},"streams":[{"codec_type":"audio"}]}')
        Path(command[-1]).write_bytes(b"RIFF" + b"\x00" * 40)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(voice_generator.subprocess, "run", fake_run)
    result = voice_generator.mix_dialogue_segments(
        None,
        [{
            "scene_index": 1, "start_seconds": 0.5, "volume": 0.8,
            "character_id": "hero", "profile_id": "pratham", "engine": "Piper TTS", "quality": "neural",
            "model_path": str(model_path), "audio_path": str(segment_path),
            "assignment_provenance": "profile_metadata_compatibility",
            "identity_verification": "assignment_consistency_only_not_biometric",
            "emotion_supported": False, "achieved_emotion": "neutral",
        }],
        [2.0, 4.0],
    )
    ffmpeg_command = next(command for command in commands if command[0].endswith("ffmpeg"))
    assert "adelay=2500|2500" in ffmpeg_command[ffmpeg_command.index("-filter_complex") + 1]
    assert result["segment_count"] == 1
    assert result["character_profiles"] == {"hero": "pratham"}
    assert result["duration_seconds"] == 6.0


def test_timed_dialogue_mixer_rejects_scene_boundary_crossing(tmp_path, monkeypatch):
    from app import voice_generator

    audio_dir = tmp_path / "generated_audio"
    audio_dir.mkdir()
    segment_path = audio_dir / "dialogue.wav"
    segment_path.write_bytes(b"RIFF" + b"\x00" * 40)
    model_path = audio_dir / "pratham.onnx"
    model_path.write_bytes(b"model")
    monkeypatch.setattr(voice_generator, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(voice_generator.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(voice_generator, "_validate_audio_file", lambda path, expected: {"size_bytes": path.stat().st_size})
    monkeypatch.setattr(voice_generator.subprocess, "run", lambda command, **kwargs: (
        SimpleNamespace(returncode=0, stdout='{"format":{"duration":"0.75"},"streams":[{"codec_type":"audio"}]}')
        if command[0].endswith("ffprobe") else pytest.fail("FFmpeg must not run for invalid metadata")
    ))
    with pytest.raises(ValueError, match="crosses its scene boundary"):
        voice_generator.mix_dialogue_segments(
            None,
            [{
                "scene_index": 0, "start_seconds": 0.5, "volume": 1,
                "character_id": "hero", "profile_id": "pratham", "engine": "Piper TTS", "quality": "neural",
                "model_path": str(model_path), "audio_path": str(segment_path),
                "assignment_provenance": "profile_metadata_compatibility",
                "identity_verification": "assignment_consistency_only_not_biometric",
                "emotion_supported": False, "achieved_emotion": "neutral",
            }],
            [1.0],
        )


def test_timed_dialogue_mixer_rejects_conflicting_character_profiles(tmp_path, monkeypatch):
    from app import voice_generator

    audio_dir = tmp_path / "generated_audio"
    audio_dir.mkdir()
    a = audio_dir / "a.wav"
    b = audio_dir / "b.wav"
    a.write_bytes(b"RIFF" + b"\x00" * 40)
    b.write_bytes(b"RIFF" + b"\x00" * 40)
    model_path = audio_dir / "pratham.onnx"
    model_path.write_bytes(b"model")
    monkeypatch.setattr(voice_generator, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(voice_generator.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(voice_generator, "_validate_audio_file", lambda path, expected: {"size_bytes": path.stat().st_size})
    monkeypatch.setattr(voice_generator.subprocess, "run", lambda command, **kwargs: (
        SimpleNamespace(returncode=0, stdout='{"format":{"duration":"0.75"},"streams":[{"codec_type":"audio"}]}')
        if command[0].endswith("ffprobe") else pytest.fail("FFmpeg must not run for invalid metadata")
    ))
    common = {
        "scene_index": 0, "start_seconds": 0, "volume": 1,
        "character_id": "hero",
        "engine": "Piper TTS", "quality": "neural",
        "model_path": str(model_path),
        "assignment_provenance": "profile_metadata_compatibility",
        "identity_verification": "assignment_consistency_only_not_biometric",
        "emotion_supported": False, "achieved_emotion": "neutral",
    }
    with pytest.raises(ValueError, match="conflicting voice profiles"):
        voice_generator.mix_dialogue_segments(
            None,
            [{**common, "profile_id": "pratham", "audio_path": str(a)},
             {**common, "profile_id": "priyamvada", "audio_path": str(b)}],
            [3.0],
        )



def test_voice_override_cannot_reference_unknown_character(tmp_path):
    with pytest.raises(VoiceAssignmentError, match="unknown character"):
        assign_character_voices(
            [{"character_id": "known", "age_group": "adult", "gender": "male", "role": "Narrator"}],
            profiles=make_profiles(tmp_path),
            overrides={"not-present": "pratham"},
        )
