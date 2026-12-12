"""Paths Windows refuses, and deletes Windows refuses.

Two failure modes his machine has and a Linux run never shows:
- a generated file named `aux.py`, `app:main.py` or `trail.` cannot be created
  on Windows at all, and the old code swallowed the OSError, so the deliverable
  silently lost a file;
- deleting a run folder that holds a read-only file raises PermissionError, so
  the run stays in the list forever.

Both are fixed in `wk_core/fsutil.py` and wired where files are written and
folders are removed.
"""
import os
import stat

import pytest

from wk_core.config import load_config
from wk_core.fsutil import WINDOWS_RESERVED, rmtree_retry, safe_rel_path
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline


def test_ordinary_paths_are_left_exactly_as_they_are():
    for rel in ("main.py", "tests/test_main.py", "src/app/lib.py", "README.md"):
        assert safe_rel_path(rel) == rel


def test_reserved_device_names_get_a_suffix_before_the_extension():
    assert safe_rel_path("aux.py") == "aux_.py"
    assert safe_rel_path("NUL.txt") == "NUL_.txt"
    assert safe_rel_path("COM1.py") == "COM1_.py"
    assert safe_rel_path("con") == "con_"
    assert safe_rel_path("src/lpt9.json") == "src/lpt9_.json"
    assert all(name.lower() in WINDOWS_RESERVED for name in ("con", "nul", "aux", "com1"))


def test_characters_windows_forbids_are_dropped():
    assert safe_rel_path("app:main.py") == "appmain.py"
    assert safe_rel_path('we"ird?.py') == "weird.py"
    assert safe_rel_path("a<b>c|d.py") == "abcd.py"
    assert safe_rel_path("tab\tname.py") == "tabname.py"


def test_trailing_dots_and_spaces_and_empty_segments_go():
    assert safe_rel_path("trail. ") == "trail"
    assert safe_rel_path("./a//b.py") == "a/b.py"
    assert safe_rel_path("../escape.py") == "escape.py"
    assert safe_rel_path("..") == ""


def _run(tmp_path, responder=None):
    cfg = load_config(tmp_path / "missing.json")
    pipe = Pipeline(cfg, MockLLM(responder), runs_root=tmp_path / "runs")
    return pipe, pipe.start("تطبيق مصاريف")


def test_a_reserved_file_name_is_written_under_a_usable_name(tmp_path):
    def responder(system, messages):
        if "Role key: dev" in system:
            return (
                "```path:aux.py\ndef helper():\n    return 1\n```\n"
                "```path:app:main.py\ndef main():\n    return 2\n```\n"
                "```path:main.py\ndef main():\n    return 3\n```\n"
            )
        return MockLLM._default_response(system, messages)

    pipe, run = _run(tmp_path, responder)
    deliverable = run.dir / "deliverable"
    assert (deliverable / "aux_.py").exists()
    assert (deliverable / "main.py").exists()
    # a colon is read as a drive letter by the parser and refused outright,
    # which is the safe side of that line - it is not silently renamed
    assert not (deliverable / "appmain.py").exists()
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "aux.py → aux_.py" in log


def test_two_files_differing_only_by_case_keep_the_first_and_say_so(tmp_path):
    def responder(system, messages):
        if "Role key: dev" in system:
            return (
                "```path:App.py\nUPPER = 1\n```\n"
                "```path:app.py\nlower = 2\n```\n"
            )
        return MockLLM._default_response(system, messages)

    pipe, run = _run(tmp_path, responder)
    names = sorted(p.name for p in (run.dir / "deliverable").iterdir())
    assert "App.py" in names
    assert "app.py" not in names
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ملف مكرر بنفس الاسم" in log


def test_a_file_that_still_cannot_be_written_is_reported_not_swallowed(tmp_path, monkeypatch):
    """Whatever else goes wrong, a lost file must appear in the activity log."""
    pipe, run = _run(tmp_path)
    (run.dir / "deliverable").mkdir(parents=True, exist_ok=True)

    real_write = type(run.dir / "deliverable").write_text

    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "denied by policy")

    monkeypatch.setattr("pathlib.Path.write_text", refuse)
    pipe._write_code_files(run, "```path:main.py\nprint(1)\n```\n", fallback=True)
    monkeypatch.setattr("pathlib.Path.write_text", real_write)
    log = (run.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ملف ما اتكتبش (main.py)" in log


def test_rmtree_retry_removes_a_tree_with_a_read_only_file(tmp_path):
    tree = tmp_path / "run"
    (tree / "sub").mkdir(parents=True)
    locked = tree / "sub" / "state.json"
    locked.write_text("{}", encoding="utf-8")
    locked.chmod(stat.S_IRUSR)  # read-only, as an unzipped or git-checked-out file is
    assert rmtree_retry(tree) is True
    assert not tree.exists()


def test_rmtree_retry_is_quiet_about_a_missing_path_and_can_ignore_errors(tmp_path):
    assert rmtree_retry(tmp_path / "not-there") is True
    assert rmtree_retry(tmp_path / "not-there", ignore_errors=True) is True
