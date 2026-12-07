"""A compact per-language map of the deliverable, added to the prompt (05b).

Moved from the original pipeline (M41): before the build's fix rounds and
before review and qa, the stage sees the files, classes, functions and
routes instead of raw file contents - the aider repo-map pattern and
RepoGraph (arXiv:2410.14684). The map builder itself is wk_runs/codemap.py,
moved unchanged. Zero model calls.
"""
from __future__ import annotations

from wk_runs.codemap import build_map

CODE_MAP_FILE = "05b-code-map.md"


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("code_map", True))


def hook(engine, run, stage, messages, ctx):
    if stage not in ("build", "review", "qa") or not _on(engine.config):
        return
    want_map = stage in ("review", "qa") or (
        stage == "build" and bool(engine._artifact_text(run, "review"))
    )
    if not want_map:
        return
    code_map = build_map(run.dir / "deliverable")
    if not code_map:
        return
    messages.append({"role": "user", "content": code_map})
    (run.dir / CODE_MAP_FILE).write_text(code_map, encoding="utf-8")
    n_files = sum(
        code_map.count(ext)
        for ext in (".py:", ".js:", ".ts:", ".php:", ".dart:", ".jsx:", ".tsx:")
    )
    from wk_runs.engine import STAGE_TITLES_AR

    engine._activity(
        run,
        f"خريطة الكود اتحدثت ({n_files} ملفات) وأُضيفت لسياق {STAGE_TITLES_AR[stage]}",
    )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    for stage in ("build", "review", "qa"):
        hooks.setdefault(stage, []).append(hook)
