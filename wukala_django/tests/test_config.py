import json
import os

from wk_core.config import DEFAULTS, load_config


def test_defaults_when_no_file(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_CONFIG", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    assert cfg.base_url == DEFAULTS["endpoint"]["base_url"]
    assert cfg.model_for("dev") == DEFAULTS["models"]["default"]


def test_role_model_resolution(tmp_path, monkeypatch):
    for var in ("WUKALA_BASE_URL", "WUKALA_MODEL"):
        monkeypatch.delenv(var, raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(
        json.dumps(
            {
                "models": {"small": "a:1b", "big": "b:30b"},
                "roles": {"dev": {"model": "big"}, "po": {"model": "small"}},
            }
        )
    )
    cfg = load_config(cfg_file)
    assert cfg.model_for("dev") == "b:30b"
    assert cfg.model_for("po") == "a:1b"
    assert cfg.model_for("qa") == DEFAULTS["models"]["default"]


def test_literal_model_name_passthrough(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"roles": {"dev": {"model": "llama3.2:3b"}}}))
    cfg = load_config(cfg_file)
    assert cfg.model_for("dev") == "llama3.2:3b"


def test_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("WUKALA_BASE_URL", "http://192.168.1.50:11434/v1")
    monkeypatch.setenv("WUKALA_MODEL", "qwen3-coder:30b")
    cfg = load_config(tmp_path / "missing.json")
    assert cfg.base_url == "http://192.168.1.50:11434/v1"
    assert cfg.model_for("dev") == "qwen3-coder:30b"
    assert cfg.model_for("po") == "qwen3-coder:30b"


def test_request_timeout_unlimited_by_default_and_zero(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_CONFIG", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    assert cfg.request_timeout is None
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"request_timeout": 0}}))
    assert load_config(cfg_file).request_timeout is None
    cfg_file.write_text(json.dumps({"pipeline": {"request_timeout": 900}}))
    assert load_config(cfg_file).request_timeout == 900


def test_null_or_wrong_typed_sections_fall_back_to_defaults(tmp_path):
    # M151: "pipeline": null in a hand-edited config made max_retries,
    # max_review_rounds and request_timeout raise AttributeError mid-run,
    # and "endpoint": null did the same to base_url/api_key, so the run and
    # the settings page both died. A section set to the wrong type is
    # replaced by the default section at load time.
    path = tmp_path / "c.json"
    for section in ("pipeline", "endpoint", "models", "roles", "notifications"):
        for bad in (None, "off", 7, []):
            path.write_text(json.dumps({section: bad}), encoding="utf-8")
            cfg = load_config(path)
            assert cfg.raw[section] == DEFAULTS[section], (section, bad)
            assert cfg.base_url == DEFAULTS["endpoint"]["base_url"]
            assert cfg.api_key == "ollama"
            assert cfg.max_retries == 2
            assert cfg.max_review_rounds == 2
            assert cfg.request_timeout is None
            assert cfg.model_for("dev") == DEFAULTS["models"]["default"]
            assert cfg.temperature_for("dev") == 0.2
            assert cfg.fallbacks_for("dev") == []


def test_real_section_values_still_win_after_normalization(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(
        json.dumps(
            {
                "endpoint": {"base_url": "http://192.168.1.9:11434/v1"},
                "pipeline": {"max_retries": 0, "max_review_rounds": 4},
                "roles": {"dev": {"model": "big:30b"}},
            }
        ),
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.base_url == "http://192.168.1.9:11434/v1"
    assert cfg.max_retries == 0
    assert cfg.max_review_rounds == 4
    assert cfg.model_for("dev") == "big:30b"


def test_null_or_blank_model_name_falls_back_to_the_default(tmp_path, monkeypatch):
    # M152: "models": {"default": null} resolved to None, so every call sent
    # "model": null (HTTP 400 mid-run) and the direct backend died on
    # None.lower(). Blank and non-string names get the same fallback.
    for var in ("WUKALA_MODEL", "WUKALA_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    path = tmp_path / "c.json"
    default = DEFAULTS["models"]["default"]
    for body in (
        {"models": {"default": None}},
        {"models": {"default": "   "}},
        {"models": {"default": 7}},
        {"roles": {"dev": {"model": None}}},
        {"models": {"default": "m", "big": None}, "roles": {"dev": {"model": "big"}}},
        {"models": {"default": "m"}, "roles": {"dev": {"model": 5}}},
    ):
        path.write_text(json.dumps(body), encoding="utf-8")
        assert load_config(path).model_for("dev") == default, body
    # a real name still wins
    path.write_text(json.dumps({"models": {"default": "real:7b"}}), encoding="utf-8")
    assert load_config(path).model_for("dev") == "real:7b"

