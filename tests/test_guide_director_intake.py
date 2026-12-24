from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_guide_agent_uses_conversational_director_intake():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "conversational Film Director and Production Manager" in source
    assert "ask exactly ONE useful question per reply" in source
    assert "2D documentary, 3D documentary, 3D long film, YouTube long, Short, Reel" in source
    assert "PLAN_READY: YES" in source
    assert "PLAN_READY: NO" in source
    assert '"/api/studio-flow/guide/chat"' in source


def test_guide_agent_requires_explicit_approval_before_starting_specialist_workflow():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "explicitStart&&planReady&&!file" in source
    assert '"/api/automation/engines/61/start"' in source
    assert "if(explicitStart&&!planReady)" in source
    assert "final MP4 केवल अलग verified render के बाद ही उपलब्ध माना जाएगा" in source


def test_new_chat_resets_intake_and_plan_approval_state():
    source = (ROOT / "app" / "static" / "guide_agent_drawer.js").read_text(encoding="utf-8")
    assert "guideHistory=[];planReady=false" in source
    assert "Requirements interview · production अभी शुरू नहीं हुई" in source
