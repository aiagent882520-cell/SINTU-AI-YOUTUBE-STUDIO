"""Focused tests for the zero-cost provider resolver and shared studio wiring."""
from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from app import ai_brain


class _Ids(HTMLParser):
    def __init__(self):
        super().__init__()
        self.seen = set()
        self.duplicates = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id" and value:
                if value in self.seen:
                    self.duplicates.add(value)
                self.seen.add(value)


def test_runtime_resolver_prefers_configured_groq_and_reports_media(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "test-account")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "test-token")
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "none", "model_available": False, "service_running": False,
    })
    monkeypatch.setattr(ai_brain.importlib.util, "find_spec", lambda name: object() if name == "edge_tts" else None)
    monkeypatch.setattr(ai_brain.shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)
    import app.comfyui_client as comfy
    monkeypatch.setattr(comfy, "image_workflow_status", lambda: {"available": False})
    status = ai_brain.resolve_runtime_providers()
    assert status["text"]["provider"] == "groq"
    assert status["image"]["provider"] == "cloudflare_workers_ai_flux_schnell"
    assert status["voice"]["provider"] == "edge-tts"
    assert status["renderer"]["ready"] is True
    assert status["paid_providers"]["veo"] == "locked"


def test_auto_text_candidates_put_groq_before_missing_local_model(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setattr(ai_brain, "provider_status", lambda selected=None: {
        "selected": "auto",
        "groq": {"configured": True, "model": "openai/gpt-oss-120b"},
        "local": {"model_available": False},
        "gemini": {"configured": False, "model": "gemini-3.5-flash-lite"},
    })
    assert ai_brain._provider_candidates() == ["groq"]


def test_dashboard_and_phase2_have_no_duplicate_dom_ids():
    root = Path(__file__).resolve().parents[1] / "app" / "static"
    for filename in ("index.html", "phase2.html"):
        parser = _Ids()
        parser.feed((root / filename).read_text(encoding="utf-8"))
        assert not parser.duplicates, f"{filename} duplicate IDs: {sorted(parser.duplicates)}"


def test_agent_catalog_worker_uses_auto_provider_not_local_only():
    source = (Path(__file__).resolve().parents[1] / "app" / "production_runtime.py").read_text(encoding="utf-8")
    assert 'run_generate(current_worker_prompt, "content", "auto")' in source
    assert 'run_generate(checker_prompt, "content", "auto")' in source
    assert 'run_generate(review_prompt, "content", "auto")' in source
