"""M72: security steering gate (static-analysis guidance,
arXiv:2611.26312).

The paper shows passing analyzer alerts to the model in the user
message ("Steering") is cheap and effective exactly on rules with a
local fix - so the gate scans only near-zero-false-positive local-fix
rules (eval/exec, os.system, pickle.load, yaml.load without SafeLoader,
subprocess shell=True, requests verify=False, JS eval /
rejectUnauthorized:false). Clean code costs zero calls; alerts cost one
steering call. A run is never blocked: remaining alerts are recorded in
05k-security-steering.md.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline

BUILD_RISKY = (
    "```path:app.py\n"
    "import subprocess\n"
    "import pickle\n\n"
    "def run(cmd):\n"
    "    return subprocess.call(cmd, shell=True)\n"
    "\n"
    "def load(blob):\n"
    "    return pickle.loads(blob)\n"
    "```\n"
)
BUILD_FIXED = (
    "```path:app.py\n"
    "import json\n"
    "import subprocess\n\n"
    "def run(cmd):\n"
    "    return subprocess.call(cmd.split())\n"
    "\n"
    "def load(blob):\n"
    "    return json.loads(blob)\n"
    "```\n"
)
BUILD_CLEAN = (
    "```path:app.py\n"
    "import json\n\n"
    "def load(blob):\n"
    "    return json.loads(blob)\n"
    "```\n"
)


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data=None):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data or {}))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def _responder(build):
    def responder(system, messages):
        user_text = "\n".join(
            m["content"] for m in messages if m["role"] == "user"
        )
        if re.search(r"Role key:\s*dev\b", system):
            if "SECURITY STEERING" in user_text:
                return BUILD_FIXED
            return build
        return MockLLM._default_response(system, messages)

    return responder


def _steering_calls(llm):
    return [
        c
        for c in llm.calls
        if any("SECURITY STEERING" in m["content"] for m in c["messages"])
    ]


def test_unit_rules_fire_and_local_fixes_are_named():
    alerts = Pipeline._security_alerts(
        "a.py",
        "import subprocess\n"
        "subprocess.call('x', shell=True)\n"
        "yaml.load(s)\n"
        "requests.get(u, verify=False)\n"
        "eval(src)\n",
    )
    assert len(alerts) == 4  # yaml/load safe check: no SafeLoader -> fires
    msgs = " ".join(m for _, _, m in alerts)
    assert "argument list" in msgs and "safe_load" in msgs
    assert "TLS" in msgs and "literal_eval" in msgs


def test_unit_safe_variants_do_not_fire():
    alerts = Pipeline._security_alerts(
        "a.py",
        "import subprocess, yaml, requests, json\n"
        "subprocess.call(['ls', '-l'])\n"
        "yaml.load(s, Loader=yaml.SafeLoader)\n"
        "yaml.safe_load(s)\n"
        "requests.get(u)\n"
        "json.loads(src)\n",
    )
    assert alerts == []


def test_unit_js_rules():
    alerts = Pipeline._security_alerts(
        "a.js", "eval(input);\nconst x = JSON.parse(input);\n"
    )
    assert len(alerts) == 1 and alerts[0][1] == 1


def test_alerts_trigger_one_steering_call(tmp_path, monkeypatch):
    llm = MockLLM(_responder(BUILD_RISKY))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert len(_steering_calls(llm)) == 1
    docs = list((tmp_path / "runs").rglob("05k-security-steering.md"))
    assert docs
    text = docs[0].read_text(encoding="utf-8")
    assert "steered by the gate: yes" in text
    build = list((tmp_path / "runs").rglob("05-build-log.md"))[0].read_text(
        encoding="utf-8"
    )
    assert "json.loads" in build and "pickle.loads" not in build


def test_clean_build_costs_zero_calls(tmp_path, monkeypatch):
    llm = MockLLM(_responder(BUILD_CLEAN))
    pipe = make_pipeline(tmp_path, monkeypatch, llm)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _steering_calls(llm) == []
    docs = list((tmp_path / "runs").rglob("05k-security-steering.md"))
    assert "steered by the gate: no" in docs[0].read_text(encoding="utf-8")


def test_flag_off_skips_the_gate(tmp_path, monkeypatch):
    llm = MockLLM(_responder(BUILD_RISKY))
    pipe = make_pipeline(
        tmp_path, monkeypatch, llm,
        cfg_data={"pipeline": {"security_steering": False}},
    )
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert _steering_calls(llm) == []
    assert not list((tmp_path / "runs").rglob("05k-security-steering.md"))


def test_unparseable_build_code_is_skipped_not_a_crash():
    """M160: a null byte (ValueError) or nesting past the parser limit
    (RecursionError) out of ast.parse crashed the security-steering scan
    instead of skipping that one unparseable file."""
    deep = "x = " + "(" * 400 + "1" + ")" * 400 + "\n"
    assert Pipeline._security_alerts("a.py", "eval('1')\x00\n") == []
    assert Pipeline._security_alerts("a.py", deep) == []
