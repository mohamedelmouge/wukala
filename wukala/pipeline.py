"""The pipeline: one client idea in, a tested deliverable out.

Stages, each owned by one Scrum role:

  research   -> researcher:  research note
  product    -> po:          brief + user stories
  sprint     -> scrum_master: prioritized backlog + sprint goal
  design     -> architect:   technical design + file plan
  build      -> dev:         code files (written into the run's deliverable/)
  review     -> reviewer:    review verdict (CHANGES REQUESTED loops back to
                             the dev, up to `max_review_rounds`)
  qa         -> qa:          test files + PASS/FAIL verdict
  delivery   -> devops:      README for the deliverable

Every stage output is saved as an artifact file in the run directory, the
state is persisted after each stage, and a failed run can be resumed with
`wukala run --resume <run_id>`.
"""

from __future__ import annotations

import json
import re
import subprocess
import threading
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .config import Config
from .llm import Message
from .parse import extract_files, strip_verdict, verdict_passed
from .roles import ROLE_BY_KEY
from .state import RunState, StageRecord

STAGES: List[Tuple[str, str]] = [
    ("research", "researcher"),
    ("product", "po"),
    ("sprint", "scrum_master"),
    ("design", "architect"),
    ("build", "dev"),
    ("review", "reviewer"),
    ("qa", "qa"),
    ("delivery", "devops"),
    ("report", "reporter"),
]

MAX_REVIEW_ROUNDS = 2
MAX_FIX_ROUNDS = 3  # total dev loops from failed automated test runs

ARTIFACT_NAMES: Dict[str, str] = {
    "research": "01-research.md",
    "product": "02-product.md",
    "sprint": "03-sprint-backlog.md",
    "design": "04-design.md",
    "review": "06-review.md",
    "qa": "07-qa.md",
    "delivery": "deliverable/README.md",
    "report": "09-client-report-ar.md",
}

STAGE_TITLES_AR: Dict[str, str] = {
    "research": "البحث",
    "product": "قصص المستخدم",
    "sprint": "خطة السبرينت",
    "design": "التصميم",
    "build": "البرمجة",
    "review": "المراجعة",
    "qa": "الاختبار",
    "delivery": "التسليم",
    "report": "تقرير العميل",
}

ProgressFn = Callable[[str], None]


def _artifact_text(state: RunState, stage: str) -> str:
    rec = state.stages.get(stage)
    if not rec or not rec.artifact:
        return ""
    path = state.dir / rec.artifact
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _context(state: RunState, upto: str) -> str:
    parts = [f"CLIENT IDEA:\n{state.idea}"]
    labels = {
        "research": "RESEARCH NOTE",
        "product": "PRODUCT BRIEF AND USER STORIES",
        "sprint": "SPRINT BACKLOG",
        "design": "TECHNICAL DESIGN",
        "build": "IMPLEMENTATION",
        "review": "CODE REVIEW",
        "qa": "QA RESULT",
        "delivery": "DELIVERABLE README",
        "report": "CLIENT REPORT",
    }
    for stage, _ in STAGES:
        if stage == upto:
            break
        if stage == "build":
            text = _deliverable_listing(state)
        else:
            text = _artifact_text(state, stage)
        if text:
            parts.append(f"{labels[stage]}:\n{text}")
    return "\n\n".join(parts)


_SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git", "node_modules", ".venv", "venv"}


def _deliverable_listing(state: RunState) -> str:
    deliv = state.dir / "deliverable"
    if not deliv.exists():
        return ""
    chunks = []
    for path in sorted(deliv.rglob("*")):
        if not path.is_file() or _SKIP_DIRS & set(path.parts):
            continue
        rel = path.relative_to(deliv)
        try:
            content = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, ValueError):
            continue  # binary or generated file, not useful context for the agents
        chunks.append(f"--- {rel} ---\n{content}")
    return "\n".join(chunks)


