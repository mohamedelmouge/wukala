"""Live literature search for the research stage.

The researcher agent grounds its note in real sources instead of model
memory alone. Primary source is the Semantic Scholar Graph API (free, no
key); fallback is OpenAlex (free, no key). If neither answers - offline,
blocked, rate-limited - the run continues and the research artifact says
plainly that it rests on model knowledge only.

Stdlib only, short timeouts, and failures never break a run.

Arabic ideas are expanded into English academic queries before hitting the
English-indexed APIs (automatic query expansion; Carpineto & Romano,
"A Survey of Automatic Query Expansion in Information Retrieval", ACM
Computing Surveys 2012): a bounded software-domain Arabic->English lexicon
plus the Latin tokens already in the idea (django, react...). Results from
several query variants merge title-deduped; results fetched with a raw
Arabic query pass the BM25 relevance gate from market.py, because
English-index providers often answer Arabic text with noise.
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


# names, not functions: providers resolve at call time so tests (and
# future provider swaps) can patch module attributes
_PROVIDERS = (
    ("Semantic Scholar", "search_semantic_scholar"),
    ("OpenAlex", "search_openalex"),
)

# Bounded Arabic->English software-domain lexicon for query expansion.
# Keys are light stems (market._light_stem) of common idea words.
AR_LEXICON = {
    "تطبيق": "app",
    "موقع": "website",
    "متجر": "online store",
    "حجز": "booking",
    "حجوزات": "booking",
    "مصاريف": "expense tracking",
    "ميزاني": "budgeting",
    "اداره": "management",
    "إدارة": "management",
    "مخزون": "inventory",
    "مطعم": "restaurant",
    "عياده": "clinic",
    "عيادة": "clinic",
    "عيادات": "clinic",
    "توصيل": "delivery",
    "دردشه": "chat",
    "شات": "chat",
    "مهام": "task management",
    "تعليم": "e-learning",
    "مدرسه": "school management",
    "طلاب": "students",
    "موظفين": "employees",
    "رواتب": "payroll",
    "فواتير": "invoicing",
    "عملاء": "crm",
    "عقارات": "real estate",
    "سيارات": "fleet management",
    "صيدليه": "pharmacy",
    "مكتبه": "library",
    "جيم": "gym",
    "لياقه": "fitness",
    "وصفات": "recipes",
    "رحلات": "travel planning",
    "عادات": "habit tracking",
    "ملاحظات": "notes",
    "تذكير": "reminders",
    "دفع": "payments",
    "لعبه": "game",
    "تحليل": "analytics",
    "لوحه": "dashboard",
    "ايجار": "rental",
    "إيجار": "rental",
    "صيانه": "maintenance",
    "مواعيد": "appointments",
    "كافيه": "cafe",
    "مطاعم": "restaurant",
    "مشروع": "project",
    "مشاريع": "project",
}

_AR_STOP = {
    "لتتبع", "تتبع", "لإدارة", "لي", "بس", "مع", "فيه", "عشان", "ده", "دي",
    "الي", "اللي", "في", "من", "على", "الي", "به", "انه", "ان", "يكون",
    "ممكن", "يبقي", "يبقى", "عامل", "عايز", "محتاج", "جديد", "بسيط",
}


def expand_query(query: str, max_variants: int = 3) -> List[str]:
    """Query variants, best first. Arabic ideas get an English variant first.

    Variant 1 (Arabic ideas): lexicon translations + Latin tokens from the
    idea itself. Variant 2: the original query as written. Variant 3: the
    idea's content words (Arabic kept, stopwords dropped). Variants that
    duplicate an earlier one are dropped.
    """
    from .market import _has_arabic, _light_stem

    original = " ".join((query or "").split())
    if not original:
        return []
    variants: List[str] = []
    if _has_arabic(original):
        english_terms: List[str] = []
        for raw_token in original.split():
            token = raw_token.strip(".,!?،()#")
            if not token:
                continue
            if not _has_arabic(token):
                english_terms.append(token.lower())  # django, react, api...
                continue
            stem = _light_stem(token.lower())
            for key in (stem, token.lower()):
                if key in AR_LEXICON:
                    english_terms.append(AR_LEXICON[key])
                    break
        seen = set()
        deduped = [t for t in english_terms if not (t in seen or seen.add(t))]
        if deduped:
            variants.append(" ".join(deduped))
    variants.append(original)
    if _has_arabic(original):
        content_words = [
            w for w in original.split()
            if w.strip(".,!?،()#") not in _AR_STOP and len(w) > 2
        ]
        trimmed = " ".join(content_words[:8])
        if trimmed:
            variants.append(trimmed)
    out: List[str] = []
    for v in variants:
        if v and v not in out:
            out.append(v)
    return out[:max_variants]


def search_literature(query: str, limit: int = 5) -> Tuple[List[Source], str]:
    """Try each provider with each query variant. (sources, provider_name).

    English variants are trusted to the provider's own ranking; results
    fetched with a raw Arabic query pass the BM25 relevance gate from
    market.py, because English-index providers often answer Arabic text
    with noise.
    """
    from .market import _has_arabic, filter_relevant

    merged: List[Source] = []
    seen_titles = set()
    provider_used = ""
    for name, attr in _PROVIDERS:
        fn = globals()[attr]
        for variant in expand_query(query):
            try:
                sources = fn(variant, limit)
            except Exception:
                continue
            if _has_arabic(variant):
                as_results = [
                    {"title": s["title"], "url": str(s.get("url", "")),
                     "snippet": str(s.get("authors", ""))}
                    for s in sources
                ]
                kept = filter_relevant(variant, as_results, limit)
                kept_urls = {r["url"] for r in kept}
                sources = [s for s in sources if str(s.get("url", "")) in kept_urls]
            for s in sources:
                key = str(s.get("title", "")).strip().lower()
                if key and key not in seen_titles:
                    seen_titles.add(key)
                    merged.append(s)
            if sources and not provider_used:
                provider_used = name
            if len(merged) >= limit:
                return merged[:limit], provider_used
    return merged[:limit], provider_used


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
