"""D6: `wukala serve` defaults to the Django backend; --legacy keeps the old one."""
import wukala.cli as cli


def _dispatch(monkeypatch, argv):
    called = {}
    monkeypatch.setattr("wukala.dj.runner.serve_django", lambda *a: called.setdefault("django", True))
    monkeypatch.setattr("wukala.web.serve", lambda *a: called.setdefault("legacy", True))
    assert cli.main(argv) == 0
    return called


def test_serve_defaults_to_django(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    called = _dispatch(monkeypatch, ["--config", str(tmp_path / "c.json"), "serve"])
    assert called == {"django": True}


def test_serve_legacy_flag(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    called = _dispatch(monkeypatch, ["--config", str(tmp_path / "c.json"), "serve", "--legacy"])
    assert called == {"legacy": True}


def test_serve_django_alias_still_accepted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    called = _dispatch(monkeypatch, ["--config", str(tmp_path / "c.json"), "serve", "--django"])
    assert called == {"django": True}
