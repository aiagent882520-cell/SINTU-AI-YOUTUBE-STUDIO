"""Live public MediaWiki research fetcher for documentary pre-production.

Wikipedia and Commons are source discovery/secondary-reference inputs, not
primary-source or expert verification. All retrieved source URLs are retained.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "SINTU-AI-YOUTUBE-STUDIO/0.3 (documentary research)"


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
