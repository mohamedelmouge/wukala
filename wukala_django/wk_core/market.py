"""Market & competitor research: a general web search to complement the
academic literature search (scholar.py).

Search is language-aware and relevance-gated: Arabic ideas query the Arabic
market/region endpoints (cross-language IR practice; Nie, "Cross-Language
Information Retrieval", 2010), and every provider's results pass a BM25
relevance filter (Robertson & Zaragoza, "The Probabilistic Relevance
Framework: BM25 and Beyond", FnTIR 2009) - a result that shares no
vocabulary with the idea is dropped instead of polluting prompts, and when
everything is filtered the pipeline says so honestly.

Uses DuckDuckGo's HTML endpoint with the stdlib only. Everything here fails
soft: no network, a blocked request or a changed page shape means "no market
sources", and the pipeline says so honestly in the artifact.
"""

from __future__ import annotations

import html
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from typing import Dict, List

DDG_HTML = "https://html.duckduckgo.com/html/"
BING_HTML = "https://www.bing.com/search"
DDG = "DuckDuckGo"
BING = "Bing"
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

Result = Dict[str, str]


class _ResultsParser(HTMLParser):
    """Extracts title+url from DDG html results (a.result__a) and snippets."""

    def __init__(self) -> None:
        super().__init__()
        self.results: List[Result] = []
        self._in_link = False
        self._in_snippet = False
        self._cur: Result = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get("class", "")
        if tag == "a" and "result__a" in cls:
            self._in_link = True
            self._cur = {"url": _clean_url(attrs.get("href", "")), "title": "", "snippet": ""}
        elif tag == "a" and "result__snippet" in cls:
            self._in_snippet = True

    def handle_endtag(self, tag):
        if tag == "a" and self._in_link:
            self._in_link = False
            if self._cur.get("title") and self._cur.get("url"):
                self.results.append(self._cur)
            self._cur = {}
        elif tag == "a" and self._in_snippet:
            self._in_snippet = False

    def handle_data(self, data):
        if self._in_link:
            self._cur["title"] = self._cur.get("title", "") + data
        elif self._in_snippet and self.results:
            self.results[-1]["snippet"] += data


def _clean_url(href: str) -> str:
    """DDG wraps result URLs in a redirect with uddg=."""
    if "uddg=" in href:
        query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
        if query.get("uddg"):
            return query["uddg"][0]
    return href


def _fetch(url: str, data: bytes = None, timeout: float = 6.0) -> str:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": _UA}, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")


def _has_arabic(text: str) -> bool:
    return bool(_ARABIC_RE.search(text))


def _search_ddg(query: str, limit: int, timeout: float) -> List[Result]:
    params = {"q": query}
    if _has_arabic(query):
        params["kl"] = "eg-ar"  # route Arabic ideas to the Arabic index
    body = urllib.parse.urlencode(params).encode("utf-8")
    parser = _ResultsParser()
    parser.feed(_fetch(DDG_HTML, data=body, timeout=timeout))
    results = []
    for r in parser.results:
        r["title"] = html.unescape(r["title"]).strip()
        r["snippet"] = html.unescape(re.sub(r"\s+", " ", r.get("snippet", ""))).strip()
        results.append(r)
    return results[:limit]


def _bing_url(href: str) -> str:
    """Bing wraps result URLs: /ck/a?...&u=a1<base64url>."""
    query = urllib.parse.parse_qs(urllib.parse.urlparse(html.unescape(href)).query)
    u = (query.get("u") or [""])[0]
    if u.startswith("a1"):
        import base64

        try:
            return base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode("utf-8", "replace")
        except Exception:
            return href
    return href


class _BingParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: List[Result] = []
        self._in_h2 = False
        self._in_link = False
        self._in_caption = False
        self._cur: Result = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        cls = attrs.get("class", "")
        if tag == "h2":
            self._in_h2 = True
        elif tag == "a" and self._in_h2 and attrs.get("href"):
            self._in_link = True
            self._cur = {"url": _bing_url(attrs["href"]), "title": "", "snippet": ""}
        elif tag == "p" and "b_lineclamp" in cls.replace("b_algoSlug", ""):
            pass
        elif tag == "p" and "b_caption" not in cls and self.results and not self.results[-1]["snippet"]:
            # captions are the first <p> inside the result block; b_lineclamp variants included
            if "b_" not in cls or "lineclamp" in cls:
                self._in_caption = True

    def handle_endtag(self, tag):
        if tag == "h2":
            self._in_h2 = False
        elif tag == "a" and self._in_link:
            self._in_link = False
            if self._cur.get("title") and self._cur.get("url"):
                self.results.append(self._cur)
            self._cur = {}
        elif tag == "p" and self._in_caption:
            self._in_caption = False

    def handle_data(self, data):
        if self._in_link:
            self._cur["title"] = self._cur.get("title", "") + data
        elif self._in_caption and self.results:
            self.results[-1]["snippet"] += data


