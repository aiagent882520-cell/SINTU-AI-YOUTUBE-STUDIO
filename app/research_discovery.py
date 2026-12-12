"""Free, bounded source discovery for documentary research.

Discovery returns candidate references only. It does not authenticate publishers,
verify source independence, or decide whether a source supports a claim.
"""
from __future__ import annotations

import hashlib
import ipaddress
import html
import json
import re
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


MAX_TOPIC_CHARS = 1000
MAX_RESPONSE_BYTES = 1_000_000
MAX_CANDIDATE_SOURCES = 50
DEFAULT_TIMEOUT_SECONDS = 8
_LANGUAGE = re.compile(r"^[a-z]{2,3}$")


class ResearchDiscoveryError(RuntimeError):
    """Raised when a configured public discovery provider cannot be queried."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request_json(url: str, *, allowed_host: str, timeout: int = DEFAULT_TIMEOUT_SECONDS):
    """Fetch JSON only from a fixed provider host; redirects and oversized bodies fail closed."""
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname != allowed_host or parsed.username or parsed.password:
        raise ResearchDiscoveryError("Research provider URL did not match its fixed HTTPS host.")
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "SINTU-AI-YouTube-Studio/1.0 (documentary research discovery)",
        },
        method="GET",
    )
    opener = build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.geturl() != url:
                raise ResearchDiscoveryError("Research provider redirected; redirects are disabled.")
            content_type = response.headers.get("Content-Type", "").lower()
            if "json" not in content_type:
                raise ResearchDiscoveryError("Research provider returned a non-JSON response.")
            raw = response.read(MAX_RESPONSE_BYTES + 1)
    except HTTPError as exc:
        raise ResearchDiscoveryError(f"Research provider returned HTTP {exc.code}.") from None
    except (URLError, TimeoutError, OSError) as exc:
        raise ResearchDiscoveryError(f"Research provider is unavailable ({type(exc).__name__}).") from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ResearchDiscoveryError("Research provider response exceeded the size limit.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ResearchDiscoveryError("Research provider returned invalid JSON.") from None
    if not isinstance(value, dict):
        raise ResearchDiscoveryError("Research provider returned an unexpected response shape.")
    return value


def _clean_excerpt(value, maximum: int = 1800) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^>]{0,500}>", " ", value)
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()[:maximum]


def _abstract_from_inverted_index(index) -> str:
    if not isinstance(index, dict):
        return ""
    positioned = []
    for word, positions in index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for position in positions:
            if type(position) is int and 0 <= position < 100_000:
                positioned.append((position, word))
    positioned.sort(key=lambda item: item[0])
    return _clean_excerpt(" ".join(word for _, word in positioned))


def _safe_public_source_url(value) -> bool:
    if not isinstance(value, str) or len(value) > 2048:
        return False
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        host = parsed.hostname.rstrip(".").lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".localhost"):
            return False
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and (
            address.is_private or address.is_loopback or address.is_link_local
            or address.is_reserved or address.is_unspecified or address.is_multicast
        ):
            return False
        if parsed.port is not None and not 1 <= parsed.port <= 65535:
            return False
        return True
    except (TypeError, ValueError):
        return False


def _source_id(prefix: str, url: str) -> str:
    return prefix + "-" + hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def _openalex_sources(topic: str, limit: int, accessed_at: str) -> list[dict]:
    params = urlencode({
        "search": topic,
        "per-page": min(max(limit, 1), 5),
        "select": "id,doi,title,publication_year,primary_location,abstract_inverted_index",
    })
    data = _request_json(
        "https://api.openalex.org/works?" + params,
        allowed_host="api.openalex.org",
    )
    results = data.get("results")
    if not isinstance(results, list):
        raise ResearchDiscoveryError("OpenAlex response did not contain a results list.")
    sources = []
    for item in results[:limit]:
        if not isinstance(item, dict):
            continue
        title = _clean_excerpt(item.get("title"), 500)
        location = item.get("primary_location") if isinstance(item.get("primary_location"), dict) else {}
        journal = location.get("source") if isinstance(location.get("source"), dict) else {}
        publisher = _clean_excerpt(journal.get("display_name"), 300) or "Publisher not identified (OpenAlex index)"
        landing = location.get("landing_page_url")
        doi = item.get("doi")
        url = landing if isinstance(landing, str) and landing.startswith("https://") else doi
        if not _safe_public_source_url(url):
            continue
        if not title:
            continue
        year = item.get("publication_year")
        published_at = None  # OpenAlex supplies a year, not a verified publication date.
        sources.append({
            "id": _source_id("oa", url),
            "title": title,
            "publisher": publisher,
            "url": url,
            "published_at": published_at,
            "publication_year": year if type(year) is int and 1000 <= year <= 9999 else None,
            "accessed_at": accessed_at,
            "source_type": "academic",
            "evidence_excerpt": _abstract_from_inverted_index(item.get("abstract_inverted_index")) or None,
            "discovery_provider": "OpenAlex",
            "discovery_note": "Search metadata/abstract candidate; publisher page and claim support require independent review.",
        })
    return sources


def _wikipedia_sources(topic: str, language: str, limit: int, accessed_at: str) -> list[dict]:
    # Wikimedia host is constructed only from a tightly validated language code.
    params = urlencode({
        "action": "query",
        "list": "search",
        "srsearch": topic,
        "format": "json",
        "utf8": "1",
        "srlimit": min(max(limit, 1), 5),
    })
    host = f"{language}.wikipedia.org"
    data = _request_json(
        f"https://{host}/w/api.php?" + params,
        allowed_host=host,
    )
    query = data.get("query") if isinstance(data.get("query"), dict) else {}
    results = query.get("search")
    if not isinstance(results, list):
        raise ResearchDiscoveryError("Wikimedia response did not contain a search list.")
    sources = []
    for item in results[:limit]:
        if not isinstance(item, dict):
            continue
        title = _clean_excerpt(item.get("title"), 500)
        pageid = item.get("pageid")
        if not title or type(pageid) is not int:
            continue
        url = f"https://{host}/?curid={pageid}"
        sources.append({
            "id": _source_id("wiki", url),
            "title": title,
            "publisher": f"Wikipedia ({language})",
            "url": url,
            "published_at": None,
            "accessed_at": accessed_at,
            "source_type": "reference",
            "evidence_excerpt": _clean_excerpt(item.get("snippet")) or None,
            "discovery_provider": "Wikimedia search",
            "discovery_note": "Reference candidate only; Wikipedia is not a substitute for primary sources.",
        })
    return sources



def build_research_draft(discovery_result: dict, claims: list[str]) -> dict:
    """Build an editable, unverified evidence ledger from discovery candidates.

    Candidate sources are deliberately not linked to claims automatically. A
    human reviewer must inspect each source and add claim/source relationships.
    """
    from .documentary_research import validate_research_package

    if not isinstance(discovery_result, dict):
        raise ValueError("discovery_result must be an object")
    topic = discovery_result.get("topic")
    sources_in = discovery_result.get("sources")
    if not isinstance(topic, str) or not topic.strip():
        raise ValueError("discovery result has no valid topic")
    if not isinstance(sources_in, list) or not sources_in:
        raise ValueError("at least one discovered source candidate is required")
    if not isinstance(claims, list) or not 1 <= len(claims) <= 100:
        raise ValueError("provide 1–100 factual claim drafts")
    clean_claims = []
    for index, value in enumerate(claims, 1):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 5000:
            raise ValueError(f"claims[{index - 1}] must contain 1–5000 characters")
        clean_claims.append({
            "id": f"claim-{index:03d}",
            "text": value.strip(),
            "claim_type": "factual",
            "status": "unverified",
            "source_ids": [],
            "evidence_notes": "",
        })

    sources = []
    seen = set()
    for item in sources_in[:MAX_CANDIDATE_SOURCES]:
        if not isinstance(item, dict):
            continue
        source_id = item.get("id")
        title = _clean_excerpt(item.get("title"), 500)
        publisher = _clean_excerpt(item.get("publisher"), 300)
        url = item.get("url")
        if (
            not isinstance(source_id, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}", source_id)
            or source_id in seen
            or not title
            or not publisher
            or not _safe_public_source_url(url)
        ):
            continue
        seen.add(source_id)
        published_at = item.get("published_at")
        if not isinstance(published_at, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", published_at):
            published_at = None
        accessed_at = item.get("accessed_at")
        if not isinstance(accessed_at, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", accessed_at):
            continue
        source_type = item.get("source_type")
        if not isinstance(source_type, str) or source_type not in {"primary", "academic", "government", "reputable_news", "reference", "other"}:
            source_type = "other"
        sources.append({
            "id": source_id,
            "title": title,
            "publisher": publisher,
            "url": url,
            "published_at": published_at,
            "accessed_at": accessed_at,
            "source_type": source_type,
            "evidence_excerpt": _clean_excerpt(item.get("evidence_excerpt"), 2000) or None,
            "discovery_provider": _clean_excerpt(item.get("discovery_provider"), 100),
            "discovery_note": _clean_excerpt(item.get("discovery_note"), 500),
        })
    if not sources:
        raise ValueError("discovery result contained no usable public source candidates")

    package = {
        "schema_version": 1,
        "topic": topic.strip(),
        "researched_at": discovery_result.get("researched_at"),
        "sources": sources[:500],
        "claims": clean_claims,
        "draft_status": "requires_human_source_review",
        "claim_source_links_created_automatically": False,
    }
    structural = validate_research_package(package)
    production = {
        "valid": False,
        "errors": ["production: draft claims remain unverified until a reviewer links and evaluates evidence"],
        "acceptance_boundary": (
            "Candidate-source draft only. No source is asserted to support any claim; "
            "independent human fact-checking remains required."
        ),
    }
    return {
        "package": package,
        "structural_validation": structural,
        "production_gate": production,
        "next_required_action": "Review each source, add source_ids and evidence_notes to each claim, then run the documentary production gate.",
    }

def discover_research_sources(
    topic: str,
    *,
    language: str = "en",
    max_results_per_provider: int = 5,
) -> dict:
    """Discover public academic/reference candidates without asserting factual verification."""
    if not isinstance(topic, str) or not topic.strip() or len(topic.strip()) > MAX_TOPIC_CHARS:
        raise ValueError(f"topic must contain 1–{MAX_TOPIC_CHARS} characters")
    if not isinstance(language, str) or not _LANGUAGE.fullmatch(language):
        raise ValueError("language must be a 2–3 letter lowercase language code")
    if type(max_results_per_provider) is not int or not 1 <= max_results_per_provider <= 5:
        raise ValueError("max_results_per_provider must be an integer from 1 to 5")

    topic = topic.strip()
    accessed_at = datetime.now(timezone.utc).date().isoformat()
    sources = []
    provider_results = {}
    errors = []
    providers = (
        ("OpenAlex", lambda: _openalex_sources(topic, max_results_per_provider, accessed_at)),
        ("Wikimedia", lambda: _wikipedia_sources(topic, language, max_results_per_provider, accessed_at)),
    )
    seen_urls = set()
    for name, search in providers:
        try:
            found = search()
            accepted = []
            for source in found:
                if source["url"] in seen_urls:
                    continue
                seen_urls.add(source["url"])
                accepted.append(source)
                sources.append(source)
            provider_results[name] = {"status": "available", "candidate_count": len(accepted)}
        except (ResearchDiscoveryError, ValueError) as exc:
            provider_results[name] = {"status": "unavailable", "candidate_count": 0}
            errors.append(f"{name}: {str(exc)[:180]}")

    return {
        "topic": topic,
        "language": language,
        "researched_at": datetime.now(timezone.utc).isoformat(),
        "status": "candidates_found" if sources else "no_provider_results",
        "sources": sources,
        "provider_results": provider_results,
        "warnings": [
            "Discovered records are candidate sources, not verified evidence.",
            "Abstracts and snippets may be incomplete or generated from provider metadata.",
            "At least two genuinely independent publishers must be reviewed for factual corroboration.",
            "Human fact-checking remains required before documentary narration or production.",
        ],
        "provider_errors": errors,
        "acceptance_boundary": (
            "Source discovery only. No source URL is fetched, no publisher is authenticated, "
            "no source independence is established, and no claim is marked fact-checked."
        ),
        "paid_services_used": False,
        "external_publication_performed": False,
    }
