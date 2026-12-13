"""The pipeline engine: one client idea in, a tested deliverable out.

Ported stage-for-stage from the original `wukala/pipeline.py` core loop.
What is the same on purpose (parity is the whole point):

- the nine stages and the role that owns each one;
- the artifact file names (01-research.md ... 09-client-report-ar.md,
  deliverable/README.md);
- the per-stage context subscription (each role only reads the artifacts
  it consumes) and the context labels;
- the stack suffix on the architect/dev/reviewer/qa prompts, the client
  profile message, the rules block, the review->build loop bounded by
  `pipeline.max_review_rounds`, the CANCEL file, the honest
  "tests skipped" log, the build snapshots, and the validate-and-retry
  loop bounded by `pipeline.validate_retries`;
- the Arabic activity log lines.

What is different: the run's state lives in the database (Run / Stage /
Artifact / Event rows) instead of state.json, and every extra quality
gate is a plug-in on `GATES` instead of a method on this class. The gates
are being ported batch by batch; PORTING.md tracks which ones are in.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from django.conf import settings
from django.utils import timezone

from wk_core.config import Config, int_setting
from wk_core.llm import LLMError, Message
from wk_core.parse import extract_files, strip_verdict, verdict_passed
from wk_teams.roles import ROLE_BY_KEY
from wk_teams.stacks import (
    detect_api_mode,
    detect_stacks,
    extract_stack_tag,
    profile_for,
    valid_stack,
)

from .dbsafe import write as _write
from .models import Artifact, Event, Run, Stage, new_run_id
from .validate import validate_stage_output

STAGES: List[tuple] = [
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

STACK_ROLES = ("architect", "dev", "reviewer", "qa")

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
BUILD_ARTIFACT = "05-build-log.md"
TEST_LOG_FILE = "08-test-results.txt"
REFLECTIONS_FILE = "05c-reflections.md"
FIX_LOOP_FILE = "05l-fix-loop.md"

# Build gates that only make sense for a single dev, exactly as the
# original skipped them for dev teams (each one repairs or traces one
# whole build output; a team writes one file each).
# Checks whose answer is required for the run to mean anything. A verdict that
# decides whether a build is accepted, or a check that a build has tests at all,
# cannot "fail open": if one of these crashes, the run stops as failed and says
# so, instead of continuing as though the check had passed. Advisory checks
# (product fit, docstrings, accessibility, the static and security reports)
# may be skipped with a line in the log, and their absence is written into the
# client report's known gaps.
REQUIRED_CHECK_MODULES = {
    "cove",
    "verdict",
    "verdict_votes",
    "qa_traceability",
    "qa_test_presence",
}


def _required(check) -> bool:
    return _check_name(check) in REQUIRED_CHECK_MODULES


def _check_name(check) -> str:
    """`wk_runs.gates.spec_align.gate` -> `spec_align`, for the activity log."""
    module = getattr(check, "__module__", "") or ""
    return module.rsplit(".", 1)[-1] or getattr(check, "__name__", "فحص")


def _utf8_child_env() -> dict:
    """Environment for a child process whose output we decode as UTF-8.

    On Windows the default is the console code page (cp1256 in Egypt,
    cp437 elsewhere), so a test run that prints Arabic either comes back
    mangled or blows up the decode. PYTHONIOENCODING/PYTHONUTF8 make the
    child speak UTF-8, which is what we read it as.
    """
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


SINGLE_DEV_BUILD_GATES = {
    "wk_runs.gates.static_gate",
    "wk_runs.gates.file_expansion",
    "wk_runs.gates.targeted_verification",
    "wk_runs.gates.build_traceability",
    "wk_runs.gates.dependency_check",
    "wk_runs.gates.interface_grounding",
    "wk_runs.gates.security_steering",
    "wk_runs.gates.security_checklist",
    "wk_runs.gates.stub_check",
}


def _parse_file_plan(text: str) -> List[dict]:
    """Tolerant parse of the lead dev's JSON file plan."""
    import re as _re

    match = _re.search(r"\[.*\]", text or "", _re.DOTALL)
    if not match:
        return []
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return []
    plan = []
    for item in data:
        if (
            isinstance(item, dict)
            and isinstance(item.get("path"), str)
            and item["path"].strip()
        ):
            plan.append(
                {
                    "path": item["path"].strip(),
                    "description": str(item.get("description", "")),
                }
            )
    return plan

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

# MetaGPT-style role subscriptions: each stage reads only the artifacts its
# role consumes. A stage missing from the map reads the full history.
STAGE_SUBSCRIPTIONS: Dict[str, Optional[tuple]] = {
    "product": ("research",),
    "sprint": ("product",),
    "design": ("product", "sprint"),
    "build": ("sprint", "design"),
    "review": ("design", "build"),
    "qa": ("design", "build"),
    "delivery": ("design", "build", "qa"),
    "report": None,
}

