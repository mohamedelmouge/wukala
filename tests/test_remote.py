import json

import pytest

from wukala import remote
from wukala.config import Config, load_config
from wukala.direct import make_client
from wukala.llm import LLMError, MockLLM
from wukala.roles import ROLES


def _cfg(**extra):
    c = Config()
    c.raw["remote"] = {"base_url": "https://api.openai.com/v1", "api_key_env": "WK_TEST_KEY"}
    c.raw.update(extra)
    return c


def test_key_only_from_env_never_stored(monkeypatch):
    monkeypatch.delenv("WK_TEST_KEY", raising=False)
    cl = remote.RemoteClient("https://api.openai.com/v1", "WK_TEST_KEY")
    with pytest.raises(LLMError) as e:
        cl.api_key
    assert "WK_TEST_KEY" in str(e.value)
    monkeypatch.setenv("WK_TEST_KEY", "sk-secret-123")
    assert cl.api_key == "sk-secret-123"
    cl.api_key = "sk-other"  # ignored
    monkeypatch.delenv("WK_TEST_KEY")
    with pytest.raises(LLMError):
        cl.api_key
    assert "sk-secret-123" not in repr(vars(cl))


def test_http_remote_refused():
    with pytest.raises(LLMError):
        remote.RemoteClient("http://example.com/v1", "K")
    remote.RemoteClient("http://localhost:1234/v1", "K")


def test_routing_by_prefix():
    local = MockLLM(lambda s, m: "LOCAL")
    rc = remote.RoutingClient(local, lambda: MockLLM(lambda s, m: "REMOTE"))
    msgs = [{"role": "user", "content": "x"}]
    with pytest.raises(LLMError):  # no consent yet
        rc.chat("remote:gpt-4o-mini", msgs)
    rc._consented = lambda: True
    assert rc.chat("qwen2.5-coder:1.5b", msgs) == "LOCAL"
    assert rc.chat("remote:gpt-4o-mini", msgs) == "REMOTE"
    assert rc.usage_log is local.usage_log


def test_no_remote_section_means_plain_local():
    c = Config()
    c.raw["endpoint"]["backend"] = "ollama"
    assert not isinstance(make_client(c), remote.RoutingClient)
    c.raw["remote"] = {"base_url": "https://api.openai.com/v1"}
    assert isinstance(make_client(c), remote.RoutingClient)


def test_doctor_warns_cost_and_privacy_and_literal_key(monkeypatch):
    monkeypatch.delenv("WK_TEST_KEY", raising=False)
    c = _cfg(roles={"reviewer": {"model": "remote:gpt-4o-mini"}})
    c.raw["remote"]["api_key"] = "sk-literal"
    text = "\n".join(remote.doctor_lines(c, ROLES))
    assert "reviewer" in text and "شركة تانية" in text and "مش موجود" in text
    assert "بتتجاهله" in text and "sk-literal" not in text
    assert remote.doctor_lines(Config(), ROLES) == []


def test_ui_api_cannot_switch_a_role_to_remote(tmp_path):
    from wukala.ops import CompanyOps as Ops
    import inspect
    # exercise only the guard through update_config on a bare object
    class Fake:
        config = Config()
    Fake.config.path = tmp_path / "c.json"
    for patch in ({"roles": {"dev": {"model": "remote:gpt-4o"}}}, {"models": {"default": "remote:x"}}):
        with pytest.raises(ValueError):
            Ops.update_config(Fake(), patch)
    assert not (tmp_path / "c.json").exists()


def test_remote_blocked_without_explicit_consent(monkeypatch, tmp_path):
    monkeypatch.setenv("WK_TEST_KEY", "k")
    c = _cfg(roles={"reviewer": {"model": "remote:gpt-4o-mini"}})
    c.path = tmp_path / "c.json"
    rc = make_client(c)
    with pytest.raises(LLMError):
        rc.chat("remote:gpt-4o-mini", [{"role": "user", "content": "x"}])
    assert "wukala remote-enable" in "\n".join(remote.doctor_lines(c, ROLES))


def test_enable_needs_exact_phrase(tmp_path):
    c = _cfg()
    c.path = tmp_path / "c.json"
    out = []
    assert not remote.enable(c, input_fn=lambda _p: "yes", out=out.append)
    assert not c.path.exists() and not remote.has_consent(c)
    assert remote.WARNING_AR in out
    assert remote.enable(c, input_fn=lambda _p: remote.CONSENT_PHRASE, out=out.append)
    assert remote.has_consent(c) and '"consent": true' in c.path.read_text(encoding="utf-8")


def test_setup_never_tries_to_pull_remote_models():
    from wukala.setupenv import configured_models

    cfg = {"models": {"default": "qwen:1b", "x": "remote:gpt-4o"}, "fallbacks": {"dev": ["remote:y", "q2"]}}
    assert configured_models(cfg) == ["q2", "qwen:1b"]
    assert configured_models({"models": {"default": "remote:gpt-4o"}}) == ["qwen2.5-coder:1.5b"]


def test_doctor_does_not_warn_about_missing_local_model_for_remote_role(tmp_path, monkeypatch, capsys):
    import json
    from wukala import cli
    import wukala.direct as direct

    cfgp = tmp_path / "c.json"
    cfgp.write_text(json.dumps({
        "endpoint": {"backend": "direct"},
        "remote": {"base_url": "https://api.openai.com/v1", "api_key_env": "WK_TEST_KEY"},
        "roles": {"researcher": {"model": "remote:gpt-4o-mini"}},
    }), encoding="utf-8")
    monkeypatch.setattr(direct, "list_ollama_models", lambda *_a, **_k: {})
    seen = []
    def fake_resolve(name, *_a, **_k):
        seen.append(name)
        if name.startswith("remote:"):
            raise LLMError("not found " + name)
    monkeypatch.setattr(direct, "resolve_model", fake_resolve)
    cli.main(["--config", str(cfgp), "doctor"])
    assert not any(n.startswith("remote:") for n in seen)
    assert "warning (researcher)" not in capsys.readouterr().out


def test_enable_reads_a_config_saved_with_a_bom(tmp_path):
    # M154: a config saved from Notepad on Windows starts with a BOM, and
    # remote-enable read it with plain utf-8, so it died with a
    # JSONDecodeError traceback and recorded no consent.
    path = tmp_path / "c.json"
    body = {"remote": {"base_url": "https://api.openai.com/v1"}}
    path.write_bytes(("\ufeff" + json.dumps(body)).encode("utf-8"))
    c = load_config(path)
    out = []
    assert remote.enable(c, input_fn=lambda _p: remote.CONSENT_PHRASE, out=out.append)
    assert remote.has_consent(c)
    saved = json.loads(path.read_text(encoding="utf-8-sig"))
    assert saved["remote"]["consent"] is True
    assert saved["remote"]["base_url"] == "https://api.openai.com/v1"


def test_enable_tolerates_a_null_remote_section(tmp_path):
    # M154: "remote": null made setdefault return None and the command died
    # with a TypeError before recording anything
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"remote": None}), encoding="utf-8")
    c = load_config(path)
    assert remote.enable(c, input_fn=lambda _p: remote.CONSENT_PHRASE, out=[].append)
    assert remote.has_consent(c)
    assert json.loads(path.read_text(encoding="utf-8"))["remote"]["consent"] is True

