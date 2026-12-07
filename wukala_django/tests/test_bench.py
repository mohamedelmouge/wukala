from pathlib import Path

from wk_runs.bench import baseline_deliverable, compare, defects, scorecard
from wk_core.llm import MockLLM


def _w(root, rel, body):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")


def test_scorecard_counts_defects(tmp_path):
    _w(tmp_path, "app.py", "def f():\n    pass\n")
    _w(tmp_path, "bad.py", "def (:\n")
    _w(tmp_path, "index.html", '<html><body><img src="a.png"></body></html>')
    c = scorecard(tmp_path)
    assert c["syntax_errors"] == 1
    assert c["stub_functions"] >= 1
    assert c["a11y_findings"] >= 1
    assert c["has_tests"] == 0 and c["has_readme"] == 0
    assert defects(c) >= 5


def test_clean_beats_dirty_and_table(tmp_path):
    clean = tmp_path / "c"
    _w(clean, "app.py", "def add(a, b):\n    return a + b\n")
    _w(clean, "test_app.py", "from app import add\n\ndef test_add():\n    assert add(1, 2) == 3\n")
    _w(clean, "README.md", "# x\n")
    dirty = tmp_path / "d"
    _w(dirty, "app.py", "def f():\n    pass\n")
    cc, dc = scorecard(clean), scorecard(dirty)
    assert defects(cc) < defects(dc)
    out = compare(cc, dc)
    assert "إجمالي العيوب" in out and "أنضف" in out


def test_baseline_single_call_writes_files(tmp_path):
    llm = MockLLM(lambda s, m: "```path=a/b.py\nx = 1\n```\n")
    n = baseline_deliverable(llm, "m", "idea", tmp_path)
    assert n == 1 and (tmp_path / "a" / "b.py").is_file()
    assert len(llm.calls) == 1


def test_scorecard_survives_a_null_byte_and_deep_nesting(tmp_path):
    """M160: a null byte or an expression nested past the parser limit in
    the baseline answer crashed the whole bench (ValueError/RecursionError
    out of ast.parse) instead of counting one bad file."""
    _w(tmp_path, "nul.py", "x = 1\x00\n")
    _w(tmp_path, "deep.py", "x = " + "(" * 400 + "1" + ")" * 400 + "\n")
    _w(tmp_path, "ok.py", "y = 2\n")
    c = scorecard(tmp_path)
    assert c["syntax_errors"] >= 1
    assert c["python_files"] == 3


def test_bench_on_a_run_with_no_deliverable_says_so(tmp_path):
    """M160: a run that never delivered scored as a nearly clean card and
    printed a comparison table that read like a verdict."""
    from wk_runs.bench import run_bench
    from wk_core.config import load_config

    llm = MockLLM(lambda s, m: "```path=a.py\nx = 1\n```\n")
    run = tmp_path / "run-empty"
    run.mkdir()
    text = run_bench(llm, load_config(tmp_path / "missing.json"), "فكرة", run)
    assert "مفيش حاجة نقارنها" in text
    assert "إجمالي العيوب" not in text
    assert llm.calls == []  # no baseline call spent on an empty run
    report = run / "10-bench-vs-single-prompt.md"
    assert report.is_file() and "مفيش حاجة نقارنها" in report.read_text(encoding="utf-8")
    assert not list(run.glob("*.tmp"))
