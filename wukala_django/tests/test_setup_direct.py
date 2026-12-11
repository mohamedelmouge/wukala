"""The direct-GGUF step inside setup (ported from tests/test_setup_direct.py).

llama-cpp-python is optional. Setup installs the prebuilt wheel for the
driver's CUDA version when it can; when the wheel will not install, or the OS
blocks the native library, it says so in Arabic and Ollama carries on. The
whole point is that this step can never stop `setup` or `doctor` working.
"""
from wk_core import setupenv as se

SMI = "| NVIDIA-SMI 551.61  Driver Version: 551.61  CUDA Version: 12.4 |"


def test_cuda_tag_picks_newest_not_above_driver():
    assert se.cuda_tag(SMI) == "cu124"
    assert se.cuda_tag("CUDA Version: 12.0") == "cu118"
    assert se.cuda_tag("CUDA Version: 11.4") == "cpu"
    assert se.cuda_tag("") == "cpu"
    assert se.cuda_tag("CUDA Version: 13.1") == "cu130"


def test_command_uses_prebuilt_wheel_index():
    cmd = se.llama_cpp_command("cu124")
    assert "--prefer-binary" in cmd and cmd[-1].endswith("/whl/cu124")


class _P:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_setup_failure_is_soft_and_falls_back(monkeypatch):
    monkeypatch.setattr(se, "llama_cpp_installed", lambda: False)
    monkeypatch.setattr(se.shutil, "which", lambda n: "/x" if n == "nvidia-smi" else None)

    def runner(cmd, **kw):
        if cmd[0] == "nvidia-smi":
            return _P(out=SMI)
        return _P(rc=1, err="no matching distribution")

    lines = []
    res = se.run_setup(
        install_python_libs=False, pull_models=False, runner=runner, out=lines.append
    )
    assert "Ollama" in res["direct"]
    assert any("cu124" in l for l in lines)


def test_installed_but_blocked_dll_is_honest_and_skips_reinstall(monkeypatch):
    # his Windows machine has the wheel installed but App Control blocks the
    # dll - setup must not claim "ready" and must not run pip again (the same
    # wheel would be blocked again)
    monkeypatch.setattr(se, "llama_cpp_installed", lambda: True)
    monkeypatch.setattr(se, "llama_cpp_loadable", lambda: False)
    calls = []
    monkeypatch.setattr(se.subprocess, "run", lambda *a, **k: calls.append(a[0]) or _P())

    lines = []
    res = se.run_setup(install_python_libs=False, pull_models=False, out=lines.append)
    assert calls == [], "no pip reinstall when the dll is policy-blocked"
    assert res["direct"] == "متسطب بس مش بيشتغل (هيرجع لـ Ollama)"
    assert any("رافض يشغّل" in l for l in lines)
    assert any("Ollama" in l for l in lines)
    assert not any("متسطب أصلا" in l for l in lines)


def test_installed_and_loadable_reports_ready(monkeypatch):
    monkeypatch.setattr(se, "llama_cpp_installed", lambda: True)
    monkeypatch.setattr(se, "llama_cpp_loadable", lambda: True)

    lines = []
    res = se.run_setup(install_python_libs=False, pull_models=False, out=lines.append)
    assert res["direct"] == "متسطب"
    assert any("الموديل المباشر جاهز" in l for l in lines)


def test_loadable_treats_oserror_like_importerror(monkeypatch):
    real_import = __import__

    def fake_import(name, *a, **k):
        if name == "llama_cpp":
            raise OSError(4551, "blocked by policy")
        return real_import(name, *a, **k)

    monkeypatch.setattr("builtins.__import__", fake_import)
    assert se.llama_cpp_loadable() is False
