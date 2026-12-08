"""The rules map for the parts an idea has (M163/M164 content, ported).

`wk_teams/rules/` holds the rules for the areas the agency has opinions
about (auth, front-end, licensing, and the rest), plus the vendored upstream
skill text under `vendor/`. A stage gets the rules for the parts its idea
names - a login-only project does not pay for the reset and roles rules -
and the front-end parts also load the vendored skills for their area.

Requirements, never code to copy: the block names the rule and why it
matters, it never carries an implementation to paste.

`pipeline.base_rules: false` opts out.
"""
from __future__ import annotations

from wk_teams.rules import block_for as rules_block
from wk_runs.engine import STAGE_TITLES_AR

RULE_STAGES = ("design", "build", "review", "qa")


def _on(config) -> bool:
    raw = config.raw.get("pipeline") or {}
    return bool(raw.get("base_rules", True))


def hook(engine, run, stage, messages, ctx) -> None:
    if stage not in RULE_STAGES or not _on(engine.config):
        return
    block = rules_block(run.stack or "", run.idea or "", stage)
    if not block:
        return
    messages.append({"role": "user", "content": block})
    engine._activity(
        run,
        "قواعد الأجزاء المتطابقة اتضافت لمرحلة "
        f"{STAGE_TITLES_AR.get(stage, stage)} ({run.stack or 'بدون ستاك'})",
    )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    for stage in RULE_STAGES:
        hooks.setdefault(stage, []).append(hook)
