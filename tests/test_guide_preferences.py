from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import guide_preferences as preferences


def test_preferences_are_scoped_by_owner_and_have_safe_defaults(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    first = preferences.get_guide_preferences(11)
    second = preferences.get_guide_preferences(12)

    assert first["language"] == "Hindi"
    assert first["cost_mode"] == "zero-cost"
    assert first["copyright_mode"] == "original-and-rights-cleared"
    assert first["auto_publish"] is False
    assert second["owner_user_id"] == 12
    assert first["owner_user_id"] == 11


def test_preferences_prompt_contains_owner_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    prompt = preferences.preferences_prompt(11)

    assert "Language: Hindi" in prompt
    assert "Cost policy: zero-cost" in prompt
    assert "never call paid APIs" in prompt
    assert "this is NOT authorization" in prompt


def test_preference_update_persists_and_does_not_enable_paid_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    request = SimpleNamespace(state=SimpleNamespace(user={"id": 27}))
    payload = preferences.GuidePreferencesInput(
        language="Bilingual",
        format="youtube-short",
        visual_style="storytelling",
        voice="Priyamvada",
        watermark="sintu-configured",
        revenue_priority="high",
        auto_publish=True,
    )

    result = preferences.save_preferences(payload, request)
    saved = result["preferences"]

    assert result["saved"] is True
    assert saved["owner_user_id"] == 27
    assert saved["language"] == "Bilingual"
    assert saved["format"] == "youtube-short"
    assert saved["voice"] == "Priyamvada"
    assert saved["cost_mode"] == "zero-cost"
    assert saved["auto_publish"] is True


def test_preferences_require_authenticated_owner():
    request = SimpleNamespace(state=SimpleNamespace(user=None))
    with pytest.raises(HTTPException) as error:
        preferences._owner_id(request)
    assert error.value.status_code == 401


def test_preferences_reject_paid_or_unapproved_values():
    with pytest.raises(ValueError):
        preferences.GuidePreferencesInput(cost_mode="paid")
    with pytest.raises(ValueError):
        preferences.GuidePreferencesInput(copyright_mode="copy-trending-video")
