"""Shared pytest isolation from developer-local environment configuration."""
import pytest


@pytest.fixture(autouse=True)
def isolate_optional_image_provider_environment(monkeypatch):
    """Keep developer .env provider selections out of the test environment.

    Tests that exercise a specific provider must opt in explicitly using
    monkeypatch.setenv(), which is automatically restored after each test.
    """
    monkeypatch.delenv("SINTU_IMAGE_GENERATION_MODE", raising=False)
    monkeypatch.delenv("SINTU_DOCUMENTARY_IMAGE_SOURCE", raising=False)


@pytest.fixture(autouse=True)
def isolate_text_model_defaults(monkeypatch):
    # Local .env model selections must not change test expectations.
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
