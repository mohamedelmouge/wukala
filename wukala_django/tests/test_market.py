from wk_core.market import (
    _ResultsParser,
    format_market_ar,
    format_market_for_prompt,
)
from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline

SAMPLE_HTML = """
<html><body>
<a class="result__a" href="https://example.com/booking-app">Best clinic booking app 2026</a>
<a class="result__snippet">A review of the top clinic booking tools for small clinics.</a>
<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fcompetitor.io%2F">Competitor.io</a>
</body></html>
"""


def test_parser_extracts_titles_urls_and_snippets():
    parser = _ResultsParser()
    parser.feed(SAMPLE_HTML)
    assert len(parser.results) == 2
    assert parser.results[0]["title"] == "Best clinic booking app 2026"
    assert parser.results[0]["url"] == "https://example.com/booking-app"
    assert "top clinic booking tools" in parser.results[0]["snippet"]
    # uddg redirect urls are unwrapped
    assert parser.results[1]["url"] == "https://competitor.io/"


def test_prompt_and_artifact_blocks():
    results = [{"title": "T", "url": "https://x.io", "snippet": "S"}]
    assert "Bing" in format_market_for_prompt(results, "Bing")
    assert "https://x.io" in format_market_for_prompt(results, "Bing")
    ar = format_market_ar(results, "DuckDuckGo")
    assert "السوق والمنافسين" in ar and "https://x.io" in ar
    assert format_market_ar([], "") == ""


def test_pipeline_injects_market_results(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    fake = [{"title": "منافس", "url": "https://m.com", "snippet": "وصف"}]
    monkeypatch.setattr("wk_runs.gates.research_sources.search_web", lambda query, limit=5: (fake, "Bing"))
    cfg = load_config(tmp_path / "missing.json")
    llm = MockLLM()
    state = Pipeline(cfg, llm, runs_root=tmp_path / "runs").start("idea")
    assert state.status == "done"
    research_call = next(
        c for c in llm.calls if "researcher" in c["messages"][0]["content"]
    )
    assert any("MARKET & COMPETITOR" in m["content"] for m in research_call["messages"])
    product_call = next(c for c in llm.calls if '"po"' in str(c["messages"][0]["content"]) or "Role key: po" in c["messages"][0]["content"])
    assert any("MARKET & COMPETITOR" in m["content"] for m in product_call["messages"])
    artifact = (state.dir / "01-research.md").read_text(encoding="utf-8")
    assert "السوق والمنافسين" in artifact and "https://m.com" in artifact
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "بحث السوق" in log


# ---------------------------------------------------------------------------
# M47: language-aware search + BM25 relevance gate
# (Nie 2010 cross-language IR; Robertson & Zaragoza 2009 BM25)

from wk_core.market import (
    _has_arabic,
    filter_relevant,
    search_web,
    BING_HTML,
)


def test_arabic_detection():
    assert _has_arabic("تطبيق لتتبع المصاريف")
    assert not _has_arabic("expense tracker app")
    assert not _has_arabic("")


def test_filter_drops_irrelevant_results():
    query = "تطبيق لتتبع المصاريف اليومية والميزانية"
    results = [
        {"title": "Gunsmithing - Bead blasted steel", "url": "https://a.com", "snippet": "Most accurate caliber"},
        {"title": "تطبيق مصاريف لإدارة الميزانية", "url": "https://b.com", "snippet": "تتبع المصاريف اليومية بسهولة"},
        {"title": "Lead estimation for marksmanship", "url": "https://c.com", "snippet": "ELD Match"},
    ]
    kept = filter_relevant(query, results, 5)
    assert [r["url"] for r in kept] == ["https://b.com"]


def test_filter_ranks_best_first_and_bounds():
    query = "clinic booking app"
    results = [
        {"title": "unrelated cooking", "url": "https://cook.io", "snippet": "recipes"},
        {"title": "clinic booking software", "url": "https://a.io", "snippet": "booking for clinics"},
        {"title": "clinic app", "url": "https://b.io", "snippet": "a clinic"},
    ]
    kept = filter_relevant(query, results, 2)
    assert len(kept) == 2
    assert {r["url"] for r in kept} == {"https://a.io", "https://b.io"}
    assert all("cook" not in r["url"] for r in kept)


def test_filter_empty_inputs():
    assert filter_relevant("", [{"title": "x", "url": "u", "snippet": ""}], 5) == []
    assert filter_relevant("query", [], 5) == []


def test_search_web_reports_filtered_provider(monkeypatch):
    monkeypatch.setattr(
        "wk_core.market._search_ddg",
        lambda q, limit, timeout: [
            {"title": "gunsmithing", "url": "https://g.io", "snippet": "caliber"}
        ],
    )
    monkeypatch.setattr("wk_core.market._search_bing", lambda q, limit, timeout: [])
    results, provider = search_web("تطبيق لتتبع المصاريف", limit=5)
    assert results == []
    assert provider == "DuckDuckGo (filtered)"


def test_search_web_returns_relevant_from_fallback(monkeypatch):
    monkeypatch.setattr(
        "wk_core.market._search_ddg",
        lambda q, limit, timeout: [
            {"title": "gunsmithing", "url": "https://g.io", "snippet": "caliber"}
        ],
    )
    monkeypatch.setattr(
        "wk_core.market._search_bing",
        lambda q, limit, timeout: [
            {"title": "مصاريف وميزانية", "url": "https://m.io", "snippet": "تتبع مصاريف"}
        ],
    )
    results, provider = search_web("تطبيق لتتبع المصاريف", limit=5)
    assert provider == "Bing"
    assert [r["url"] for r in results] == ["https://m.io"]


def test_arabic_query_adds_region_params(monkeypatch):
    captured = {}

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"<html></html>"

    calls = []

    def fake_urlopen(req, timeout=6):
        calls.append(req)
        return FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    search_web("تطبيق مصاريف", limit=1)
    ddg_posts = [r for r in calls if r.data]
    assert ddg_posts and "kl=eg-ar" in ddg_posts[0].data.decode()
    calls.clear()
    search_web("expense tracker", limit=1)
    ddg_posts = [r for r in calls if r.data]
    assert ddg_posts and "kl=" not in ddg_posts[0].data.decode()


def test_bing_arabic_params(monkeypatch):
    captured = {}

    class FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"<html></html>"

    def fake_urlopen(req, timeout=6):
        captured["url"] = req.full_url
        return FakeResp()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    monkeypatch.setattr("wk_core.market._search_ddg", lambda q, limit, timeout: [])
    search_web("تطبيق مصاريف", limit=1)
    url = captured["url"]
    assert url.startswith(BING_HTML)
    assert "setlang=ar" in url and "mkt=ar-EG" in url and "cc=EG" in url


def test_pipeline_reports_filtered_market_results(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "wk_runs.gates.research_sources.search_web", lambda query, limit=5: ([], "Bing (filtered)")
    )
    cfg = load_config(tmp_path / "missing.json")
    state = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("فكرة")
    assert state.status == "done"
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "اتفلترت" in log
