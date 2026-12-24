import json

import pytest

from app import ai_brain

def test_provider_status_never_exposes_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-test-value")
    monkeypatch.setenv("GROQ_API_KEY", "groq-secret-test-value")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(ai_brain, "_ollama_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    status = ai_brain.provider_status()
    assert status["openai"]["configured"] is True
    assert status["groq"]["configured"] is True
    assert "secret-test-value" not in repr(status)
    assert "groq-secret-test-value" not in repr(status)

def test_gemini_uses_native_rest_and_accepts_aq_key(monkeypatch):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return b'{"candidates":[{"content":{"parts":[{"text":"Namaste from Gemini"}]}}]}'

    captured = {}
    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["api_key_header"] = request.get_header("X-goog-api-key")
        captured["authorization"] = request.get_header("Authorization")
        captured["body"] = request.data.decode("utf-8")
        return FakeResponse()

    # AQ. is an opaque Google API key prefix; do not impose an AIza-only check.
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.Ab8RN-test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)

    assert ai_brain._generate_gemini("hello") == "Namaste from Gemini"
    assert captured["url"] == (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        "gemini-2.5-flash:generateContent"
    )
    assert captured["api_key_header"] == "AQ.Ab8RN-test-key"
    assert captured["authorization"] is None
    assert '"role": "user"' in captured["body"]


