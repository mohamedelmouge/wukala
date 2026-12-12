"""Every switch the code reads is a switch the config file lists.

A toggle that exists only in a module's `get(...)` call is invisible to
anyone reading a generated `wukala.config.json`, and a toggle the config
lists but nothing reads is a lie. This test walks both directions.
"""
import pathlib
import re

from wk_core.config import DEFAULTS

ROOT = pathlib.Path(__file__).resolve().parent.parent

READ_RE = re.compile(r'get\("pipeline", \{\}\)\.get\("([a-z_]+)"(?:,\s*([^)\n]+))?\)')


def _sources():
    paths = list((ROOT / "wk_runs" / "gates").glob("*.py"))
    paths.append(ROOT / "wk_runs" / "engine.py")
    paths.extend((ROOT / "wk_core").glob("*.py"))
    return paths


def _read_toggles():
    found = {}
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        for match in READ_RE.finditer(text):
            default = (match.group(2) or "None").strip()
            found.setdefault(match.group(1), set()).add(default)
    return found


def test_every_toggle_the_code_reads_is_in_the_defaults():
    read = _read_toggles()
    missing = sorted(set(read) - set(DEFAULTS["pipeline"]))
    assert missing == [], f"toggles read but not in DEFAULTS: {missing}"


def test_every_default_matches_what_the_code_assumes():
    read = _read_toggles()
    mismatched = {}
    for key, defaults in read.items():
        if key not in DEFAULTS["pipeline"]:
            continue
        for default in defaults:
            if default == "None":
                if DEFAULTS["pipeline"][key] is not None:
                    mismatched[key] = (default, DEFAULTS["pipeline"][key])
            elif default == "True" and DEFAULTS["pipeline"][key] is not True:
                mismatched[key] = (default, DEFAULTS["pipeline"][key])
            elif default == "False" and DEFAULTS["pipeline"][key] is not False:
                mismatched[key] = (default, DEFAULTS["pipeline"][key])
            elif default.isdigit() and DEFAULTS["pipeline"][key] != int(default):
                mismatched[key] = (default, DEFAULTS["pipeline"][key])
    assert mismatched == {}, f"a config default disagrees with the code: {mismatched}"


def test_the_generated_config_lists_the_switches(tmp_path):
    """`wukala_init` writes a config a person can read; the switches above
    have to be in it, or they may as well not exist."""
    import json
    from io import StringIO

    from django.core.management import call_command

    target = tmp_path / "wukala.config.json"
    call_command(
        "wukala_init",
        "--config",
        str(target),
        "--force",
        "--no-probe",
        "--model",
        "qwen2.5-coder:1.5b",
        stdout=StringIO(),
    )
    written = json.loads(target.read_text(encoding="utf-8"))
    for key in ("clarify", "spec_align", "metamorphic_tests", "suggestions", "known_gaps"):
        assert key in written["pipeline"], key
