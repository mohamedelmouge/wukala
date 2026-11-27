from wukala.market import (
    _ResultsParser,
    format_market_ar,
    format_market_for_prompt,
)
from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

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
    monkeypatch.setattr("wukala.pipeline.search_web", lambda query, limit=5: (fake, "Bing"))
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
