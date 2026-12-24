from app.guide_knowledge import GUIDE_RESEARCH_DOMAINS, guide_knowledge_prompt


def test_guide_agent_knows_all_thirty_requested_research_domains():
    assert len(GUIDE_RESEARCH_DOMAINS) == 30
    prompt = guide_knowledge_prompt().casefold()
    for term in (
        "earning systems", "trending video", "history", "geography", "physics",
        "chemistry", "biology", "political and social", "law", "government rules",
        "ai and llm", "adca", "firewall", "cybersecurity", "bug research",
        "ethical hacking", "freelancing", "religion and culture", "economy",
        "hindi literature", "mathematics", "engineering", "vehicles and transport",
        "industrial plants", "health and disease", "entertainment",
    ):
        assert term in prompt


def test_guide_agent_prompt_prioritizes_revenue_without_promising_income():
    prompt = guide_knowledge_prompt().casefold()
    assert "revenue priority" in prompt
    assert "never promise income" in prompt
    assert "estimated revenue" in prompt
    assert "money received" in prompt


def test_guide_agent_prompt_enforces_originality_branding_and_safety():
    prompt = guide_knowledge_prompt().casefold()
    assert "do not plagiarize" in prompt
    assert "do not remove another creator's watermark" in prompt
    assert "apply the owner's sintu watermark" in prompt
    assert "authorized labs" in prompt
    assert "emergency stop" in prompt
    assert "paid apis remain locked" in prompt


def test_guide_agent_prompt_does_not_claim_unimplemented_video_analysis():
    prompt = guide_knowledge_prompt().casefold()
    assert "when media-analysis/editing tools are available" in prompt
    assert "never claim to have watched or edited a video" in prompt
