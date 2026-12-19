from app import documentary_research_api as research_api


def test_mysterious_ancient_temple_topic_fetches_five_official_sources(monkeypatch):
    calls = []

    def fake_fetch(source_id, title, url, publisher, keywords):
        calls.append((source_id, url, publisher))
        return {
            "id": source_id,
            "title": title,
            "url": url,
            "publisher": publisher,
            "source_type": "official_heritage_reference",
            "accessed_at": "2026-12-18",
            "evidence_excerpt": "Official heritage source evidence excerpt.",
            "verification_level": "official heritage/government source",
        }

    monkeypatch.setattr(research_api, "_fetch_official_source", fake_fetch)
    result = research_api.research_topic("भारत के 5 सबसे रहस्यमय प्राचीन मंदिर")

    assert result["research_status"].startswith("official_heritage_sources_fetched")
    assert len(calls) == 5
    assert len(result["sources"]) == 5
    assert len(result["claims"]) == 5
    assert calls[2][1] == "https://whc.unesco.org/en/list/243/"
    assert calls[3][1] == "https://whc.unesco.org/en/list/249/"
    assert all("asi.gov.in" not in url for _, url, _ in calls)
    assert all(source["source_type"] == "official_heritage_reference" for source in result["sources"])
    assert all(claim["source_ids"] for claim in result["claims"])
    assert "supernatural stories are not narrated as verified facts." in " ".join(result["limitations"])


def test_ancient_temple_research_fails_closed_when_an_official_source_is_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise research_api.ResearchUnavailable("official source unavailable")

    monkeypatch.setattr(research_api, "_fetch_official_source", unavailable)
    try:
        research_api.research_topic("भारत के 5 सबसे रहस्यमय प्राचीन मंदिर")
    except research_api.ResearchUnavailable as exc:
        assert "official source unavailable" in str(exc)
    else:
        raise AssertionError("Research must fail closed instead of silently claiming official verification.")