def _search_bing(query: str, limit: int, timeout: float) -> List[Result]:
    params = {"q": query, "count": str(limit * 2)}
    if _has_arabic(query):
        params.update({"setlang": "ar", "mkt": "ar-EG", "cc": "EG"})
    url = BING_HTML + "?" + urllib.parse.urlencode(params)
    parser = _BingParser()
    parser.feed(_fetch(url, timeout=timeout))
    results = []
    for r in parser.results:
        r["title"] = html.unescape(r["title"]).strip()
        r["snippet"] = html.unescape(re.sub(r"\s+", " ", r.get("snippet", ""))).strip()
        results.append(r)
    return results[:limit]


_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

# Arabic light-stem affixes (Larkey et al., SIGIR 2002): without them,
# 'المصاريف' and 'مصاريف' or 'لتتبع' and 'تتبع' count as different words
# and the relevance gate would drop on-topic Arabic results.
_AR_PREFIXES = ("\u0648\u0627\u0644", "\u0641\u0627\u0644", "\u0628\u0627\u0644",
                "\u0643\u0627\u0644", "\u0644\u0644", "\u0627\u0644",
                "\u0648", "\u0641", "\u0628", "\u0643", "\u0644")
_AR_SUFFIXES = ("\u0629", "\u0647\u0627", "\u0647\u0645", "\u0646\u0627", "\u0643\u0645")


def _light_stem(token: str) -> str:
    """Conservative Arabic light stem; Latin tokens pass through."""
    if not _ARABIC_RE.search(token):
        return token
    for pre in _AR_PREFIXES:
        if token.startswith(pre) and len(token) - len(pre) >= 3:
            token = token[len(pre):]
            break
    for suf in _AR_SUFFIXES:
        if token.endswith(suf) and len(token) - len(suf) >= 3:
            token = token[: -len(suf)]
            break
    return token


def _tokens(text: str) -> List[str]:
    return [
        stemmed
        for t in _TOKEN_RE.findall(text.lower())
        if len(t) > 1
        for stemmed in [_light_stem(t)]
        if len(stemmed) > 1
    ]


def filter_relevant(query: str, results: List[Result], limit: int) -> List[Result]:
    """BM25 relevance gate: rank results against the idea, drop zero-overlap.

    A result that shares no token with the query is noise (it happens often
    when an English-index provider answers an Arabic query) and must not
    reach the models. Returns at most `limit` results, best first.
    """
    query_terms = _tokens(query)
    if not query_terms or not results:
        return []
    import math
    from collections import Counter

    docs = []
    for r in results:
        # titles carry more meaning than snippets: triple their tokens
        docs.append(_tokens(r["title"]) * 3 + _tokens(r.get("snippet", "")))
    n_docs = len(docs)
    avgdl = sum(len(d) for d in docs) / max(1, n_docs) or 1.0
    df: Counter = Counter()
    for d in docs:
        for tok in set(d):
            df[tok] += 1
    k1, b = 1.2, 0.75

    scored = []
    for idx, d in enumerate(docs):
        tf = Counter(d)
        score = 0.0
        for term in query_terms:
            if term not in tf:
                continue
            idf = math.log((n_docs - df[term] + 0.5) / (df[term] + 0.5) + 1.0)
            denom = tf[term] + k1 * (1 - b + b * len(d) / avgdl)
            score += idf * (tf[term] * (k1 + 1)) / denom
        if score > 0.0:
            scored.append((score, idx))
    scored.sort(key=lambda s: s[0], reverse=True)
    return [results[idx] for _, idx in scored[:limit]]


def search_web(query: str, limit: int = 5, timeout: float = 6.0):
    """General web results for the idea: (results, provider).

    ([], "") on failure; ([], "<provider> (filtered)") when results came
    back but none shared vocabulary with the idea, so the pipeline can say
    honestly that results were filtered instead of claiming no internet.
    DuckDuckGo first, Bing as fallback.
    """
    filtered_from = ""
    for provider, fn in ((DDG, _search_ddg), (BING, _search_bing)):
        try:
            raw = fn(query, limit * 2, timeout)
        except Exception:
            raw = []
        if not raw:
            continue
        relevant = filter_relevant(query, raw, limit)
        if relevant:
            return relevant, provider
        if not filtered_from:
            filtered_from = provider
    if filtered_from:
        return [], f"{filtered_from} (filtered)"
    return [], ""


def format_market_for_prompt(results: List[Result], provider: str) -> str:
    """English prompt block: small local models follow English more reliably."""
    lines = [
        f"MARKET & COMPETITOR RESULTS found via {provider} - use them for the "
        "market and competitor analysis:",
    ]
    for r in results:
        lines.append(f"- {r['title']} ({r['url']})")
        if r.get("snippet"):
            lines.append(f"  {r['snippet'][:300]}")
    return "\n".join(lines)


def format_market_ar(results: List[Result], provider: str) -> str:
    """Arabic block appended to the research artifact."""
    if not results:
        return ""
    lines = [f"\n\n## نتائج السوق والمنافسين (عبر {provider})\n"]
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r['title']}\n   {r['url']}")
        if r.get("snippet"):
            lines.append(f"   {r['snippet'][:200]}")
    return "\n".join(lines) + "\n"
