import json
import struct
import wave

import pytest

from app import audio_pipeline


def _write_wav(path, duration=2, rate=22050, channels=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(struct.pack("<h", 100) * int(duration * rate * channels))


def _mock_tools(monkeypatch, voice_duration=5.0, final_ok=True, loudness_lufs='-16.0', true_peak='-1.5'):
    def fake_which(name):
        return f"/usr/bin/{name}"

    def fake_run(command, **kwargs):
        if command[0].endswith("ffprobe"):
            path = command[-1]
            if path.endswith("final.wav"):
                metadata = {
                    "format": {"duration": "6.0"},
                    "streams": [{"codec_type": "audio", "codec_name": "pcm_s16le",
                                 "sample_rate": "48000" if final_ok else "44100", "channels": 2}],
                }
            elif path.endswith("voice.wav"):
                metadata = {"format": {"duration": str(voice_duration)},
                            "streams": [{"codec_type": "audio", "codec_name": "pcm_s16le",
                                         "sample_rate": "22050", "channels": 1}]}
            else:
                metadata = {"format": {"duration": "8.0"},
                            "streams": [{"codec_type": "audio", "codec_name": "pcm_s16le",
                                         "sample_rate": "22050", "channels": 1}]}
            return type("Result", (), {"returncode": 0, "stdout": json.dumps(metadata), "stderr": ""})()
        if command[-1] == "-" and "-af" in command:
            report = {"input_i": loudness_lufs, "input_tp": true_peak,
                      "input_lra": "4.0", "input_thresh": "-26.0", "target_offset": "0.0"}
            return type("Result", (), {"returncode": 0, "stdout": "", "stderr": json.dumps(report)})()
        output = __import__("pathlib").Path(command[-1])
        _write_wav(output, duration=6, rate=48000, channels=2)
        return type("Result", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(audio_pipeline.shutil, "which", fake_which)
    monkeypatch.setattr(audio_pipeline.render_process, "run_render_process", fake_run)


def test_local_audio_mix_generates_verified_48khz_stereo_wav(tmp_path, monkeypatch):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_wav(voice)
    _write_wav(music)
    _mock_tools(monkeypatch)
    result = audio_pipeline.mix_local_production_audio(
        voice, music, ["युद्ध का दृश्य", "रहस्यमयी जंगल", "नदी में बारिश"],
        2, tmp_path / "final.wav", voice_provider="Piper TTS",
    )
    assert result["verified"] is True
    assert result["sample_rate"] == 48000
    assert result["channels"] == 2
    assert result["codec"] == "PCM s16le WAV"
    assert result["narration_provider"] == "Local Piper TTS"
    assert result["music_provider"].endswith("not AI music)")


def test_audio_mix_refuses_to_truncate_narration(tmp_path, monkeypatch):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_wav(voice)
    _write_wav(music)
    _mock_tools(monkeypatch, voice_duration=7.0)
    with pytest.raises(audio_pipeline.AudioMixFailed, match="exceeds the visual timeline"):
        audio_pipeline.mix_local_production_audio(
            voice, music, ["एक दृश्य", "दूसरा दृश्य", "तीसरा दृश्य"],
            2, tmp_path / "final.wav", voice_provider="Piper TTS",
        )
    assert not (tmp_path / "final.wav").exists()


def test_audio_mix_rejects_non_48khz_output_and_cleans_it(tmp_path, monkeypatch):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_wav(voice)
    _write_wav(music)
    _mock_tools(monkeypatch, final_ok=False)
    with pytest.raises(audio_pipeline.AudioMixFailed, match="48 kHz"):
        audio_pipeline.mix_local_production_audio(
            voice, music, ["युद्ध का दृश्य", "रहस्यमयी जंगल", "नदी में बारिश"],
            2, tmp_path / "final.wav", voice_provider="Piper TTS",
        )
    assert not (tmp_path / "final.wav").exists()


def test_audio_mix_rejects_fallback_voice_provider(tmp_path, monkeypatch):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_wav(voice)
    _write_wav(music)
    _mock_tools(monkeypatch)
    with pytest.raises(audio_pipeline.AudioMixFailed, match="only a previously verified local Piper"):
        audio_pipeline.mix_local_production_audio(
            voice, music, ["युद्ध का दृश्य"], 2, tmp_path / "final.wav",
            voice_provider="eSpeak NG Hindi",
        )


def test_audio_mix_rejects_loudness_outside_ebu_r128_acceptance(tmp_path, monkeypatch):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_wav(voice)
    _write_wav(music)
    _mock_tools(monkeypatch, loudness_lufs="-10.0", true_peak="-0.5")
    with pytest.raises(audio_pipeline.AudioMixFailed, match="loudness outside acceptance range"):
        audio_pipeline.mix_local_production_audio(
            voice, music, ["एक दृश्य"], 2, tmp_path / "final.wav",
            voice_provider="Piper TTS",
        )
    assert not (tmp_path / "final.wav").exists()


def test_audio_mix_respects_disabled_sound_effects(tmp_path, monkeypatch):
    voice = tmp_path / "voice.wav"
    music = tmp_path / "music.wav"
    _write_wav(voice)
    _write_wav(music)
    _mock_tools(monkeypatch)
    monkeypatch.setattr(
        audio_pipeline, "generate_scene_sound_effects",
        lambda *args, **kwargs: pytest.fail("disabled SFX must not be generated"),
    )
    result = audio_pipeline.mix_local_production_audio(
        voice, music, ["एक दृश्य"], 2, tmp_path / "final.wav",
        voice_provider="Piper TTS", sound_effects_volume=0.0,
    )
    assert result["sound_effect_cue_count"] == 0
    assert result["verified"] is True