CONTEXT_LABELS: Dict[str, str] = {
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

# Two plug-in points per stage, both registered by wk_runs.gates modules:
#
#   PRE_HOOKS[stage]  callable(engine, run, stage, messages, ctx) - may
#                     append prompt messages and stash data in ctx (a
#                     per-stage dict) for the post gate to use.
#   GATES[stage]      callable(engine, run, stage, output, messages, model,
#                     temperature, ctx) -> (output, model) - runs right
#                     after the model call, before validation.
PRE_HOOKS: Dict[str, List[Callable]] = {}
GATES: Dict[str, List[Callable]] = {}
# POST_GATES run after validation and before the artifact is saved: things
# the original engine appends to a finished stage (the sources block).
POST_GATES: Dict[str, List[Callable]] = {}

VALIDATE_RETRY_CAP = 2
MAX_FIX_ROUNDS = 3

SKIP_DEFAULT = (
    "SKIPPED: automated test execution is OFF by default. Running the tests "
    "means running AI-generated code, so this tool never executes them on "
    "your machine unless you deliberately enable it. The QA verdict above "
    "is the agent reading the code, not an executed result. To enable: set "
    'pipeline.run_tests to true and pipeline.test_runner to "docker" '
    '(isolated container, no network) - or "host" only after reviewing the '
    "risk, which also needs pipeline.allow_host_execution: true.\n"
)

ProgressFn = Callable[[str], None]


def _now():
    return timezone.now()


class Pipeline:
    CANDIDATE_CAP = 8  # deliberate ceiling; local models first

    def __init__(
        self,
        config: Config,
        llm,
        runs_root: Optional[Path] = None,
        progress: Optional[ProgressFn] = None,
    ):
        self.config = config
        self.llm = llm
        self.runs_root = Path(runs_root or settings.WUKALA_RUNS_DIR)
        self.progress = progress or (lambda msg: None)

    # -- entry points ------------------------------------------------------

    def start(
        self,
        idea: str,
        client_name: str = "",
        client: str = "",
        stack: str = "",
        owner=None,
    ) -> Run:
        """Create the run row and execute it in this thread."""
        run = self.create_run(
            idea, client_name=client_name, client=client, stack=stack, owner=owner
        )
        return self._execute(run)

    def create_run(
        self,
        idea: str,
        client_name: str = "",
        client: str = "",
        stack: str = "",
        owner=None,
    ) -> Run:
        """Create the Run row (stack chosen, folder made) without executing.
        The web layer uses this so the page gets a run id immediately and a
        background thread can execute the same row."""
        if stack and not valid_stack(stack):
            from wk_teams.stacks import STACKS

            raise ValueError(
                "unknown stack " + repr(stack) + "; known: " + ", ".join(sorted(STACKS))
            )
        run_id = new_run_id()
        run = _write(lambda: Run.objects.create(
            run_id=run_id,
            run_dir=str(self.runs_root / run_id),
            idea=idea,
            client_name=client_name,
            client=client,
            owner=owner,
            status="running",
        ))
        if stack:
            run.stack = stack
            origin = "اختيار يدوي"
        else:
            tag, cleaned_idea = extract_stack_tag(idea)
            if tag:
                run.stack = tag
                run.idea = cleaned_idea
                origin = f"تاج #{tag}"
            else:
                keys = detect_stacks(idea + "\n" + (client or ""))
                run.stack = keys[0]
                if len(keys) > 1:
                    run.stack_frontend = keys[1]
                origin = "تشخيص تلقائي"
        if run.stack_frontend:
            run.stack_api = True
        elif run.stack and detect_api_mode(idea + "\n" + (client or "")):
            run.stack_api = True
        _write(run.save)
        run.dir.mkdir(parents=True, exist_ok=True)
        self._activity(run, f"تشغيلة جديدة بدأت: {run.idea}")
        profile = profile_for(run.stack)
        self._activity(run, f"فريق التقنية: {profile.title_ar} ({origin})")
        if run.stack_frontend:
            front = profile_for(run.stack_frontend)
            if front.tier == "mobile":
                self._activity(
                    run,
                    f"فريق الموبايل: {front.title_ar} - تشغيلة بفريقين (باك اند + موبايل)",
                )
            else:
                self._activity(
                    run,
                    f"فريق الواجهة: {front.title_ar} - تشغيلة بفريقين (باك اند + فرونت إند)",
                )
        if run.stack_api:
            self._activity(
                run, "وضع API: الفريق الخلفي بيرجّع JSON بس (من غير قوالب)"
            )
        return run

    def execute(self, run: Run) -> Run:
        """Run the stages of an existing Run row (used by the background
        thread; `start` does create + execute in one call)."""
        return self._execute(run)

    def resume(self, run_id: str) -> Run:
        run = Run.objects.get(run_id=run_id)
        run.status = "running"
        self._save_run(run)
        self._activity(run, "استئناف التشغيلة")
        return self._execute(run)

    # -- the loop ----------------------------------------------------------

    def _execute(self, run: Run) -> Run:
        """Run the stages, and never leave a row stuck at "running".

        An unexpected exception (a required check that crashed, a bug in a
        gate) used to walk out of here with the row still marked running, so
        the dashboard showed a live run forever and a resume was refused. The
        row is marked failed with the reason, then the error is re-raised so a
        CLI caller still exits non-zero.
        """
        try:
            return self._execute_stages(run)
        except Exception as exc:  # noqa: BLE001 - see the docstring
            try:
                run.status = "failed"
                self._save_run(run)
                self._activity(
                    run, f"التشغيلة اتوقفت بخطأ غير متوقع: {exc.__class__.__name__}: {str(exc)[:200]}"
                )
            except Exception:  # noqa: BLE001 - the original error matters more
                pass
            raise

    def _execute_stages(self, run: Run) -> Run:
        review_round = 0
        fix_round = 0
        build_hashes: List[str] = []
        idx = self._next_stage_index(run)
        while idx < len(STAGES):
            if (run.dir / "CANCEL").exists():
                run.status = "canceled"
                self._save_run(run)
                self._activity(run, "ألغيت التشغيلة بطلب من المستخدم")
                self.progress("run canceled by user at a stage boundary")
                return run
            stage, role_key = STAGES[idx]
            role = ROLE_BY_KEY[role_key]
            self.progress(f"[{stage}] {role.title} ({role.title_ar}) working...")
            self._activity(run, f"بدأ: {STAGE_TITLES_AR[stage]} ({role.title_ar})")
            try:
                output = self._run_stage(run, stage, role_key)
            except LLMError as exc:
                rec = run.stage_map[stage]
                rec.status = "failed"
                rec.finished_at = _now()
                self._save_stage(rec)
                run.status = "failed"
                self._save_run(run)
                self._activity(
                    run,
                    f"فشلت التشغيلة: الموديل مردّش ({str(exc)[:120]}) - "
                    "اتأكد إن الموديل شغال، وبعدين دوس «استكمال الجولة»",
                )
                self.progress(f"stage {stage} failed: model unreachable; run failed")
                return run

            if stage == "build":
                self._snapshot_previous_build(run)
                self._write_code_files(run, output, fallback=True)
                artifact = self._save_artifact(run, stage, BUILD_ARTIFACT, output)
                build_hashes.append(self._build_fingerprint(output))
            elif stage == "qa":
                self._write_code_files(run, output)
                artifact = self._save_artifact(run, stage, ARTIFACT_NAMES["qa"], output)
            elif stage == "delivery":
                artifact = ARTIFACT_NAMES[stage]
                self._write_delivery_readme(run, output)
                readme_path = run.dir / artifact
                content = (
                    readme_path.read_text(encoding="utf-8")
                    if readme_path.exists()
                    else output
                )
                self._record_artifact(run, artifact, content)
            else:
                artifact = self._save_artifact(
                    run, stage, ARTIFACT_NAMES.get(stage, f"{stage}.md"), output
                )

            verdict = strip_verdict(output)
            rec = run.stage_map[stage]
            rec.status = "done"
            rec.artifact = artifact
            first_line = output.strip().splitlines()[0][:120] if output.strip() else ""
            rec.summary = verdict or first_line
            self._save_stage(rec)
            dur = (
                f"{int((rec.finished_at - rec.started_at).total_seconds())} ث"
                if rec.started_at and rec.finished_at
                else ""
            )
            self._activity(run, f"خلص: {STAGE_TITLES_AR[stage]} {dur}".strip())

            if stage == "review" and not verdict_passed(verdict, "APPROVED"):
                stuck = self._fix_loop_stuck(build_hashes)
                if stuck:
                    return self._fail_stuck_loop(run, build_hashes, stuck)
                review_round += 1
                if review_round > self.config.max_review_rounds:
                    run.status = "failed"
                    self._save_run(run)
                    self._activity(
                        run, "فشلت التشغيلة: المراجعة رفضت بعد أقصى عدد محاولات"
                    )
                    self.progress("review did not approve after max rounds; run failed")
                    return run
                self._activity(
                    run, f"المراجعة طلبت تعديلات (جولة {review_round}) - رجوع للمطور"
                )
                self.progress(
                    f"review requested changes (round {review_round}); back to the dev"
                )
                self._reflect(run, "المراجعة", output)
                idx = STAGES.index(("build", "dev"))
                continue
            if stage == "review" and review_round:
                review_round = 0
            if stage == "qa" and static_gate.static_gate_on(self.config):
                errors, _findings = static_gate.run_after_qa(self, run)
                if errors:
                    stuck = self._fix_loop_stuck(build_hashes)
                    if stuck:
                        return self._fail_stuck_loop(run, build_hashes, stuck)
                    fix_round += 1
                    if fix_round > static_gate.MAX_FIX_ROUNDS:
                        run.status = "failed"
                        self._save_run(run)
                        self._activity(
                            run,
                            "فشلت التشغيلة: أخطاء البوابة الساكنة لسه موجودة بعد أقصى "
                            "عدد محاولات إصلاح",
                        )
                        self.progress(
                            "static gate errors remain after max fix rounds; run failed"
                        )
                        return run
                    self._activity(
                        run,
                        f"البوابة الساكنة لقت أخطاء في واجهات الكود (جولة إصلاح "
                        f"{fix_round}) - رجوع للمطور",
                    )
                    self.progress(
                        f"static analysis found interface errors (fix round "
                        f"{fix_round}); back to the dev"
                    )
                    gate_path = run.dir / "07b-static-gate.md"
                    gate_text = (
                        gate_path.read_text(encoding="utf-8")
                        if gate_path.exists()
                        else ""
                    )
                    self._reflect(run, "البوابة الساكنة", gate_text)
                    idx = STAGES.index(("build", "dev"))
                    continue
            if stage == "qa":
                outcome, log = self._maybe_run_tests(run)
                log_file = run.dir / TEST_LOG_FILE
                build_rec = run.stage_map.get("build")
                attempts = build_rec.attempts if build_rec else 0
                with log_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n===== test run after build attempt {attempts} =====\n")
                    fh.write(log)
                    fh.write("\n")
                if outcome == "failed":
                    stuck = self._fix_loop_stuck(build_hashes)
                    if stuck:
                        return self._fail_stuck_loop(run, build_hashes, stuck)
                    fix_round += 1
                    if fix_round > static_gate.MAX_FIX_ROUNDS:
                        run.status = "failed"
                        self._save_run(run)
                        self._activity(
                            run,
                            "فشلت التشغيلة: الاختبارات لسه فاشلة بعد أقصى عدد "
                            "محاولات إصلاح",
                        )
                        self.progress(
                            "automated tests still failing after max fix rounds; "
                            "run failed"
                        )
                        return run
                    self._activity(
                        run, "الاختبارات فشلت - رجوع للمطور"
                    )
                    self.progress(
                        f"automated tests failed (fix round {fix_round}); back to the dev"
                    )
                    self._reflect(run, "الاختبارات الآلية", log[-2000:])
                    idx = STAGES.index(("build", "dev"))
                    continue
                if outcome == "passed":
                    self._activity(run, "الاختبارات الآلية نجحت ✅")
                else:
                    self._activity(
                        run,
                        "الاختبارات الآلية متخطاة (مقفولة افتراضياً) - رأي الـ QA استشاري",
                    )
                    self.progress("automated tests skipped; the QA verdict is advisory only")
            idx += 1

        run.status = "done"
        self._save_run(run)
        self._activity(run, "التشغيلة خلصت بنجاح 🎉")
        from .gates import memory as _memory

        _memory.write_card(self, run)
        self.progress(f"done -> {run.dir / 'deliverable'}")
        return run

    # -- one stage ---------------------------------------------------------

    def _run_stage(self, run: Run, stage: str, role_key: str) -> str:
        role = ROLE_BY_KEY[role_key]
        model = self.config.model_for(role_key)
        temperature = self.config.temperature_for(role_key)
        rec = run.stage_map.get(stage) or Stage(run=run, key=stage)
        rec.role = role_key
        rec.model = model
        rec.status = "running"
        rec.attempts += 1
        rec.started_at = _now()
        self._save_stage(rec)
        usage_mark = len(getattr(self.llm, "usage_log", []))

        system_prompt = role.system_prompt
        if role_key in STACK_ROLES and run.stack:
            system_prompt += self._stack_suffix(run)
        messages: List[Message] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": self._context(run, upto=stage)},
        ]
        if run.client:
            messages.append(
                {
                    "role": "user",
                    "content": "CLIENT PROFILE (from the agency's records - tailor the "
                    "work to this client):\n" + run.client,
                }
            )
        if stage == "build":
            refl_path = run.dir / REFLECTIONS_FILE
            if refl_path.exists():
                lessons = refl_path.read_text(encoding="utf-8").strip()
                if lessons:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                "LESSONS FROM YOUR TEAM'S PREVIOUS FAILED ATTEMPTS "
                                "- these mistakes were already made; do NOT repeat "
                                "them (Reflexion memory):\n" + lessons
                            ),
                        }
                    )
            review = self._artifact_text(run, "review")
            if review:
                messages.append(
                    {"role": "user", "content": f"CODE REVIEW FINDINGS TO FIX:\n{review}"}
                )
            test_log_path = run.dir / TEST_LOG_FILE
            if test_log_path.exists():
                test_log = test_log_path.read_text(encoding="utf-8")
                if test_log:
                    messages.append(
                        {
                            "role": "user",
                            "content": "AUTOMATED TEST FAILURES TO FIX (rewrite the code "
                            "so these pass):\n" + test_log,
                        }
                    )
            gate_report_path = run.dir / "07b-static-gate.md"
            if gate_report_path.exists():
                messages.append(
                    {
                        "role": "user",
                        "content": "STATIC ANALYSIS FINDINGS TO FIX (execution-free - "
                        "no code was run; these come from reading the code like a "
                        "compiler front-end. Fix the referenced interfaces):\n"
                        + gate_report_path.read_text(encoding="utf-8"),
                    }
                )
            ui_report_path = run.dir / "07c-ui-rules.md"
            if ui_report_path.exists() and "[ui." in ui_report_path.read_text(encoding="utf-8"):
                messages.append(
                    {
                        "role": "user",
                        "content": "UI RULES FINDINGS TO FIX (the built page breaks the "
                        "design rules; each line names the rule id):\n"
                        + ui_report_path.read_text(encoding="utf-8"),
                    }
                )
            messages[0]["content"] += (
                " Implement the sprint backlog now. If a code review or test "
                "failure follows, address its findings."
            )
        live_path = run.dir / "10-live.json"

        def on_chunk(text: str) -> None:
            try:
                live_path.write_text(
                    json.dumps(
                        {"stage": stage, "role_ar": role.title_ar, "text": text},
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            except OSError:
                pass

        ctx: dict = {}
        for hook in PRE_HOOKS.get(stage, []):
            # a check that breaks is a check that is skipped, never a run that
            # dies: the original's inline checks were wrapped the same way
            try:
                hook(self, run, stage, messages, ctx)
            except Exception as exc:  # noqa: BLE001 - see the line above
                self._activity(
                    run,
                    f"فحص {_check_name(hook)} وقع قبل الموديل "
                    f"({exc.__class__.__name__}) - الجولة مكملة من غيره",
                )
        competition = stage == "build" and self._candidate_count() > 1
        dev_team = stage == "build" and not competition and self._dev_count() > 1
        try:
            if competition:
                # M39: N independent builds, optional cross-critique, judged
                # winner. The build gates are skipped on purpose, as in the
                # original: a competition is its own quality mechanism.
                output, model = self._run_competition(
                    run, messages, model, temperature
                )
            elif dev_team:
                # M48: the build split across several dev agents
                output, model = self._run_dev_team(
                    run, messages, model, temperature
                )
            else:
                output, model = self._chat_with_fallback(
                    run, role_key, model, messages, temperature, on_chunk=on_chunk
                )
        finally:
            # the original clears this too: a stale live file would show
            # "writing now" on a finished run forever
            live_path.unlink(missing_ok=True)
        if not competition:
            for gate in GATES.get(stage, []):
                if dev_team and getattr(gate, "__module__", "") in SINGLE_DEV_BUILD_GATES:
                    continue
                try:
                    output, model = gate(
                        self, run, stage, output, messages, model, temperature, ctx
                    )
                except Exception as exc:  # noqa: BLE001 - see REQUIRED_CHECK_MODULES
                    if _required(gate):
                        # fail closed: this check decides whether the work is
                        # acceptable, so a crash must not read as a pass
                        self._activity(
                            run,
                            f"فحص مطلوب وقع ({_check_name(gate)}, "
                            f"{exc.__class__.__name__}) - التشغيلة اتوقفت بدل ما "
                            "تعدّيه من غير فحص",
                        )
                        raise
                    self._activity(
                        run,
                        f"فحص {_check_name(gate)} وقع ({exc.__class__.__name__}) - "
                        "الجولة مكملة من غيره",
                    )
        output, model = self._validate_and_retry(
            run, stage, role_key, output, model, messages, temperature, rec,
            competition=competition,
        )
        if not competition:
            for gate in POST_GATES.get(stage, []):
                try:
                    output, model = gate(
                        self, run, stage, output, messages, model, temperature, ctx
                    )
                except Exception as exc:  # noqa: BLE001 - see REQUIRED_CHECK_MODULES
                    if _required(gate):
                        # fail closed: this check decides whether the work is
                        # acceptable, so a crash must not read as a pass
                        self._activity(
                            run,
                            f"فحص مطلوب وقع ({_check_name(gate)}, "
                            f"{exc.__class__.__name__}) - التشغيلة اتوقفت بدل ما "
                            "تعدّيه من غير فحص",
                        )
                        raise
                    self._activity(
                        run,
                        f"فحص {_check_name(gate)} وقع ({exc.__class__.__name__}) - "
                        "الجولة مكملة من غيره",
                    )
        rec.model = model
        rec.finished_at = _now()
        for entry in getattr(self.llm, "usage_log", [])[usage_mark:]:
            rec.tokens_prompt += int(entry.get("prompt_tokens", 0))
            rec.tokens_completion += int(entry.get("completion_tokens", 0))
        self._save_stage(rec)
        return output

    def _validate_and_retry(
        self, run, stage, role_key, output, model, messages, temperature, rec,
        competition: bool = False,
    ):
        """Validate the stage output; feed failures back; retry (bounded).

        Keeps the best attempt: a repair that errors out or comes back
        worse must not replace output that was usable. A competition is
        validated and recorded but never re-run - it already has its own
        quality mechanism (the judge), and re-running N builds on a wording
        issue would multiply cost for no gain.
        """
        if not self._validate_outputs():
            return output, model
        retries_left = 0 if competition else self._validate_retries()
        best = None
        while True:
            failures = validate_stage_output(stage, output)
            if best is None or len(failures) <= best[0]:
                best = (len(failures), output, model, failures)
            else:
                _n, output, model, failures = best
            rec.validation_failures = failures
            if not failures:
                return output, model
            reasons = "؛ ".join(failures)
            if retries_left <= 0:
                note = (
                    "ملاحظات تحقق مسجلة بدون إعادة"
                    if competition
                    else "المحاولات التصحيحية خلصت"
                )
                self._activity(run, f"تحقق المخرجات: {note} - {reasons}")
                return output, model
            rec.validation_retries += 1
            retries_left -= 1
            self._activity(
                run,
                f"تحقق المخرجات فشل ({reasons}) - محاولة تصحيحية {rec.validation_retries}",
            )
            retry_messages = messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "Your previous output failed these validation checks: "
                        + "; ".join(failures)
                        + ". Rewrite your FULL output fixing exactly these "
                        "problems. Do not apologize or explain - produce the "
                        "corrected deliverable."
                    ),
                },
            ]
            try:
                if stage == "build" and self._dev_count() > 1:
                    output, model = self._run_dev_team(
                        run, retry_messages, model, temperature
                    )
                else:
                    output, model = self._chat_with_fallback(
                        run, role_key, model, retry_messages, temperature
                    )
            except LLMError as exc:
                _n, output, model, failures = best
                rec.validation_failures = failures
                self._activity(
                    run,
                    f"المحاولة التصحيحية وقعت ({str(exc)[:80]}) - كمّلت بأحسن مخرج متاح",
                )
                return output, model
            rec.model = model

    def _chat_with_fallback(
        self, run, role_key, model, messages, temperature, on_chunk=None, response_format=None
    ):
        """chat() over the role's model chain: primary, then each fallback."""
        chain = [model] + [m for m in self.config.fallbacks_for(role_key) if m != model]
        last_exc: Exception = LLMError("no models configured")
        for candidate in chain:
            try:
                out = self.llm.chat(
                    candidate,
                    messages,
                    temperature=temperature,
                    on_chunk=on_chunk,
                    response_format=response_format,
                )
                if candidate != model:
                    self._activity(
                        run, f"الموديل الأساسي ({model}) فشل — كمّلت بـ {candidate}"
                    )
                return out, candidate
            except LLMError as exc:
                last_exc = exc
                if candidate != chain[-1]:
                    self._activity(
                        run, f"الموديل {candidate} فشل ({str(exc)[:80]}) - بجرب البديل"
                    )
        raise last_exc

    # -- helpers -----------------------------------------------------------

    def _validate_outputs(self) -> bool:
        """pipeline.validate_outputs: false accepts every stage output as-is."""
        return bool(self.config.raw.get("pipeline", {}).get("validate_outputs", True))

    def _validate_retries(self) -> int:
        raw = self.config.raw.get("pipeline", {}).get("validate_retries", 2)
        try:
            n = int(raw)
        except (TypeError, ValueError):
            return 2
        return max(0, min(n, VALIDATE_RETRY_CAP))

    def _next_stage_index(self, run: Run) -> int:
        done = {s.key for s in run.stages.all() if s.status == "done"}
        for i, (stage, _) in enumerate(STAGES):
            if stage not in done:
                return i
        return len(STAGES)

    def _context(self, run: Run, upto: str) -> str:
        parts = [f"CLIENT IDEA:\n{run.idea}"]
        subscribe = STAGE_SUBSCRIPTIONS.get(upto)
        for stage, _ in STAGES:
            if stage == upto:
                break
            if subscribe is not None and stage not in subscribe:
                continue
            text = self._artifact_text(run, stage)
            if not text:
                continue
            parts.append(f"{CONTEXT_LABELS[stage]}:\n{text}")
            if stage == "research":
                from .gates.business_canvas import canvas_text

                canvas = canvas_text(run)
                if canvas:
                    parts.append("BUSINESS MODEL CANVAS:\n" + canvas)
        if upto == "build":
            listing = self._deliverable_listing(run)
            if listing:
                parts.append("CURRENT DELIVERABLE FILES:\n" + listing)
        if upto == "report":
            # the client report summarizes the security posture too
            sec = []
            for name in (
                "05o-security-checklist.md",
                "05k-security-steering.md",
                "11-security-audit.md",
            ):
                sec_path = run.dir / name
                if sec_path.exists():
                    # the audit report can be long; the report needs its summary
                    sec.append(sec_path.read_text(encoding="utf-8")[:2500])
            if sec:
                parts.append(
                    "SECURITY GATE RESULTS (summarize briefly in Arabic in the "
                    "client report):\n" + "\n\n".join(sec)
                )
        return "\n\n".join(parts)

    def _artifact_text(self, run: Run, stage: str) -> str:
        name = ARTIFACT_NAMES.get(stage) or (BUILD_ARTIFACT if stage == "build" else "")
        if not name:
            return ""
        row = run.artifacts.filter(name=name).first()
        if row is not None and row.content:
            return row.content
        path = run.dir / name
        return path.read_text(encoding="utf-8") if path.exists() else ""

    def _deliverable_listing(self, run: Run) -> str:
        deliv = run.dir / "deliverable"
        if not deliv.exists():
            return ""
        skip_dirs = {"__pycache__", ".git", "node_modules", ".venv", "venv"}
        chunks = []
        for path in sorted(deliv.rglob("*")):
            if not path.is_file() or skip_dirs & set(path.parts):
                continue
            rel = path.relative_to(deliv)
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, ValueError):
                continue
            chunks.append(f"--- {rel} ---\n{content}")
        return "\n".join(chunks)

    def _stack_suffix(self, run: Run) -> str:
        if not run.stack:
            return ""
        suffix = profile_for(run.stack, api=run.stack_api).prompt_suffix
        if run.stack_frontend:
            tier = profile_for(run.stack_frontend).tier
            label = "mobile app team" if tier == "mobile" else "frontend team"
            suffix += (
                " SECOND TEAM: a " + label + " builds the client app against this API."
                + profile_for(run.stack_frontend).prompt_suffix
            )
        return suffix

    def _snapshot_previous_build(self, run: Run) -> None:
        """Keep the previous build so the dashboard can diff review rounds."""
        build_rec = run.stage_map.get("build")
        deliverable_dir = run.dir / "deliverable"
        if not build_rec or build_rec.attempts <= 1 or not deliverable_dir.exists():
            return
        snap = run.dir / "snapshots" / f"attempt-{build_rec.attempts - 1}"
        if snap.exists():
            shutil.rmtree(snap)
        try:
            shutil.copytree(deliverable_dir, snap)
        except OSError:
            pass

    @staticmethod
    def _build_fingerprint(output: str) -> str:
        """Content hash of the files a build emitted (M73). Prose around the
        code fences is ignored, so a reworded but code-identical build counts
        as identical."""
        files = sorted(
            (path, hashlib.sha256(text.encode("utf-8")).hexdigest())
            for path, text in extract_files(output)
        )
        if not files:
            return hashlib.sha256(output.encode("utf-8")).hexdigest()
        return hashlib.sha256(repr(files).encode("utf-8")).hexdigest()

    @staticmethod
    def _fix_loop_stuck(build_hashes: List[str]) -> Optional[str]:
        """Pseudo-bug-fixing detection ("If It's Not Buggy, Don't Fix It",
        Wang-Lin et al., arXiv:2609.10123 - M73): two identical consecutive
        builds mean the loop is stuck; a build equal to the one two rounds ago
        means it is oscillating. Either way the remaining rounds cannot
        converge, so the run stops early instead of burning to the round cap.
        Returns "identical" / "oscillating" or None."""
        if len(build_hashes) >= 2 and build_hashes[-1] == build_hashes[-2]:
            return "identical"
        if len(build_hashes) >= 3 and build_hashes[-1] == build_hashes[-3]:
            return "oscillating"
        return None

    def _fail_stuck_loop(
        self, run: Run, build_hashes: List[str], stuck: str
    ) -> Run:
        """Fail a run whose rejected build repeats an earlier one (M73).
        Checked only on a rejection, never on an approval path: the verdict is
        never weakened - the loop was already failing, it just fails now with
        the reason named instead of at the round cap."""
        run.status = "failed"
        self._save_run(run)
        reason_ar = (
            "المطور بيعيد نفس الكود حرفياً"
            if stuck == "identical"
            else "المطور بيرجع لكود كتبه قبل كده"
        )
        self._activity(
            run,
            "فشلت التشغيلة: حلقة الإصلاح بتلف في مكانها - "
            + reason_ar
            + ". وقفنا بدري بدل ما نحرق باقي الجولات "
            "(pseudo-bug-fixing, arXiv:2609.10123)",
        )
        self.progress(
            f"fix loop {stuck}: stopping early "
            "(pseudo-bug-fixing cycle, arXiv:2609.10123); run failed"
        )
        short = [h[:8] for h in build_hashes]
        self._save_artifact(
            run,
            "build",
            FIX_LOOP_FILE,
            "# Fix-loop stabilizer (arXiv:2609.10123)\n\n"
            f"Stopped: {stuck}\n"
            f"Builds observed: {len(build_hashes)}\n"
            f"Fingerprints: {', '.join(short)}\n\n"
            "حلقة الإصلاح وقفت بدري: "
            + reason_ar
            + ". الجولات الباقية كانت هتكرر نفس النتيجة، "
            "والتشغيلة فشلت بصراحة بدل ما تحرق وقت.",
        )
        return run

    def _reflect(self, run: Run, kind: str, signal: str) -> None:
        """Verbal self-reflection after a failed attempt (Reflexion, Shinn
        et al., arXiv:2303.11366 - M51): distill 2-4 concrete lessons and
        append them to the run's reflection memory. Every later build attempt
        reads ALL accumulated lessons, so a mistake made once is not repeated
        in the next round. A failed reflection call never breaks the run."""
        try:
            model = self.config.model_for("dev")
            temperature = self.config.temperature_for("dev")
            path = run.dir / REFLECTIONS_FILE
            prior = path.read_text(encoding="utf-8") if path.exists() else ""
            messages: List[Message] = [
                {
                    "role": "system",
                    "content": (
                        ROLE_BY_KEY["dev"].system_prompt
                        + " You are now the team's self-reflection. Read why the "
                        "last attempt failed and write 2-4 SHORT bullet lessons "
                        "for the next attempt: what concretely went wrong and "
                        "what to do differently. Name exact files and "
                        "interfaces. No apologies, no restating the task."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"SELF-REFLECTION REQUEST. The last attempt failed at: {kind}.\n"
                        f"FAILURE SIGNAL (truncated):\n{signal[:2000]}\n\n"
                        + (f"LESSONS ALREADY RECORDED:\n{prior}\n\n" if prior else "")
                        + "Write ONLY the new lessons, each starting with '- '."
                    ),
                },
            ]
            text, _ = self._chat_with_fallback(run, "dev", model, messages, temperature)
            lessons = "\n".join(
                line for line in text.splitlines() if line.strip().startswith("-")
            ).strip() or text.strip()[:600]
            stamp = time.strftime("%H:%M:%S")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(f"\n## {stamp} - {kind}\n{lessons}\n")
            count = lessons.count("\n-") + (1 if lessons.startswith("-") else 0)
            self._activity(
                run,
                f"تأمل ذاتي: {count} دروس اتسجلت من فشل «{kind}» - "
                "المحاولة الجاية هتقراهم قبل ما تبني",
            )
        except Exception:  # noqa: BLE001 - reflection is advisory
            self.progress("self-reflection call failed; continuing without it")

    # -- candidate competition (M39) --------------------------------------
    # Technique: multiagent debate (Du et al., 2023, arXiv:2305.14325) with
    # LLM-as-a-Judge scoring (survey: arXiv:2412.05579). N dev agents solve
    # the same build independently, optionally critique each other, then the
    # reviewer role judges them on an explicit rubric and picks the winner.
    # Cost is honest: roughly N+1 build calls worth of tokens and time.

    def _dev_count(self) -> int:
        """pipeline.dev_count: how many dev agents build in parallel (1 = one)."""
        try:
            n = int(self.config.raw.get("pipeline", {}).get("dev_count", 1))
        except (TypeError, ValueError):
            return 1
        return max(1, n)

    def _second_team_label(self, run: Run) -> str:
        """Prompt label for the composed second team: 'frontend team' for a
        web UI, 'mobile app team' for android/flutter."""
        if not run.stack_frontend:
            return ""
        tier = profile_for(run.stack_frontend).tier
        return "mobile app team" if tier == "mobile" else "frontend team"

    def _run_dev_team(
        self, run: Run, base_messages: List[Message], model: str, temperature: float
    ):
        """Split the build across several dev agents working concurrently.

        Step 1: a lead dev turns the design into a JSON file plan.
        Step 2: files are routed to the stack roster's members (backend
        first), each dev implements its share with the full shared context,
        and the pieces are reassembled. Falls back to a single dev when the
        plan is unusable.
        """
        from .codemap import language_of, map_from_sources
        from .gates import code_map as _code_map

        context = base_messages[1]["content"]
        extra = [m for m in base_messages[2:]]
        stack_suffix = self._stack_suffix(run)
        plan_messages: List[Message] = [
            {
                "role": "system",
                "content": ROLE_BY_KEY["dev"].system_prompt
                + stack_suffix
                + " You are the lead developer coordinating a team. Do NOT write code now.",
            },
            {"role": "user", "content": context},
            *extra,
            {
                "role": "user",
                "content": (
                    "FILE PLAN REQUEST. Reply with ONLY a JSON array of "
                    '{"path": "relative/path", "description": "one line"} '
                    "covering every file the team must write. No prose."
                    + (
                        " The build has TWO parts: a "
                        + run.stack
                        + " backend (JSON API) and a "
                        + run.stack_frontend
                        + " "
                        + self._second_team_label(run)
                        + " - plan files for both, backend files first."
                        if run.stack_frontend
                        else ""
                    )
                ),
            },
        ]
        plan_text, model = self._chat_with_fallback(
            run, "dev", model, plan_messages, temperature
        )
        plan = _parse_file_plan(plan_text)
        dev_count = self._dev_count()
        if len(plan) < 2:
            self.progress("file plan unusable; falling back to a single dev")
            return self._chat_with_fallback(run, "dev", model, base_messages, temperature)

        back_profile = profile_for(run.stack, api=run.stack_api) if run.stack else None
        back_roster = list(back_profile.members) if back_profile and back_profile.members else []
        front_roster = (
            list(profile_for(run.stack_frontend).members) if run.stack_frontend else []
        )
        roster = back_roster + front_roster
        back_count = len(back_roster)
        if roster:
            assigned: List[List[dict]] = [[] for _ in roster]
            matched: List[int] = []
            robin = 0
            for item in plan:
                haystack = (item["path"] + " " + item.get("description", "")).lower()
                target = -1
                if front_roster:
                    b_hit = f_hit = -1
                    for mi, member in enumerate(roster):
                        if any(kw in haystack for kw in member.route_keywords):
                            if mi < back_count:
                                if b_hit < 0:
                                    b_hit = mi
                            elif f_hit < 0:
                                f_hit = mi
                    if b_hit >= 0 and f_hit >= 0:
                        path_l = item["path"].lower()
                        if path_l.endswith((".kt", ".kts", ".dart", ".jsx", ".tsx", ".swift")):
                            target = f_hit
                        elif path_l.endswith((".py", ".php")) or re.search(
                            r"(^|/)(routes?|controllers?|models?|serializers?|viewsets?)(/|\.)",
                            path_l,
                        ):
                            target = b_hit
                        else:
                            target = f_hit
                    else:
                        target = b_hit if b_hit >= 0 else f_hit
                else:
                    for mi, member in enumerate(roster):
                        if any(kw in haystack for kw in member.route_keywords):
                            target = mi
                            break
                if target < 0:
                    pool = matched or list(range(len(roster)))
                    target = pool[robin % len(pool)]
                    robin += 1
                elif target not in matched:
                    matched.append(target)
                assigned[target].append(item)
            used = [i for i, b in enumerate(assigned) if b]
            while len(used) > max(1, dev_count):
                smallest = min(used, key=lambda i: len(assigned[i]))
                used.remove(smallest)
                for item in assigned[smallest]:
                    target = min(used, key=lambda i: len(assigned[i]))
                    assigned[target].append(item)
                assigned[smallest] = []
            members = [roster[i] for i in used]
            buckets = [assigned[i] for i in used]
            member_front = [i >= back_count for i in used]
        else:
            members = []
            buckets = [[] for _ in range(dev_count)]
            for i, item in enumerate(plan):
                buckets[i % dev_count].append(item)
            buckets = [b for b in buckets if b]
            member_front = []
        if members:
            roster_line = "، ".join(
                f"{m.title_ar} ({len(buckets[i])} ملف)"
                for i, m in enumerate(members)
                if i < len(buckets)
            )
            self._activity(run, f"فريق البناء: {roster_line}")

        contract_text = ""
        if front_roster:
            cpath = run.dir / "04b-api-contract.md"
            if cpath.exists():
                contract_text = cpath.read_text(encoding="utf-8")

        results: List[Optional[str]] = [None] * len(buckets)
        errors: List[Optional[BaseException]] = [None] * len(buckets)

        def work(i: int, files: List[dict], map_snapshot: str = "", is_frontend: bool = False) -> None:
            assignment = "\n".join(
                f"- {f['path']}: {f.get('description', '')}" for f in files
            )
            if members:
                member = members[i]
                who = (
                    f" You are the {member.title_en} (developer #{i + 1} of "
                    f"{len(buckets)}). Your sole responsibility: "
                    f"{member.responsibility}"
                )
            else:
                who = f" You are developer #{i + 1} of {len(buckets)} on a team."
            messages: List[Message] = [
                {
                    "role": "system",
                    "content": ROLE_BY_KEY["dev"].system_prompt
                    + stack_suffix
                    + who
                    + " Implement ONLY your assigned files; other devs handle the rest. "
                    "Your files may import from files you do not own - write "
                    "against the interfaces in the design.",
                },
                {"role": "user", "content": context},
                *extra,
                {"role": "user", "content": f"YOUR ASSIGNED FILES:\n{assignment}"},
            ]
            if map_snapshot:
                messages.append({"role": "user", "content": map_snapshot})
            if is_frontend and contract_text:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "API CONTRACT - the backend team built exactly these "
                            "endpoints. Call them as written and do not invent "
                            "others:\n" + contract_text
                        ),
                    }
                )
            try:
                results[i], _ = self._chat_with_fallback(
                    run, "dev", model, messages, temperature
                )
            except BaseException as exc:  # noqa: BLE001 - surfaced to the caller
                errors[i] = exc

        if _code_map._on(self.config):
            # Members run SEQUENTIALLY; each member's finished files join a
            # growing map that feeds the NEXT member's prompt, so later
            # members write against interfaces that actually exist.
            written: Dict[str, str] = {}
            prior = run.dir / "deliverable"
            if prior.is_dir():
                for f in sorted(prior.rglob("*")):
                    if f.is_file() and language_of(f):
                        rel = f.relative_to(prior).as_posix()
                        written[rel] = f.read_text(encoding="utf-8", errors="replace")
            for i, files in enumerate(buckets):
                snapshot = map_from_sources(
                    written,
                    header=(
                        "CODE MAP SO FAR - files your teammates already "
                        "finished. Match their interfaces EXACTLY (imports, "
                        "class and function names, signatures); do not "
                        "redefine anything that exists here:"
                    ),
                )
                work(i, files, snapshot, member_front[i] if members else False)
                if errors[i] is not None:
                    raise errors[i]
                for rel, content in extract_files(results[i] or ""):
                    written[rel] = content
                    target = run.dir / "deliverable" / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                self._activity(
                    run,
                    f"خريطة الكود الحية: {len(written)} ملف جاهز بعد العضو "
                    f"{i + 1} من {len(buckets)}",
                )
        else:
            threads = [
                threading.Thread(
                    target=work,
                    args=(i, files),
                    kwargs={"is_frontend": member_front[i] if members else False},
                    daemon=True,
                )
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
        if members:
            header += "\nTeam: " + ", ".join(
                f"{members[i].title_en} [{', '.join(f['path'] for f in bucket)}]"
                for i, bucket in enumerate(buckets)
            )
        return header + "\n\n" + "\n\n".join(r or "" for r in results), model

    def _candidate_count(self) -> int:
        raw = self.config.raw.get("pipeline", {}).get("candidates", 1)
        try:
            count = int(raw)
        except (TypeError, ValueError):
            return 1
        return max(1, min(count, self.CANDIDATE_CAP))

    def _debate_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("debate", False))

    def _run_competition(
        self, run: Run, base_messages: List[Message], model: str, temperature: float
    ):
        """N independent solutions, optional cross-critique, judged winner."""
        import re as _re

        count = self._candidate_count()
        self._activity(
            run,
            f"مناظرة البناء بدأت: {count} متسابقين "
            f"(التكلفة ≈ {count + 1} أضعاف البناء العادي)",
        )
        cand_dir = run.dir / "candidates"
        cand_dir.mkdir(parents=True, exist_ok=True)
        outputs: List[str] = []
        for i in range(1, count + 1):
            self._activity(run, f"المتسابق {i}/{count} بيشتغل...")
            out, model = self._chat_with_fallback(
                run, "dev", model, base_messages, temperature
            )
            outputs.append(out)
            (cand_dir / f"candidate-{i}.md").write_text(out, encoding="utf-8")
            self._activity(run, f"المتسابق {i} خلّص حلّه")

        if self._debate_on() and count > 1:
            for i, out in enumerate(outputs, start=1):
                others = "\n\n".join(
                    f"CANDIDATE {j} (excerpt):\n{o[:2000]}"
                    for j, o in enumerate(outputs, start=1)
                    if j != i
                )
                critique_messages: List[Message] = [
                    {"role": "system", "content": base_messages[0]["content"]},
                    {
                        "role": "user",
                        "content": (
                            base_messages[1]["content"]
                            + f"\n\nYOUR OWN SOLUTION (candidate {i}) excerpt:\n"
                            + out[:2000]
                            + "\n\nOTHER CANDIDATES:\n"
                            + others
                            + "\n\nDEBATE ROUND: in at most 8 lines, say what the "
                            "other candidates do better than yours and what yours "
                            "does better than theirs. Be specific."
                        ),
                    },
                ]
                critique, model = self._chat_with_fallback(
                    run, "dev", model, critique_messages, temperature
                )
                (cand_dir / f"debate-{i}.md").write_text(critique, encoding="utf-8")
            self._activity(run, "جولة المناظرة خلصت — كل متسابق علّق على زمايله")

        judge = ROLE_BY_KEY["reviewer"]
        rubric = (
            " You are the JUDGE of a coding competition between "
            f"{count} candidate solutions to the same task. Score each "
            "candidate 1-10 on: correctness, completeness against the sprint "
            "backlog, code structure, and test quality. Then pick ONE winner. "
            "Reply in EXACTLY this format:\n"
            "WINNER: <candidate number>\n"
            "SCORES: c1=<n>, c2=<n>, ...\n"
            "WHY: <2-3 sentences>"
        )
        judge_messages: List[Message] = [
            {"role": "system", "content": judge.system_prompt + rubric},
            {"role": "user", "content": base_messages[1]["content"]},
            {
                "role": "user",
                "content": "\n\n".join(
                    f"===== CANDIDATE {i} =====\n{o[:6000]}"
                    for i, o in enumerate(outputs, start=1)
                ),
            },
        ]
        verdict, model = self._chat_with_fallback(
            run, "reviewer", model, judge_messages, temperature
        )
        (cand_dir / "judge-verdict.md").write_text(verdict, encoding="utf-8")

        match = _re.search(r"WINNER:\s*(\d+)", verdict)
        winner = int(match.group(1)) if match else 0
        if not 1 <= winner <= count:
            winner = 1
            self._activity(
                run, "حكم المناظرة ماختارش رقم واضح — المتسابق 1 اتختار افتراضياً"
            )
        scores = _re.search(r"SCORES:[^\n]*", verdict)
        self._activity(
            run,
            f"الحكم اختار المتسابق {winner} من {count}"
            + (f" — {scores.group(0)}" if scores else ""),
        )
        header = (
            f"Competition build: {count} candidates, judge picked candidate "
            f"{winner}. Full verdict in candidates/judge-verdict.md; all "
            "candidates kept under candidates/."
        )
        return header + "\n\n" + outputs[winner - 1], model

    def _save_artifact(self, run: Run, stage: str, name: str, content: str) -> str:
        path = run.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        _write(lambda: Artifact.objects.update_or_create(
            run=run,
            name=name,
            defaults={"content": content, "size": len(content.encode("utf-8"))},
        ))
        return name

    def _record_artifact(self, run: Run, name: str, content: str) -> None:
        """Keep the artifact text in the database without rewriting the
        file (delivery/README.md is written by _write_delivery_readme)."""
        _write(lambda: Artifact.objects.update_or_create(
            run=run,
            name=name,
            defaults={"content": content, "size": len(content.encode("utf-8"))},
        ))

    def _write_code_files(self, run: Run, output: str, fallback: bool = False) -> None:
        files = extract_files(output)
        if not files:
            if fallback:
                files = [("main.py", output if output.strip() else "# empty\n")]
            else:
                return
        deliv = run.dir / "deliverable"
        deliv.mkdir(parents=True, exist_ok=True)
        root = deliv.resolve()
        from wk_core.fsutil import fit_windows_path, safe_rel_path

        written: set[str] = set()  # exact paths already written
        seen_lower: set[str] = set()  # the same, case-folded for Windows
        for rel, content in files:
            # Windows refuses "aux.py", "app:main.py" and a trailing dot, and
            # its filesystem ignores case: a model that emits two of those
            # would otherwise lose one file with nothing in the log. The
            # sanitizer leaves ordinary paths exactly as they are.
            safe = safe_rel_path(rel)
            if not safe:
                continue
            # a deep path is refused by Windows past 260 characters; shorten
            # the file name (keeping a hash) instead of losing the file
            fitted = fit_windows_path(deliv, safe)
            if fitted != safe:
                self._activity(
                    run, f"مسار طويل على ويندوز اتقصّر: {safe} → {fitted}"
                )
                safe = fitted
            key = safe.lower()  # Windows is case-insensitive
            if safe not in written and key in seen_lower:
                # a different file that Windows would treat as the same one:
                # keep the first and say so rather than lose it silently
                self._activity(
                    run, f"ملف مكرر بنفس الاسم (حروف كبيرة/صغيرة): {safe} - سيبنا الأول"
                )
                continue
            target = deliv / safe
            try:
                # a file "a" followed by "a/b" (or a symlink) must not crash
                # the run or write outside the deliverable
                if not target.resolve().is_relative_to(root):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                # the same path twice in one answer is the model showing a
                # file and then its fixed version: the last one wins, as before
                written.add(safe)
                seen_lower.add(key)
                if safe != str(rel):
                    self._activity(
                        run, f"اسم ملف مش مسموح على ويندوز اتغيّر: {rel} → {safe}"
                    )
            except OSError as exc:
                # a lost file must be visible, never silent
                self._activity(run, f"ملف ما اتكتبش ({safe}): {exc.__class__.__name__}")
                continue

    def _write_delivery_readme(self, run: Run, output: str) -> None:
        files = extract_files(output)
        readme = None
        for rel, content in files:
            if rel.lower().endswith("readme.md"):
                readme = content
                break
        if readme is None:
            readme = output.strip() + "\n"
        deliv = run.dir / "deliverable"
        deliv.mkdir(parents=True, exist_ok=True)
        (deliv / "README.md").write_text(readme, encoding="utf-8")

    # The docker isolation flags live here in code, never in the config.
    # pipeline.test_command only replaces what runs INSIDE the container
    # (everything after the image name); it cannot touch the docker run
    # flags, because docker parses flags only before the image name.
    _DOCKER_IMAGE = "python:3.11-slim"
    _DOCKER_DEFAULT_CMD = [
        "python", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py",
    ]
    # sandbox resource caps and hardening flags, pinned in code like every
    # other docker flag (OWASP Docker Security Cheat Sheet: unprivileged user,
    # --cap-drop ALL + no-new-privileges, limit resources). A runaway generated
    # test - infinite loop, fork bomb, memory eater - must never take the host
    # down with it.
    _DOCKER_LIMITS = [
        "--memory", "512m",      # OOM kills the container, not the host
        "--cpus", "2",           # CPU cap: a spin loop costs 2 cores max
        "--pids-limit", "256",   # fork-bomb cap
        "--cap-drop", "ALL",     # no linux capabilities at all
        "--security-opt", "no-new-privileges",  # no setuid escalation
        "--user", "65534:65534",  # nobody: unprivileged inside
    ]

    def _maybe_run_tests(self, run: Run) -> tuple:
        """(outcome, log) with outcome passed | failed | skipped.

        Executing generated tests is executing generated code, so the default
        is to skip honestly rather than pass silently.
        """
        pipe = self.config.raw.get("pipeline", {})
        if not pipe.get("run_tests", False):
            return "skipped", SKIP_DEFAULT
        runner = pipe.get("test_runner", "none")
        if runner == "docker":
            return self._run_tests_docker(run, pipe)
        if runner == "host":
            if not pipe.get("allow_host_execution", False):
                return "skipped", (
                    'SKIPPED: test_runner is "host" but pipeline.allow_host_execution '
                    "is not true. Host execution runs AI-generated code with your "
                    "user's full filesystem and network permissions; set the flag "
                    "only if you understand and accept that.\n"
                )
            return self._run_tests_host(run, pipe)
        return "skipped", (
            f'SKIPPED: pipeline.test_runner is {runner!r}; expected "docker" or "host".\n'
        )

    def _run_tests_docker(self, run: Run, pipe: dict) -> tuple:
        docker = shutil.which("docker")
        if not docker:
            return "skipped", (
                'SKIPPED: test_runner is "docker" but docker was not found on PATH. '
                "Install Docker or switch test_runner.\n"
            )
        deliv = (run.dir / "deliverable").resolve()
        timeout = int_setting(pipe, "test_timeout", 300, minimum=1)
        container_cmd = pipe.get("test_command")
        if not container_cmd:
            container_cmd = self._DOCKER_DEFAULT_CMD
        elif isinstance(container_cmd, str):
            container_cmd = shlex.split(container_cmd)
        container_cmd = [str(arg) for arg in container_cmd]
        name = f"wukala-test-{run.dir.name}"
        cmd = [
            docker, "run", "--rm",
            "--name", name,
            "--network", "none",          # no internet for generated code
            "--read-only",                # immutable root fs
            "--tmpfs", "/tmp:rw,noexec",
            *self._DOCKER_LIMITS,
            "-v", f"{deliv}:/work:ro",    # the deliverable, read-only
            "-w", "/work",
            self._DOCKER_IMAGE,
            *container_cmd,               # in-container command only
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            return "skipped", f"SKIPPED: could not start the docker runner ({exc}).\n"
        except subprocess.TimeoutExpired:
            # killing the docker CLI does NOT stop the container - a timed-out
            # test would keep spinning forever. Force-remove the named
            # container (best effort).
            try:
                subprocess.run([docker, "rm", "-f", name], capture_output=True, timeout=30)
            except Exception:
                pass
            return "failed", "test run timed out; the container was force-removed\n"
        log = proc.stdout + proc.stderr
        if "Ran 0 tests" in log:
            return "skipped", log + "\n(no automated tests found in the deliverable)\n"
        return ("passed" if proc.returncode == 0 else "failed"), log

    def _run_tests_host(self, run: Run, pipe: dict) -> tuple:
        """Host execution: generated code runs with this user's permissions.

        Only reachable when run_tests AND allow_host_execution are both true.
        """
        deliv = run.dir / "deliverable"
        timeout = int_setting(pipe, "test_timeout", 300, minimum=1)
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-x", "--tb=short", "."],
                cwd=deliv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_utf8_child_env(),
                timeout=timeout,
            )
            log = proc.stdout + proc.stderr
            if "No module named pytest" not in log:
                return ("passed" if proc.returncode == 0 else "failed"), log
            # pytest not installed: fall through to unittest
        except FileNotFoundError:
            pass
        except subprocess.TimeoutExpired:
            return "failed", "test run timed out\n"
        try:
            proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"],
                cwd=deliv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=_utf8_child_env(),
                timeout=timeout,
            )
            log = proc.stdout + proc.stderr
            if "Ran 0 tests" in log:
                return "skipped", log + "\n(no automated tests found; QA verdict only)\n"
            return ("passed" if proc.returncode == 0 else "failed"), log
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            return "skipped", f"could not execute tests ({exc}); QA verdict only\n"

    @staticmethod
    def _save_run(run: Run) -> None:
        """Save the run's status, waiting out a locked database."""
        _write(lambda: run.save(update_fields=["status"]))

    @staticmethod
    def _save_stage(rec: Stage) -> None:
        _write(rec.save)

    def _activity(self, run: Run, message: str) -> None:
        """One timestamped line in the run's activity log (file + row)."""
        _write(lambda: Event.objects.create(run=run, message=message))
        try:
            line = time.strftime("%H:%M:%S") + "  " + message + "\n"
            with (run.dir / "00-activity.log").open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


from .gates import static_gate  # noqa: E402
from .gates import register_all as _register_gates  # noqa: E402

_register_gates(GATES, PRE_HOOKS, POST_GATES)
