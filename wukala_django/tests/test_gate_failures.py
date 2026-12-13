"""A broken check must never take the run with it.

Found by injecting a gate that raises: the exception walked out of
`Pipeline.start` and the whole run was lost, even though the stage's output was
already in hand. The original's inline checks were wrapped the same way these
are now - a check that breaks is skipped, named in the activity log, and the
run continues.
"""
from pathlib import Path

import pytest

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs import engine as engine_mod


@pytest.fixture
def pipe(runs_dir):
    cfg = load_config(Path(runs_dir).parent / "missing.json")
    return engine_mod.Pipeline(cfg, MockLLM(), runs_root=runs_dir)


def _boom(*a, **k):
    raise RuntimeError("check exploded")


def test_a_gate_that_raises_is_skipped_and_the_run_finishes(pipe):
    engine_mod.GATES.setdefault("research", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.GATES["research"].remove(_boom)
    assert run.status == "done"
    assert (run.dir / "01-research.md").exists()
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وقع (RuntimeError)" in log


def test_a_post_gate_that_raises_is_skipped_too(pipe):
    engine_mod.POST_GATES.setdefault("delivery", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.POST_GATES["delivery"].remove(_boom)
    assert run.status == "done"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وقع (RuntimeError)" in log


def test_a_hook_that_raises_is_skipped(pipe):
    engine_mod.PRE_HOOKS.setdefault("research", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.PRE_HOOKS["research"].remove(_boom)
    assert run.status == "done"
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "وقع قبل الموديل (RuntimeError)" in log


def test_the_log_names_the_check(pipe):
    engine_mod.GATES.setdefault("research", []).append(_boom)
    try:
        run = pipe.start("فكرة")
    finally:
        engine_mod.GATES["research"].remove(_boom)
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "test_gate_failures" in log  # the module the check lives in
