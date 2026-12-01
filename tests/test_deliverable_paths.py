"""M128: model-written paths cannot plant git config/hooks or crash the writer."""
from wukala.parse import extract_files
from wukala.pipeline import Pipeline
from wukala.state import RunState


def _fence(p):
    return f"```path:{p}\nx\n```"


def test_vcs_and_credential_dirs_are_renamed():
    for p in (".git/config", ".git/hooks/pre-commit", "a/.git/x", ".ssh/authorized_keys", ".GIT/config", "x/.hg/hgrc"):
        assert extract_files(_fence(p))[0][0] == "unnamed.txt", p
    assert extract_files(_fence(".github/workflows/ci.yml"))[0][0] == ".github/workflows/ci.yml"
    assert extract_files(_fence(".env.example"))[0][0] == ".env.example"
    assert extract_files(_fence("a//b.py"))[0][0] == "a/b.py"


def test_file_then_dir_conflict_does_not_crash_and_symlink_cannot_escape(tmp_path):
    state = RunState(run_id="r1", idea="x", created_at=0.0, runs_root=str(tmp_path))
    state.dir.mkdir(parents=True)
    p = Pipeline.__new__(Pipeline)
    p._write_code_files(state, _fence("a") + "\n" + _fence("a/b.txt") + "\n" + _fence("ok.py"))
    assert (state.dir / "deliverable" / "ok.py").exists()
    outside = tmp_path / "outside"
    outside.mkdir()
    (state.dir / "deliverable" / "link").symlink_to(outside)
    p._write_code_files(state, _fence("link/pwn.txt"))
    assert not (outside / "pwn.txt").exists()


def test_export_and_download_zips_skip_symlinks(tmp_path):
    import io, json, threading, urllib.request, zipfile
    from wukala.config import load_config
    from wukala.dj.runner import make_dj_server

    runs = tmp_path / "runs"
    st = RunState(run_id="r9", idea="x", created_at=0.0, runs_root=str(runs))
    st.save()
    d = st.dir / "deliverable"
    d.mkdir()
    (d / "ok.py").write_text("x")
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET")
    (d / "leak.txt").symlink_to(secret)
    httpd = make_dj_server(load_config(tmp_path / "none.json"), "mock", "127.0.0.1", 0, runs)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{httpd.server_port}"
        for ep in ("download", "export"):
            data = urllib.request.urlopen(f"{base}/api/runs/r9/{ep}", timeout=10).read()
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
            assert any(n.endswith("ok.py") for n in names)
            assert not any("leak" in n for n in names)
    finally:
        httpd.shutdown()
