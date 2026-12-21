from pathlib import Path


def test_runtime_requirements_are_separate_valid_lines():
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    lines = requirements.read_text(encoding="utf-8").splitlines()

    assert r"\n" not in requirements.read_text(encoding="utf-8")
    assert "edge-tts>=7.2,<8" in lines
    assert "python-multipart>=0.0.9,<1.0" in lines
