"""The parity harness: same idea, both engines, compared artifacts.

This is the test behind "نفس الادوات و نفس كل حاجه". It runs the
original engine and the Django engine on the same idea with the mock
model and compares stages and artifacts.
"""
from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from wk_runs.management.commands import parity


def _have_old_engine() -> bool:
    try:
        parity._old_root()
    except CommandError:
        return False
    return True


pytestmark = pytest.mark.skipif(
    not _have_old_engine(), reason="the original wukala package is not next to this project"
)


def test_both_engines_finish_every_stage(tmp_path, settings, db):
    old = parity.run_old_engine("موقع حجز مواعيد", tmp_path / "old")
    new = parity.run_new_engine("موقع حجز مواعيد", tmp_path / "new")
    assert old["status"] == new["status"] == "done"
    assert old["stages"] == new["stages"]
    assert len(new["stages"]) == 9


def test_core_artifacts_exist_in_both_engines(tmp_path, settings, db):
    old = parity.run_old_engine("موقع حجز مواعيد", tmp_path / "old")
    new = parity.run_new_engine("موقع حجز مواعيد", tmp_path / "new")
    old_files = parity._files(old["run_dir"])
    new_files = parity._files(new["run_dir"])
    for name in parity.CORE_ARTIFACTS:
        assert name in old_files, name
        assert name in new_files, name


@pytest.mark.xfail(
    reason="two gates are not ported yet: the QA verdict normalization and "
    "the README link check that feeds the report's known-gaps section",
    strict=True,
)
def test_core_artifacts_have_identical_content(tmp_path, settings, db):
    old = parity.run_old_engine("موقع حجز مواعيد", tmp_path / "old")
    new = parity.run_new_engine("موقع حجز مواعيد", tmp_path / "new")
    old_files = parity._files(old["run_dir"])
    new_files = parity._files(new["run_dir"])
    for name in parity.CORE_ARTIFACTS:
        assert old_files[name].read_text(encoding="utf-8") == new_files[name].read_text(
            encoding="utf-8"
        ), name


def test_parity_command_prints_the_comparison(tmp_path, settings, db):
    out = StringIO()
    try:
        call_command("parity", "موقع حجز مواعيد", stdout=out)
    except CommandError:
        pass  # today the command exits non-zero while gates are missing
    text = out.getvalue()
    assert "المراحل" in text
    assert "01-research.md" in text
