"""Config loading and per-role model resolution.

Config is a single JSON file (default: wukala.config.json next to the
project, overridable with --config or WUKALA_CONFIG). Everything about
*which model plays which role* lives there, so upgrading hardware later
means editing one file, not the code.

Shape:
{
  "endpoint": {"base_url": "http://localhost:11434/v1", "api_key": "ollama"},
  "models": {"default": "qwen2.5-coder:1.5b", "planner": "qwen2.5-coder:1.5b"},
  "roles": {"po": {"model": "planner", "temperature": 0.4}, ...},
  "pipeline": {"max_retries": 2}
}

Resolution rules, in order:
1. role.model -> key in "models" -> model name
2. role.model that is not a known key is treated as a literal model name
3. missing role config falls back to models.default

Environment overrides (useful for a LAN model server):
  WUKALA_BASE_URL  -> endpoint.base_url
  WUKALA_MODEL     -> every role's model (quick "try a bigger model" switch)
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from typing import Any, Dict

# same file the original tool reads: wukala.config.json at the repo root
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent / "wukala.config.json"

DEFAULTS: Dict[str, Any] = {
    "endpoint": {"base_url": "http://localhost:11434/v1", "api_key": "ollama"},
    "models": {"default": "qwen2.5-coder:1.5b"},
    "roles": {},
    # Ordered backup models tried when a role's model fails (server
    # unreachable, model missing, out of memory). Per-role override:
    # "roles": {"dev": {"fallbacks": ["qwen2.5-coder:0.5b"]}}
    "fallbacks": [],
    # Hosted providers, used only when a role's model is written as
    # "<provider>:<model>" (M164). Empty = local Ollama only, exactly as
    # before. The key is never stored here - only the NAME of the environment
    # variable that holds it:
    # "providers": {"nvidia": {"base_url": "https://integrate.api.nvidia.com/v1",
    #                          "api_key_env": "NVIDIA_API_KEY", "rpm": 40}}
    "providers": {},
    "notifications": {
        # POST a JSON summary to this URL when a run reaches a final state.
        # Empty = off. The URL must be plain http(s); delivery never blocks
        # or breaks a run.
        "webhook_url": "",
        "webhook_events": ["done", "failed"],
        "webhook_timeout": 5,
    },
    "pipeline": {
        # Two architects debate the design before the build (5 design calls
        # instead of 1). Quality up, wall-clock up; false on tight machines.
        "design_debate": True,
        # The finished design is read once by an agent that never saw the brief
        # (EGM fresh-eyes review, 04d). One extra call; never blocks the run.
        "design_review": True,
        # The designer writes a UI spec (04e) and a critic reviews it before
        # any code. Two extra calls, skipped when the build has no interface.
        "ui_spec": True,
        # The reviewer verifies its own factual claims against the code
        # before the verdict (4 review calls instead of 1 per round).
        "review_verification": True,
        # The gating verdict is sampled N times and the majority wins
        # (1..5, kept odd; 1 restores the single guided call).
        "verdict_votes": 3,
        # Cross-run agency memory: retrieved passages from past runs in the
        # early stages, and a distilled memory card at the end of a run.
        "run_memory": True,
        "memory_cards": True,
        # The rules map for the parts the idea has, injected into the
        # design/build/review/qa prompts (requirements, never code to copy).
        "base_rules": True,
        # Every interface the design declares must be defined in the
        # code; drift costs one targeted repair (05j).
        "interface_grounding": True,
        # Each file of 30+ lines in a draft build is rewritten in its own
        # focused dev call, then reassembled (skeleton-of-thought).
        "file_expansion": True,
        # Structural validation of each stage output with bounded
        # corrective retries (Arabic failure reasons in the log).
        "validate_outputs": True,
        # Candidate competition (M39): N dev builds judged by the
        # reviewer, 1 = the normal single build. Capped at 8.
        # Dev agents building in parallel (1 = a single dev). Files are
        # planned by a lead dev and routed to the stack roster.
        "dev_count": 1,
        "candidates": 1,
        # Cross-critique round between the candidates (M39).
        "debate": False,
        "max_retries": 2,
        "request_timeout": None,
        # Executing AI-generated tests means running AI-generated code.
        # Off by default: the QA stage then reports "skipped", never "passed".
        "run_tests": False,
        # "none" (never execute), "docker" (isolated container, no network), or
        # "host" (this machine, same permissions as you - dangerous with
        # generated code; requires allow_host_execution: true).
        "test_runner": "none",
        "allow_host_execution": False,
        "test_timeout": 300,
        # -- the gates and stages that were on by default but were not in
        # this file, so a generated config now lists everything that can be
        # switched. Every one of these is True unless noted, and each is read
        # by its own module: turn one off to skip that check, never to make a
        # run safer than it already is.
        "clarify": True,  # 01b open questions + assumptions
        "spec_align": True,  # 04c perceived spec, checked by the reviewer
        "metamorphic_tests": True,  # QA relation tests + the audit
        "suggestions": True,  # proposals after delivery, approved by the client
        "known_gaps": True,  # the report's known-gaps section
        "product_fit": True,  # 05p product fit against the canvas
        "docstring_audit": True,  # 08b
        "readme_check": True,  # 08a
        "report_grounding": True,  # 09a
        "static_gate": True,  # 07b
        "test_depth": True,  # 07c
        "code_map": True,  # 05b
        "dependency_check": True,  # 05i
        "task_decomposition": True,  # 05d
        "self_refine": True,  # 05e
        "security_audit": True,  # 11
        "security_checklist": True,  # 05o
        "security_steering": True,  # 05k
        "validate_retries": 2,  # corrective attempts per stage
        "max_review_rounds": 2,  # dev<-review rounds before the run fails
    },
}


def int_setting(section: Dict[str, Any], key: str, default: int, minimum: int = 0) -> int:
    """Integer from a hand-editable section; bad or missing -> default (M149)."""
    try:
        return max(int(section.get(key, default)), minimum)
    except (TypeError, ValueError, AttributeError):
        return default


class ConfigError(ValueError):
    """The config file exists but cannot be read as a JSON object (M147)."""


@dataclass
class Config:
    raw: Dict[str, Any] = field(default_factory=lambda: json.loads(json.dumps(DEFAULTS)))
    path: Path | None = None

    @property
    def base_url(self) -> str:
        return os.environ.get("WUKALA_BASE_URL") or self.raw["endpoint"]["base_url"]

    @property
    def api_key(self) -> str:
        return self.raw["endpoint"].get("api_key", "ollama")

    def fallbacks_for(self, role_key: str) -> list:
        """Ordered backup models for a role: role-specific, else global."""
        role_cfg = (self.raw.get("roles") or {}).get(role_key) or {}
        chain = role_cfg.get("fallbacks")
        if not chain:
            chain = self.raw.get("fallbacks") or []
        return [str(m) for m in chain if str(m).strip()]

    @property
    def max_retries(self) -> int:
        # M148: a hand-edited bad value falls back to the default instead of
        # crashing a run halfway (same tolerance max_review_rounds has).
        try:
            return max(int(self.raw.get("pipeline", {}).get("max_retries", 2)), 0)
        except (TypeError, ValueError):
            return 2

    @property
    def max_review_rounds(self) -> int:
        """How many dev<-review fix loops a run may take before failing."""
        raw = self.raw.get("pipeline", {}).get("max_review_rounds", 2)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return 2
        return min(max(value, 0), 10)

    @property
    def request_timeout(self) -> Optional[int]:
        """Seconds one model call may take. None (the default) = no cap,
        so slow local hardware never fails a run on a wall-clock limit;
        set a number (or 0, treated as None) to bring a cap back."""
        val = self.raw.get("pipeline", {}).get("request_timeout", None)
        if val in (None, 0):
            return None
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    def model_for(self, role_key: str) -> str:
        override = os.environ.get("WUKALA_MODEL")
        if override:
            return override
        role_cfg = (self.raw.get("roles") or {}).get(role_key) or {}
        ref = role_cfg.get("model") or "default"
        models = self.raw.get("models") or {}
        name = models.get(ref, ref)
        # M152: "models": {"default": null} (or a blank/number name, or a role
        # model pointing at a null entry) used to resolve to None, so every
        # call sent "model": null and the server answered 400 mid-run, or the
        # direct backend died on None.lower(). Fall back to the default name.
        if not isinstance(name, str) or not name.strip():
            return DEFAULTS["models"]["default"]
        return name

    def temperature_for(self, role_key: str, fallback: float = 0.2) -> float:
        role_cfg = (self.raw.get("roles") or {}).get(role_key) or {}
        try:
            return float(role_cfg.get("temperature", fallback))
        except (TypeError, ValueError):
            return fallback


def load_config(path: str | os.PathLike | None = None) -> Config:
    cfg_path = Path(path or os.environ.get("WUKALA_CONFIG") or DEFAULT_CONFIG_PATH)
    raw: Dict[str, Any] = json.loads(json.dumps(DEFAULTS))
    if cfg_path.exists():
        # M147: utf-8-sig, because Windows Notepad saves a BOM that plain
        # utf-8 hands to json as an invalid first character.
        try:
            user = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise ConfigError(
                f"ملف الإعدادات {cfg_path} فيه غلط في صيغة JSON "
                f"(سطر {exc.lineno}، عمود {exc.colno}): {exc.msg}. "
                "غالبا فاصلة زيادة أو علامة تنصيص ناقصة."
            ) from exc
        if not isinstance(user, dict):
            raise ConfigError(f"ملف الإعدادات {cfg_path} لازم يبدأ بـ {{ }} (كائن JSON).")
        for key, value in user.items():
            if isinstance(value, dict) and isinstance(raw.get(key), dict):
                raw[key].update(value)
            else:
                raw[key] = value
        # M151: a whole section set to null (or to a string, or a number) -
        # "pipeline": null in a hand-edited file - replaced the default
        # section with None, and every reader of raw["pipeline"] then died
        # on None.get(...) mid-run or on the settings page. Restore the
        # default section here, at the one place every config passes
        # through, instead of guarding each of the ~40 readers.
        for key, default_value in DEFAULTS.items():
            if isinstance(default_value, dict) and not isinstance(raw.get(key), dict):
                raw[key] = json.loads(json.dumps(default_value))
    return Config(raw=raw, path=cfg_path)
