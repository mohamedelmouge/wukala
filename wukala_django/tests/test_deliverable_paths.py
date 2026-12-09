"""M128: model-written paths cannot plant git config/hooks or crash the
writer. Ported from the original; the third original test (export/download
zips skipping symlinks) drove the old dev server, so it is not here - the
Django side needs its own download/export test once that surface is ported.
"""
from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_core.parse import extract_files
from wk_runs.engine import Pipeline


def make_pipeline(tmp_path, settings):
    settings.WUKALA_RUNS_DIR = tmp_path / "runs"
    return Pipeline(
        load_config(tmp_path / "missing.json"), MockLLM(), runs_root=tmp_path / "runs"
    )


def _fence(p):
    return f"```path:{p}\nx\n```"


def test_vcs_and_credential_dirs_are_renamed():
    for p in (".git/config", ".git/hooks/pre-commit", "a/.git/x", ".ssh/authorized_keys", ".GIT/config", "x/.hg/hgrc"):
        assert extract_files(_fence(p))[0][0] == "unnamed.txt", p
    assert extract_files(_fence(".github/workflows/ci.yml"))[0][0] == ".github/workflows/ci.yml"
    assert extract_files(_fence(".env.example"))[0][0] == ".env.example"
    assert extract_files(_fence("a//b.py"))[0][0] == "a/b.py"


def test_file_then_dir_conflict_does_not_crash_and_symlink_cannot_escape(tmp_path, settings, db):
    pipe = make_pipeline(tmp_path, settings)
    run = pipe.create_run("x")
    run.dir.mkdir(parents=True, exist_ok=True)
    pipe._write_code_files(run, _fence("a") + "\n" + _fence("a/b.txt") + "\n" + _fence("ok.py"))
    assert (run.dir / "deliverable" / "ok.py").exists()
    outside = tmp_path / "outside"
    outside.mkdir()
    (run.dir / "deliverable" / "link").symlink_to(outside)
    pipe._write_code_files(run, _fence("link/pwn.txt"))
    assert not (outside / "pwn.txt").exists()
