import wukala.scholar as scholar
from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline


S2_SOURCES = [
    {"title": "Multi-Agent Collaboration: A Survey", "authors": "Guo, Chen", "year": 2024, "url": "https://example.org/1"},
    {"title": "AutoGen: Enabling Next-Gen LLM Applications", "authors": "Wu et al.", "year": 2023, "url": "https://example.org/2"},
]


def test_semantic_scholar_parsing(monkeypatch):
    body = {
        "data": [
            {
                "title": "Multi-Agent Collaboration: A Survey",
                "authors": [{"name": "Guo"}, {"name": "Chen"}],
                "year": 2024,
                "url": "https://example.org/1",
            }
        ]
    }
    monkeypatch.setattr(scholar, "_get_json", lambda url, timeout=12: body)
    sources = scholar.search_semantic_scholar("multi-agent llm")
    assert sources[0]["title"].startswith("Multi-Agent")
    assert sources[0]["authors"] == "Guo, Chen"


def test_fallback_to_openalex_when_semantic_fails(monkeypatch):
    def fake_get(url, timeout=12):
        if "semanticscholar" in url:
            raise OSError("blocked")
        return {
            "results": [
                {
                    "title": "An OpenAlex Work",
                    "authorships": [{"author": {"display_name": "Ali"}}],
                    "publication_year": 2022,
                    "doi": "https://doi.org/10.1/x",
                }
            ]
        }

    monkeypatch.setattr(scholar, "_get_json", fake_get)
    sources, provider = scholar.search_literature("agents")
    assert provider == "OpenAlex"
    assert sources[0]["title"] == "An OpenAlex Work"


def test_all_providers_down_returns_empty(monkeypatch):
    def dead(url, timeout=12):
        raise OSError("offline")

    monkeypatch.setattr(scholar, "_get_json", dead)
    sources, provider = scholar.search_literature("agents")
    assert sources == [] and provider == ""
    assert "معرفة الموديل فقط" in scholar.format_sources_ar([], "")


def test_research_stage_grounds_in_sources(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "wukala.pipeline.search_literature",
        lambda q, limit=5: (S2_SOURCES, "Semantic Scholar"),
    )
    cfg = load_config(tmp_path / "missing.json")
    state = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("multi-agent tools")
    research = (state.dir / "01-research.md").read_text(encoding="utf-8")
    assert "مصادر حقيقية (عبر Semantic Scholar)" in research
    assert "AutoGen" in research
    assert "https://example.org/2" in research
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "2 مصادر حقيقية" in log


def test_research_stage_notes_when_offline(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)  # conftest already stubs search to ([], "")
    cfg = load_config(tmp_path / "missing.json")
    state = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("idea")
    research = (state.dir / "01-research.md").read_text(encoding="utf-8")
    assert "معرفة الموديل فقط" in research
