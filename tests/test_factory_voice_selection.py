from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_factory_exposes_only_supported_local_hindi_speakers():
    html = (ROOT / "app" / "static" / "factory.html").read_text(encoding="utf-8")
    assert 'id="factoryVoice"' in html
    assert 'value="male"' in html and "Pratham" in html
    assert 'value="female"' in html and "Priyamvada" in html
    assert "silently switching speakers" in html


def test_factory_sends_selected_speaker_to_approved_media_endpoint():
    script = (ROOT / "app" / "static" / "factory.js").read_text(encoding="utf-8")
    assert 'voice:$("factoryVoice").value==="female"?"female":"male"' in script
    assert '"/api/production/runs/"+encodeURIComponent(id)+"/produce-media"' in script