def test_auto_provider_requires_a_ready_free_provider(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "none", "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    with pytest.raises(ai_brain.ProviderNotConfigured, match="No configured free AI provider"):
        ai_brain._selected_provider()

def test_auto_provider_never_selects_paid_keys(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert ai_brain._selected_provider() == "gemini"

def test_paid_upgrade_policy_globally_blocks_in_zero_cost_mode(monkeypatch):
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "true")
    assert ai_brain.paid_upgrades_allowed() is False


def test_gemini_free_tier_is_allowed_without_paid_approval(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-free-key")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "false")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    assert ai_brain._selected_provider() == "gemini"



def test_gemini_35_flash_lite_is_allowed_in_zero_cost_mode(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    assert ai_brain._selected_provider() == "gemini"

def test_zero_cost_mode_rejects_non_free_gemini_model(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-pro")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="allowlisted"):
        ai_brain._selected_provider()


def test_zero_cost_mode_blocks_paid_provider_even_if_paid_flags_are_true(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-paid-key")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "true")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="Zero-cost mode"):
        ai_brain._selected_provider()

def test_explicit_provider_without_key_fails(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    with pytest.raises(ai_brain.ProviderNotConfigured):
        ai_brain._selected_provider()



def test_auto_prefers_gemini_then_groq_when_local_is_not_ready(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test")
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "none", "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    assert ai_brain._provider_candidates() == ["gemini", "groq"]


def test_auto_uses_local_only_when_local_backend_is_ready(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "ollama", "service_running": True, "model_available": True,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    assert ai_brain._provider_candidates() == ["gemini", "local"]


def test_default_gemini_model_is_free_allowlisted(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    assert ai_brain._selected_provider() == "gemini"
    assert ai_brain.provider_status()["gemini"]["model"] == "gemini-3.5-flash-lite"


def test_auto_preserves_gemini_error_when_local_is_unavailable(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "none", "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    monkeypatch.setattr(ai_brain, "_generate_gemini", lambda prompt: (_ for _ in ()).throw(
        ai_brain.ProviderRequestError("Gemini API returned HTTP 404. Check key, model, and quota.")
    ))
    with pytest.raises(ai_brain.ProviderRequestError, match="Gemini API returned HTTP 404"):
        ai_brain.generate_text("topic", "content")


def test_auto_falls_back_to_groq_when_gemini_fails(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test")
    monkeypatch.setattr(ai_brain, "_generate_gemini", lambda prompt: (_ for _ in ()).throw(ai_brain.ProviderRequestError("quota")))
    monkeypatch.setattr(ai_brain, "_generate_groq", lambda prompt: "Groq Free response")
    result = ai_brain.generate_text("भारत का इतिहास", "content")
    assert result["provider"] == "groq"
    assert result["output"] == "Groq Free response"


def test_zero_cost_mode_never_enters_openai_client(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "test-paid-key")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="Zero-cost mode"):
        ai_brain._selected_provider()


def test_groq_free_model_allowlist_rejects_paid_or_unknown_models(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test")
    monkeypatch.setenv("GROQ_MODEL", "some-paid-model")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="allowlisted"):
        ai_brain._selected_provider()

def test_video_generation_prompt_enforces_hindi_and_no_text_overlay(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "local")
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "ollama", "service_running": True, "model_available": True,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    captured = {}

    def fake_generate(prompt):
        captured["prompt"] = prompt
        return "निर्माण पैकेज"

    monkeypatch.setattr(ai_brain, "_generate_ollama", fake_generate)
    result = ai_brain.generate_text("भारत के रहस्य पर वीडियो बनाओ", "shorts")
    assert result["output"] == "निर्माण पैकेज"
    assert "At least 90% Hindi" in captured["prompt"]
    assert "Generated visual assets must be text-free" in captured["prompt"]
    assert "separate timed text track" in captured["prompt"]
    assert "SINTU AI YOUTUBE STUDIO brand watermark" in captured["prompt"]


def test_auto_local_backend_falls_back_to_compatible_server(monkeypatch):
    monkeypatch.setenv("LOCAL_AI_BACKEND", "auto")
    monkeypatch.setattr(ai_brain, "_ollama_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": True, "model_available": True,
        "model": "qwen2.5-3b-instruct", "base_url": "http://127.0.0.1:8080/v1"
    })
    selected = ai_brain._active_local_backend()
    assert selected["backend"] == "openai-compatible"
    assert selected["model"] == "qwen2.5-3b-instruct"


def test_local_openai_compatible_response_is_parsed(monkeypatch):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'{"choices":[{"message":{"content":"\\u0928\\u092e\\u0938\\u094d\\u0924\\u0947"}}]}'

    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", lambda *args, **kwargs: FakeResponse())
    result = ai_brain._generate_openai_compatible("hello", {
        "base_url": "http://127.0.0.1:8080/v1", "model": "local-model"
    })
    assert result == "नमस्ते"


def test_local_openai_compatible_status_discovers_first_model(monkeypatch):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self): return b'{"data":[{"id":"qwen-local"}]}'

    monkeypatch.setenv("LOCAL_OPENAI_BASE_URL", "http://127.0.0.1:8080/v1")
    monkeypatch.setenv("LOCAL_OPENAI_MODEL", "auto")
    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", lambda *args, **kwargs: FakeResponse())
    status = ai_brain._local_openai_compatible_status()
    assert status["service_running"] is True
    assert status["model_available"] is True
    assert status["model"] == "qwen-local"


def test_local_openai_compatible_rejects_remote_endpoint(monkeypatch):
    monkeypatch.setenv("LOCAL_OPENAI_BASE_URL", "http://example.com/v1")
    status = ai_brain._local_openai_compatible_status()
    assert status["service_running"] is False
    assert status["model_available"] is False


def test_invalid_local_backend_preference_falls_back_to_auto(monkeypatch):
    monkeypatch.setenv("LOCAL_AI_BACKEND", "unknown-backend")
    monkeypatch.setattr(ai_brain, "_ollama_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": True, "model_available": True,
        "model": "qwen-local", "base_url": "http://127.0.0.1:8080/v1"
    })
    assert ai_brain._active_local_backend()["backend"] == "openai-compatible"


def test_deepseek_provider_status_never_exposes_key(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-secret-test")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-flash")
    monkeypatch.setattr(ai_brain, "_ollama_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    status = ai_brain.provider_status()
    assert status["deepseek"] == {"configured": True, "model": "deepseek-flash"}
    assert "deepseek-secret-test" not in repr(status)


def test_deepseek_provider_is_locked_until_revenue_and_approval(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "deepseek")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "false")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "false")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="Paid upgrade locked"):
        ai_brain._selected_provider()


def test_deepseek_chat_completion_uses_official_compatible_endpoint(monkeypatch):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return b'{"choices":[{"message":{"content":"Namaste from DeepSeek"}}]}'
    captured = {}
    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["auth"] = request.get_header("Authorization")
        captured["body"] = request.data.decode("utf-8")
        return FakeResponse()
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-flash")
    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)
    assert ai_brain._generate_deepseek("hello") == "Namaste from DeepSeek"
    assert captured["url"] == "https://api.deepseek.com/chat/completions"
    assert captured["auth"] == "Bearer test-key"
    assert '"model": "deepseek-flash"' in captured["body"]


def test_claude_provider_status_never_exposes_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "claude-secret-test")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    monkeypatch.setattr(ai_brain, "_ollama_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    status = ai_brain.provider_status()
    assert status["claude"] == {"configured": True, "model": "claude-sonnet-5-5"}
    assert "claude-secret-test" not in repr(status)


def test_claude_provider_is_locked_until_revenue_and_approval(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "claude")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "false")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "false")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "false")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="Paid upgrade locked"):
        ai_brain._selected_provider()


def test_claude_provider_without_key_fails(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "claude")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "false")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "true")
    with pytest.raises(ai_brain.ProviderNotConfigured, match="API key server par set nahi hai"):
        ai_brain._selected_provider()


