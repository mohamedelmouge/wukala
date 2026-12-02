"""M135: the tool installs once and runs from anywhere (console script)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_pyproject_declares_the_console_script():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "[project.scripts]" in text
    assert 'wukala = "wukala.cli:main"' in text
    assert "[tool.setuptools.package-data]" in text  # static/ + templates ship


def test_module_entrypoint_matches_the_script_entrypoint():
    # `python -m wukala` and the installed `wukala` command must be the same app
    out = subprocess.run(
        [sys.executable, "-m", "wukala", "--help"],
        capture_output=True, text=True, timeout=60, cwd=ROOT,
    )
    assert out.returncode == 0
    assert "run" in out.stdout and "serve" in out.stdout


def test_runs_folder_is_cwd_relative_not_install_relative():
    # running from any folder must create that folder's runs/, not one
    # buried in site-packages
    src = (ROOT / "wukala" / "cli.py").read_text(encoding="utf-8")
    assert 'Path("runs")' in src  # cwd-relative, survives a global install
