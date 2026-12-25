import asyncio
from types import SimpleNamespace

from app import main


class FakeRequest:
    def __init__(self, payload):
        self.state = SimpleNamespace(user={"id": 27, "username": "owner"})
        self._payload = payload

    async def json(self):
        return self._payload


def test_guide_chat_loads_preferences_for_authenticated_owner(monkeypatch, tmp_path):
    monkeypatch.setenv("SINTU_DATA_DIR", str(tmp_path))
    observed = {}

    monkeypatch.setattr(main, "_studio_owner", lambda request: "owner")
    monkeypatch.setattr(main, "_conversation_owner_id", lambda request: 27)
    monkeypatch.setattr(main, "guide_knowledge_prompt", lambda: "studio knowledge")
    monkeypatch.setattr(main, "get_guide_preferences", lambda owner_id: {"voice": "Pratham"})
    monkeypatch.setattr(main, "resolve_runtime_providers", lambda: {"text": {"provider": "groq", "ready": True}})
    monkeypatch.setattr(
        main,
        "preferences_prompt",
        lambda owner_id: (observed.update(owner_id=owner_id) or "owner preferences"),
    )
    monkeypatch.setattr(
        main,
        "generate_text",
        lambda prompt, category, provider: (
            observed.update(prompt=prompt, provider_arg=provider)
            or {
                "output": "नमस्ते। आपका विषय क्या है?",
                "provider": "groq",
                "model": "test-model",
            }
        ),
    )

    result = asyncio.run(main.studio_guide_chat(FakeRequest({
        "message": "भारत की अर्थव्यवस्था पर डॉक्यूमेंट्री बनाओ",
        "history": [],
    })))

    assert observed["owner_id"] == 27
    assert result["output"] == "नमस्ते। आपका विषय क्या है?"
    assert result["provider"] == "groq"
    assert result["executed"] is False
    assert result["intent"] == "GENERAL_CHAT"
    assert observed["provider_arg"] == "groq"
    assert "recent_conversation" in observed["prompt"]
