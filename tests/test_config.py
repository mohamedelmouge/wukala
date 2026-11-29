import json
import os

from wukala.config import DEFAULTS, load_config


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
