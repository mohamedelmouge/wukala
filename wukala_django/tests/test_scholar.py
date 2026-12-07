import wk_core.scholar as scholar
from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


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
        "wk_runs.gates.research_sources.search_literature",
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


# ---------------------------------------------------------------------------
# M48: query expansion for Arabic ideas (Carpineto & Romano 2012)

from wk_core.scholar import expand_query, search_literature


def test_arabic_idea_gets_english_variant_first():
    variants = expand_query("تطبيق لتتبع المصاريف والميزانية")
    assert variants[0] == "app expense tracking budgeting"
    assert variants[1] == "تطبيق لتتبع المصاريف والميزانية"


def test_latin_tokens_ride_along():
    variants = expand_query("تطبيق django لإدارة المخزون")
    assert "django" in variants[0]
    assert "inventory" in variants[0]


def test_english_query_single_variant():
    assert expand_query("multi-agent code review") == ["multi-agent code review"]


def test_expansion_bounded_and_deduped():
    variants = expand_query("متجر متجر متجر")
    assert len(variants) <= 3
    assert len(variants) == len(set(variants))


def test_empty_query():
    assert expand_query("") == []
    assert expand_query("   ") == []


def test_arabic_raw_results_pass_relevance_gate(monkeypatch):
    noise = [
        {"title": "Gunsmithing forum thread", "authors": "X", "year": 2020, "url": "https://g.io"},
    ]
    good = [
        {"title": "Personal expense tracking with LLM agents", "authors": "Y", "year": 2024, "url": "https://e.io"},
    ]

    def fake_s2(q, limit=5):
        if "expense" in q:
            return good
        return noise  # raw Arabic variant gets noise from the API

    monkeypatch.setattr(scholar, "search_semantic_scholar", fake_s2)
    monkeypatch.setattr(scholar, "search_openalex", lambda q, limit=5: [])
    sources, provider = search_literature("تطبيق لتتبع المصاريف", limit=5)
    assert provider == "Semantic Scholar"
    assert [s["url"] for s in sources] == ["https://e.io"]


def test_variants_merge_title_deduped(monkeypatch):
    def fake_s2(q, limit=5):
        return [
            {"title": "Same Paper", "authors": "A", "year": 2023, "url": "https://1.io"},
            {"title": "same paper", "authors": "A", "year": 2023, "url": "https://2.io"},
        ]

    monkeypatch.setattr(scholar, "search_semantic_scholar", fake_s2)
    monkeypatch.setattr(scholar, "search_openalex", lambda q, limit=5: [])
    sources, _ = search_literature("clinic booking app", limit=5)
    assert len(sources) == 1


def test_provider_name_from_first_variant_with_surviving_results(monkeypatch):
    calls = []

    def fake_s2(q, limit=5):
        calls.append(q)
        return []

    def fake_oa(q, limit=5):
        calls.append(q)
        return [{"title": "Booking Systems Survey", "authors": "B", "year": 2022, "url": "https://o.io"}]

    monkeypatch.setattr(scholar, "search_semantic_scholar", fake_s2)
    monkeypatch.setattr(scholar, "search_openalex", fake_oa)
    sources, provider = search_literature("تطبيق حجز عيادات", limit=5)
    assert provider == "OpenAlex"
    assert calls[0] == "app booking clinic"  # expanded variant tried first
