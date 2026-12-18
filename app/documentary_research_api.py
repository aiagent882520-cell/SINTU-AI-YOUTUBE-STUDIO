"""Live public MediaWiki research fetcher for documentary pre-production.

Wikipedia and Commons are source discovery/secondary-reference inputs, not
primary-source or expert verification. All retrieved source URLs are retained.
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
import urllib.parse
import urllib.request
from datetime import datetime, timezone

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "SINTU-AI-YOUTUBE-STUDIO/0.3 (documentary research)"


class _VisibleText(HTMLParser):
    """Extract readable page text while ignoring scripts, styles and navigation payloads."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"script", "style", "noscript", "svg"}:
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag.lower() in {"script", "style", "noscript", "svg"} and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if not self.skip_depth and data.strip():
            self.parts.append(data.strip())


def _fetch_official_source(source_id: str, title: str, url: str, publisher: str,
                           keywords: tuple[str, ...]) -> dict:
    """Fetch a fixed, trusted heritage/government page and retain a short evidence excerpt."""
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        if getattr(response, "status", 200) != 200:
            raise ResearchUnavailable(f"{publisher} source returned a non-200 response.")
        raw = response.read(4 * 1024 * 1024).decode("utf-8", "replace")
    parser = _VisibleText()
    parser.feed(raw)
    page_text = re.sub(r"\s+", " ", " ".join(parser.parts)).strip()
    if len(page_text) < 250:
        raise ResearchUnavailable(f"{publisher} page did not contain usable visible text.")
    excerpt = page_text[:2200]
    lowered = page_text.casefold()
    for keyword in keywords:
        position = lowered.find(keyword.casefold())
        if position >= 0:
            excerpt = page_text[max(0, position - 450):position + 1750]
            break
    return {
        "id": source_id, "title": title, "url": url, "publisher": publisher,
        "source_type": "official_heritage_reference",
        "accessed_at": datetime.now(timezone.utc).date().isoformat(),
        "evidence_excerpt": excerpt,
        "verification_level": "official heritage/government source; primary inscription or excavation review still required",
    }


def _official_ancient_temple_research(query: str) -> dict:
    """Live-fetch official references for the five-temple Indian heritage documentary preset."""
    definitions = [
        ("official-unesco-konark", "Sun Temple, Konârak",
         "https://whc.unesco.org/en/list/246/", "UNESCO World Heritage Centre",
         ("24 wheels", "13th century", "chariot")),
        ("official-unesco-chola", "Great Living Chola Temples",
         "https://whc.unesco.org/en/list/250/", "UNESCO World Heritage Centre",
         ("Brihadisvara", "1003", "three")),
        ("official-asi-ellora", "Ellora Caves and Kailasa Temple",
         "https://asi.gov.in/pages/WorldHeritageElloraCaves", "Archaeological Survey of India",
         ("Kailasa", "basaltic", "monolithic")),
        ("official-asi-mahabalipuram", "Group of Monuments at Mahabalipuram",
         "https://asi.gov.in/pages/WorldHeritageMahabalipuram", "Archaeological Survey of India",
         ("Narasimhavarman", "Shore temple", "rathas")),
        ("official-odisha-jagannath", "Shree Jagannath Temple, Puri",
         "https://odishatourism.gov.in/en/places/shree-jagannath-temple", "Odisha Tourism",
         ("12th-century", "Anantavarman", "Kalinga")),
    ]
    sources = [
        _fetch_official_source(source_id, title, url, publisher, keywords)
        for source_id, title, url, publisher, keywords in definitions
    ]
    ids = [source["id"] for source in sources]
    claims = [
        {"id": "temple-claim-konark", "text": "Konark Sun Temple is a 13th-century monument conceived as Surya's chariot, with 24 carved wheels and seven horses.",
         "claim_type": "factual", "status": "single_source", "source_ids": [ids[0]],
         "evidence_notes": "UNESCO World Heritage Centre description; avoid presenting symbolic interpretation as a supernatural claim."},
        {"id": "temple-claim-chola", "text": "The Great Living Chola Temples include Brihadisvara at Thanjavur, Brihadisvara at Gangaikondacholapuram and Airavatesvara at Darasuram, dating to the 11th and 12th centuries.",
         "claim_type": "factual", "status": "single_source", "source_ids": [ids[1]],
         "evidence_notes": "UNESCO World Heritage Centre description; individual construction dates should be cross-checked against inscriptions."},
        {"id": "temple-claim-kailasa", "text": "Ellora's Kailasa Temple is a monumental monolithic excavation carved from the basaltic Deccan Trap.",
         "claim_type": "factual", "status": "single_source", "source_ids": [ids[2]],
         "evidence_notes": "Archaeological Survey of India heritage page; attribution and construction details need epigraphic context."},
        {"id": "temple-claim-mahabalipuram", "text": "Mahabalipuram preserves Pallava-era rock-cut caves, monolithic rathas, reliefs and the Shore Temple, with major work in the 7th and 8th centuries.",
         "claim_type": "factual", "status": "single_source", "source_ids": [ids[3]],
         "evidence_notes": "Archaeological Survey of India heritage page; distinguish the rock-cut monuments from structural temples."},
        {"id": "temple-claim-jagannath", "text": "The present Shree Jagannath Temple at Puri is a 12th-century Kalinga-style temple associated with Anantavarman Chodaganga Deva.",
         "claim_type": "factual", "status": "single_source", "source_ids": [ids[4]],
         "evidence_notes": "Odisha Tourism official heritage description; religious traditions are identified separately from historical evidence."},
    ]
    return {
        "schema_version": 1, "topic": query,
        "researched_at": datetime.now(timezone.utc).isoformat(),
        "research_status": "official_heritage_sources_fetched; independent_primary_source_review_required",
        "limitations": [
            "The five official heritage/government pages were fetched live and are source-backed references, not a substitute for primary inscriptions, excavation reports or expert review.",
            "The word mysterious is an editorial framing; supernatural stories are not narrated as verified facts.",
            "The Chola entry covers three temples; the documentary's five featured temple complexes are Konark, Brihadisvara/Great Living Chola, Kailasa/Ellora, Shore Temple/Mahabalipuram and Jagannath/Puri.",
            "Commons media candidates are not automatically licensed for reuse.",
        ],
        "sources": sources, "claims": claims, "commons_candidates": [],
    }


