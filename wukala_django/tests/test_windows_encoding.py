"""Arabic and emoji must not crash a command on a legacy Windows code page.

He runs this on Windows, where the console is cp1256 by default. Printing
"التشغيلة خلصت بنجاح 🎉" there raises UnicodeEncodeError and kills the command
after the run already succeeded. These tests pin the two fixes: the streams
are hardened, and a child process we read back is told to speak UTF-8.
"""
import io
import subprocess

import pytest

from wk_core import console


def _cp1256_stream():
    raw = io.BytesIO()
    return raw, io.TextIOWrapper(raw, encoding="cp1256", errors="strict", newline="")


def test_a_legacy_code_page_stream_really_would_raise():
    """The failure is real, not theoretical: the emoji is what breaks."""
    raw, stream = _cp1256_stream()
    with pytest.raises(UnicodeEncodeError):
        stream.write("التشغيلة خلصت بنجاح 🎉")
    stream.detach()


def test_harden_makes_the_same_write_survive():
    raw, stream = _cp1256_stream()
    console.harden(stream)
    stream.write("التشغيلة خلصت بنجاح 🎉\n")
    stream.flush()
    text = raw.getvalue().decode("cp1256")
    assert "التشغيلة خلصت بنجاح" in text  # the Arabic survives
    assert "🎉" not in text  # the emoji became a placeholder
    assert "?" in text


def test_harden_is_idempotent_and_leaves_utf8_and_plain_streams_alone():
    raw, stream = _cp1256_stream()
    console.harden(stream)
    console.harden(stream)
    stream.write("خلصت ✅\n")
    stream.detach()

    buffer = io.StringIO()
    assert console.harden(buffer) is buffer  # no reconfigure method
    assert console.harden(None) is None

    utf8 = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
    console.harden(utf8)
    utf8.write("خلصت 🎉")
    utf8.detach()


def test_harden_streams_covers_both(monkeypatch):
    raw_out, out = _cp1256_stream()
    raw_err, err = _cp1256_stream()
    monkeypatch.setattr("sys.stdout", out)
    monkeypatch.setattr("sys.stderr", err)
    console.harden_streams()
    out.write("تم 🎉\n")
    err.write("غلط ❌\n")
    out.flush()
    err.flush()
    assert "تم" in raw_out.getvalue().decode("cp1256")
    assert "غلط" in raw_err.getvalue().decode("cp1256")
    out.detach()
    err.detach()


def test_the_host_test_runner_tells_the_child_to_speak_utf8(tmp_path, monkeypatch):
    """`text=True` alone decodes with the console code page on Windows, so a
    test run printing Arabic would blow up the decode. The child is told
    UTF-8 and we read UTF-8."""
    from wk_runs import engine as engine_mod

    seen = {}

    class _Proc:
        returncode = 0
        stdout = "Ran 3 tests\nOK\n"
        stderr = ""

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen.update(kwargs)
        return _Proc()

    import os

    before = dict(os.environ)
    monkeypatch.setattr(engine_mod.subprocess, "run", fake_run)
    pipe = engine_mod.Pipeline.__new__(engine_mod.Pipeline)
    run = type("R", (), {"dir": tmp_path})()
    (tmp_path / "deliverable").mkdir()
    status, log = pipe._run_tests_host(run, {"test_timeout": 30})
    assert status == "passed"
    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"
    assert seen["env"]["PYTHONIOENCODING"] == "utf-8"
    assert seen["env"]["PYTHONUTF8"] == "1"
    # the parent's own environment is not mutated
    assert dict(os.environ) == before