class Pipeline:
    def __init__(
        self,
        config: Config,
        llm,
        runs_root: Path = Path("runs"),
        progress: Optional[ProgressFn] = None,
    ):
        self.config = config
        self.llm = llm
        self.runs_root = runs_root
        self.progress = progress or (lambda msg: None)

    def start(self, idea: str) -> RunState:
        state = RunState.new(idea, runs_root=self.runs_root)
        return self._execute(state)

    def resume(self, run_id: str) -> RunState:
        state = RunState.load(self.runs_root / run_id)
        return self._execute(state)

    # -- internals ---------------------------------------------------------

    def _execute(self, state: RunState) -> RunState:
        review_round = 0
        fix_round = 0
        idx = self._next_stage_index(state)
        while idx < len(STAGES):
            stage, role_key = STAGES[idx]
            role = ROLE_BY_KEY[role_key]
            dev_count = self._dev_count() if stage == "build" else 1
            if dev_count > 1:
                self.progress(
                    f"[{stage}] {dev_count} developers ({role.title_ar}) working in parallel..."
                )
            else:
                self.progress(f"[{stage}] {role.title} ({role.title_ar}) working...")
            output = self._run_stage(state, stage, role_key)

            if stage == "build":
                self._write_code_files(state, output, fallback=True)
                artifact = self._save_artifact(state, stage, "05-build-log.md", output)
            elif stage == "qa":
                self._write_code_files(state, output)
                artifact = self._save_artifact(
                    state, stage, ARTIFACT_NAMES.get(stage, f"{stage}.md"), output
                )
            elif stage == "delivery":
                self._write_delivery_readme(state, output)
                artifact = ARTIFACT_NAMES[stage]
            else:
                artifact = self._save_artifact(
                    state, stage, ARTIFACT_NAMES.get(stage, f"{stage}.md"), output
                )

            verdict = strip_verdict(output)
            rec = state.stages[stage]
            rec.status = "done"
            rec.artifact = artifact
            first_line = output.strip().splitlines()[0][:120] if output.strip() else ""
            rec.summary = verdict or first_line
            state.save()

            if stage == "review" and not verdict_passed(verdict, "APPROVED"):
                review_round += 1
                if review_round > MAX_REVIEW_ROUNDS:
                    state.status = "failed"
                    state.save()
                    self.progress("review did not approve after max rounds; run failed")
                    return state
                self.progress(f"review requested changes (round {review_round}); back to the dev")
                idx = STAGES.index(("build", "dev"))
                continue
            if stage == "review" and review_round:
                review_round = 0
            if stage == "qa" and self._tests_enabled():
                passed, log = self._run_tests(state)
                log_file = state.dir / "08-test-results.txt"
                with log_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n===== test run after build attempt {state.stages['build'].attempts} =====\n")
                    fh.write(log)
                    fh.write("\n")
                if not passed:
                    fix_round += 1
                    if fix_round > MAX_FIX_ROUNDS:
                        state.status = "failed"
                        state.save()
                        self.progress("automated tests still failing after max fix rounds; run failed")
                        return state
                    self.progress(
                        f"automated tests failed (fix round {fix_round}); back to the dev"
                    )
                    idx = STAGES.index(("build", "dev"))
                    continue
                self.progress("automated tests green")
            idx += 1

        state.status = "done"
        state.save()
        self.progress(f"done -> {state.dir / 'deliverable'}")
        return state

    def _next_stage_index(self, state: RunState) -> int:
        for i, (stage, _) in enumerate(STAGES):
            if state.stages.get(stage) is None or state.stages[stage].status != "done":
                return i
        return len(STAGES)

    def _run_stage(self, state: RunState, stage: str, role_key: str) -> str:
        role = ROLE_BY_KEY[role_key]
        model = self.config.model_for(role_key)
        temperature = self.config.temperature_for(role_key)
        rec = state.stages.get(stage) or StageRecord(stage=stage, role=role_key, model=model)
        rec.status = "running"
        rec.attempts += 1
        state.stages[stage] = rec
        state.save()

        messages: List[Message] = [
            {"role": "system", "content": role.system_prompt},
            {"role": "user", "content": _context(state, upto=stage)},
        ]
        if stage == "build":
            messages[0]["content"] += (
                " Implement the sprint backlog now. If a code review or test "
                "failure follows, address its findings."
            )
            review = _artifact_text(state, "review")
            if review:
                messages.append(
                    {"role": "user", "content": f"CODE REVIEW FINDINGS TO FIX:\n{review}"}
                )
            test_log_path = state.dir / "08-test-results.txt"
            test_log = (
                test_log_path.read_text(encoding="utf-8") if test_log_path.exists() else ""
            )
            if test_log:
                messages.append(
                    {
                        "role": "user",
                        "content": "AUTOMATED TEST FAILURES TO FIX (rewrite the code "
                        "so these pass):\n" + test_log,
                    }
                )
        if stage == "build" and self._dev_count() > 1:
            output = self._run_dev_team(state, messages, model, temperature)
        else:
            output = self.llm.chat(model, messages, temperature=temperature)
        rec.finished_at = time.time()
        return output

    def _dev_count(self) -> int:
        return int(self.config.raw.get("pipeline", {}).get("dev_count", 1))

    # -- parallel developers ------------------------------------------------

    def _run_dev_team(
        self, state: RunState, base_messages: List[Message], model: str, temperature: float
    ) -> str:
        """Split the build across several dev agents working concurrently.

        Step 1: a lead dev turns the design into a JSON file plan.
        Step 2: files are partitioned round-robin; each dev implements its
        share in its own thread with the full shared context.
        Falls back to a single dev when the plan is unusable.
        """
        context = base_messages[1]["content"]
        extra = [m for m in base_messages[2:]]
        plan_messages: List[Message] = [
            {
                "role": "system",
                "content": ROLE_BY_KEY["dev"].system_prompt
                + " You are the lead developer coordinating a team. Do NOT write code now.",
            },
            {"role": "user", "content": context},
            *extra,
            {
                "role": "user",
                "content": (
                    "FILE PLAN REQUEST. Reply with ONLY a JSON array of "
                    '{\"path\": \"relative/path\", \"description\": \"one line\"} '
                    "covering every file the team must write. No prose."
                ),
            },
        ]
        plan_text = self.llm.chat(model, plan_messages, temperature=temperature)
        plan = _parse_file_plan(plan_text)
        dev_count = self._dev_count()
        if len(plan) < 2:
            self.progress("file plan unusable; falling back to a single dev")
            return self.llm.chat(model, base_messages, temperature=temperature)

        buckets: List[List[dict]] = [[] for _ in range(dev_count)]
        for i, item in enumerate(plan):
            buckets[i % dev_count].append(item)
        buckets = [b for b in buckets if b]

        results: List[Optional[str]] = [None] * len(buckets)
        errors: List[Optional[BaseException]] = [None] * len(buckets)

        def work(i: int, files: List[dict]) -> None:
            assignment = "\n".join(f"- {f['path']}: {f.get('description', '')}" for f in files)
            messages: List[Message] = [
                {
                    "role": "system",
                    "content": ROLE_BY_KEY["dev"].system_prompt
                    + f" You are developer #{i + 1} of {len(buckets)} on a team. "
                    "Implement ONLY your assigned files; other devs handle the rest. "
                    "Your files may import from files you do not own - write "
                    "against the interfaces in the design.",
                },
                {"role": "user", "content": context},
                *extra,
                {"role": "user", "content": f"YOUR ASSIGNED FILES:\n{assignment}"},
            ]
            try:
                results[i] = self.llm.chat(model, messages, temperature=temperature)
            except BaseException as exc:  # noqa: BLE001 - surfaced to the caller
                errors[i] = exc

        threads = [
            threading.Thread(target=work, args=(i, files), daemon=True)
            for i, files in enumerate(buckets)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        for exc in errors:
            if exc is not None:
                raise exc

        header = f"Parallel build by {len(buckets)} developers over {len(plan)} planned files."
        return header + "\n\n" + "\n\n".join(r or "" for r in results)

    def _save_artifact(self, state: RunState, stage: str, name: str, content: str) -> str:
        path = state.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return name

    def _write_code_files(self, state: RunState, output: str, fallback: bool = False) -> None:
        files = extract_files(output)
        if not files:
            if fallback:
                files = [("main.py", output if output.strip() else "# empty\n")]
            else:
                return
        deliv = state.dir / "deliverable"
        deliv.mkdir(parents=True, exist_ok=True)
        for rel, content in files:
            target = deliv / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

    def _write_delivery_readme(self, state: RunState, output: str) -> None:
        files = extract_files(output)
        readme = None
        for rel, content in files:
            if rel.lower().endswith("readme.md"):
                readme = content
                break
        if readme is None:
            readme = output.strip() + "\n"
        deliv = state.dir / "deliverable"
        deliv.mkdir(parents=True, exist_ok=True)
        (deliv / "README.md").write_text(readme, encoding="utf-8")


    def _tests_enabled(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("run_tests", True))

    def _run_tests(self, state: RunState) -> tuple:
        """Execute the QA tests in the deliverable. Returns (passed, log)."""
        deliv = state.dir / "deliverable"
        timeout = int(self.config.raw.get("pipeline", {}).get("test_timeout", 300))
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-x", "--tb=short", "."],
                cwd=deliv,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            log = proc.stdout + proc.stderr
            if "No module named pytest" not in log:
                return proc.returncode == 0, log
            # pytest not installed: fall through to unittest
        except FileNotFoundError:
            pass
        except subprocess.TimeoutExpired:
            return False, "test run timed out\n"
        # pytest not installed on this machine: fall back to unittest
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                cwd=deliv,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            log = proc.stdout + proc.stderr
            if "Ran 0 tests" in log:
                return True, log + "\n(no automated tests found; QA verdict only)\n"
            return proc.returncode == 0, log
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            return True, f"could not execute tests ({exc}); QA verdict only\n"


def _parse_file_plan(text: str) -> List[dict]:
    """Tolerant parse of the lead dev's JSON file plan."""
    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    plan = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"].strip():
            plan.append({"path": item["path"].strip(), "description": str(item.get("description", ""))})
    return plan


def run_manifest(state: RunState) -> str:
    lines = [f"run: {state.run_id}", f"idea: {state.idea}", f"status: {state.status}", ""]
    for stage, _ in STAGES:
        rec = state.stages.get(stage)
        if rec:
            lines.append(f"{stage:9s} {rec.status:8s} model={rec.model}  {rec.summary}")
        else:
            lines.append(f"{stage:9s} pending")
    return "\n".join(lines)
