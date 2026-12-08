"""Break the build into ordered subtasks before any code is written (05d).

Ported from the original pipeline (M55): least-to-most prompting (Zhou et
al., arXiv:2205.10625). The scrum master decomposes once per run, the plan is
kept in 05d-task-decomposition.md, and every build attempt (including the
fix rounds) reads the saved plan instead of paying for a new call. One
scrum-master call per run; `pipeline.task_decomposition: false` opts out.
"""
from __future__ import annotations

from wk_core.llm import LLMError
from wk_teams.roles import ROLE_BY_KEY

DECOMP_FILE = "05d-task-decomposition.md"


def _on(config) -> bool:
    return bool(config.raw.get("pipeline", {}).get("task_decomposition", True))


def _decompose(engine, run) -> str:
    role = ROLE_BY_KEY["scrum_master"]
    msgs = [
        {"role": "system", "content": role.system_prompt},
        {"role": "user", "content": engine._context(run, upto="build")},
        {
            "role": "user",
            "content": (
                "TASK DECOMPOSITION - least-to-most (Zhou et al., "
                "arXiv:2205.10625). Before the team writes any code, break this "
                "build into 3-7 ORDERED subtasks, shared foundations first, each "
                "naming the exact files it produces. The developers will implement "
                "them strictly in this order, each subtask building on the previous "
                "ones. Reply with the numbered subtask list only."
            ),
        },
    ]
    engine._activity(run, "السكرم ماستر بيقسّم البناء لمهام صغيرة مرتبة (least-to-most)")
    try:
        text, _model = engine._chat_with_fallback(
            run,
            "scrum_master",
            engine.config.model_for("scrum_master"),
            msgs,
            engine.config.temperature_for("scrum_master"),
        )
    except LLMError:
        engine._activity(run, "تقسيم المهام: الموديل مردّش - الجولة مكملة من غيره")
        return ""
    if not text.strip():
        return ""
    engine._save_artifact(
        run,
        "build",
        DECOMP_FILE,
        "# Task decomposition (least-to-most, arXiv:2205.10625)\n\n" + text,
    )
    return text


def hook(engine, run, stage, messages, ctx):
    if stage != "build" or not _on(engine.config):
        return
    path = run.dir / DECOMP_FILE
    decomp = path.read_text(encoding="utf-8") if path.exists() else ""
    if decomp:
        # the saved artifact carries the gate's own heading; the plan is what
        # follows it
        decomp = decomp.split("\n\n", 1)[1] if "\n\n" in decomp else decomp
    else:
        decomp = _decompose(engine, run)
    if decomp.strip():
        messages.append(
            {
                "role": "user",
                "content": (
                    "TASK PLAN - implement the subtasks in this exact order, each one "
                    "fully working before the next (least-to-most decomposition):\n"
                    + decomp
                ),
            }
        )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("build", []).append(hook)
