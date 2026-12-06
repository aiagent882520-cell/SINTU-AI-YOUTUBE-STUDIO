from pathlib import Path
from types import SimpleNamespace

import pytest

from app import main


def test_production_dialogue_helper_synthesizes_assigned_piper_and_mixes(tmp_path, monkeypatch):
    audio_dir = tmp_path / "generated_audio"
    audio_dir.mkdir()
    model = tmp_path / "pratham.onnx"
    model.write_bytes(b"verified-model")
    generated = audio_dir / "segment.wav"
    calls = {}

    monkeypatch.setattr(main, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(main, "assign_character_voices", lambda characters, overrides=None: {
        "assignments": {
            "hero": {
                "character_id": "hero", "gender": "male", "profile_id": "pratham",
                "model_path": str(model), "supports_emotions": [], "engine": "Piper TTS", "quality": "neural",
                "assignment_provenance": "profile_metadata_compatibility",
                "identity_verification": "assignment_consistency_only_not_biometric",
            }
        }
    })

    def fake_generate(text, voice):
        calls["voice"] = voice
        generated.write_bytes(b"RIFF" + b"\x00" * 40)
        return {"voice": "Piper TTS", "model": "pratham.onnx", "filename": generated.name}

    def fake_mix(narration_path, segments, scene_durations):
        calls["narration"] = narration_path
        calls["segments"] = segments
        calls["durations"] = scene_durations
        return {"path": audio_dir / "mixed.wav", "segment_count": len(segments),
                "character_profiles": {"hero": "pratham"}}

    monkeypatch.setattr(main, "generate_voiceover", fake_generate)
    monkeypatch.setattr(main, "mix_dialogue_segments", fake_mix)
    mixed, report = main._synthesize_character_dialogue(
        [{"character_id": "hero", "age_group": "adult", "gender": "male", "role": "Narrator"}],
        [{"character_id": "hero", "scene_index": 1, "text": "नमस्कार", "start_seconds": 0.5,
          "volume": 0.8, "emotion": "hopeful"}],
        {}, [4.0, 5.0], narration_path=audio_dir / "narration.wav",
    )
    assert calls["voice"] == "male"
    assert calls["durations"] == [4.0, 5.0]
    assert calls["segments"][0]["profile_id"] == "pratham"
    assert calls["segments"][0]["achieved_emotion"] == "neutral"
    assert mixed == audio_dir / "mixed.wav"
    assert report["segment_count"] == 1


def test_production_dialogue_helper_rejects_synthetic_substitution(tmp_path, monkeypatch):
    audio_dir = tmp_path / "generated_audio"
    audio_dir.mkdir()
    model = tmp_path / "pratham.onnx"
    model.write_bytes(b"verified-model")
    generated = audio_dir / "synthetic.wav"
    generated.write_bytes(b"RIFF" + b"\x00" * 40)
    monkeypatch.setattr(main, "AUDIO_DIR", audio_dir)
    monkeypatch.setattr(main, "assign_character_voices", lambda *a, **k: {
        "assignments": {"hero": {"gender": "male", "profile_id": "pratham",
                                  "model_path": str(model), "supports_emotions": [], "engine": "Piper TTS", "quality": "neural"}}
    })
    monkeypatch.setattr(main, "generate_voiceover", lambda *a, **k: {
        "voice": "eSpeak NG Hindi", "model": "Hindi", "filename": generated.name
    })
    with pytest.raises(main.VoiceUnavailable, match="substituted voice"):
        main._synthesize_character_dialogue(
            [{"character_id": "hero", "age_group": "adult", "gender": "male", "role": "Narrator"}],
            [{"character_id": "hero", "scene_index": 0, "text": "नमस्कार"}],
            {}, [4.0],
        )
    assert not generated.exists()


def test_mixed_timeline_dialogue_offsets_use_trimmed_clip_duration(monkeypatch, tmp_path):
    monkeypatch.setattr(main.shutil, "which", lambda name: "/usr/bin/ffprobe")
    monkeypatch.setattr(main.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="8.0", stderr=""
    ))
    clip_path = tmp_path / "clip.mp4"
    clip_path.write_bytes(b"test-video-placeholder")
    items = [
        {"kind": "image", "duration": 3, "path": tmp_path / "still.jpg"},
        {"kind": "video", "path": clip_path, "trim_start": 1.0, "trim_end": 5.0},
    ]
    assert main._probe_render_scene_durations([], timeline_items=items) == [3.0, 4.0]
