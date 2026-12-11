"""Strict local Hindi narration executor tests."""
import struct
import wave

import pytest

from app.production_runtime import (
    _execute_local_hindi_narration,
    _extract_hindi_narration_section,
)


SCRIPT = """# Script

## HINDI NARRATION
भारत की प्राचीन सभ्यता ने दुनिया को ज्ञान और संस्कृति की अनमोल विरासत दी।
यह कहानी इतिहास के महत्वपूर्ण अध्यायों को सरल भाषा में समझाती है।

## VISUAL NOTES
पुराने नगर और ऐतिहासिक दृश्य।
"""


def _write_wav(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(8000)
        output.writeframes(struct.pack("<h", 0) * 1600)


def test_extract_hindi_narration_uses_only_explicit_section():
    narration = _extract_hindi_narration_section(SCRIPT)
    assert "भारत की प्राचीन सभ्यता" in narration
    assert "पुराने नगर" not in narration


def test_extract_hindi_narration_rejects_missing_or_non_hindi_section():
    with pytest.raises(ValueError, match="HINDI NARRATION"):
        _extract_hindi_narration_section("भारत की कहानी।")
    with pytest.raises(ValueError, match="95%"):
        _extract_hindi_narration_section(
            "# HINDI NARRATION\nThis is mostly English text with few हिंदी शब्द."
        )


def test_local_narration_requires_real_piper_wav(tmp_path):
    audio_id = "a" * 32

    def fake_piper(text, voice):
        path = tmp_path / f"{audio_id}.wav"
        _write_wav(path)
        return {
            "audio_id": audio_id,
            "filename": path.name,
            "format": "WAV",
            "voice": "Piper TTS",
            "provider": "Local TTS",
            "voice_name": "Pratham",
            "speaker": "male",
            "url": f"/api/audio/{audio_id}",
        }

    evidence = _execute_local_hindi_narration(
        SCRIPT, audio_dir=tmp_path, generate_fn=fake_piper
    )
    assert evidence["kind"] == "verified_local_piper_hindi_narration"
    assert evidence["provider"] == "Piper TTS"
    assert evidence["stage_scope"].startswith("narration_only")


def test_local_narration_rejects_espeak_and_deletes_fallback_file(tmp_path):
    audio_id = "b" * 32

    def fake_espeak(text, voice):
        path = tmp_path / f"{audio_id}.wav"
        _write_wav(path)
        return {
            "audio_id": audio_id,
            "filename": path.name,
            "format": "WAV",
            "voice": "eSpeak NG Hindi",
            "provider": "Local TTS",
            "url": f"/api/audio/{audio_id}",
        }

    with pytest.raises(RuntimeError, match="Piper TTS"):
        _execute_local_hindi_narration(
            SCRIPT, audio_dir=tmp_path, generate_fn=fake_espeak
        )
    assert not (tmp_path / f"{audio_id}.wav").exists()
