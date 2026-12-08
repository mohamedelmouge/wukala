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

import json
import shutil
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
        run = Run.objects.create(
            run_id=run_id,
            run_dir=str(self.runs_root / run_id),
            idea=idea,
            client_name=client_name,
            client=client,
            owner=owner,
            status="running",
        )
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
        run.save()
        run.dir.mkdir(parents=True, exist_ok=True)
        self._activity(run, f"تشغيلة جديدة بدأت: {run.idea}")
        profile = profile_for(run.stack)
        self._activity(run, f"فريق التقنية: {profile.title_ar} ({origin})")
        if run.stack_frontend:
            front = profile_for(run.stack_frontend)
            self._activity(run, f"فريق تاني: {front.title_ar} (API مشترك)")
        return run

    def execute(self, run: Run) -> Run:
        """Run the stages of an existing Run row (used by the background
        thread; `start` does create + execute in one call)."""
        return self._execute(run)

    def resume(self, run_id: str) -> Run:
        run = Run.objects.get(run_id=run_id)
        run.status = "running"
        run.save(update_fields=["status"])
        self._activity(run, "استئناف التشغيلة")
        return self._execute(run)

    # -- the loop ----------------------------------------------------------

    def _execute(self, run: Run) -> Run:
        review_round = 0
        fix_round = 0
        idx = self._next_stage_index(run)
        while idx < len(STAGES):
            if (run.dir / "CANCEL").exists():
                run.status = "canceled"
                run.save(update_fields=["status"])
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
                rec.save()
                run.status = "failed"
                run.save(update_fields=["status"])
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
            rec.save()
            dur = (
                f"{int((rec.finished_at - rec.started_at).total_seconds())} ث"
                if rec.started_at and rec.finished_at
                else ""
            )
            self._activity(run, f"خلص: {STAGE_TITLES_AR[stage]} {dur}".strip())

            if stage == "review" and not verdict_passed(verdict, "APPROVED"):
                review_round += 1
                if review_round > self.config.max_review_rounds:
                    run.status = "failed"
                    run.save(update_fields=["status"])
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
                idx = STAGES.index(("build", "dev"))
                continue
            if stage == "review" and review_round:
                review_round = 0
            if stage == "qa" and static_gate.static_gate_on(self.config):
                errors, _findings = static_gate.run_after_qa(self, run)
                if errors:
                    fix_round += 1
                    if fix_round > static_gate.MAX_FIX_ROUNDS:
                        run.status = "failed"
                        run.save(update_fields=["status"])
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
                    self._activity(
                        run, "الاختبارات فشلت - رجوع للمطور"
                    )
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
        run.save(update_fields=["status"])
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
        rec.save()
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
            hook(self, run, stage, messages, ctx)
        output, model = self._chat_with_fallback(
            run, role_key, model, messages, temperature, on_chunk=on_chunk
        )
        for gate in GATES.get(stage, []):
            output, model = gate(
                self, run, stage, output, messages, model, temperature, ctx
            )
        output, model = self._validate_and_retry(
            run, stage, role_key, output, model, messages, temperature, rec
        )
        for gate in POST_GATES.get(stage, []):
            output, model = gate(
                self, run, stage, output, messages, model, temperature, ctx
            )
        rec.model = model
        rec.finished_at = _now()
        for entry in getattr(self.llm, "usage_log", [])[usage_mark:]:
            rec.tokens_prompt += int(entry.get("prompt_tokens", 0))
            rec.tokens_completion += int(entry.get("completion_tokens", 0))
        rec.save()
        return output

    def _validate_and_retry(
        self, run, stage, role_key, output, model, messages, temperature, rec
    ):
        """Validate the stage output; feed failures back; retry (bounded).

        Keeps the best attempt: a repair that errors out or comes back
        worse must not replace output that was usable.
        """
        retries_left = self._validate_retries()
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
                self._activity(run, f"تحقق المخرجات: المحاولات التصحيحية خلصت - {reasons}")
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

    def _save_artifact(self, run: Run, stage: str, name: str, content: str) -> str:
        path = run.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        Artifact.objects.update_or_create(
            run=run,
            name=name,
            defaults={"content": content, "size": len(content.encode("utf-8"))},
        )
        return name

    def _record_artifact(self, run: Run, name: str, content: str) -> None:
        """Keep the artifact text in the database without rewriting the
        file (delivery/README.md is written by _write_delivery_readme)."""
        Artifact.objects.update_or_create(
            run=run,
            name=name,
            defaults={"content": content, "size": len(content.encode("utf-8"))},
        )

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
        for rel, content in files:
            target = deliv / rel
            try:
                # a file "a" followed by "a/b" (or a symlink) must not crash
                # the run or write outside the deliverable
                if not target.resolve().is_relative_to(root):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            except OSError:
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

    def _maybe_run_tests(self, run: Run) -> tuple:
        """(outcome, log) with outcome passed | failed | skipped.

        Executing generated tests is executing generated code, so the
        default is to skip honestly rather than pass silently. Docker and
        host execution are ported in a later batch; until then a config
        that asks for them still skips with the reason written down.
        """
        pipe = self.config.raw.get("pipeline", {})
        if not pipe.get("run_tests", False):
            return "skipped", SKIP_DEFAULT
        runner = pipe.get("test_runner", "none")
        return "skipped", (
            f"SKIPPED: pipeline.test_runner is {runner!r}. Test execution "
            "(docker/host) is not ported into the Django engine yet - "
            "PORTING.md tracks it. Nothing was executed.\n"
        )

    def _activity(self, run: Run, message: str) -> None:
        """One timestamped line in the run's activity log (file + row)."""
        Event.objects.create(run=run, message=message)
        try:
            line = time.strftime("%H:%M:%S") + "  " + message + "\n"
            with (run.dir / "00-activity.log").open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


from .gates import static_gate  # noqa: E402
from .gates import register_all as _register_gates  # noqa: E402

_register_gates(GATES, PRE_HOOKS, POST_GATES)
