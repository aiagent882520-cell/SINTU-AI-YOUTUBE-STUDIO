from app import research_discovery as discovery


def _provider_payloads(url, *, allowed_host, timeout=8):
    if allowed_host == "api.openalex.org":
        return {
            "results": [{
                "title": "A peer reviewed historical study",
                "doi": "https://doi.org/10.1234/example",
                "publication_year": 2022,
                "primary_location": {
                    "landing_page_url": "https://journal.example.org/article/1",
                    "source": {"display_name": "Journal of Example History"},
                },
                "abstract_inverted_index": {"Carefully": [0], "Evidence": [1], "matters.": [2]},
            }]
        }
    return {
        "query": {
            "search": [{
                "title": "Example historical topic",
                "pageid": 12345,
                "snippet": "A <span>reference</span> entry for the topic.",
            }]
        }
    }


def test_discovery_returns_academic_and_reference_candidates_without_claiming_verification(monkeypatch):
    monkeypatch.setattr(discovery, "_request_json", _provider_payloads)
    result = discovery.discover_research_sources("Example historical topic", language="en", max_results_per_provider=2)

    assert result["status"] == "candidates_found"
    assert {item["source_type"] for item in result["sources"]} == {"academic", "reference"}
    assert result["provider_results"]["OpenAlex"]["status"] == "available"
    assert result["provider_results"]["Wikimedia"]["status"] == "available"
    assert all(item["accessed_at"] for item in result["sources"])
    assert all(item["id"] and item["url"].startswith("https://") for item in result["sources"])
    assert any("Carefully Evidence matters." in (item["evidence_excerpt"] or "") for item in result["sources"])
    assert any("reference entry" in (item["evidence_excerpt"] or "") for item in result["sources"])
    assert "no claim is marked fact-checked" in result["acceptance_boundary"]
    assert result["paid_services_used"] is False
    assert result["external_publication_performed"] is False


def test_discovery_fails_closed_when_providers_are_unavailable(monkeypatch):
    def unavailable(*args, **kwargs):
        raise discovery.ResearchDiscoveryError("provider timeout")

    monkeypatch.setattr(discovery, "_request_json", unavailable)
    result = discovery.discover_research_sources("A research topic")

    assert result["status"] == "no_provider_results"
    assert result["sources"] == []
    assert len(result["provider_errors"]) == 2
    assert all(item["status"] == "unavailable" for item in result["provider_results"].values())


def test_discovery_rejects_invalid_input_before_network(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError("network must not be called for invalid input")

    monkeypatch.setattr(discovery, "_request_json", unexpected)
    for kwargs in (
        {"topic": ""},
        {"topic": "x" * (discovery.MAX_TOPIC_CHARS + 1)},
        {"topic": "topic", "language": "en/evil"},
        {"topic": "topic", "max_results_per_provider": 0},
        {"topic": "topic", "max_results_per_provider": True},
    ):
        try:
            discovery.discover_research_sources(**kwargs)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {kwargs}")


def test_provider_fetch_rejects_unapproved_hosts_before_network():
    try:
        discovery._request_json("https://127.0.0.1/private", allowed_host="api.openalex.org")
    except discovery.ResearchDiscoveryError as exc:
        assert "fixed HTTPS host" in str(exc)
    else:
        raise AssertionError("unapproved host must be rejected")


def test_wikipedia_language_is_validated_before_host_construction(monkeypatch):
    monkeypatch.setattr(discovery, "_request_json", _provider_payloads)
    try:
        discovery.discover_research_sources("topic", language="en.example")
    except ValueError as exc:
        assert "language" in str(exc)
    else:
        raise AssertionError("invalid language code must be rejected")
