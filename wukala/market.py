"""Market & competitor research: a general web search to complement the
academic literature search (scholar.py).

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


def _search_ddg(query: str, limit: int, timeout: float) -> List[Result]:
    body = urllib.parse.urlencode({"q": query}).encode("utf-8")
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
    url = BING_HTML + "?" + urllib.parse.urlencode({"q": query, "count": str(limit * 2)})
    parser = _BingParser()
    parser.feed(_fetch(url, timeout=timeout))
    results = []
    for r in parser.results:
        r["title"] = html.unescape(r["title"]).strip()
        r["snippet"] = html.unescape(re.sub(r"\s+", " ", r.get("snippet", ""))).strip()
        results.append(r)
    return results[:limit]


def search_web(query: str, limit: int = 5, timeout: float = 6.0):
    """General web results for the idea: (results, provider). ([], "") on failure.

    DuckDuckGo first, Bing as fallback - home/residential IPs usually get
    through one of them; datacenter IPs are often blocked by both.
    """
    for provider, fn in ((DDG, _search_ddg), (BING, _search_bing)):
        try:
            results = fn(query, limit, timeout)
        except Exception:
            results = []
        if results:
            return results, provider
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