def test_claude_messages_api_uses_official_endpoint_and_parses_text(monkeypatch):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return b'{"content":[{"type":"thinking","thinking":"internal"},{"type":"text","text":"Namaste from Claude"}]}'
    captured = {}
    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["api_key"] = request.get_header("X-api-key")
        captured["version"] = request.get_header("Anthropic-version")
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("ANTHROPIC_API_VERSION", "2026-10-21")
    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)
    assert ai_brain._generate_claude("hello") == "Namaste from Claude"
    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    assert captured["api_key"] == "test-anthropic-key"
    assert captured["version"] == "2026-10-21"
    assert captured["body"]["model"] == "claude-sonnet-5-5"
    assert captured["body"]["messages"] == [{"role": "user", "content": "hello"}]


def test_claude_generation_uses_selected_provider(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-anthropic-key")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "false")
    monkeypatch.setenv("SINTU_REVENUE_CONFIRMED", "true")
    monkeypatch.setenv("ALLOW_PAID_UPGRADES", "true")
    monkeypatch.setattr(ai_brain, "_generate_claude", lambda prompt: "Claude deliverable")
    monkeypatch.setattr(ai_brain, "provider_status", lambda selected_override=None: {
        "claude": {"configured": True, "model": "claude-sonnet-5-5"}
    })
    result = ai_brain.generate_text("topic", "content")
    assert result == {"provider": "claude", "model": "claude-sonnet-5-5", "output": "Claude deliverable"}



@pytest.mark.parametrize("model", [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
])
def test_groq_native_request_uses_browser_user_agent_and_configured_model(monkeypatch, model):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return b'{"choices":[{"message":{"content":"Groq response"}}]}'

    captured = {}

    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["user_agent"] = request.get_header("User-agent")
        captured["authorization"] = request.get_header("Authorization")
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse()

    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key")
    monkeypatch.setenv("GROQ_MODEL", model)
    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)

    assert ai_brain._generate_groq("hello") == "Groq response"
    assert captured["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert captured["user_agent"] == "Mozilla/5.0"
    assert captured["authorization"] == "Bearer groq-test-key"
    assert captured["body"]["model"] == model


def test_groq_model_defaults_to_gpt_oss_120b(monkeypatch):
    # Isolate this Groq-only test from a real Gemini key loaded from .env.
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_MODEL", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key")
    monkeypatch.setattr(ai_brain, "_ollama_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    monkeypatch.setattr(ai_brain, "_local_openai_compatible_status", lambda: {
        "service_running": False, "model_available": False,
        "model": "auto", "base_url": "http://127.0.0.1:8080/v1"
    })
    assert ai_brain.provider_status()["groq"]["model"] == "openai/gpt-oss-120b"
    assert ai_brain._provider_candidates() == ["groq"]



def test_gemini_vision_review_sends_sampled_contact_sheet_as_inline_image(monkeypatch):
    class FakeResponse:
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def read(self):
            return json.dumps({"candidates":[{"content":{"parts":[{"text":"दृश्य समीक्षा तैयार है"}]}}]}, ensure_ascii=False).encode("utf-8")

    captured = {}
    def fake_urlopen(request, timeout=0):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode("utf-8"))
        captured["key"] = request.get_header("X-goog-api-key")
        return FakeResponse()

    monkeypatch.setenv("GEMINI_API_KEY", "free-test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("SINTU_ZERO_COST_MODE", "true")
    monkeypatch.setattr(ai_brain, "_provider_candidates", lambda selected: ["gemini"])
    monkeypatch.setattr(ai_brain.urllib.request, "urlopen", fake_urlopen)

    result = ai_brain.generate_vision_review("aGVsbG8=", "Review the uploaded video.")
    parts = captured["body"]["contents"][0]["parts"]

    assert result["provider"] == "gemini-free-vision"
    assert result["review"] == "दृश्य समीक्षा तैयार है"
    assert parts[1]["inline_data"]["mime_type"] == "image/jpeg"
    assert parts[1]["inline_data"]["data"] == "aGVsbG8="
    assert captured["key"] == "free-test-key"
    assert "generativelanguage.googleapis.com" in captured["url"]


def test_gemini_vision_review_rejects_oversized_image_before_request(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "free-test-key")
    monkeypatch.setattr(ai_brain, "_provider_candidates", lambda selected: ["gemini"])
    with pytest.raises(ai_brain.ProviderRequestError, match="too large"):
        ai_brain.generate_vision_review("x" * 3_000_001, "Review this.")



def test_runtime_status_reports_free_video_review_and_safe_edit_capabilities(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "free-test-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setattr(ai_brain.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(ai_brain, "_active_local_backend", lambda: {
        "backend": "none", "service_running": False, "model_available": False,
        "model": "qwen2.5:3b", "base_url": "http://127.0.0.1:11434"
    })
    status = ai_brain.resolve_runtime_providers()
    assert status["video"]["sampled_frame_review"]["ready"] is True
    assert status["video"]["sampled_frame_review"]["scope"] == "six sampled frames only"
    assert status["video"]["safe_branded_edit"]["ready"] is True
    assert status["video"]["safe_branded_edit"]["input"] == "MP4 up to 100 MiB"
