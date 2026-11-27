"""Live literature search for the research stage.

The researcher agent grounds its note in real sources instead of model
memory alone. Primary source is the Semantic Scholar Graph API (free, no
key); fallback is OpenAlex (free, no key). If neither answers - offline,
blocked, rate-limited - the run continues and the research artifact says
plainly that it rests on model knowledge only.

Stdlib only, short timeouts, and failures never break a run.
"""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from typing import Dict, List, Tuple

Source = Dict[str, object]

_UA = {"User-Agent": "wukala-research/0.1 (local dev tool)"}


def _get_json(url: str, timeout: int = 12) -> dict:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def search_semantic_scholar(query: str, limit: int = 5) -> List[Source]:
    params = urllib.parse.urlencode(
        {"query": query, "limit": limit, "fields": "title,authors,year,url"}
    )
    body = _get_json(f"https://api.semanticscholar.org/graph/v1/paper/search?{params}")
    sources = []
    for paper in body.get("data", []):
        title = (paper.get("title") or "").strip()
        if not title:
            continue
        authors = ", ".join(a.get("name", "") for a in (paper.get("authors") or [])[:3])
        sources.append(
            {
                "title": title,
                "authors": authors,
                "year": paper.get("year"),
                "url": paper.get("url") or "",
            }
        )
    return sources


def search_openalex(query: str, limit: int = 5) -> List[Source]:
    params = urllib.parse.urlencode(
        {"search": query, "per-page": limit, "select": "title,authorships,publication_year,doi"}
    )
    body = _get_json(f"https://api.openalex.org/works?{params}")
    sources = []
    for work in body.get("results", []):
        title = (work.get("title") or "").strip()
        if not title:
            continue
        authors = ", ".join(
            (a.get("author") or {}).get("display_name", "")
            for a in (work.get("authorships") or [])[:3]
        )
        sources.append(
            {
                "title": title,
                "authors": authors,
                "year": work.get("publication_year"),
                "url": work.get("doi") or "",
            }
        )
    return sources


_PROVIDERS = (
    ("Semantic Scholar", search_semantic_scholar),
    ("OpenAlex", search_openalex),
)


def search_literature(query: str, limit: int = 5) -> Tuple[List[Source], str]:
    """Try each provider in order. Returns (sources, provider_name)."""
    for name, fn in _PROVIDERS:
        try:
            sources = fn(query, limit)
            if sources:
                return sources, name
        except Exception:
            continue
    return [], ""


def format_sources_ar(sources: List[Source], provider: str) -> str:
    """The sources block appended to the research artifact (and shown in the UI)."""
    if not sources:
        return (
            "\n\n## ملاحظة عن المصادر\n\n"
            "لم يتم العثور على مصادر حية (لا يوجد إنترنت أو الخدمة محجوبة)، "
            "فهذا البحث مبني على معرفة الموديل فقط.\n"
        )
    lines = [f"\n\n## مصادر حقيقية (عبر {provider})\n"]
    for i, src in enumerate(sources, 1):
        authors = f" - {src['authors']}" if src.get("authors") else ""
        year = f" ({src['year']})" if src.get("year") else ""
        url = f"\n   {src['url']}" if src.get("url") else ""
        lines.append(f"{i}. {src['title']}{authors}{year}{url}")
    return "\n".join(lines) + "\n"


def format_sources_for_prompt(sources: List[Source], provider: str) -> str:
    """English prompt block: small local models follow English more reliably."""
    lines = [
        f"REAL SOURCES found via {provider} - ground the research note in them "
        "and mention the most relevant ones by name:"
    ]
    for src in sources:
        year = f" ({src['year']})" if src.get("year") else ""
        lines.append(f"- {src['title']}{year}")
    return "\n".join(lines)
