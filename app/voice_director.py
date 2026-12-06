"""Deterministic character-to-Hindi-voice assignment with truthful capability reporting.

Profiles are data-driven. The built-in Piper profiles are adult-only because the
currently shipped Pratham and Priyamvada models do not establish child, adolescent,
or elderly suitability. Additional verified models can be registered through
SINTU_VOICE_PROFILES_JSON without changing story/planner code.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

SUPPORTED_EMOTIONS = frozenset({
    "happy", "sad", "angry", "fearful", "curious", "surprised",
    "calm", "hopeful", "serious", "whispering", "neutral",
})
AGE_GROUPS = frozenset({"child", "adolescent", "adult", "elderly"})
GENDERS = frozenset({"male", "female"})


class VoiceAssignmentError(ValueError):
    """Raised when a character has no compatible, verified voice profile."""


def _normal(value: Any) -> str:
    return str(value or "").strip().casefold()


def load_voice_profiles(raw: str | None = None) -> list[dict]:
    """Load explicit profile records; never infer age suitability from model names."""
    source = raw if raw is not None else os.getenv("SINTU_VOICE_PROFILES_JSON", "")
    if source:
        try:
            records = json.loads(source)
        except (TypeError, json.JSONDecodeError):
            raise VoiceAssignmentError("SINTU_VOICE_PROFILES_JSON must be valid JSON.") from None
        if not isinstance(records, list):
            raise VoiceAssignmentError("Voice profile configuration must be a JSON array.")
    else:
        records = []
        try:
            from .voice_generator import _local_tts_engines
            for profile_id, gender, speaker in (
                ("pratham", "male", "male"),
                ("priyamvada", "female", "female"),
            ):
                engine, executable, model = _local_tts_engines(speaker)
                if engine == "Piper TTS" and executable and model:
                    records.append({
                        "profile_id": profile_id,
                        "gender": gender,
                        "age_groups": ["adult"],
                        "roles": ["*"],
                        "engine": engine,
                        "model_path": model,
                        "quality": "neural",
                        "supports_emotions": [],
                        "enabled": True,
                    })
        except (ImportError, OSError):
            records = []
    validated = []
    seen = set()
    for item in records:
        if not isinstance(item, dict):
            raise VoiceAssignmentError("Each voice profile must be an object.")
        profile_id = _normal(item.get("profile_id"))
        gender = _normal(item.get("gender"))
        ages = item.get("age_groups")
        roles = item.get("roles", ["*"])
        emotions = item.get("supports_emotions", [])
        if (not profile_id or profile_id in seen or gender not in GENDERS
                or not isinstance(ages, list) or not ages
                or any(_normal(age) not in AGE_GROUPS for age in ages)
                or not isinstance(roles, list) or not roles
                or not isinstance(emotions, list)
                or any(_normal(emotion) not in SUPPORTED_EMOTIONS for emotion in emotions)):
            raise VoiceAssignmentError("Voice profile has invalid id, gender, age groups, roles, or emotion capabilities.")
        if item.get("enabled", True) is not True:
            continue
        model_path = str(item.get("model_path") or "")
        if not model_path or Path(model_path).is_symlink() or not Path(model_path).is_file():
            continue
        seen.add(profile_id)
        validated.append({
            "profile_id": profile_id,
            "gender": gender,
            "age_groups": [_normal(age) for age in ages],
            "roles": [_normal(role) for role in roles],
            "engine": str(item.get("engine") or "unknown"),
            "model_path": model_path,
            "quality": str(item.get("quality") or "unknown"),
            "supports_emotions": [_normal(emotion) for emotion in emotions],
            "enabled": True,
        })
    return validated


def assign_character_voices(
    characters: list[dict],
    *,
    profiles: list[dict] | None = None,
    overrides: dict[str, str] | None = None,
) -> dict:
    """Assign one compatible profile per character and reuse it across all scenes.

    Character role is preserved and matched only against explicit profile role tags;
    no new role taxonomy is imposed. Overrides select a profile, but do not bypass
    age, gender, role, enabled-state, or verified-model checks.
    """
    if not isinstance(characters, list) or not characters:
        raise VoiceAssignmentError("At least one character is required for dialogue voice assignment.")
    profiles = load_voice_profiles() if profiles is None else profiles
    overrides = overrides or {}
    if not isinstance(overrides, dict):
        raise VoiceAssignmentError("Voice overrides must map character IDs to profile IDs.")
    known_character_ids = {
        str(item.get("character_id") or "").strip()
        for item in characters if isinstance(item, dict)
    }
    if any(str(key).strip() not in known_character_ids for key in overrides):
        raise VoiceAssignmentError("Voice override references an unknown character ID.")
    by_id = {}
    assignments = {}
    results = []
    for character in characters:
        if not isinstance(character, dict):
            raise VoiceAssignmentError("Each character must be an object.")
        character_id = str(character.get("character_id") or "").strip()
        age = _normal(character.get("age_group"))
        gender = _normal(character.get("gender"))
        role = str(character.get("role") or "").strip()
        if not character_id or character_id in by_id:
            raise VoiceAssignmentError("Character IDs must be non-empty and unique.")
        if age not in AGE_GROUPS or gender not in GENDERS or not role:
            raise VoiceAssignmentError(f"Character {character_id!r} needs a valid age_group, gender, and existing project role.")
        requested_override = str(overrides.get(character_id) or character.get("voice_profile_id") or "").strip()
        candidates = [
            profile for profile in profiles
            if profile.get("enabled") is True
            and _normal(profile.get("gender")) == gender
            and _normal(profile.get("engine")) == "piper tts"
            and _normal(profile.get("quality")) == "neural"
            and age in [_normal(value) for value in profile.get("age_groups", [])]
            and ("*" in [_normal(value) for value in profile.get("roles", [])]
                 or _normal(role) in [_normal(value) for value in profile.get("roles", [])])
            and profile.get("model_path")
            and Path(str(profile["model_path"])).is_file()
            and not Path(str(profile["model_path"])).is_symlink()
        ]
        if requested_override:
            candidates = [p for p in candidates if _normal(p.get("profile_id")) == _normal(requested_override)]
        if not candidates:
            reason = f"override {requested_override!r} is incompatible" if requested_override else "no verified compatible profile is installed"
            raise VoiceAssignmentError(f"Character {character_id!r} ({age}, {gender}, role={role!r}): {reason}.")
        profile = sorted(candidates, key=lambda p: _normal(p.get("profile_id")))[0]
        requested_emotion = _normal(character.get("emotion") or "neutral")
        if requested_emotion not in SUPPORTED_EMOTIONS:
            raise VoiceAssignmentError(f"Character {character_id!r} requested an unsupported emotion label.")
        emotion_supported = requested_emotion in profile.get("supports_emotions", [])
        assignment = {
            "character_id": character_id,
            "role": role,
            "age_group": age,
            "gender": gender,
            "profile_id": profile["profile_id"],
            "engine": profile.get("engine"),
            "model_path": profile.get("model_path"),
            "quality": profile.get("quality"),
            "requested_emotion": requested_emotion,
            "achieved_emotion": requested_emotion if emotion_supported else "neutral",
            "emotion_supported": emotion_supported,
            "supports_emotions": list(profile.get("supports_emotions", [])),
            "assignment_provenance": "profile_metadata_compatibility",
            "identity_verification": "assignment_consistency_only_not_biometric",
        }
        by_id[character_id] = assignment
        assignments[character_id] = assignment
        results.append(assignment)
    return {
        "assignments": assignments,
        "assignment_count": len(results),
        "emotion_capability": "verified_profile_metadata_only",
        "identity_verification": "assignment_consistency_only_not_biometric",
    }
