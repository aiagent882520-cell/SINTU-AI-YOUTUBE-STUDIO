import pytest
from pathlib import Path

from app import voice_generator


def test_bounded_audio_writer_saves_chunks(tmp_path):
    output = tmp_path / "voice.mp3"
    size = voice_generator._write_bounded_audio([b"ID3", b"audio-data"], output)
    assert size == 13
    assert output.read_bytes() == b"ID3audio-data"


def test_bounded_audio_writer_rejects_oversized_stream_and_cleans_file(tmp_path):
    output = tmp_path / "voice.mp3"
    with pytest.raises(voice_generator.VoiceGenerationFailed, match="50 MB"):
        voice_generator._write_bounded_audio(
            [b"x" * voice_generator.MAX_AUDIO_BYTES, b"x"], output
        )
    assert not output.exists()


def test_bounded_audio_writer_rejects_empty_stream(tmp_path):
    output = tmp_path / "voice.mp3"
    with pytest.raises(voice_generator.VoiceGenerationFailed, match="empty"):
        voice_generator._write_bounded_audio([], output)
    assert not output.exists()


def test_audio_validator_accepts_wav_header_without_optional_ffprobe(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_generator.shutil, "which", lambda _: None)
    output = tmp_path / "voice.wav"
    output.write_bytes(b"RIFF" + (36).to_bytes(4, "little") + b"WAVE" + b"\x00" * 36)
    result = voice_generator._validate_audio_file(output, "wav")
    assert result["size_bytes"] == 48


def test_audio_validator_rejects_invalid_mp3_header(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_generator.shutil, "which", lambda _: None)
    output = tmp_path / "voice.mp3"
    output.write_bytes(b"not-a-real-mp3-audio-file" + b"\x00" * 30)
    with pytest.raises(voice_generator.VoiceGenerationFailed, match="signature"):
        voice_generator._validate_audio_file(output, "mp3")


def test_audio_validator_rejects_oversized_file(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_generator.shutil, "which", lambda _: None)
    output = tmp_path / "voice.wav"
    output.write_bytes(b"RIFF" + b"\x00" * (voice_generator.MAX_AUDIO_BYTES))
    with pytest.raises(voice_generator.VoiceGenerationFailed, match="safe limits"):
        voice_generator._validate_audio_file(output, "wav")


def test_owner_configured_local_piper_model_bypasses_paid_provider_and_uses_profile_name(tmp_path, monkeypatch):
    model = tmp_path / "child-hi.onnx"
    model.write_bytes(b"verified-model")
    monkeypatch.setattr(voice_generator, "AUDIO_DIR", tmp_path)
    monkeypatch.setattr(voice_generator, "voice_status", lambda: {
        "local_available": False,
        "enabled_by_admin": False,
        "provider_configured": False,
        "model": "disabled",
    })
    monkeypatch.setattr(voice_generator, "_find_executable", lambda configured: "/usr/bin/piper")
    monkeypatch.setattr(voice_generator.shutil, "which", lambda _: None)

    def fake_piper(command, **kwargs):
        output = Path(command[command.index("--output_file") + 1])
        output.write_bytes(b"RIFF" + (36).to_bytes(4, "little") + b"WAVE" + b"\x00" * 36)
        return type("Result", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(voice_generator.subprocess, "run", fake_piper)
    result = voice_generator.generate_voiceover(
        "यह एक परीक्षण वाक्य है।",
        "male",
        model_path_override=str(model),
        voice_name_override="Child Hindi Male",
    )
    assert result["voice"] == "Piper TTS"
    assert result["voice_name"] == "Child Hindi Male"
    assert result["model"] == "child-hi.onnx"
    assert result["provider"] == "Local TTS"