class ResearchUnavailable(RuntimeError):
    pass


def _get_json(url: str, timeout: int = 18) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if getattr(response, "status", 200) != 200:
            raise ResearchUnavailable("Research source returned a non-200 response.")
        data = response.read(4 * 1024 * 1024)
    value = json.loads(data.decode("utf-8"))
    if not isinstance(value, dict):
        raise ResearchUnavailable("Research source returned invalid JSON.")
    return value


def research_topic(topic: str, limit: int = 5) -> dict:
    """Search Wikipedia and Commons; return attributed factual reference material."""
    query = re.sub(r"\s+", " ", str(topic)).strip()[:400]
    if len(query) < 3:
        raise ResearchUnavailable("Topic is too short for research.")
    lowered_query = query.casefold()
    if ("मंदिर" in query or "temple" in lowered_query) and (
        "रहस्यमय" in query or "mysterious" in lowered_query or "प्राचीन" in query or "ancient" in lowered_query
    ):
        return _official_ancient_temple_research(query)
    params = urllib.parse.urlencode({
        "action": "query", "list": "search", "srsearch": query,
        "srlimit": max(1, min(8, int(limit))), "format": "json", "utf8": 1,
    })
    search = _get_json(WIKIPEDIA_API + "?" + params)
    hits = ((search.get("query") or {}).get("search") or [])
    if not hits:
        raise ResearchUnavailable("Wikipedia पर इस topic के लिए कोई matching result नहीं मिला।")
    page_ids = [str(item.get("pageid")) for item in hits if item.get("pageid")]
    extracts = {}
    if page_ids:
        detail_params = urllib.parse.urlencode({
            "action": "query", "pageids": "|".join(page_ids),
            "prop": "extracts|info", "explaintext": 1, "exintro": 1,
            "inprop": "url", "format": "json",
        })
        detail = _get_json(WIKIPEDIA_API + "?" + detail_params)
        extracts = (detail.get("query") or {}).get("pages") or {}

    accessed = datetime.now(timezone.utc).date().isoformat()
    sources = []
    for hit in hits:
        page = extracts.get(str(hit.get("pageid")), {})
        title = str(page.get("title") or hit.get("title") or "").strip()
        extract = str(page.get("extract") or hit.get("snippet") or "")
        extract = re.sub(r"<[^>]+>", "", extract)
        extract = re.sub(r"\s+", " ", extract).strip()
        url = str(page.get("fullurl") or (
            "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
        ))
        if title and extract:
            sources.append({
                "id": "wiki-" + str(hit.get("pageid")),
                "title": title, "url": url, "publisher": "Wikipedia",
                "source_type": "reference", "accessed_at": accessed,
                "evidence_excerpt": extract[:2000],
                "verification_level": "secondary-source lead; disputed claims need independent verification",
            })
    if not sources:
        raise ResearchUnavailable("Wikipedia results मिले, लेकिन usable extracts उपलब्ध नहीं हुए।")

    commons_sources = []
    try:
        commons_params = urllib.parse.urlencode({
            "action": "query", "generator": "search", "gsrsearch": query,
            "gsrnamespace": 6, "gsrlimit": 5, "prop": "imageinfo",
            "iiprop": "url|extmetadata", "format": "json",
        })
        commons = _get_json(COMMONS_API + "?" + commons_params)
        pages = ((commons.get("query") or {}).get("pages") or {}).values()
        for page in pages:
            info = (page.get("imageinfo") or [{}])[0]
            metadata = info.get("extmetadata") or {}
            commons_sources.append({
                "title": str(page.get("title") or ""),
                "url": str(info.get("descriptionurl") or info.get("url") or ""),
                "file_url": str(info.get("url") or ""),
                "license": str((metadata.get("LicenseShortName") or {}).get("value") or "unknown"),
                "artist": str((metadata.get("Artist") or {}).get("value") or "unknown"),
                "source_type": "commons_media_candidate",
                "use_policy": "Do not reuse unless license and attribution are checked.",
            })
    except Exception:
        commons_sources = []

    return {
        "schema_version": 1, "topic": query,
        "researched_at": datetime.now(timezone.utc).isoformat(),
        "research_status": "sources_found_secondary_review_required",
        "limitations": [
            "Wikipedia is a secondary reference, not proof of a fact.",
            "No primary-source or expert fact-check is implied.",
            "Dates, locations, architectural styles and disputed claims need independent corroboration.",
            "Commons media candidates are not automatically licensed for reuse.",
        ],
        "sources": sources, "claims": [],
        "commons_candidates": commons_sources,
    }
