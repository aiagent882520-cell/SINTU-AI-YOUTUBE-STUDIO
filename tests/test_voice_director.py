from pathlib import Path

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
    with pytest.raises(VoiceAssignmentError, match="no verified compatible profile"):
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
