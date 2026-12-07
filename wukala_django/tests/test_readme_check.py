"""M71: README/deliverable consistency gate (READU, Baek et al.,
arXiv:2607.15780).

The README is the first thing the client runs; a small model happily
writes `python main.py` when the entry point is app.py, or
`pip install -r requirements.txt` with no requirements file. The gate
scans only the README's commands (fenced blocks and inline code), and
every referenced file must exist in the deliverable or in the packaging
files themselves. Drift costs one targeted repair; a run is never
blocked - remaining gaps are recorded in 08a-readme-check.md.
"""
import json
import re

from wk_core.config import load_config
from wk_core.llm import MockLLM
from wk_runs.engine import Pipeline

BUILD_APP = (
    "```path:app.py\n"
    "def main():\n"
    "    print('hi')\n"
    "```\n"
)
README_BROKEN = (
    "```path:README.md\n"
    "# app\n\n"
    "Install: `pip install -r requirements.txt`\n\n"
    "Run: `python app.py`\n"
    "```\n"
)
README_FIXED = (
    "```path:README.md\n"
    "# app\n\n"
    "Install: `pip install -r requirements.txt`\n\n"
    "Run: `python app.py`\n"
    "```\n\n"
    "```path:requirements.txt\n"
    "# standard library only\n"
    "```\n"
)
README_CLEAN = (
    "```path:README.md\n"
    "# app\n\n"
    "Run: `python app.py`\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(readme):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*dev\b", system):
            return BUILD_APP
        if re.search(r"Role key:\s*devops\b", system):
            if "README CHECK FAILED" in user_text:
                return README_FIXED
            return readme
        return MockLLM._default_response(system, messages)

    return responder


def _repair_calls(llm):
    return [
        c
        for c in llm.calls
        if any(
            "README CHECK FAILED" in m["content"] for m in c["messages"]
        )
    ]


def test_unit_references_come_from_commands_only():
    text = (
        "Prose mentions config.py but prose never counts.\n"
        "See https://example.com/setup.py for nothing.\n"
        "```bash\npip install -r requirements.txt\npython app.py\n```\n"
        "Then run `python helper.py --flag style.css`.\n"
    )
    from wk_runs.gates.readme_check import readme_references

    refs = readme_references(text)
    assert "requirements.txt" in refs
    assert "app.py" in refs
    assert "helper.py" in refs
    assert "config.py" not in refs  # prose
    assert "example.com/setup.py" not in refs  # URL


def test_missing_reference_triggers_one_repair(tmp_path, monkeypatch):
    llm = MockLLM(_responder(README_BROKEN))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert len(_repair_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("08a-readme-check.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "- app.py: exists" in text
    assert "- requirements.txt: exists" in text
    assert "repaired by the gate: yes" in text
    # the repair added the missing packaging file to what the run kept
    readme = list((tmp_path / "runs").rglob("deliverable/README.md"))[
        0
    ].read_text(encoding="utf-8")
    assert "python app.py" in readme


def test_clean_readme_costs_zero_calls(tmp_path, monkeypatch):
    llm = MockLLM(_responder(README_CLEAN))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _repair_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("08a-readme-check.md"))
    assert "repaired by the gate: no" in docs[0].read_text(encoding="utf-8")


def test_flag_off_skips_the_gate(tmp_path, monkeypatch):
    llm = MockLLM(_responder(README_BROKEN))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        cfg_data={"pipeline": {"readme_check": False}},
    )
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _repair_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("08a-readme-check.md"))
