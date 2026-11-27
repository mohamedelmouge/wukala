import pytest


@pytest.fixture(autouse=True)
def _no_live_literature_search(monkeypatch):
    """The research stage must never hit the network in tests."""
    monkeypatch.setattr(
        "wukala.pipeline.search_literature", lambda query, limit=5: ([], "")
    )
    monkeypatch.setattr("wukala.pipeline.search_web", lambda query, limit=5: ([], ""))
