from wukala import setupenv as se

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
    res = se.run_setup(install_python_libs=False, pull_models=False, runner=runner, out=lines.append)
    assert "Ollama" in res["direct"]
    assert any("cu124" in l for l in lines)
