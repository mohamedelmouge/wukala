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

import ast
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import threading
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from .config import Config
from .llm import LLMError, Message
from .market import format_market_ar, format_market_for_prompt, search_web
from .scholar import format_sources_ar, format_sources_for_prompt, search_literature
from .validate import validate_stage_output
from .codemap import build_map, language_of, map_from_sources
from .parse import (
    extract_files,
    parse_guided_critique,
    parse_guided_verdict,
    strip_verdict,
    verdict_passed,
)
from .verifq import parse_answers, render_questions, targeted_questions
from .staticgate import analyze as gate_analyze
from .staticgate import shallow_test_functions
from .staticgate import stub_functions
from .a11y import audit_deliverable as a11y_audit
from .staticgate import security_checklist
from .staticgate import optional_security_scanners
from .staticgate import errors_only as gate_errors
from .staticgate import format_report as gate_format
from .runmem import build_memory_context
from .roles import ROLE_BY_KEY
from .stacks import (
    detect_api_mode,
    detect_stack,
    detect_stacks,
    extract_stack_tag,
    profile_for,
    valid_stack,
)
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

# roles whose prompts are specialized per tech stack
STACK_ROLES = ("architect", "dev", "reviewer", "qa")

MAX_REVIEW_ROUNDS = 2  # default; pipeline config `max_review_rounds` overrides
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

# M99: the researcher also writes a Business Model Canvas for the idea
# itself (the business the agents are building), saved next to the
# research note. Multi-agent business analysis per MaRGen (Koshkin et
# al., arXiv:2508.01370).
CANVAS_FILE = "01a-business-canvas.md"
INVESTOR_FILE = "01c-investor-view.md"

# M117 - keep the business canvas within its input. FrameCheck
# (arXiv:2611.26968, a plug-in) finds that LLM-drafted financial text can
# state every number correctly yet go beyond its input, and fixes drafts
# with rules and no extra model call. Our adaptation is NOT their framing
# lexicon: it marks only figures (prices, percents, big counts) that appear
# in none of the idea, client brief, research note or live market results,
# so a small model's invented "market of 5 million users" is labelled as an
# unsourced estimate instead of passing as fact. The paper's removal
# results do not transfer.
UNSOURCED_TAG = "(تقدير غير مصدَّر)"
_AR_DIGITS = str.maketrans("\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669", "0123456789")
_FIGURE_RE = re.compile(
    r"(?<![\w.])(\d[\d,\u066c.]*\d|\d)(\s?(?:%|٪|k\b|m\b|million|مليون|ألف|الف|جنيه|دولار|\$|EGP|USD))?",
    re.IGNORECASE,
)


def _norm_figure(raw: str) -> str:
    return re.sub(r"[,\u066c]", "", raw.translate(_AR_DIGITS))


def flag_ungrounded_numbers(canvas: str, sources: str):
    """Tag figures in the canvas that no source mentions. Returns
    (new_text, count). Only 'figures' count: a number with a unit/percent
    sign, or 3+ digits that is not a year. Lines already tagged, and the
    investor/risk test numbers, are left alone."""
    known = set(re.findall(r"\d+(?:\.\d+)?", _norm_figure(sources or "")))
    flagged = 0
    out_lines = []
    for line in (canvas or "").splitlines():
        if UNSOURCED_TAG in line or line.lstrip().startswith("#"):
            out_lines.append(line)
            continue
        pieces = []
        last = 0
        added_here = False
        for m in _FIGURE_RE.finditer(line):
            num = _norm_figure(m.group(1))
            unit = m.group(2)
            core = re.sub(r"\D", "", num)
            if re.fullmatch(r"(19|20)\d\d", num):
                continue
            if not unit and len(core) < 3:
                continue
            if num in known or num.rstrip("0").rstrip(".") in known:
                continue
            if added_here:
                continue
            pieces.append(line[last:m.end()])
            pieces.append(" " + UNSOURCED_TAG)
            last = m.end()
            flagged += 1
            added_here = True
        pieces.append(line[last:])
        out_lines.append("".join(pieces))
    text = "\n".join(out_lines)
    if canvas.endswith("\n"):
        text += "\n"
    return text, flagged
KNOWN_GAPS_HEADING = "## حدود معروفة (من سجلات الجولة نفسها، مش من كلام الموديل)"


def known_gaps(state: RunState) -> List[str]:
    """Unfinished or unverified things the run's own files record (M114)."""
    gaps: List[str] = []
    log = state.dir / "08-test-results.txt"
    try:
        if log.is_file() and "SKIPPED:" in log.read_text(encoding="utf-8"):
            gaps.append(
                "الاختبارات المولّدة ما اتنفذتش (SKIPPED) - مفيش تأكيد إن الكود شغال"
            )
    except OSError:
        pass
    if (state.dir / "07b-static-gate.md").is_file():
        gaps.append("البوابة الساكنة سابت ملاحظات (07b-static-gate.md)")
    if (state.dir / "08a-readme-check.md").is_file():
        gaps.append("الـ README بيشاور على ملفات مش موجودة (08a-readme-check.md)")
    if (state.dir / "08c-a11y-audit.md").is_file():
        gaps.append("واجهة الـ HTML فيها ملاحظات إتاحة (08c-a11y-audit.md)")
    fit = state.dir / "05p-product-fit.md"
    try:
        if fit.is_file():
            m = re.search(r"Fit:\s*(YES|PARTIAL|NO)", fit.read_text(encoding="utf-8"), re.I)
            if m and m.group(1).upper() != "YES":
                gaps.append(
                    f"فحص ملاءمة المنتج للـ MVP طلع {m.group(1).upper()} (05p-product-fit.md)"
                )
    except OSError:
        pass
    for name, rec in state.stages.items():
        if name != "report" and getattr(rec, "validation_failures", None):
            gaps.append(
                f"مرحلة {name} خلصت وفيها ملاحظات تحقق متبقية: "
                + "؛ ".join(rec.validation_failures[:2])
            )
    return gaps

# M113 - MoSCoW-tagged MVP scope, zero extra calls. Small local models were
# used for MoSCoW prioritisation in arXiv:2610.31280 (Beyond Accuracy), which
# attributes gains to specialised prompts rather than typed state. Our use is
# an adaptation: tags on the canvas's MVP lines, so the dev (who reads the
# canvas) builds MUST first and the product-fit check judges MUST strictly.
# The paper measured classification F1 on PROMISE NFR+, not build quality,
# so none of its numbers transfer.
MOSCOW_PROMPT = (
    "\n\nIn the نطاق الـ MVP section, start EVERY line with exactly one tag: "
    "[MUST], [SHOULD] or [COULD]. At most 5 lines may be [MUST]: the "
    "smallest set without which the product has no value."
)
_MOSCOW_RE = re.compile(r"\[\s*(MUST|SHOULD|COULD)\s*\]", re.I)


def moscow_counts(text: str) -> dict:
    counts = {"MUST": 0, "SHOULD": 0, "COULD": 0}
    for m in _MOSCOW_RE.finditer(text or ""):
        counts[m.group(1).upper()] += 1
    return counts

# M111 - business thinking on the idea itself, zero extra model calls.
# (1) Investor case: DIALECTIC (arXiv:2603.12274) screens a startup by
# synthesising arguments FOR and AGAINST an investment and keeping the most
# convincing ones. Our adaptation is a single-pass for/against list with a
# verdict - NOT their question tree or simulated debate, so their precision
# result does not transfer. (2) Riskiest assumption with a commitment-based
# test: Synthetic Founders (arXiv:2509.02605) found commitment-based demand
# signals recur across founders and AI personas, and that synthetic personas
# overstate adoption, so the test must be real-world, never a simulated
# customer.
INVESTOR_PROMPT = (
    "\n\nThen add TWO more sections with EXACTLY these headings:\n"
    "## INVESTOR CASE: حجج مع وضد\n"
    "Three arguments FOR backing this idea and three AGAINST, each one "
    "sentence and specific to this idea, then a last line "
    "'Verdict: GO' or 'Verdict: PIVOT' or 'Verdict: STOP'.\n"
    "## RISKIEST ASSUMPTION: الفرضية الأخطر وتجربة التحقق\n"
    "The single assumption that, if wrong, kills the business, and ONE "
    "real-world commitment test for it (pre-order, deposit, signed letter "
    "of intent, or a paid pilot) with a number that counts as success. A "
    "survey or an imagined customer is not a valid test."
)
_INVESTOR_HEADS = ("## INVESTOR CASE", "## RISKIEST ASSUMPTION")


def extract_investor_view(canvas: str) -> str:
    """Pull the two M111 sections out of a canvas ('' when absent)."""
    lines = (canvas or "").splitlines()
    out: List[str] = []
    grab = False
    for line in lines:
        if line.startswith("#"):
            grab = line.strip().upper().startswith(_INVESTOR_HEADS)
        if grab:
            out.append(line)
    text = "\n".join(out).strip()
    return text if len(text) > 40 else ""


def investor_verdict(text: str) -> str:
    m = re.search(r"Verdict:\s*(GO|PIVOT|STOP)", text or "", re.I)
    return m.group(1).upper() if m else ""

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


def _canvas_text(state: RunState) -> str:
    path = state.dir / CANVAS_FILE
    return path.read_text(encoding="utf-8").strip() if path.exists() else ""


REFLECTIONS_FILE = "05c-reflections.md"
DECOMP_FILE = "05d-task-decomposition.md"
SELFREFINE_FILE = "05e-build-selfrefine.md"

_CONTRACT_RE = re.compile(r"```contract\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)


def extract_contract(text: str) -> str:
    """Pull the API-contract block out of an architect's design (M49)."""
    match = _CONTRACT_RE.search(text or "")
    return match.group(1).strip() if match else ""


# Consensus early-stop for the design debate (M75; ReConcile, Chen et al.,
# arXiv:2309.13007): discussion stops once the agents agree. Agreement is
# strict on purpose - the API contract and the declared interfaces must
# match exactly, and the prose must be near-identical - so a merge that
# would have caught a real divergence is never skipped.
_CONSENSUS_JACCARD = 0.9


def _token_jaccard(a: str, b: str) -> float:
    """Word-token Jaccard similarity; two empty texts count as identical."""
    ta = set(re.findall(r"\w+", (a or "").lower()))
    tb = set(re.findall(r"\w+", (b or "").lower()))
    if not ta and not tb:
        return 1.0
    union = ta | tb
    return len(ta & tb) / len(union) if union else 1.0


# MetaGPT-style role subscriptions (M53, arXiv:2308.00352): each stage reads
# only the artifacts its role actually consumes, like a role subscribing to a
# shared message pool - smaller prompts, less dilution, faster runs. A stage
# missing from the map keeps the old behavior (full history so far).
_STAGE_SUBSCRIPTIONS = {
    "product": ("research",),
    "sprint": ("product",),
    "design": ("product", "sprint"),
    "build": ("sprint", "design"),
    "review": ("design", "build"),
    "qa": ("design", "build"),
    "delivery": ("design", "build", "qa"),
    "report": None,  # the client report summarizes the whole run
}


def _context(state: RunState, upto: str) -> str:
    parts = [f"CLIENT IDEA:\n{state.idea}"]
    subscribe = _STAGE_SUBSCRIPTIONS.get(upto)  # None: full history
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
        if subscribe is not None and stage not in subscribe:
            continue  # not a stage this role subscribes to (M53)
        if stage == "build":
            text = _deliverable_listing(state)
        else:
            text = _artifact_text(state, stage)
        if text:
            parts.append(f"{labels[stage]}:\n{text}")
        if stage == "research":
            canvas = _canvas_text(state)
            if canvas:
                parts.append(f"BUSINESS MODEL CANVAS:\n{canvas}")
    if upto == "report":
        # M81: the client report summarizes the security posture too.
        sec = []
        for name in ("05o-security-checklist.md", "05k-security-steering.md",
                     "11-security-audit.md"):
            sec_path = state.dir / name
            if sec_path.exists():
                # M161: the audit report can be long; the client report only
                # needs its summary block
                sec.append(sec_path.read_text(encoding="utf-8")[:2500])
        if sec:
            parts.append(
                "SECURITY GATE RESULTS (summarize briefly in Arabic in "
                "the client report):\n" + "\n\n".join(sec)
            )
    return "\n\n".join(parts)


_SKIP_DIRS = {"__pycache__", ".pytest_cache", ".git", "node_modules", ".venv", "venv"}


# M83: report grounding (ALCE citation recall, Gao et al.,
# arXiv:2305.14627 - even the best systems leave statements without
# citation support ~50% of the time). The client report is the run's
# user-facing surface, and a small local reporter can invent file
# names. The deterministic part of citation recall: every path-like
# token in the report must name a file that actually exists.
_REPORT_PATH_RE = re.compile(
    r"`([^`\s]+)`"
    r"|(?<![\w/.])([\w][\w./-]*\.(?:py|jsx?|tsx?|html?|css|json|ya?ml"
    r"|toml|txt|md|sql|env|sh|php|dart|kt|ini|cfg|example))\b"
)
_CODE_EXTS = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".html", ".htm", ".css",
    ".json", ".yml", ".yaml", ".toml", ".txt", ".md", ".sql", ".env",
    ".sh", ".php", ".dart", ".kt", ".ini", ".cfg", ".example",
)


def _phantom_report_paths(report_text: str, real_names: Set[str]) -> List[str]:
    """Path-like tokens in the report that name no real file.

    real_names holds deliverable relative paths, deliverable basenames
    and run-artifact basenames. Backticked tokens count only with "/"
    or a code extension; bare tokens need a code extension. URLs never
    count.
    """
    found: List[str] = []
    seen: Set[str] = set()
    for match in _REPORT_PATH_RE.finditer(report_text or ""):
        token = (match.group(1) or match.group(2) or "").strip()
        token = token.strip("(),;:\"'")
        if not token or "://" in token or token.startswith("www."):
            continue
        base = token.split("/")[-1]
        if "." not in base or not base.endswith(_CODE_EXTS):
            continue
        if token in real_names or base in real_names:
            continue
        if token not in seen:
            seen.add(token)
            found.append(token)
    return found


# M84: test-presence check - the degenerate case of M79's adequacy rule
# (mutation testing, Petrovic et al., arXiv:2102.11378): a QA verdict
# with NO test file at all. M40 validation requires files + a Verdict
# line, M79 deepens the tests that exist - but a QA output carrying only
# source files and a "PASS" slips past both, and with execution off by
# default "PASS" is then the model's word alone.
_TEST_FILE_RE = re.compile(
    r"(^|/)(test_[^/]*\.py|[^/]*_test\.py|[^/]*\.test\.(js|jsx|ts|tsx)"
    r"|[^/]*\.spec\.(js|jsx|ts|tsx)|[^/]*_test\.go)$"
)


def _has_test_file(files) -> bool:
    """True when any (path, body) pair is a test file."""
    for path, _ in files:
        if _TEST_FILE_RE.search(path.replace("\\", "/")):
            return True
    return False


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

    def start(
        self, idea: str, client_name: str = "", client: str = "", stack: str = ""
    ) -> RunState:
        if stack and not valid_stack(stack):
            from .stacks import STACKS

            raise ValueError(
                "unknown stack " + repr(stack) + "; known: " + ", ".join(sorted(STACKS))
            )
        state = RunState.new(
            idea, runs_root=self.runs_root, client_name=client_name, client=client
        )
        if stack:
            state.stack = stack
            origin = "اختيار يدوي"
        else:
            tag, cleaned_idea = extract_stack_tag(idea)
            if tag:
                state.stack = tag
                state.idea = cleaned_idea
                origin = f"تاج #{tag}"
            else:
                keys = detect_stacks(idea + "\n" + (client or ""))
                state.stack = keys[0]
                if len(keys) > 1:
                    state.stack_frontend = keys[1]
                origin = "تشخيص تلقائي"
        if state.stack_frontend:
            # a two-team build: the backend team exposes a JSON API
            state.stack_api = True
        elif state.stack and detect_api_mode(idea + "\n" + (client or "")):
            state.stack_api = True
        state.save()
        self._activity(state, f"تشغيلة جديدة بدأت: {state.idea}")
        profile = profile_for(state.stack)
        self._activity(state, f"فريق التقنية: {profile.title_ar} ({origin})")
        if state.stack_frontend:
            front = profile_for(state.stack_frontend)
            if front.tier == "mobile":
                self._activity(
                    state,
                    f"فريق الموبايل: {front.title_ar} - تشغيلة بفريقين (باك اند + موبايل)",
                )
            else:
                self._activity(
                    state,
                    f"فريق الواجهة: {front.title_ar} - تشغيلة بفريقين (باك اند + فرونت إند)",
                )
        if state.stack_api:
            self._activity(
                state, "وضع API: الفريق الخلفي بيرجّع JSON بس (من غير قوالب)"
            )
        if client_name:
            self._activity(state, f"العميل: {client_name}")
        return self._execute(state)

    def _activity(self, state: RunState, message: str) -> None:
        """Append one timestamped line to the run's activity log."""
        try:
            line = time.strftime("%H:%M:%S") + "  " + message + "\n"
            with (state.dir / "00-activity.log").open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass

    def resume(self, run_id: str) -> RunState:
        state = RunState.load(self.runs_root / run_id)
        state.status = "running"
        state.save()
        self._activity(state, "استئناف التشغيلة")
        return self._execute(state)

    # -- internals ---------------------------------------------------------

    def _execute(self, state: RunState) -> RunState:
        review_round = 0
        fix_round = 0
        build_hashes: List[str] = []
        idx = self._next_stage_index(state)
        while idx < len(STAGES):
            if (state.dir / "CANCEL").exists():
                state.status = "canceled"
                state.save()
                self._activity(state, "ألغيت التشغيلة بطلب من المستخدم")
                self.progress("run canceled by user at a stage boundary")
                return state
            stage, role_key = STAGES[idx]
            role = ROLE_BY_KEY[role_key]
            dev_count = self._dev_count() if stage == "build" else 1
            if dev_count > 1:
                self.progress(
                    f"[{stage}] {dev_count} developers ({role.title_ar}) working in parallel..."
                )
            else:
                self.progress(f"[{stage}] {role.title} ({role.title_ar}) working...")
            self._activity(state, f"بدأ: {STAGE_TITLES_AR[stage]} ({role.title_ar})")
            try:
                output = self._run_stage(state, stage, role_key)
                if stage == "build":
                    build_hashes.append(self._build_fingerprint(output))
            except Exception as exc:
                from .llm import LLMError

                if not isinstance(exc, LLMError):
                    raise
                rec = state.stages[stage]
                rec.status = "failed"
                rec.finished_at = time.time()
                state.status = "failed"
                state.save()
                self._activity(
                    state,
                    f"فشلت التشغيلة: الموديل مردّش ({str(exc)[:120]}) - "
                    "اتأكد إن الموديل شغال، وبعدين دوس «استكمال الجولة»",
                )
                self.progress(f"stage {stage} failed: model unreachable; run failed")
                return state

            if stage == "build":
                # snapshot the previous build so the dashboard can diff review rounds
                deliverable_dir = state.dir / "deliverable"
                build_rec = state.stages.get("build")
                if (
                    build_rec
                    and build_rec.attempts > 1
                    and deliverable_dir.exists()
                ):
                    snap = state.dir / "snapshots" / f"attempt-{build_rec.attempts - 1}"
                    if snap.exists():
                        shutil.rmtree(snap)
                    shutil.copytree(deliverable_dir, snap)
                self._write_code_files(state, output, fallback=True)
                self._save_perceived_spec(state, output)
                artifact = self._save_artifact(state, stage, "05-build-log.md", output)
            elif stage == "qa":
                self._write_code_files(state, output)
                self._audit_metamorphic(state, output)
                artifact = self._save_artifact(
                    state, stage, ARTIFACT_NAMES.get(stage, f"{stage}.md"), output
                )
            elif stage == "delivery":
                self._write_delivery_readme(state, output)
                artifact = ARTIFACT_NAMES[stage]
                self._run_product_fit(state)
                self._run_docstring_audit(state)
                self._run_a11y_audit(state)
                self._run_suggestions(state)
            else:
                artifact = self._save_artifact(
                    state, stage, ARTIFACT_NAMES.get(stage, f"{stage}.md"), output
                )

            if stage == "design" and state.stack_frontend:
                contract = extract_contract(output)
                if contract:
                    self._save_artifact(state, stage, "04b-api-contract.md", contract)
                    self._activity(state, "عقد الـ API اتكتب: 04b-api-contract.md")
                else:
                    self._activity(
                        state,
                        "المعماري ما كتبش عقد API - الفريق التاني هيشتغل من خريطة الكود",
                    )
            verdict = strip_verdict(output)
            rec = state.stages[stage]
            rec.status = "done"
            rec.artifact = artifact
            first_line = output.strip().splitlines()[0][:120] if output.strip() else ""
            rec.summary = verdict or first_line
            state.save()
            dur = (
                f"{rec.finished_at - rec.started_at:.0f} ث"
                if rec.started_at and rec.finished_at
                else ""
            )
            self._activity(state, f"خلص: {STAGE_TITLES_AR[stage]} {dur}".strip())

            if stage == "review" and not verdict_passed(verdict, "APPROVED"):
                stuck = self._fix_loop_stuck(build_hashes)
                if stuck:
                    return self._fail_stuck_loop(state, build_hashes, stuck)
                review_round += 1
                if review_round > self.config.max_review_rounds:
                    state.status = "failed"
                    state.save()
                    self._activity(state, "فشلت التشغيلة: المراجعة رفضت بعد أقصى عدد محاولات")
                    self.progress("review did not approve after max rounds; run failed")
                    return state
                self._activity(state, f"المراجعة طلبت تعديلات (جولة {review_round}) - رجوع للمطور")
                self.progress(f"review requested changes (round {review_round}); back to the dev")
                self._reflect(state, "المراجعة", output)
                idx = STAGES.index(("build", "dev"))
                continue
            if stage == "review" and review_round:
                review_round = 0
            if stage == "qa" and self._static_gate_on():
                gate_path = state.dir / "07b-static-gate.md"
                findings = gate_analyze(state.dir / "deliverable")
                errors = gate_errors(findings)
                if findings:
                    gate_path.write_text(gate_format(findings), encoding="utf-8")
                    self._activity(
                        state,
                        f"البوابة الساكنة: {len(errors)} أخطاء و "
                        f"{len(findings) - len(errors)} تحذيرات (تحليل بدون تنفيذ)",
                    )
                else:
                    if gate_path.exists():
                        gate_path.unlink()
                    self._activity(state, "البوابة الساكنة سليمة (تحليل بدون تنفيذ) ✅")
                if errors:
                    stuck = self._fix_loop_stuck(build_hashes)
                    if stuck:
                        return self._fail_stuck_loop(state, build_hashes, stuck)
                    fix_round += 1
                    if fix_round > MAX_FIX_ROUNDS:
                        state.status = "failed"
                        state.save()
                        self._activity(
                            state,
                            "فشلت التشغيلة: أخطاء البوابة الساكنة لسه موجودة "
                            "بعد أقصى عدد محاولات إصلاح",
                        )
                        self.progress(
                            "static gate errors remain after max fix rounds; "
                            "run failed"
                        )
                        return state
                    self._activity(
                        state,
                        f"البوابة الساكنة لقت أخطاء في واجهات الكود "
                        f"(جولة إصلاح {fix_round}) - رجوع للمطور",
                    )
                    self.progress(
                        f"static analysis found interface errors (fix round "
                        f"{fix_round}); back to the dev"
                    )
                    self._reflect(state, "البوابة الساكنة", gate_format(findings))
                    idx = STAGES.index(("build", "dev"))
                    continue
            if stage == "qa" and self._security_audit_on():
                self._run_security_audit(state)
            if stage == "qa":
                outcome, log = self._maybe_run_tests(state)
                log_file = state.dir / "08-test-results.txt"
                with log_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n===== test run after build attempt {state.stages['build'].attempts} =====\n")
                    fh.write(log)
                    fh.write("\n")
                if outcome == "failed":
                    stuck = self._fix_loop_stuck(build_hashes)
                    if stuck:
                        return self._fail_stuck_loop(state, build_hashes, stuck)
                    fix_round += 1
                    if fix_round > MAX_FIX_ROUNDS:
                        state.status = "failed"
                        state.save()
                        self._activity(state, "فشلت التشغيلة: الاختبارات لسه فاشلة بعد أقصى عدد محاولات إصلاح")
                        self.progress("automated tests still failing after max fix rounds; run failed")
                        return state
                    self._activity(state, f"الاختبارات فشلت (جولة إصلاح {fix_round}) - رجوع للمطور")
                    self.progress(
                        f"automated tests failed (fix round {fix_round}); back to the dev"
                    )
                    self._reflect(state, "الاختبارات الآلية", log[-2000:])
                    idx = STAGES.index(("build", "dev"))
                    continue
                if outcome == "passed":
                    self._activity(state, "الاختبارات الآلية نجحت ✅")
                    self.progress("automated tests green")
                else:
                    self._activity(state, "الاختبارات الآلية متخطاة (مقفولة افتراضياً) - رأي الـ QA استشاري")
                    self.progress("automated tests skipped; the QA verdict is advisory only")
            idx += 1

        state.status = "done"
        state.save()
        self._activity(state, "التشغيلة خلصت بنجاح 🎉")
        if self._memory_cards_on():
            self._write_memory_card(state)
        self.progress(f"done -> {state.dir / 'deliverable'}")
        return state

    def _validate_and_retry(
        self,
        state: RunState,
        stage: str,
        role_key: str,
        output: str,
        model: str,
        messages: List[Message],
        temperature: float,
        on_chunk,
        rec: StageRecord,
        competition: bool,
    ):
        """Reflexion loop: validate, feed failures back, retry (bounded).

        A competition already has its own quality mechanism (the judge), so
        it is validated and recorded but never re-run - re-running N full
        builds on a wording issue would multiply cost for no quality gain.
        """
        from .llm import LLMError

        retries_left = 0 if competition else self._validate_retries()
        # M133: keep the best attempt. A repair that errors out, or comes back
        # worse (more failures), must not replace output that was usable.
        best = None  # (n_failures, output, model, failures)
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
                note = "ملاحظات تحقق مسجلة بدون إعادة" if competition else "المحاولات التصحيحية خلصت"
                self._activity(state, f"تحقق المخرجات: {note} - {reasons}")
                state.save()
                return output, model
            rec.validation_retries += 1
            retries_left -= 1
            self._activity(
                state,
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
                        state, retry_messages, model, temperature
                    )
                else:
                    output, model = self._chat_with_fallback(
                        state, role_key, model, retry_messages, temperature,
                        on_chunk=on_chunk,
                    )
            except LLMError as exc:
                _n, output, model, failures = best
                rec.validation_failures = failures
                self._activity(
                    state,
                    f"المحاولة التصحيحية وقعت ({str(exc)[:80]}) - كمّلت بأحسن مخرج متاح",
                )
                state.save()
                return output, model
            rec.model = model

    def _next_stage_index(self, state: RunState) -> int:
        for i, (stage, _) in enumerate(STAGES):
            if state.stages.get(stage) is None or state.stages[stage].status != "done":
                return i
        return len(STAGES)

    def _chat_with_fallback(
        self,
        state: RunState,
        role_key: str,
        model: str,
        messages: List[Message],
        temperature: float,
        on_chunk=None,
        response_format=None,
    ):
        """chat() over the role's model chain: primary, then each fallback.

        Returns (output, model_used). Raises the last LLMError when every
        model in the chain fails.
        """
        from .llm import LLMError

        chain = [model] + [
            m for m in self.config.fallbacks_for(role_key) if m != model
        ]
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
                        state,
                        f"الموديل الأساسي ({model}) فشل — كمّلت بـ {candidate}",
                    )
                return out, candidate
            except LLMError as exc:
                last_exc = exc
                if candidate != chain[-1]:
                    self._activity(
                        state,
                        f"الموديل {candidate} فشل ({str(exc)[:80]}) — بجرب البديل",
                    )
        raise last_exc

    def _review_cove_on(self) -> bool:
        # Chain-of-verification review (M54). Costs 4 reviewer calls instead
        # of 1 per review round; pipeline.review_verification: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("review_verification", True)
        )

    def _run_cove_review(
        self,
        state: RunState,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Draft review -> factual verification questions -> answers grounded
        strictly in the code -> revised final review (Chain-of-Verification,
        Dhuliawala et al., arXiv:2309.11495 - M54). Stops the reviewer from
        approving (or rejecting) on claims the code does not support; the
        Q&A trail is kept in 06a-review-verification.md."""
        system = base_messages[0]["content"]
        context = base_messages[1]["content"]
        extra = [m for m in base_messages[2:]]

        self._activity(
            state, "المراجعة بتتحقق من ادعاءاتها قبل الحكم (chain-of-verification)"
        )
        # 1. draft review (the normal review call)
        draft, model = self._chat_with_fallback(
            state, "reviewer", model, base_messages, temperature
        )
        # 2. plan verification questions about the draft's factual claims
        plan_messages: List[Message] = [
            {"role": "system", "content": system},
            {"role": "user", "content": context},
            *extra,
            {"role": "assistant", "content": draft},
            {
                "role": "user",
                "content": (
                    "VERIFICATION PLANNING. List 2-4 factual claims your "
                    "review above makes about the code (imports, missing "
                    "files, test coverage, contract mismatches). Write one "
                    "yes/no verification question per claim, each line "
                    "starting with 'Q: '. No answers yet."
                ),
            },
        ]
        plan, model = self._chat_with_fallback(
            state, "reviewer", model, plan_messages, temperature
        )
        # 3. answer independently, strictly from the code (factored step:
        # the reviewer role sees the deliverable listing in context already)
        answer_messages: List[Message] = [
            {
                "role": "system",
                "content": system
                + " You are now a fact-checker. Answer each verification "
                "question independently and strictly from the code shown - "
                "never trust the review's own wording.",
            },
            {"role": "user", "content": context},
            {
                "role": "user",
                "content": (
                    "Answer each question below strictly from the code above. "
                    "For each: restate the question, answer YES or NO, and "
                    "cite the exact file and line evidence:\n" + plan
                ),
            },
        ]
        answers, model = self._chat_with_fallback(
            state, "reviewer", model, answer_messages, temperature
        )
        # 4. revised final review, verdict included
        revise_messages: List[Message] = [
            {"role": "system", "content": system},
            {"role": "user", "content": context},
            *extra,
            {"role": "assistant", "content": draft},
            {
                "role": "user",
                "content": (
                    "VERIFICATION RESULTS:\n" + answers[:4000] + "\n\n"
                    "Write your FINAL corrected review: drop any claim the "
                    "verification disproved, keep what survived, add anything "
                    "the verification exposed. End with the usual verdict "
                    "line."
                ),
            },
        ]
        votes = self._verdict_votes()
        if votes > 1:
            final, model = self._vote_verdict(state, revise_messages, model, votes)
        else:
            final, model = self._chat_with_fallback(
                state,
                "reviewer",
                model,
                revise_messages + [self.GUIDED_SUFFIX],
                temperature,
                response_format=self.VERDICT_SCHEMA,
            )
            verdict, feedback = parse_guided_verdict(final)
            if verdict:
                final = feedback + "\n\nVerdict: " + verdict
        trail = (
            "# Review verification trail (CoVe, arXiv:2309.11495)\n\n"
            "## Draft review\n" + draft + "\n\n"
            "## Verification questions\n" + plan + "\n\n"
            "## Answers from the code\n" + answers
        )
        self._save_artifact(
            state, "review", "06a-review-verification.md", trail
        )
        return final, model

    def _memory_cards_on(self) -> bool:
        # Distilled cross-run memory cards (M58). Costs 1 reporter call per
        # completed run; pipeline.memory_cards: false opts out.
        return bool(self.config.raw.get("pipeline", {}).get("memory_cards", True))

    def _write_memory_card(self, state: RunState) -> None:
        """Distill the finished run into a structured memory card that
        future runs retrieve instead of raw log fragments (GraphRAG-style
        global summarization, Edge et al., arXiv:2404.16130 - M58). A failed
        card call never breaks a finished run."""
        role = ROLE_BY_KEY["reporter"]
        digest_parts = [f"CLIENT IDEA:\n{state.idea}"]
        if state.stack:
            digest_parts.append(f"STACK: {state.stack}")
        for stage in ("product", "design", "review", "report"):
            text = _artifact_text(state, stage)
            if text:
                digest_parts.append(f"{stage.upper()}:\n{text[:1800]}")
        messages: List[Message] = [
            {"role": "system", "content": role.system_prompt},
            {"role": "user", "content": "\n\n".join(digest_parts)},
            {
                "role": "user",
                "content": (
                    "Write the MEMORY CARD for this completed run - a dense "
                    "summary a future team retrieves before starting similar "
                    "work. Exactly this shape:\n"
                    "IDEA: one line\n"
                    "STACK: one line\n"
                    "KEY DECISIONS: 3-5 bullets\n"
                    "WHAT FAILED: bullets, or 'nothing'\n"
                    "OUTCOME: one line\n"
                    "Be specific: real technology names, real mistakes."
                ),
            },
        ]
        try:
            card, _ = self._chat_with_fallback(
                state,
                "reporter",
                self.config.model_for("reporter"),
                messages,
                self.config.temperature_for("reporter"),
            )
        except LLMError:
            self._activity(
                state,
                "بطاقة الذاكرة: النداء فشل - اتخطّيت من غير تأثير على التشغيلة",
            )
            return
        (state.dir / "09-memory-card.md").write_text(
            "# Memory card (GraphRAG-style distillation, arXiv:2404.16130)\n\n"
            + card,
            encoding="utf-8",
        )
        self._activity(
            state,
            "بطاقة ذاكرة التشغيلة اتكتبت (memory card) - التشغيلات الجاية هتسترجعها",
        )

    def _verdict_votes(self) -> int:
        # Self-consistency voting on the gating review verdict (M57). Odd
        # count 1..5, default 3; pipeline.verdict_votes: 1 restores the
        # single revise call. Applies to the CoVe revise step (the default
        # gating verdict); the CoVe-off path stays a single review call.
        raw = self.config.raw.get("pipeline", {}).get("verdict_votes", 3)
        try:
            votes = int(raw)
        except (TypeError, ValueError):
            return 3
        votes = max(1, min(votes, 5))
        if votes > 1 and votes % 2 == 0:
            votes -= 1
        return votes

    # Self-consistency needs DIVERSE samples (Wang et al., arXiv:2203.11171),
    # so the verdict vote samples at a higher temperature than the
    # reviewer's usual careful setting.
    VOTE_TEMPERATURE = 0.7

    # Constrained/guided decoding on the gating verdict (Outlines, Willard
    # & Louf, arXiv:2307.09702 - M62): the model server enforces this JSON
    # schema at decoding time, so a small model can no longer lose the
    # verdict to formatting (an unparseable sample used to be dropped, and
    # a fully unparseable round cost a whole build+review retry). Servers
    # too old for response_format fall back to prose and the classic
    # parser, so nothing breaks on older Ollama.
    VERDICT_SCHEMA: Dict[str, object] = {
        "type": "json_schema",
        "json_schema": {
            "name": "review_verdict",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "verdict": {
                        "type": "string",
                        "enum": ["APPROVED", "CHANGES REQUESTED"],
                    },
                    "feedback": {"type": "string"},
                },
                "required": ["verdict", "feedback"],
                "additionalProperties": False,
            },
        },
    }

    GUIDED_SUFFIX: Message = {
        "role": "user",
        "content": (
            "GUIDED VERDICT. Reply ONLY as one JSON object, no prose around "
            'it: {"verdict": "APPROVED" or "CHANGES REQUESTED", "feedback": '
            '"your full corrected review"}.'
        ),
    }

    # Guided self-critique (M77): the Self-Refine loop stops when the
    # feedback is empty (Madaan et al., arXiv:2303.17651) - a critique that
    # finds no problems must not trigger a pointless rewrite. The schema
    # lets a small model SAY "nothing found" reliably; older servers fall
    # back to prose and the classic always-rewrite behavior.
    CRITIQUE_SCHEMA: Dict[str, object] = {
        "type": "json_schema",
        "json_schema": {
            "name": "self_critique",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {
                    "problems_found": {"type": "boolean"},
                    "critique": {"type": "string"},
                },
                "required": ["problems_found", "critique"],
                "additionalProperties": False,
            },
        },
    }

    CRITIQUE_SUFFIX = (
        " Reply ONLY as one JSON object, no prose around it: "
        '{"problems_found": true or false, "critique": "your critique, '
        'empty when nothing is wrong"}.'
    )

    def _vote_verdict(
        self,
        state: RunState,
        revise_messages: List[Message],
        model: str,
        votes: int,
    ):
        """Sample the final corrected review N times and let the MAJORITY
        verdict gate the build (self-consistency, Wang et al.,
        arXiv:2203.11171 - M57). One noisy sample can no longer flip a run
        from approve to reject; the tally and every sample are kept in
        06b-verdict-votes.md. Sampling stops early once the remaining
        votes cannot change the majority (ESC, Li et al.,
        arXiv:2401.10480 - M74): exact same winner, fewer calls."""
        def norm(text: str) -> str:
            verdict = strip_verdict(text).upper()
            if verdict.startswith("APPROVED"):
                return "APPROVED"
            if verdict.startswith("CHANGES REQUESTED"):
                return "CHANGES REQUESTED"
            return ""

        guided = revise_messages + [self.GUIDED_SUFFIX]
        samples: List[str] = []
        schema_hits = 0
        taken = 0
        for i in range(votes):
            text, model = self._chat_with_fallback(
                state,
                "reviewer",
                model,
                guided,
                self.VOTE_TEMPERATURE,
                response_format=self.VERDICT_SCHEMA,
            )
            taken += 1
            verdict, feedback = parse_guided_verdict(text)
            if verdict:
                schema_hits += 1
                # Rebuild a full review: feedback + a verdict line that is
                # always exactly one of the two gated values, so the
                # downstream gate can never lose it to formatting.
                samples.append(feedback + "\n\nVerdict: " + verdict)
            else:
                samples.append(text)  # prose: the classic parser below decides
            # Early-stopping self-consistency (ESC, Li et al.,
            # arXiv:2401.10480 - M74): once the unsampled votes cannot
            # flip the majority, the winner is already decided - skip
            # them. Exact same outcome, fewer calls: with the default 3
            # votes, two agreeing samples save the third call, which on
            # a small local model is the difference the round feels.
            rest = votes - i - 1
            if rest:
                ranked = Counter(
                    v for v in (norm(s) for s in samples) if v
                ).most_common(2)
                if ranked:
                    lead = ranked[0][1]
                    second = ranked[1][1] if len(ranked) > 1 else 0
                    if lead - second > rest:
                        break

        tally = Counter(v for v in (norm(s) for s in samples) if v)
        if tally:
            winner = tally.most_common(1)[0][0]
            final = next(s for s in samples if norm(s) == winner)
        else:
            final = samples[0]  # nothing parseable; validation retry decides
        esc_note = (
            f"Early-stopping (ESC, arXiv:2401.10480): stopped after {taken} "
            f"of {votes} samples - the rest could not change the majority.\n\n"
            if taken < votes
            else ""
        )
        doc = (
            "# Verdict self-consistency vote (Wang et al., arXiv:2203.11171)\n\n"
            + esc_note
            + f"Guided decoding (Outlines, arXiv:2307.09702): {schema_hits}/{taken} "
            "samples schema-valid.\n\n"
            f"Votes: {taken} of {votes} -> "
            + (", ".join(f"{k}: {n}" for k, n in tally.most_common()) or "none parseable")
            + "\n\n"
            + "\n\n".join(
                f"## Sample {i + 1} (verdict: {norm(s) or 'unparseable'})\n" + s
                for i, s in enumerate(samples)
            )
        )
        self._save_artifact(state, "review", "06b-verdict-votes.md", doc)
        self._activity(
            state,
            "تصويت الحكم: "
            + str(taken)
            + (f" من {votes}" if taken < votes else "")
            + " عينات - الأغلبية "
            + (tally.most_common(1)[0][0] if tally else "غير مقروء")
            + " (self-consistency)"
            + (" - إيقاف مبكر (ESC)" if taken < votes else ""),
        )
        return final, model

    def _design_debate_on(self) -> bool:
        # Two-architect design debate (M52). Costs 5 architect calls instead
        # of 1 per run; set pipeline.design_debate: false on tight machines.
        return bool(self.config.raw.get("pipeline", {}).get("design_debate", True))

    def _run_design_debate(
        self,
        state: RunState,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Two independent architects design, see each other's proposal and
        update, then a lead merges the strongest decisions (multi-agent
        debate, Du et al., arXiv:2305.14325 - M52). The debate transcript is
        preserved as 04a-design-debate.md; the merged design is the stage
        output, so everything downstream (contract extraction, build) works
        unchanged."""
        context = base_messages[1]["content"]
        extra = [m for m in base_messages[2:]]
        system = base_messages[0]["content"]

        used_model = [model]

        def propose(variant: str) -> str:
            msgs: List[Message] = [
                {
                    "role": "system",
                    "content": system
                    + (
                        f" You are architect {variant} of TWO independent "
                        "architects designing the same system. Propose your "
                        "BEST design on your own; another architect reviews "
                        "it next."
                    ),
                },
                {"role": "user", "content": context},
                *extra,
            ]
            text, used_model[0] = self._chat_with_fallback(
                state, "architect", model, msgs, temperature
            )
            return text

        def update(own: str, other: str) -> str:
            msgs = [
                {"role": "system", "content": system},
                {"role": "user", "content": context},
                *extra,
                {"role": "assistant", "content": own},
                {
                    "role": "user",
                    "content": (
                        "EXCHANGE ROUND. The OTHER architect proposed this "
                        "design:\n\n"
                        + other[:6000]
                        + "\n\nCritique their design honestly, then present "
                        "your UPDATED complete design: adopt their stronger "
                        "ideas, defend your better ones. Reply with the full "
                        "updated design only."
                    ),
                },
            ]
            text, used_model[0] = self._chat_with_fallback(
                state, "architect", model, msgs, temperature
            )
            return text

        self._activity(
            state, "نقاش التصميم: معماريان مستقلان بيصمّموا وبيتناقشوا"
        )
        self.progress("design debate: 2 proposals, 1 exchange round, merge")
        prop_a = propose("A")
        prop_b = propose("B")
        if self._designs_agree(prop_a, prop_b):
            debate_doc = (
                "# Design debate (Du et al., arXiv:2305.14325)\n\n"
                "## Proposal A (initial)\n" + prop_a + "\n\n"
                "## Proposal B (initial)\n" + prop_b + "\n\n"
                "## Consensus reached at proposal stage (ReConcile, "
                "arXiv:2309.13007)\n"
                "Both architects independently proposed the same decisions "
                "(matching contract and interfaces, near-identical prose), "
                "so the exchange round and the merge call were skipped."
            )
            self._save_artifact(
                state, "design", "04a-design-debate.md", debate_doc
            )
            self._activity(
                state,
                "نقاش التصميم: المعماريان اتفقوا من أول تصميمين - "
                "جولة التبادل والدمج اتخطّوا (ReConcile)",
            )
            return prop_a, used_model[0]
        upd_a = update(prop_a, prop_b)
        upd_b = update(prop_b, prop_a)
        if self._designs_agree(upd_a, upd_b):
            debate_doc = (
                "# Design debate (Du et al., arXiv:2305.14325)\n\n"
                "## Proposal A (initial)\n" + prop_a + "\n\n"
                "## Proposal B (initial)\n" + prop_b + "\n\n"
                "## Architect A after the debate round\n" + upd_a + "\n\n"
                "## Architect B after the debate round\n" + upd_b + "\n\n"
                "## Consensus reached after the exchange round (ReConcile, "
                "arXiv:2309.13007)\n"
                "The debated designs converged on the same decisions "
                "(matching contract and interfaces, near-identical prose), "
                "so the merge call was skipped."
            )
            self._save_artifact(
                state, "design", "04a-design-debate.md", debate_doc
            )
            self._activity(
                state,
                "نقاش التصميم: اتفاق بعد جولة التبادل - "
                "نداء الدمج اتخطّى (ReConcile)",
            )
            return upd_a, used_model[0]
        merge_messages: List[Message] = [
            {
                "role": "system",
                "content": system
                + " You are the LEAD architect merging two debated designs.",
            },
            {"role": "user", "content": context},
            *extra,
            {
                "role": "user",
                "content": (
                    "Two architects debated and produced these two updated "
                    "designs:\n\n===== ARCHITECT A (after debate) =====\n"
                    + upd_a[:6000]
                    + "\n\n===== ARCHITECT B (after debate) =====\n"
                    + upd_b[:6000]
                    + "\n\nWrite the FINAL technical design combining the "
                    "strongest decisions from both. This is the design the "
                    "team will build."
                ),
            },
        ]
        final, model = self._chat_with_fallback(
            state, "architect", model, merge_messages, temperature
        )
        debate_doc = (
            "# Design debate (Du et al., arXiv:2305.14325)\n\n"
            "## Proposal A (initial)\n" + prop_a + "\n\n"
            "## Proposal B (initial)\n" + prop_b + "\n\n"
            "## Architect A after the debate round\n" + upd_a + "\n\n"
            "## Architect B after the debate round\n" + upd_b
        )
        self._save_artifact(state, "design", "04a-design-debate.md", debate_doc)
        self._activity(state, "نقاش التصميم خلص: التصميم النهائي دمج أقوى القرارين")
        return final, model

    # Skeleton-of-thought file expansion (M59): long files degrade when a
    # small model emits the whole project in one shot, so every substantial
    # file gets rewritten in its own focused call. Short files are already
    # complete thoughts and are left as drafted.
    EXPANSION_MIN_LINES = 30
    EXPANSION_MAX_FILES = 6

    def _file_expansion_on(self) -> bool:
        # Costs up to EXPANSION_MAX_FILES extra dev calls per build attempt;
        # pipeline.file_expansion: false opts out. Skipped for dev teams
        # (members already write one file each) and during competition.
        return bool(
            self.config.raw.get("pipeline", {}).get("file_expansion", True)
        )

    def _traceability_on(self) -> bool:
        # Requirements traceability gate (ReqToCode, arXiv:2603.13999 -
        # M66): zero calls when every backlog item is traced in the design,
        # one targeted revision call when drift is found.
        # pipeline.traceability: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("traceability", True)
        )

    TRACE_FILE = "04c-traceability.md"

    @staticmethod
    def _backlog_ids(sprint_text: str) -> List[str]:
        """Tagged backlog ids ('#1', '#2', ...) in first-appearance order.

        The scrum master tags each story with a stable id; tags are
        language-neutral and never collide with numbered report sections,
        so the gate works on Arabic and English plans alike."""
        ids: List[str] = []
        for n in re.findall(r"#(\d+)", sprint_text):
            tag = "#" + n
            if tag not in ids:
                ids.append(tag)
        return ids

    def _run_traceability_gate(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Verify the design traces every numbered backlog item, and revise
        it locally when it does not (requirements traceability embedded at
        generation time, ReqToCode, arXiv:2603.13999 - M66). Item numbers
        are language-neutral, so the check works on Arabic and English
        plans alike, and it is fully local: zero model calls when coverage
        is complete. Drift caught here costs one revision; drift caught
        after the build costs a whole build+review round. A run is never
        blocked: whatever stays missing is recorded in 04c and the run
        goes on."""
        sprint = _artifact_text(state, "sprint")
        ids = self._backlog_ids(sprint)
        if not ids:
            return output, model
        cited = {"#" + n for n in re.findall(r"#(\d+)", output)}
        missing = [i for i in ids if i not in cited]
        revised = False
        if missing:
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "TRACEABILITY CHECK FAILED (requirements "
                        "traceability). Your design does not trace backlog "
                        "items " + ", ".join(missing) + " to any file or "
                        "interface. Extend the design so every backlog item "
                        "is delivered, and end with a TRACEABILITY section "
                        "mapping every #n item to the file or interface "
                        "that implements it. Keep everything else as is."
                    ),
                },
            ]
            self._activity(
                state,
                "بوابة التتبع: التصميم مش بيغطي "
                + ", ".join(missing)
                + " - المعماري بيراجع",
            )
            text, model = self._chat_with_fallback(
                state, "architect", model, rev_msgs, temperature
            )
            if text.strip():
                output = text
                revised = True
                cited = {"#" + n for n in re.findall(r"#(\d+)", output)}
                missing = [i for i in ids if i not in cited]
        lines = [
            "# Requirements traceability (ReqToCode, arXiv:2603.13999)",
            "",
        ]
        for i in ids:
            lines.append(f"- {i}: {'covered' if i in cited else 'MISSING'}")
        lines += ["", "Design revised by the gate: " + ("yes" if revised else "no")]
        self._save_artifact(state, "design", self.TRACE_FILE, "\n".join(lines))
        if missing:
            self._activity(
                state,
                "بوابة التتبع: لسه ناقص " + ", ".join(missing)
                + " بعد المراجعة - مسجل في 04c ومكملين",
            )
        elif revised:
            self._activity(state, "بوابة التتبع: التصميم بيغطي كل العناصر بعد المراجعة")
        else:
            self._activity(state, "بوابة التتبع: كل عناصر الباك لوج متغطية")
        return output, model

    BUILD_TRACE_FILE = "05h-build-traceability.md"

    @staticmethod
    def _build_trace_ids(build_text: str) -> List[str]:
        """Backlog ids cited in the build's BUILD TRACEABILITY section,
        in first-appearance order.

        Only ids inside the section count: a stray '#3' in a code
        comment must not fake coverage. An empty list (section absent)
        is treated as drift and earns one targeted revision."""
        marker = re.search(r"BUILD TRACEABILITY", build_text, re.IGNORECASE)
        if not marker:
            return []
        ids: List[str] = []
        for n in re.findall(r"#(\d+)", build_text[marker.end():]):
            tag = "#" + n
            if tag not in ids:
                ids.append(tag)
        return ids

    def _run_build_traceability_gate(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Verify the build traces every backlog item to a file, and
        repair it locally when it does not (self-reflective consistency
        verification over requirement-to-code links, in the spirit of
        R2Code's SRCV, arXiv:2604.22432 - M67; extends the design-time
        gate of ReqToCode, arXiv:2603.13999 - M66). The design gate
        proves the plan covers the backlog; this one proves the code
        does, which is where a small model drops a story most. Fully
        local: zero model calls when every item is traced, one targeted
        revision when drift is found. A run is never blocked: whatever
        stays missing is recorded in 05h-build-traceability.md."""
        sprint = _artifact_text(state, "sprint")
        ids = self._backlog_ids(sprint)
        if not ids:
            return output, model
        cited = set(self._build_trace_ids(output))
        missing = [i for i in ids if i not in cited]
        revised = False
        if missing:
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "BUILD TRACEABILITY GATE FAILED "
                        "(requirements-to-code traceability). Your build "
                        "does not trace backlog items "
                        + ", ".join(missing)
                        + " to any file. Implement the missing items (if "
                        "one is already implemented, trace it in the "
                        "map), re-emit ALL files in full, and end with a "
                        "BUILD TRACEABILITY section mapping every file "
                        "to the #n backlog items it implements."
                    ),
                },
            ]
            self._activity(
                state,
                "بوابة تتبع البناء: الكود مش بيغطي "
                + ", ".join(missing)
                + " - المطور بيراجع",
            )
            text, model = self._chat_with_fallback(
                state, "dev", model, rev_msgs, temperature
            )
            if text.strip():
                output = text
                revised = True
                cited = set(self._build_trace_ids(output))
                missing = [i for i in ids if i not in cited]
        lines = [
            "# Requirements-to-code traceability (R2Code, arXiv:2604.22432)",
            "",
        ]
        for i in ids:
            lines.append(f"- {i}: {'covered' if i in cited else 'MISSING'}")
        lines += [
            "",
            "Build revised by the gate: " + ("yes" if revised else "no"),
        ]
        self._save_artifact(
            state, "build", self.BUILD_TRACE_FILE, "\n".join(lines)
        )
        if missing:
            self._activity(
                state,
                "بوابة تتبع البناء: لسه ناقص "
                + ", ".join(missing)
                + " بعد المراجعة - مسجل في 05h ومكملين",
            )
        elif revised:
            self._activity(
                state,
                "بوابة تتبع البناء: الكود بيغطي كل العناصر بعد المراجعة",
            )
        else:
            self._activity(
                state, "بوابة تتبع البناء: كل عناصر الباك لوج متنفذة"
            )
        return output, model

    DEP_CHECK_FILE = "05i-dependency-check.md"

    # import-name -> package-name aliases, so a design naming the package
    # still clears the import (package-hallucination gate, M68).
    _DEP_ALIASES = {
        "yaml": "pyyaml",
        "pil": "pillow",
        "cv2": "opencv-python",
        "sklearn": "scikit-learn",
        "bs4": "beautifulsoup4",
        "crypto": "pycryptodome",
        "dotenv": "python-dotenv",
        "jose": "python-jose",
        "docx": "python-docx",
    }
    _NODE_BUILTINS = {
        "assert", "buffer", "child_process", "cluster", "console",
        "crypto", "dgram", "dns", "events", "fs", "http", "http2",
        "https", "module", "net", "os", "path", "perf_hooks", "process",
        "querystring", "readline", "repl", "stream", "string_decoder",
        "timers", "tls", "tty", "url", "util", "v8", "vm", "zlib",
    }
    _JS_IMPORT_RE = re.compile(
        r"(?:import(?:\s+[^'\"]+?\s+from)?|require\()\s*['\"]([^'\"]+)['\"]"
    )

    @staticmethod
    def _third_party_imports(
        path: str, content: str, local_stems: Set[str]
    ) -> Set[str]:
        """Third-party packages one deliverable file imports (M68).

        Python: top-level module of absolute imports, minus stdlib and
        sibling modules. JS/TS: the package of bare import/require
        specifiers, minus node builtins and relative paths. Any other
        language returns empty: the gate only judges what it can parse
        with near-zero false positives."""
        deps: Set[str] = set()
        if path.endswith(".py"):
            try:
                tree = ast.parse(content)
            except SyntaxError:
                return deps  # the static gate owns syntax errors
            except (ValueError, RecursionError):
                return deps  # M160: unparseable, same as a syntax error
            names: Set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names.update(a.name.split(".")[0] for a in node.names)
                elif (
                    isinstance(node, ast.ImportFrom)
                    and node.level == 0
                    and node.module
                ):
                    names.add(node.module.split(".")[0])
            stdlib = sys.stdlib_module_names
            deps = {
                n for n in names if n not in stdlib and n not in local_stems
            }
        elif path.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")):
            for spec in Pipeline._JS_IMPORT_RE.findall(content):
                if spec.startswith("node:"):
                    spec = spec[5:]
                if spec.startswith("."):
                    continue
                first = spec.split("/")[0]
                if first in Pipeline._NODE_BUILTINS:
                    continue
                if spec.startswith("@"):
                    deps.add("/".join(spec.split("/")[:2]))
                else:
                    deps.add(first)
        return deps

    @classmethod
    def _unnamed_dependencies(cls, deps: Set[str], design_text: str) -> Set[str]:
        """Imported packages the design never named (M68)."""
        low = design_text.lower()
        out: Set[str] = set()
        for dep in deps:
            names = {dep.lower()}
            alias = cls._DEP_ALIASES.get(dep.lower())
            if alias:
                names.add(alias)
            if not any(
                re.search(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])", low)
                for n in names
            ):
                out.add(dep)
        return out

    def _dependency_check_on(self) -> bool:
        # Package-hallucination gate (Spracklen et al., "We Have a Package
        # for You!", arXiv:2406.10279 - M68): open-source models
        # hallucinate ~21.7% of package names, so every third-party import
        # must be one the design named (dev rule 5, now enforced).
        # pipeline.dependency_check: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("dependency_check", True)
        )

    def _run_dependency_check(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Verify every third-party import is one the design named, and
        repair locally when it is not (package-hallucination mitigation,
        Spracklen et al., arXiv:2406.10279 - M68). A hallucinated package
        is not just a broken install: an attacker can publish the
        invented name and turn the import into a supply-chain hole, so
        the mitigation is a named-set policy, not a registry lookup. The
        check is fully local (zero model calls when imports conform);
        drift costs one targeted repair. A run is never blocked: whatever
        stays unnamed is recorded in 05i-dependency-check.md."""
        design = _artifact_text(state, "design")
        if not design.strip() or not extract_files(output):
            return output, model

        def scan(text: str):
            parsed = extract_files(text)
            local = {Path(p).stem for p, _ in parsed if p.endswith(".py")}
            by_file: Dict[str, Set[str]] = {}
            for p, body in parsed:
                deps = self._third_party_imports(p, body, local)
                if deps:
                    by_file[p] = deps
            flat: Set[str] = set()
            for deps in by_file.values():
                flat |= deps
            return by_file, self._unnamed_dependencies(flat, design)

        by_file, violations = scan(output)
        repaired = False
        if violations:
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "DEPENDENCY CHECK FAILED (package-hallucination "
                        "guard). These imports were never named in the "
                        "design: "
                        + ", ".join(sorted(violations))
                        + ". Replace them with the dependencies the "
                        "design named or with the standard library, then "
                        "re-emit ALL files in full. If the design truly "
                        "forgot a required dependency, use the standard "
                        "library instead."
                    ),
                },
            ]
            self._activity(
                state,
                "فحص الحزم: استيرادات مش متسمية في التصميم ("
                + ", ".join(sorted(violations))
                + ") - المطور بيصلح",
            )
            text, model = self._chat_with_fallback(
                state, "dev", model, rev_msgs, temperature
            )
            if text.strip() and extract_files(text):
                output = text
                repaired = True
                by_file, violations = scan(output)
        lines = [
            "# Dependency check (package hallucination, arXiv:2406.10279)",
            "",
        ]
        if by_file:
            for p in sorted(by_file):
                lines.append("- " + p + ": " + ", ".join(sorted(by_file[p])))
        else:
            lines.append("- (no third-party imports found)")
        lines += [
            "",
            "Unnamed in the design: "
            + (", ".join(sorted(violations)) if violations else "none"),
            "Build repaired by the gate: " + ("yes" if repaired else "no"),
        ]
        self._save_artifact(
            state, "build", self.DEP_CHECK_FILE, "\n".join(lines)
        )
        if violations:
            self._activity(
                state,
                "فحص الحزم: لسه فيه استيرادات مش متسمية في التصميم"
                " - مسجل في 05i ومكملين",
            )
        elif repaired:
            self._activity(
                state, "فحص الحزم: كل الاستيرادات من التصميم بعد الإصلاح"
            )
        else:
            self._activity(state, "فحص الحزم: كل الاستيرادات مطابقة للتصميم")
        return output, model

    IFACE_FILE = "05j-interface-grounding.md"

    _IFACE_RE = re.compile(
        r"^\s*[-*]\s*`?([A-Za-z_][\w]*)\s*\(", re.MULTILINE
    )

    @staticmethod
    def _design_interfaces(design_text: str) -> List[str]:
        """Interface names the design declares, in first-appearance order
        (M69). Only bullet lines of the form `- name(...)` count: prose
        and endpoint lines (`- GET /path`) never match."""
        names: List[str] = []
        for n in Pipeline._IFACE_RE.findall(design_text):
            if n not in names:
                names.append(n)
        return names

    def _designs_agree(self, a: str, b: str) -> bool:
        """Consensus test for the design debate (M75; ReConcile, Chen et
        al., arXiv:2309.13007). Strict on purpose: the load-bearing
        decisions (the API contract and the declared interfaces) must
        match exactly, and the prose must be near-identical (token
        Jaccard >= _CONSENSUS_JACCARD) before discussion stops."""
        if extract_contract(a) != extract_contract(b):
            return False
        if sorted(self._design_interfaces(a)) != sorted(
            self._design_interfaces(b)
        ):
            return False
        return _token_jaccard(a, b) >= _CONSENSUS_JACCARD

    @staticmethod
    def _undefined_interfaces(names: List[str], build_text: str) -> List[str]:
        """Declared interfaces the build never defines (M69). A def,
        class, function or plain assignment all count as a definition -
        the gate flags missing interfaces, not stylistic choices."""
        missing: List[str] = []
        for n in names:
            pat = re.compile(
                r"(?:def|class|function)\s+" + re.escape(n) + r"\b"
                + r"|\b" + re.escape(n) + r"\s*=\s*[^=]"
            )
            if not pat.search(build_text):
                missing.append(n)
        return missing

    def _interface_grounding_on(self) -> bool:
        # Interface grounding gate (De-Hallucinator, Eghbali & Pradel,
        # arXiv:2401.01701 - M69): ground the build in the project's own
        # API reference - the design's interface list - instead of letting
        # the dev invent variants. pipeline.interface_grounding: false
        # opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("interface_grounding", True)
        )

    def _run_interface_grounding(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Verify the build defines every interface the design declares,
        and repair locally when it does not (iterative grounding in the
        spirit of De-Hallucinator, arXiv:2401.01701 - M69): the design's
        interface list is the project-specific API reference, and the
        check grounds the build in it with at most one repair iteration.
        Drift here is the failure a small model feels most: it renames or
        drops a designed function, and the QA tests - written against the
        design - then test a contract the code does not have. Fully local:
        zero model calls when the interfaces match. A run is never
        blocked: whatever stays undefined is recorded in
        05j-interface-grounding.md."""
        design = _artifact_text(state, "design")
        names = self._design_interfaces(design)
        if not names:
            return output, model
        missing = self._undefined_interfaces(names, output)
        repaired = False
        if missing:
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "INTERFACE GROUNDING FAILED (interface "
                        "hallucination guard). The design declares these "
                        "interfaces but your code does not define them: "
                        + ", ".join(missing)
                        + ". Define them exactly as designed, with the "
                        "same names (if one exists under a different "
                        "name, rename it). Re-emit ALL files in full."
                    ),
                },
            ]
            self._activity(
                state,
                "تأسيس الواجهات: الكود مش بيعرّف "
                + ", ".join(missing)
                + " - المطور بيصلح",
            )
            text, model = self._chat_with_fallback(
                state, "dev", model, rev_msgs, temperature
            )
            if text.strip() and extract_files(text):
                output = text
                repaired = True
                missing = self._undefined_interfaces(names, output)
        lines = [
            "# Interface grounding (De-Hallucinator, arXiv:2401.01701)",
            "",
        ]
        for n in names:
            lines.append(f"- {n}: {'defined' if n not in missing else 'MISSING'}")
        lines += [
            "",
            "Build repaired by the gate: " + ("yes" if repaired else "no"),
        ]
        self._save_artifact(state, "build", self.IFACE_FILE, "\n".join(lines))
        if missing:
            self._activity(
                state,
                "تأسيس الواجهات: لسه ناقص "
                + ", ".join(missing)
                + " بعد الإصلاح - مسجل في 05j ومكملين",
            )
        elif repaired:
            self._activity(
                state, "تأسيس الواجهات: كل الواجهات متعرفة بعد الإصلاح"
            )
        else:
            self._activity(state, "تأسيس الواجهات: الكود مطابق للتصميم")
        return output, model

    QA_TRACE_FILE = "07a-qa-traceability.md"

    @staticmethod
    def _qa_trace_ids(qa_text: str) -> List[str]:
        """Backlog ids cited in the QA's TEST TRACEABILITY section, in
        first-appearance order (M70). Only ids between the section marker
        and the Verdict line count."""
        marker = re.search(r"TEST TRACEABILITY", qa_text, re.IGNORECASE)
        if not marker:
            return []
        section = qa_text[marker.end():]
        verdict = re.search(r"^Verdict:", section, re.MULTILINE)
        if verdict:
            section = section[: verdict.start()]
        ids: List[str] = []
        for n in re.findall(r"#(\d+)", section):
            tag = "#" + n
            if tag not in ids:
                ids.append(tag)
        return ids

    def _run_qa_traceability_gate(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Verify the test suite traces every backlog item, and revise it
        locally when it does not (requirements-based test generation -
        Yang et al. survey, arXiv:2505.02015 - M70). This closes the
        chain M66/M67 started: the design traces the backlog, the code
        traces the backlog, and now the tests - the client-facing
        evidence - trace it too. A story with no test is how a run
        reaches PASS with an unverified requirement. Fully local: zero
        model calls when coverage is complete. A run is never blocked:
        whatever stays untraced is recorded in 07a-qa-traceability.md."""
        sprint = _artifact_text(state, "sprint")
        ids = self._backlog_ids(sprint)
        if not ids:
            return output, model
        cited = set(self._qa_trace_ids(output))
        missing = [i for i in ids if i not in cited]
        revised = False
        if missing:
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "QA TRACEABILITY GATE FAILED (requirements-based "
                        "test coverage). Your tests do not trace backlog "
                        "items "
                        + ", ".join(missing)
                        + ". Add the missing tests (at least one per "
                        "uncovered item), then the criteria assessment, "
                        "then a TEST TRACEABILITY section mapping every "
                        "#n to its test, and keep the final Verdict "
                        "line."
                    ),
                },
            ]
            self._activity(
                state,
                "بوابة تتبع الاختبارات: الاختبارات مش بتغطي "
                + ", ".join(missing)
                + " - الجودة بتراجع",
            )
            text, model = self._chat_with_fallback(
                state, "qa", model, rev_msgs, temperature
            )
            if text.strip():
                output = text
                revised = True
                cited = set(self._qa_trace_ids(output))
                missing = [i for i in ids if i not in cited]
        lines = [
            "# Test traceability (requirements-based test generation, "
            "arXiv:2505.02015)",
            "",
        ]
        for i in ids:
            lines.append(f"- {i}: {'covered' if i in cited else 'MISSING'}")
        lines += [
            "",
            "QA revised by the gate: " + ("yes" if revised else "no"),
        ]
        self._save_artifact(state, "qa", self.QA_TRACE_FILE, "\n".join(lines))
        if missing:
            self._activity(
                state,
                "بوابة تتبع الاختبارات: لسه ناقص "
                + ", ".join(missing)
                + " بعد المراجعة - مسجل في 07a ومكملين",
            )
        elif revised:
            self._activity(
                state,
                "بوابة تتبع الاختبارات: الاختبارات بتغطي كل العناصر بعد المراجعة",
            )
        else:
            self._activity(
                state, "بوابة تتبع الاختبارات: كل عناصر الباك لوج متختبرة"
            )
        return output, model

    README_CHECK_FILE = "08a-readme-check.md"

    _README_CODE_RE = re.compile(
        r"```[^\n]*\n(.*?)```|`([^`\n]+)`", re.DOTALL
    )
    _README_PATH_RE = re.compile(
        r"(?<![\w./-])([\w][\w./-]*\.(?:py|txt|md|js|jsx|ts|tsx|json|"
        r"toml|cfg|ini|html|css|sh|yml|yaml))(?![\w/-])"
    )

    @staticmethod
    def _readme_references(readme_text: str) -> List[str]:
        """File paths referenced in the README's commands, in
        first-appearance order (M71). Only fenced code blocks and inline
        `code` spans are scanned - prose never counts - and URLs and
        absolute paths are skipped."""
        refs: List[str] = []
        for m in Pipeline._README_CODE_RE.finditer(readme_text):
            span = m.group(1) if m.group(1) is not None else m.group(2)
            for tok in Pipeline._README_PATH_RE.findall(span):
                if "://" in tok or tok.startswith("/"):
                    continue
                if tok.startswith("./"):
                    tok = tok[2:]
                if tok not in refs:
                    refs.append(tok)
        return refs

    @staticmethod
    def _deliverable_paths(state: RunState) -> Set[str]:
        """Relative paths and basenames of every file in the
        deliverable (M71)."""
        paths: Set[str] = set()
        deliv = state.dir / "deliverable"
        if deliv.exists():
            for p in deliv.rglob("*"):
                if p.is_file() and not any(
                    part in _SKIP_DIRS for part in p.parts
                ):
                    paths.add(p.relative_to(deliv).as_posix())
                    paths.add(p.name)
        return paths

    @staticmethod
    def _build_fingerprint(output: str) -> str:
        """Content hash of the files a build emitted (M73). Prose
        around the code fences is ignored, so a reworded but
        code-identical build counts as identical."""
        files = sorted(
            (path, hashlib.sha256(text.encode("utf-8")).hexdigest())
            for path, text in extract_files(output)
        )
        if not files:
            return hashlib.sha256(output.encode("utf-8")).hexdigest()
        return hashlib.sha256(repr(files).encode("utf-8")).hexdigest()

    @staticmethod
    def _fix_loop_stuck(build_hashes: List[str]) -> Optional[str]:
        """Pseudo-bug-fixing detection ("If It's Not Buggy, Don't Fix
        It", Wang-Lin et al., arXiv:2609.10123 - M73): in iterative
        fix loops LLMs keep "repairing" code that needs no repair and
        settle into cycles where the same change is added and removed
        ad infinitum. Two identical consecutive builds means the loop
        is stuck; a build equal to the one two rounds ago means it is
        oscillating. Either way the remaining rounds cannot converge,
        so the run stops early instead of burning to the round cap.
        Returns "identical" / "oscillating" or None."""
        if len(build_hashes) >= 2 and build_hashes[-1] == build_hashes[-2]:
            return "identical"
        if len(build_hashes) >= 3 and build_hashes[-1] == build_hashes[-3]:
            return "oscillating"
        return None

    def _fail_stuck_loop(
        self, state: RunState, build_hashes: List[str], stuck: str
    ) -> RunState:
        """Fail a run whose rejected build repeats an earlier one
        (M73). Checked only on a rejection, never on an approval path:
        the verdict is never weakened - the loop was already failing,
        it just fails now with the reason named instead of at the
        round cap."""
        state.status = "failed"
        state.save()
        reason_ar = (
            "المطور بيعيد نفس الكود حرفياً"
            if stuck == "identical"
            else "المطور بيرجع لكود كتبه قبل كده"
        )
        self._activity(
            state,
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
            state,
            "build",
            "05l-fix-loop.md",
            "# Fix-loop stabilizer (arXiv:2609.10123)\n\n"
            f"Stopped: {stuck}\n"
            f"Builds observed: {len(build_hashes)}\n"
            f"Fingerprints: {', '.join(short)}\n\n"
            "حلقة الإصلاح وقفت بدري: "
            + reason_ar
            + ". الجولات الباقية كانت هتكرر نفس النتيجة، "
            "والتشغيلة فشلت بصراحة بدل ما تحرق وقت.",
        )
        return state

    def _readme_check_on(self) -> bool:
        # README-bug gate (READU, Baek et al., arXiv:2607.15780 - M71):
        # instructions referencing files the deliverable does not have
        # are README bugs the client hits first. pipeline.readme_check:
        # false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("readme_check", True)
        )

    def _run_readme_check(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Verify every file the README's commands reference exists in
        the deliverable, and repair locally when one does not (the
        internal consistency checker of READU, arXiv:2607.15780 - M71).
        The README is the first thing the client runs; a small model
        happily writes `python main.py` when the entry point is app.py.
        Fully local: zero model calls when every reference resolves. A
        run is never blocked: whatever stays broken is recorded in
        08a-readme-check.md."""
        refs = self._readme_references(output)
        if not refs:
            return output, model

        def known_paths(text: str) -> Set[str]:
            known = self._deliverable_paths(state)
            for p, _ in extract_files(text):
                known.add(p)
                known.add(Path(p).name)
            return known

        missing = [r for r in refs if r not in known_paths(output)]
        repaired = False
        if missing:
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "README CHECK FAILED (documentation "
                        "consistency). These files are referenced in "
                        "your instructions but do not exist in the "
                        "deliverable: "
                        + ", ".join(missing)
                        + ". Point the instructions at the real files "
                        "(exact paths), add any missing packaging file "
                        "(like requirements.txt), or drop the stale "
                        "reference. Re-emit ALL packaging files in "
                        "full."
                    ),
                },
            ]
            self._activity(
                state,
                "فحص التعليمات: ملفات مش موجودة في التسليم ("
                + ", ".join(missing)
                + ") - التسليم بيصلح",
            )
            text, model = self._chat_with_fallback(
                state, "devops", model, rev_msgs, temperature
            )
            if text.strip() and extract_files(text):
                output = text
                repaired = True
                known = known_paths(output)
                missing = [
                    r for r in self._readme_references(output)
                    if r not in known
                ]
        lines = [
            "# README check (READU, arXiv:2607.15780)",
            "",
        ]
        for r in refs:
            lines.append(
                f"- {r}: {'exists' if r not in missing else 'MISSING'}"
            )
        lines += [
            "",
            "README repaired by the gate: " + ("yes" if repaired else "no"),
        ]
        self._save_artifact(
            state, "delivery", self.README_CHECK_FILE, "\n".join(lines)
        )
        if missing:
            self._activity(
                state,
                "فحص التعليمات: لسه فيه مراجع ناقصة بعد الإصلاح"
                " - مسجل في 08a ومكملين",
            )
        elif repaired:
            self._activity(
                state, "فحص التعليمات: كل المراجع سليمة بعد الإصلاح"
            )
        else:
            self._activity(state, "فحص التعليمات: كل المراجع موجودة")
        return output, model

    SEC_STEER_FILE = "05k-security-steering.md"
    SEC_CHECKLIST_FILE = "05o-security-checklist.md"
    # M81: checks that are recorded but never sent to the repair
    # call - the right fix depends on the framework in play.
    ADVISORY_SEC_CHECKS = frozenset({"no_rate_limiting"})

    @staticmethod
    def _security_alerts(path: str, content: str) -> List[Tuple[str, int, str]]:
        """Near-zero-false-positive security smells with a known LOCAL
        fix (static-analysis guidance, arXiv:2611.26312 - M72; the paper
        shows guidance pays off exactly on local-fix rules, so those are
        the only rules here). Returns (path, line, message) triples."""
        alerts: List[Tuple[str, int, str]] = []

        def full_name(func) -> str:
            if isinstance(func, ast.Name):
                return func.id
            parts: List[str] = []
            node = func
            while isinstance(node, ast.Attribute):
                parts.append(node.attr)
                node = node.value
            if isinstance(node, ast.Name):
                parts.append(node.id)
            return ".".join(reversed(parts))

        def kw_is(node, name, val) -> bool:
            for kw in node.keywords:
                if (
                    kw.arg == name
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is val
                ):
                    return True
            return False

        if path.endswith(".py"):
            try:
                tree = ast.parse(content)
            except SyntaxError:
                return alerts  # the static gate owns syntax errors
            except (ValueError, RecursionError):
                return alerts  # M160: unparseable, same as a syntax error
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                full = full_name(node.func)
                if full in ("eval", "exec"):
                    alerts.append((path, node.lineno,
                        "eval/exec on dynamic input - parse data with "
                        "ast.literal_eval or a real parser"))
                elif full == "os.system":
                    alerts.append((path, node.lineno,
                        "os.system runs a shell - use subprocess with an "
                        "argument list"))
                elif full in ("pickle.load", "pickle.loads"):
                    alerts.append((path, node.lineno,
                        "pickle deserializes arbitrary objects - use "
                        "json for data"))
                elif full == "yaml.load":
                    safe = any(
                        "SafeLoader" in ast.dump(a) for a in node.args[1:]
                    ) or any(
                        kw.arg == "Loader" and "SafeLoader" in ast.dump(kw.value)
                        for kw in node.keywords
                    )
                    if not safe:
                        alerts.append((path, node.lineno,
                            "yaml.load without SafeLoader - use "
                            "yaml.safe_load"))
                elif full.startswith("subprocess.") and kw_is(node, "shell", True):
                    alerts.append((path, node.lineno,
                        "subprocess with shell=True - pass an argument "
                        "list instead"))
                elif full.startswith("requests.") and kw_is(node, "verify", False):
                    alerts.append((path, node.lineno,
                        "requests with verify=False disables TLS "
                        "verification - remove the argument"))
        elif path.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs")):
            for i, line in enumerate(content.splitlines(), 1):
                if re.search(r"\beval\s*\(", line):
                    alerts.append((path, i,
                        "eval on dynamic input - use JSON.parse or a "
                        "real parser"))
                elif re.search(r"rejectUnauthorized\s*:\s*false", line):
                    alerts.append((path, i,
                        "rejectUnauthorized:false disables TLS "
                        "verification - remove it"))
        return alerts

    def _security_steering_on(self) -> bool:
        # Security steering gate (static-analysis guidance,
        # arXiv:2611.26312 - M72): pass analyzer alerts to the dev in the
        # user message ("Steering") - cheap and effective on local-fix
        # rules, at a fraction of an iterative repair loop's tokens.
        # pipeline.security_steering: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("security_steering", True)
        )

    def _test_presence_on(self) -> bool:
        # Test-presence check on the qa output (M84): the degenerate
        # case of M79's adequacy rule - a verdict with NO test file at
        # all. Zero model calls when tests exist; one bounded QA repair
        # otherwise. pipeline.test_presence: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("test_presence", True)
        )

    def _report_grounding_on(self) -> bool:
        # Report grounding on the client report (ALCE citation recall,
        # arXiv:2305.14627 - M83): every file the report mentions must
        # exist in the deliverable or the run artifacts. Fully local
        # check, one bounded reporter repair, never blocks.
        # pipeline.report_grounding: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("report_grounding", True)
        )

    def _security_checklist_on(self) -> bool:
        # Mohamed's 7-point security checklist on the build output (M81,
        # OWASP Top 10): secrets in env files, object-level
        # authorization, server-side input validation, parameterized
        # SQL, pinned dependencies, DEBUG off, optional security
        # tooling. Fully local scan + one bounded repair; never blocks
        # a run. pipeline.security_checklist: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("security_checklist", True)
        )

    def _base_rules_on(self) -> bool:
        # M132: the login/logout rules (wukala/rules) go to the stages that
        # decide, build, review and test them - as rules, not as code to
        # copy. `pipeline.base_rules: false` opts out; the M131 key
        # `reference_patterns: false` still turns it off for old configs.
        pipe = self.config.raw.get("pipeline", {}) or {}
        if pipe.get("base_rules") is False:
            return False
        return pipe.get("reference_patterns", True) is not False

    def _test_depth_on(self) -> bool:
        # Test-depth check on the qa output (M79). Zero model calls when
        # every test has real assertions; one targeted QA repair when
        # shallow ones are found. pipeline.test_depth: false opts out.
        return bool(self.config.raw.get("pipeline", {}).get("test_depth", True))

    def _run_test_presence_check(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
        role_key: str,
    ):
        """A QA verdict with NO test file (M84 - the degenerate case of
        M79's adequacy rule, Petrovic et al., arXiv:2102.11378). M40
        validation requires files + a Verdict line, M79 deepens the
        tests that exist; a QA output carrying only source files and a
        "PASS" slips past both, and with execution off by default "PASS"
        is then the model's word alone. One bounded QA repair; never
        blocks - the outcome is recorded in 07d-test-presence.md."""
        files = extract_files(output)
        if not files or _has_test_file(files):
            return output, model
        detail = ", ".join(p for p, _ in files)
        self._activity(
            state,
            "فحص وجود اختبارات: مهندس الجودة حكم من غير أي ملف اختبار - "
            "بيكتب اختبارات حقيقية",
        )
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]
        fix_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "TEST PRESENCE CHECK (test adequacy). Your QA output "
                    "contains NO test file - only: " + detail + ". A "
                    "verdict without tests proves nothing; with code "
                    "execution off by default, a PASS is your word "
                    "alone. Write real tests for the deliverable and "
                    "re-emit your COMPLETE QA output with at least one "
                    "test file (test_*.py or similar) and the Verdict "
                    "line."
                ),
            },
        ]
        text, model = self._chat_with_fallback(
            state, role_key, model, fix_msgs, temperature
        )
        repaired = False
        bodies: Dict[str, str] = {}
        order: List[str] = []
        for path, body in files:
            if path not in bodies:
                order.append(path)
            bodies[path] = body
        for new_path, new_body in extract_files(text):
            if new_path not in bodies:
                order.append(new_path)
            bodies[new_path] = new_body
            repaired = True
        if repaired and text.strip():
            output = re.sub(
                r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL
            ).rstrip()
            tail = "\n\n".join(
                f"```path:{p}\n{bodies[p]}```" for p in order
            )
            output = output + "\n\n" + tail
            # the original Verdict line survives the block splice
        has_tests = _has_test_file([(p, bodies[p]) for p in order])
        doc = (
            "# Test-presence check (adequacy, arXiv:2102.11378)\n\n"
            "QA output had no test file; files present: " + detail + "\n"
            "Repair attempted: " + ("yes" if repaired else "no") + "\n"
            "Test file present after the repair: "
            + ("yes" if has_tests else "no")
            + "\n"
        )
        self._save_artifact(state, "qa", "07d-test-presence.md", doc)
        if has_tests:
            self._activity(
                state, "فحص وجود اختبارات: فيه اختبارات حقيقية دلوقتي"
            )
        else:
            self._activity(
                state,
                "فحص وجود اختبارات: لسه مفيش ملف اختبار بعد الإصلاح - "
                "متسجل في 07d-test-presence.md",
            )
        return output, model

    def _run_test_depth_check(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
        role_key: str,
    ):
        """Flag test functions with no real assertion and send them back
        to the QA engineer once (mutation-testing adequacy, Petrović et
        al., arXiv:2102.11378 - M79). Mutation analysis is the strongest
        test-adequacy criterion, and its degenerate failure is visible
        without executing anything: a constant assertion (`assert True`)
        or no assertion at all kills zero mutants. Small models emit
        exactly those tests when they run out of steam, and the suite
        then PASSES while verifying nothing - a fake quality signal in
        the shipped deliverable. Fully local check, one bounded repair,
        never blocks a run: whatever stays shallow is recorded in
        07c-test-depth.md."""
        files = extract_files(output)
        shallow = shallow_test_functions(files)
        if not shallow:
            return output, model
        detail = "\n".join(f"- {p}: {fn}()" for p, fn in shallow)
        self._activity(
            state,
            f"عمق الاختبارات: {len(shallow)} اختبارات من غير تأكيدات "
            "حقيقية - مهندس الجودة بيصلحها",
        )
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]
        fix_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "TEST DEPTH CHECK (mutation-testing adequacy, "
                    "arXiv:2102.11378). These test functions contain no "
                    "real assertion - a constant assertion like "
                    "`assert True` kills no mutants and verifies "
                    "nothing:\n" + detail + "\n\nRewrite the COMPLETE "
                    "content of each listed test file with real "
                    "assertions that check the behavior the design's "
                    "contract promises. Reply with one ```path:<path> "
                    "block per fixed file only - do not touch anything "
                    "else."
                ),
            },
        ]
        text, model = self._chat_with_fallback(
            state, role_key, model, fix_msgs, temperature
        )
        repaired: List[str] = []
        bodies: Dict[str, str] = {}
        order: List[str] = []
        for path, body in files:
            if path not in bodies:
                order.append(path)
            bodies[path] = body
        for new_path, new_body in extract_files(text):
            if new_path in bodies:
                bodies[new_path] = new_body
                repaired.append(new_path)
        if repaired:
            rebuilt_files = [(p, bodies[p]) for p in order]
            output = re.sub(
                r"```path:[^\n]*\n.*?```",
                "",
                output,
                flags=re.DOTALL,
            ).rstrip()
            output = (
                output
                + "\n\n"
                + "\n\n".join(
                    f"```path:{p}\n{b}```" for p, b in rebuilt_files
                )
            )
        remaining = shallow_test_functions(
            [(p, bodies[p]) for p in order]
        )
        doc = (
            "# Test-depth check (mutation testing, arXiv:2102.11378)\n\n"
            "Shallow tests found:\n" + detail + "\n\n"
            "Repaired files: " + (", ".join(repaired) or "none") + "\n"
            "Still shallow after the repair: "
            + ("none" if not remaining else ", ".join(
                f"{p}:{fn}" for p, fn in remaining
            ))
            + "\n"
        )
        self._save_artifact(state, "qa", "07c-test-depth.md", doc)
        if remaining:
            self._activity(
                state,
                "عمق الاختبارات: لسه فيه اختبارات ضحلة بعد الإصلاح - "
                "متسجلة في 07c-test-depth.md",
            )
        return output, model

    def _stub_check_on(self) -> bool:
        # Stub-function check on the build output (M80). Zero model calls
        # when every function is implemented; one targeted dev repair when
        # stubs are found. pipeline.stub_check: false opts out.
        return bool(self.config.raw.get("pipeline", {}).get("stub_check", True))

    def _run_stub_check(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
        role_key: str,
    ):
        """Flag functions whose body does nothing and send them back to
        the dev once (SonarQube S1186 / pylint W0107 - M80). A stub body
        (`pass`, `...`, a bare `return`, `raise NotImplementedError`)
        passes syntax, imports, traceability and interface grounding -
        the name IS defined - yet does nothing, and with execution off
        by default nothing downstream catches it. Runs LAST in the build
        hook chain so file expansion (whose prompt already fights
        truncation) had its chance on the substantial files first. Fully
        local check, one bounded repair, never blocks a run: whatever
        stays a stub is recorded in 05n-stub-check.md."""
        files = extract_files(output)
        stubs = stub_functions(files)
        if not stubs:
            return output, model
        detail = "\n".join(f"- {p}: {fn}()" for p, fn in stubs)
        self._activity(
            state,
            f"فحص الدوال الفاضية: {len(stubs)} دوال جسمها فارغ - "
            "المطور بيكمّلها",
        )
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]
        fix_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "STUB CHECK (static analysis, SonarQube S1186). These "
                    "functions have an empty or placeholder body (pass, "
                    "..., bare return, raise NotImplementedError) - they "
                    "define the name but do NOTHING:\n" + detail
                    + "\n\nImplement each one fully and correctly. If "
                    "one is truly unnecessary, remove it and every call "
                    "to it. Reply with one ```path:<path> block per "
                    "fixed file only - do not touch anything else."
                ),
            },
        ]
        text, model = self._chat_with_fallback(
            state, role_key, model, fix_msgs, temperature
        )
        repaired: List[str] = []
        bodies: Dict[str, str] = {}
        order: List[str] = []
        for path, body in files:
            if path not in bodies:
                order.append(path)
            bodies[path] = body
        for new_path, new_body in extract_files(text):
            if new_path in bodies:
                bodies[new_path] = new_body
                repaired.append(new_path)
        if repaired:
            output = re.sub(
                r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL
            ).rstrip()
            output = (
                output
                + "\n\n"
                + "\n\n".join(
                    f"```path:{p}\n{bodies[p]}```" for p in order
                )
            )
        remaining = stub_functions([(p, bodies[p]) for p in order])
        doc = (
            "# Stub-function check (SonarQube S1186 / pylint W0107)\n\n"
            "Stub functions found:\n" + detail + "\n\n"
            "Repaired files: " + (", ".join(repaired) or "none") + "\n"
            "Still stubs after the repair: "
            + ("none" if not remaining else ", ".join(
                f"{p}:{fn}" for p, fn in remaining
            ))
            + "\n"
        )
        self._save_artifact(state, "build", "05n-stub-check.md", doc)
        if remaining:
            self._activity(
                state,
                "فحص الدوال الفاضية: لسه فيه دوال فاضية بعد الإصلاح - "
                "متسجلة في 05n-stub-check.md",
            )
        return output, model

    REPORT_GROUNDING_FILE = "09a-report-grounding.md"

    def _run_report_grounding(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Every file the client report mentions must exist (ALCE
        citation recall, arXiv:2305.14627 - M83). The client report is
        the run's user-facing surface; a small local reporter can
        invent file names, and Mohamed reads this report. Fully local
        deterministic check against the deliverable + run artifacts,
        one bounded reporter repair, never blocks: whatever stays
        phantom is recorded in 09a-report-grounding.md."""
        deliv = state.dir / "deliverable"
        real: Set[str] = set()
        if deliv.exists():
            for f in deliv.rglob("*"):
                if f.is_file():
                    real.add(f.relative_to(deliv).as_posix())
                    real.add(f.name)
        for f in state.dir.glob("*.md"):
            real.add(f.name)
        phantoms = _phantom_report_paths(output, real)
        repaired = False
        if phantoms:
            self._activity(
                state,
                f"فحص التقرير: التقرير بيذكر {len(phantoms)} ملف مش "
                "موجود في التسليم - المراسل بيصحح",
            )
            listing = ", ".join(sorted(real)[:40])
            fix_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "REPORT GROUNDING (attribution check, ALCE). "
                        "You mentioned files that do NOT exist: "
                        + ", ".join(phantoms)
                        + ". The real files are: " + listing
                        + ". Rewrite the COMPLETE report mentioning "
                        "only real files - same language, same "
                        "structure."
                    ),
                },
            ]
            text, model = self._chat_with_fallback(
                state, "reporter", model, fix_msgs, temperature
            )
            if text.strip():
                output = text
                repaired = True
                phantoms = _phantom_report_paths(output, real)
        lines = [
            "# Report grounding (ALCE citation recall, arXiv:2305.14627)",
            "",
        ]
        if phantoms:
            lines += [
                "Phantom files still mentioned after the check:",
            ] + [f"- {p}" for p in phantoms]
        else:
            lines.append("- (no phantom files - every mention is real)")
        lines.append(
            ""
            "Report rewritten by the gate: " + ("yes" if repaired else "no")
        )
        self._save_artifact(
            state, "report", self.REPORT_GROUNDING_FILE, "\n".join(lines)
        )
        if phantoms:
            self._activity(
                state,
                "فحص التقرير: لسه فيه ملفات مش موجودة بعد التصحيح - "
                "متسجلة في 09a-report-grounding.md",
            )
        elif repaired:
            self._activity(state, "فحص التقرير: التقرير اتصحح")
        return output, model

    def _run_security_checklist(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
        role_key: str,
    ):
        """Mohamed's 7-point security checklist on the build output
        (OWASP Top 10 - M81): (1) secrets in env files, (2) object-level
        authorization, (3) server-side input validation, (4)
        parameterized SQL only, (5) pinned dependencies, (6) DEBUG off
        in production, (7) optional security tooling when installed.
        M72's steering gate flags dangerous CALLS (eval, shell=True...);
        this gate checks the project's security POSTURE - the two never
        overlap. Fully local scan, one bounded dev repair, never blocks
        a run: whatever stays flagged is recorded in
        05o-security-checklist.md with an Arabic summary the client
        report picks up. The artifact is always written, even when
        clean, so the report can carry the security line."""
        files = extract_files(output)
        findings = security_checklist(files) if files else []
        repaired: List[str] = []
        to_fix = [
            f for f in findings if f.check not in self.ADVISORY_SEC_CHECKS
        ]
        remaining = to_fix
        if to_fix:
            detail = "\n".join(f.render() for f in to_fix)
            self._activity(
                state,
                f"فحص الأمان: {len(findings)} ملاحظة من قايمة OWASP - "
                "المطور بيصلح",
            )
            system = base_messages[0]["content"]
            context_msgs = [m for m in base_messages[1:]]
            fix_msgs: List[Message] = [
                {"role": "system", "content": system},
                *context_msgs,
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "SECURITY CHECKLIST (OWASP Top 10). The static "
                        "scan flagged:\n" + detail + "\n\nFix every "
                        "finding with the local fix it names: secrets, "
                        "DEBUG, ALLOWED_HOSTS and database credentials "
                        "come from os.environ (add a .env.example "
                        "documenting every variable); SQL is always "
                        "parameterized; querysets are filtered by "
                        "request.user; request data is validated with a "
                        "Form or Serializer; dependencies are pinned "
                        "with ==; password-reset tokens come from secrets, only "
                        "their hash is stored, they expire in 10-15 minutes "
                        "and work once; passwords use Django's hashers. "
                        "If a flag truly contradicts the task, "
                        "leave that line and add one comment saying "
                        "why. Reply with one ```path:<path> block per "
                        "changed file only - new files such as "
                        ".env.example are welcome."
                    ),
                },
            ]
            text, model = self._chat_with_fallback(
                state, role_key, model, fix_msgs, temperature
            )
            bodies: Dict[str, str] = {}
            order: List[str] = []
            for path, body in files:
                if path not in bodies:
                    order.append(path)
                bodies[path] = body
            for new_path, new_body in extract_files(text):
                if new_path not in bodies:
                    order.append(new_path)
                bodies[new_path] = new_body
                repaired.append(new_path)
            if repaired:
                output = re.sub(
                    r"```path:[^\n]*\n.*?```", "", output, flags=re.DOTALL
                ).rstrip()
                output = (
                    output
                    + "\n\n"
                    + "\n\n".join(
                        f"```path:{p}\n{bodies[p]}```" for p in order
                    )
                )
            files = [(p, bodies[p]) for p in order]
            remaining = [
                f
                for f in security_checklist(files)
                if f.check not in self.ADVISORY_SEC_CHECKS
            ]
        scanners = optional_security_scanners(files)
        advisories = [
            f
            for f in security_checklist(files)
            if f.check in self.ADVISORY_SEC_CHECKS
        ] if files else []
        lines = [
            "# Security checklist (Mohamed's 7 points, OWASP Top 10)",
            "",
            "1. secrets in env files | 2. object-level authorization | "
            "3. server-side input validation | 4. parameterized SQL "
            "only | 5. pinned dependencies | 6. DEBUG off in "
            "production | 7. optional security tooling when installed",
            "",
            "## Findings",
        ]
        if findings:
            lines += [f"- {f.render()}" for f in findings]
        else:
            lines.append("- (none - the project is clean)")
        lines += [
            "",
            "## Repair",
            "Repaired files: " + (", ".join(repaired) or "none"),
            "Remaining after the repair: "
            + (
                "none"
                if not remaining
                else "; ".join(f.render() for f in remaining)
            ),
            "",
            "## Advisories (recorded, not auto-repaired)",
        ]
        if advisories:
            lines += [f"- {f.render()}" for f in advisories]
        else:
            lines.append("- (none)")
        lines += [
            "",
            "## Optional external scanners (run only when installed)",
        ]
        lines += ["- " + s for s in scanners]
        lines += ["", "## ملخص بالعربي"]
        if remaining:
            lines += [f"- {f.message_ar}" for f in remaining]
        elif to_fix:
            lines.append(
                f"- كانت فيه {len(to_fix)} ملاحظة أمان واتصلحت كلها "
                "قبل التسليم"
            )
        if advisories:
            lines += [f"- {f.message_ar}" for f in advisories]
        if not remaining and not to_fix and not advisories:
            lines.append(
                "- فحص الأمان سليم: المشروع عدّى على قايمة OWASP السبع "
                "نقاط من غير ملاحظات"
            )
        self._save_artifact(
            state, "build", self.SEC_CHECKLIST_FILE, "\n".join(lines)
        )
        if remaining:
            self._activity(
                state,
                "فحص الأمان: لسه فيه ملاحظات بعد الإصلاح - متسجلة في "
                "05o-security-checklist.md",
            )
        elif to_fix:
            self._activity(state, "فحص الأمان: كل الملاحظات اتصلحت")
        elif advisories:
            self._activity(
                state,
                "فحص الأمان: فيه ملاحظات استرشادية متسجلة في "
                "05o-security-checklist.md",
            )
        else:
            self._activity(
                state, "فحص الأمان: المشروع نضيف من قايمة OWASP"
            )
        return output, model

    def _run_security_steering(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Scan the build for near-zero-FP security smells with local
        fixes, and steer the dev once when any fire (static-analysis
        guidance, arXiv:2611.26312 - M72). Zero model calls when the
        code is clean. The paper's caution - models follow the analyzer
        even when it contradicts the task - is why only local-fix rules
        are scanned and why a run is never blocked: whatever stays
        flagged is recorded in 05k-security-steering.md."""
        files = extract_files(output)
        if not files:
            return output, model

        def scan(text: str) -> List[Tuple[str, int, str]]:
            found: List[Tuple[str, int, str]] = []
            for p, body in extract_files(text):
                found.extend(self._security_alerts(p, body))
            return found

        alerts = scan(output)
        steered = False
        if alerts:
            detail = "; ".join(
                f"{p}:{line} - {msg}" for p, line, msg in alerts
            )
            rev_msgs = base_messages + [
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "SECURITY STEERING (static analysis). The "
                        "analyzer flagged: " + detail + ". Fix each one "
                        "with the local fix named above. If a flag truly "
                        "contradicts the task, leave that line and add "
                        "one comment saying why. Re-emit ALL files in "
                        "full."
                    ),
                },
            ]
            self._activity(
                state,
                f"توجيه أمني: المحلل الساكن لاقى {len(alerts)} ملاحظة - المطور بيصلح",
            )
            text, model = self._chat_with_fallback(
                state, "dev", model, rev_msgs, temperature
            )
            if text.strip() and extract_files(text):
                output = text
                steered = True
                alerts = scan(output)
        lines = [
            "# Security steering (static-analysis guidance, arXiv:2611.26312)",
            "",
        ]
        if alerts:
            for p, line, msg in alerts:
                lines.append(f"- {p}:{line}: {msg}")
        else:
            lines.append("- (no alerts)")
        lines += [
            "",
            "Build steered by the gate: " + ("yes" if steered else "no"),
        ]
        self._save_artifact(
            state, "build", self.SEC_STEER_FILE, "\n".join(lines)
        )
        if alerts:
            self._activity(
                state,
                "توجيه أمني: لسه فيه ملاحظات بعد الإصلاح - مسجلة في 05k ومكملين",
            )
        elif steered:
            self._activity(state, "توجيه أمني: الكود نضيف بعد الإصلاح")
        else:
            self._activity(state, "توجيه أمني: مفيش ملاحظات")
        return output, model

    def _targeted_verification_on(self) -> bool:
        # AST-targeted verification questions on the build (CTV,
        # arXiv:2405.13932 - M63). 1 answer call + at most 1 repair call
        # per build attempt, and only when bug-prone nodes exist;
        # pipeline.targeted_verification: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("targeted_verification", True)
        )

    TVQ_FILE = "05g-targeted-verification.md"

    def _run_targeted_verification(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Ask the dev targeted yes/no questions about bug-prone AST nodes
        in its own code, then repair only the files a NO flags (Chain of
        Targeted Verification Questions, Nguyen et al., arXiv:2405.13932 -
        M63). Localized questions are what a small model answers reliably;
        open-ended self-checks are not. No execution, no extra deps: the
        questions come from a stdlib AST walk. Skipped entirely (zero
        calls) when the build has no Python or no bug-prone nodes, and
        during competition and dev-team builds (members already own one
        file each)."""
        questions = targeted_questions(output)
        if not questions:
            return output, model
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]
        ask_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "TARGETED VERIFICATION (chain of targeted verification "
                    "questions, arXiv:2405.13932). Each question points at "
                    "one concrete spot in your code. Answer each on its own "
                    "line, starting with 'Q<n>: YES' (the code is safe) or "
                    "'Q<n>: NO' (a real bug), then one sentence of "
                    "reasoning. Answer strictly from the code, not from "
                    "intention:\n\n" + render_questions(questions)
                ),
            },
        ]
        self._activity(
            state,
            f"أسئلة تحقق موجهة: {len(questions)} سؤال عن نقاط في الكود "
            "نفسه (targeted verification)",
        )
        answers_text, model = self._chat_with_fallback(
            state, "dev", model, ask_msgs, temperature
        )
        bugs = parse_answers(answers_text, len(questions))
        repaired: List[str] = []
        rebuilt = output
        if bugs:
            affected = sorted({questions[i].path for i, _ in bugs})
            fix_msgs: List[Message] = [
                {"role": "system", "content": system},
                *context_msgs,
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "Your verification answers confirmed real bugs in: "
                        + ", ".join(affected)
                        + ". The questions and your answers:\n\n"
                        + render_questions(questions)
                        + "\n\n"
                        + answers_text[:3000]
                        + "\n\nRewrite the COMPLETE corrected version of "
                        "each affected file as one ```path:<path> code "
                        "block per file. Fix exactly the flagged bugs - do "
                        "not redesign anything else."
                    ),
                },
            ]
            self._activity(
                state,
                f"إصلاح موجه: {len(affected)} ملفات فيها أخطاء مؤكدة بتتصلح",
            )
            text, model = self._chat_with_fallback(
                state, "dev", model, fix_msgs, temperature
            )
            files = extract_files(rebuilt)
            bodies: Dict[str, str] = {}
            order: List[str] = []
            for path, body in files:
                if path not in bodies:
                    order.append(path)
                bodies[path] = body
            for new_path, new_body in extract_files(text):
                if new_path in bodies and new_path in affected:
                    bodies[new_path] = new_body
                    repaired.append(new_path)
            if repaired:
                rebuilt = (
                    "Implementation after targeted verification repair "
                    "(CTV, arXiv:2405.13932).\n\n"
                    + "\n\n".join(f"```path:{pp}\n{bodies[pp]}```" for pp in order)
                )
        self._save_artifact(
            state,
            "build",
            self.TVQ_FILE,
            "# Targeted verification questions (CTV, arXiv:2405.13932)\n\n"
            "## Questions\n"
            + render_questions(questions)
            + "\n\n## Answers\n"
            + answers_text
            + "\n\n## Repaired files\n"
            + (", ".join(repaired) if repaired else "none"),
        )
        return rebuilt, model

    # Draft static gate (M76): a FrugalGPT-style cascade (Chen et al.,
    # arXiv:2305.05176) - the cheapest component (execution-free static
    # analysis) runs FIRST and only a clean draft is allowed to trigger the
    # expensive components (per-file expansion, self-refine, the review
    # round). A draft with broken imports or dangling paths would fail the
    # qa static gate anyway, minutes later, after all those calls were paid.
    DRAFT_GATE_MAX_REDRAFTS = 2

    def _run_draft_gate(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Run the static gate on the raw build draft BEFORE expansion.
        Errors go straight back to the dev for a bounded redraft; a draft
        still broken after DRAFT_GATE_MAX_REDRAFTS proceeds anyway, so the
        gate can never introduce a new way for a run to fail. Every round
        is recorded in 05m-draft-gate.md."""
        files = extract_files(output)
        if not files:
            return output, model
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]
        rounds: List[str] = []
        for attempt in range(self.DRAFT_GATE_MAX_REDRAFTS + 1):
            scan = state.dir / ".draft-scan"
            shutil.rmtree(scan, ignore_errors=True)
            scan.mkdir(parents=True)
            for rel, content in files:
                fp = scan / rel
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(content, encoding="utf-8")
            errors = gate_errors(gate_analyze(scan))
            shutil.rmtree(scan, ignore_errors=True)
            if not errors:
                if rounds:
                    doc = (
                        "# Draft static gate (FrugalGPT cascade, "
                        "arXiv:2305.05176)\n\n"
                        + "\n\n".join(rounds)
                        + f"\n\nDraft clean after redraft {attempt} - "
                        "expansion and review proceed on the fixed draft.\n"
                    )
                    self._save_artifact(state, "build", "05m-draft-gate.md", doc)
                return output, model
            rounds.append(
                f"## Round {attempt + 1}: {len(errors)} errors\n"
                + gate_format(errors)
            )
            if attempt == self.DRAFT_GATE_MAX_REDRAFTS:
                break
            self._activity(
                state,
                f"بوابة المسودة: {len(errors)} أخطاء في المسودة - "
                f"المطور بيصلّحها قبل التوسيع (جولة {attempt + 1})",
            )
            redraft_msgs: List[Message] = [
                {"role": "system", "content": system},
                *context_msgs,
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        "STATIC ANALYSIS OF YOUR DRAFT found these "
                        "structural errors (broken imports, paths "
                        "referenced but never written, unbalanced "
                        "braces). Rewrite the COMPLETE implementation "
                        "with every error fixed, same file-fence "
                        "format:\n" + gate_format(errors)
                    ),
                },
            ]
            output, model = self._chat_with_fallback(
                state, "dev", model, redraft_msgs, temperature
            )
            files = extract_files(output)
            if not files:
                # an unparseable redraft: stop gating, the classic
                # validation path downstream knows how to handle it
                return output, model
        doc = (
            "# Draft static gate (FrugalGPT cascade, arXiv:2305.05176)\n\n"
            + "\n\n".join(rounds)
            + "\n\nDraft still has errors after "
            f"{self.DRAFT_GATE_MAX_REDRAFTS} redrafts - proceeding "
            "unchanged; review and the qa static gate decide.\n"
        )
        self._save_artifact(state, "build", "05m-draft-gate.md", doc)
        self._activity(
            state,
            "بوابة المسودة: الأخطاء لسه موجودة بعد أقصى عدد إعادة مسودة - "
            "مكملين بالمسودة والمراجعة هي اللي تحكم",
        )
        return output, model

    def _run_file_expansion(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """Rewrite each substantial file from the draft build in its own
        focused call, then reassemble the build output (skeleton-of-thought,
        Ning et al., arXiv:2307.15337 - M59). The draft is the skeleton;
        each expansion call has one file as its whole attention budget, the
        same reason SoT expands skeleton points separately."""
        files = extract_files(output)
        targets = [
            (path, body)
            for path, body in files
            if body.count("\n") + 1 >= self.EXPANSION_MIN_LINES
        ][: self.EXPANSION_MAX_FILES]
        if not targets:
            return output, model
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]
        bodies: Dict[str, str] = {}
        order: List[str] = []
        for path, body in files:
            if path not in bodies:
                order.append(path)
            bodies[path] = body
        expanded: List[str] = []
        for path, _draft in targets:
            msgs: List[Message] = [
                {"role": "system", "content": system},
                *context_msgs,
                {"role": "assistant", "content": output},
                {
                    "role": "user",
                    "content": (
                        f"FILE EXPANSION (skeleton-of-thought): `{path}` is "
                        "the largest, most error-prone part of your draft. "
                        "Rewrite its COMPLETE final version now: every "
                        "function finished, every import real, nothing "
                        "truncated or left as a TODO. Reply with exactly one "
                        f"```path:{path} code block and no other files."
                    ),
                },
            ]
            text, model = self._chat_with_fallback(
                state, "dev", model, msgs, temperature
            )
            for new_path, new_body in extract_files(text):
                if new_path == path:
                    bodies[path] = new_body
                    expanded.append(path)
                    break
        if not expanded:
            return output, model
        rebuilt = (
            "Implementation expanded file by file (skeleton-of-thought, "
            "arXiv:2307.15337).\n\n"
            + "\n\n".join(f"```path:{p}\n{bodies[p]}```" for p in order)
        )
        self._save_artifact(
            state,
            "build",
            "05f-file-expansion.md",
            "# File expansion (skeleton-of-thought, arXiv:2307.15337)\n\n"
            "Expanded files: " + ", ".join(expanded),
        )
        self._activity(
            state,
            f"توسيع الملفات: {len(expanded)} ملفات كبيرة اتكتبت لوحدها من "
            "الأول (skeleton-of-thought)",
        )
        return rebuilt, model

    def _self_refine_on(self) -> bool:
        # Self-refine on the build output (M56). Costs 2 extra dev calls per
        # build attempt; pipeline.self_refine: false opts out. Skipped
        # automatically while candidate competition is on - it already has
        # its own quality mechanism.
        return bool(self.config.raw.get("pipeline", {}).get("self_refine", True))

    def _run_self_refine(
        self,
        state: RunState,
        output: str,
        base_messages: List[Message],
        model: str,
        temperature: float,
    ):
        """The dev critiques its own just-written code, then rewrites the
        complete implementation fixing every point found (Self-Refine,
        Madaan et al., arXiv:2303.17651 - M56). One feedback call plus one
        rewrite call per build attempt; the critique is kept in
        05e-build-selfrefine.md so the team (and the client) can see what
        the dev caught in its own work."""
        system = base_messages[0]["content"]
        context_msgs = [m for m in base_messages[1:]]

        critique_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "SELF-CRITIQUE (Self-Refine). Re-read the code you just "
                    "wrote as a strict reviewer of your own work: broken "
                    "imports, files referenced but never written, unhandled "
                    "errors, incomplete functions. List every concrete "
                    "problem briefly. If a part is solid, do not mention it."
                )
                + self.CRITIQUE_SUFFIX,
            },
        ]
        self._activity(
            state, "المطور بيراجع كوده بنفسه قبل التسليم (self-refine)"
        )
        raw_feedback, _ = self._chat_with_fallback(
            state,
            "dev",
            model,
            critique_msgs,
            temperature,
            response_format=self.CRITIQUE_SCHEMA,
        )
        found, feedback = parse_guided_critique(raw_feedback)
        if found is None:
            # prose fallback (older server): keep the classic behavior
            feedback = raw_feedback
        if found is False:
            # Self-Refine stops when the feedback is empty (M77): the dev
            # found nothing to fix, so the rewrite call is skipped - one
            # dev call saved per build attempt, and a pointless rewrite
            # can no longer revert good code.
            self._save_artifact(
                state,
                "build",
                SELFREFINE_FILE,
                "# Self-refine (Madaan et al., arXiv:2303.17651)\n\n"
                "## Self-critique\n"
                + (feedback or "(no problems reported)")
                + "\n\nCritique found no problems - the rewrite call "
                "was skipped (guided critique, M77).\n",
            )
            self._activity(
                state,
                "المطور راجع كوده بنفسه: مفيش مشاكل - وفّرنا نداء إعادة الكتابة",
            )
            return output, model

        refine_msgs: List[Message] = [
            {"role": "system", "content": system},
            *context_msgs,
            {"role": "assistant", "content": output},
            {
                "role": "user",
                "content": (
                    "Your self-critique found:\n"
                    + feedback[:4000]
                    + "\n\nRewrite the COMPLETE implementation fixing every "
                    "point. Reply with the full corrected file set in the "
                    "EXACT same format as before - every file, not only the "
                    "changed ones."
                ),
            },
        ]
        refined, model = self._chat_with_fallback(
            state, "dev", model, refine_msgs, temperature
        )
        self._save_artifact(
            state,
            "build",
            SELFREFINE_FILE,
            "# Self-refine (Madaan et al., arXiv:2303.17651)\n\n"
            "## Self-critique\n" + feedback,
        )
        self._activity(state, "المطور حسّن كوده بناءً على مراجعته الذاتية")
        return refined, model

    def _task_decomp_on(self) -> bool:
        # Least-to-most task decomposition (M55). Costs 1 scrum-master call
        # per run (the plan is reused across fix rounds);
        # pipeline.task_decomposition: false opts out.
        return bool(
            self.config.raw.get("pipeline", {}).get("task_decomposition", True)
        )

    def _run_task_decomposition(
        self, state: RunState, model: str, temperature: float
    ) -> str:
        """Break the build into ordered subtasks before any code is written
        (least-to-most prompting, Zhou et al., arXiv:2205.10625 - M55). The
        scrum master decomposes once per run; the plan is kept in
        05d-task-decomposition.md and injected into every build attempt, so
        the dev team implements foundations first instead of emitting all
        files in one unordered shot."""
        role = ROLE_BY_KEY["scrum_master"]
        msgs: List[Message] = [
            {"role": "system", "content": role.system_prompt},
            {"role": "user", "content": _context(state, upto="build")},
            {
                "role": "user",
                "content": (
                    "TASK DECOMPOSITION - least-to-most (Zhou et al., "
                    "arXiv:2205.10625). Before the team writes any code, "
                    "break this build into 3-7 ORDERED subtasks, shared "
                    "foundations first, each naming the exact files it "
                    "produces. The developers will implement them strictly "
                    "in this order, each subtask building on the previous "
                    "ones. Reply with the numbered subtask list only."
                ),
            },
        ]
        self._activity(
            state,
            "السكرم ماستر بيقسّم البناء لمهام صغيرة مرتبة (least-to-most)",
        )
        text, _ = self._chat_with_fallback(
            state, "scrum_master", model, msgs, temperature
        )
        self._save_artifact(
            state,
            "build",
            DECOMP_FILE,
            "# Task decomposition (least-to-most, arXiv:2205.10625)\n\n" + text,
        )
        return text

    def _reflect(self, state: RunState, kind: str, signal: str) -> None:
        """Verbal self-reflection after a failed attempt (Reflexion, Shinn
        et al., arXiv:2303.11366 - M51): distill 2-4 concrete lessons and
        append them to the run's reflection memory. Every later build
        attempt reads ALL accumulated lessons, so a mistake made once is
        not repeated in the next round. A failed reflection call never
        breaks the run."""
        try:
            model = self.config.model_for("dev")
            temperature = self.config.temperature_for("dev")
            path = state.dir / REFLECTIONS_FILE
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
                        + (
                            f"LESSONS ALREADY RECORDED:\n{prior}\n\n"
                            if prior
                            else ""
                        )
                        + "Write ONLY the new lessons, each starting with '- '."
                    ),
                },
            ]
            text, _ = self._chat_with_fallback(
                state, "dev", model, messages, temperature
            )
            lessons = "\n".join(
                line for line in text.splitlines() if line.strip().startswith("-")
            ).strip() or text.strip()[:600]
            stamp = time.strftime("%H:%M:%S")
            with path.open("a", encoding="utf-8") as fh:
                fh.write(f"\n## {stamp} - {kind}\n{lessons}\n")
            count = lessons.count("\n-") + (1 if lessons.startswith("-") else 0)
            self._activity(
                state,
                f"تأمل ذاتي: {count} دروس اتسجلت من فشل «{kind}» - "
                "المحاولة الجاية هتقراهم قبل ما تبني",
            )
        except Exception:  # noqa: BLE001 - reflection is advisory
            self.progress("self-reflection call failed; continuing without it")

    def _second_team_label(self, state: RunState) -> str:
        """Prompt label for the composed second team: 'frontend team' for a
        web UI, 'mobile app team' for android/flutter (M50)."""
        if not state.stack_frontend:
            return ""
        tier = profile_for(state.stack_frontend).tier
        return "mobile app team" if tier == "mobile" else "frontend team"

    def _stack_suffix(self, state: RunState) -> str:
        """Combined stack guidance for role prompts (M49): in a two-team
        build every stack-aware role hears BOTH teams' conventions."""
        if not state.stack:
            return ""
        suffix = profile_for(state.stack, api=state.stack_api).prompt_suffix
        if state.stack_frontend:
            suffix += (
                " SECOND TEAM: a "
                + self._second_team_label(state)
                + " builds the client app against this API."
                + profile_for(state.stack_frontend).prompt_suffix
            )
        return suffix

    def _run_stage(self, state: RunState, stage: str, role_key: str) -> str:
        role = ROLE_BY_KEY[role_key]
        model = self.config.model_for(role_key)
        temperature = self.config.temperature_for(role_key)
        rec = state.stages.get(stage) or StageRecord(stage=stage, role=role_key, model=model)
        rec.status = "running"
        rec.attempts += 1
        rec.started_at = time.time()
        state.stages[stage] = rec
        state.save()
        usage_mark = len(self.llm.usage_log)

        system_prompt = role.system_prompt
        if role_key in STACK_ROLES and state.stack:
            system_prompt += self._stack_suffix(state)
        messages: List[Message] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": _context(state, upto=stage)},
        ]
        if state.client:
            messages.append(
                {
                    "role": "user",
                    "content": "CLIENT PROFILE (from the agency's records - tailor the "
                    "work to this client):\n" + state.client,
                }
            )
        if stage == "build":
            # Reflexion (M51): every rebuild reads the lessons the team
            # verbalized after earlier failed attempts
            refl_path = state.dir / REFLECTIONS_FILE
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
        if stage in ("design", "build", "review", "qa") and self._base_rules_on():
            # M132+M134: the rules for the parts this idea has, for
            # the stage the team is in - requirements, never code to copy
            from .rules import block_for as _rules_block

            # M164: how much vendored front-end skill text one stage may
            # carry. Default 6000 chars; "rules": {"vendor_budget": N} in the
            # config raises it for a bigger model (0 = none).
            rules_cfg = self.config.raw.get("rules")
            budget = rules_cfg.get("vendor_budget") if isinstance(rules_cfg, dict) else None
            block = _rules_block(
                state.stack or "", state.idea, stage, vendor_budget=budget
            )
            if block:
                messages.append({"role": "user", "content": block})
                self._activity(
                    state,
                    "قواعد الأجزاء المتطابقة اتضافت لمرحلة "
                    f"{STAGE_TITLES_AR[stage]} ({state.stack or 'بدون ستاك'})",
                )
        memory_stages = ("research", "product", "sprint", "design", "build")
        if stage in memory_stages and self._run_memory_on():
            query = state.idea + "\n" + (state.client or "")
            if stage == "build":
                # The dev learns from past builds too (Voyager's skill
                # library, Fan et al., arXiv:2305.16291 - M65): retrieve by
                # the technical content (stack + design), not just the idea,
                # so yesterday's fence or contract mistake is in the prompt
                # BEFORE the model repeats it - every avoided mistake is a
                # retry round saved.
                query += (
                    "\n" + (state.stack or "")
                    + "\n" + _artifact_text(state, "design")[:600]
                )
            memory = build_memory_context(
                self.runs_root,
                query,
                exclude_run_id=state.run_id,
            )
            if memory:
                messages.append({"role": "user", "content": memory})
                self._activity(
                    state,
                    "ذاكرة الوكالة: استرجعت مقتطفات من تشغيلات سابقة لمرحلة "
                    f"{STAGE_TITLES_AR[stage]}",
                )
        if stage == "design" and state.stack_frontend:
            team_label = self._second_team_label(state)
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "TWO-TEAM BUILD: a backend team ("
                        + state.stack
                        + ", JSON API only) and a "
                        + team_label
                        + " ("
                        + state.stack_frontend
                        + ") build this product together. End your design with a "
                        "fenced code block opening with ```contract that lists "
                        "EVERY API endpoint the "
                        + team_label
                        + " will call: METHOD /path, request fields, and "
                        "response fields, one per line."
                    ),
                }
            )
        research_sources: List[dict] = []
        research_provider = ""
        market_results: List[dict] = []
        market_provider = ""
        if stage in ("research", "product"):
            market_results, market_provider = search_web(state.idea)
            if market_results:
                messages.append(
                    {
                        "role": "user",
                        "content": format_market_for_prompt(market_results, market_provider),
                    }
                )
                self._activity(
                    state,
                    f"بحث السوق: {len(market_results)} نتائج حقيقية عبر {market_provider}",
                )
            elif market_provider:
                self._activity(
                    state,
                    f"بحث السوق: نتائج {market_provider} مش مرتبطة بالفكرة - اتفلترت",
                )
            else:
                self._activity(state, "بحث السوق: لا توجد نتائج حية (لا إنترنت أو حجب)")
        if stage == "research":
            research_sources, research_provider = search_literature(state.idea)
            if research_sources:
                messages.append(
                    {
                        "role": "user",
                        "content": format_sources_for_prompt(
                            research_sources, research_provider
                        ),
                    }
                )
                self._activity(
                    state,
                    f"الباحث وجد {len(research_sources)} مصادر حقيقية عبر {research_provider}",
                )
            else:
                self._activity(state, "الباحث: لا توجد مصادر حية - اعتماد على معرفة الموديل")
        if stage == "research" and self._clarify_on():
            # Requirement clarification (M108): ClarifyGPT, Mu et al.,
            # arXiv:2310.10996 - ambiguous requirements make LLMs guess
            # silently. The pipeline is non-interactive, so the researcher
            # names the ambiguities and the assumption it takes for each;
            # zero extra calls, and the client can overrule them.
            messages[0]["content"] += (
                " Also end your note with a section under the exact heading "
                "'## OPEN QUESTIONS AND ASSUMPTIONS': list each ambiguity in "
                "the client idea as a question (for example: which users, "
                "which platform, what is out of scope) and, for each, the "
                "assumption you took so the team can proceed."
            )
        if stage == "qa" and self._metamorphic_on():
            # Metamorphic tests for LLM-generated code (M107): Wang & Zhu,
            # arXiv:2406.06864 - example-based oracles are exactly what LLM
            # code fools; relations between inputs/outputs hold whatever
            # the implementation. Zero extra calls: an instruction plus a
            # deterministic audit of the '# METAMORPHIC' markers.
            messages[0]["content"] += (
                " Besides example-based tests, write METAMORPHIC tests: "
                "assertions about relations that must hold between the "
                "program's inputs and outputs WHATEVER the implementation - "
                "idempotence, inverse operations, permutation invariance, "
                "monotonicity - derived from the requirements, not from the "
                "code you see. Mark each such test with a '# METAMORPHIC' "
                "comment line so it is auditable."
            )
        if stage == "review" and self._spec_align_on():
            spec_path = state.dir / self.PERCEIVED_SPEC_FILE
            if spec_path.exists():
                messages.append(
                    {
                        "role": "user",
                        "content": "DEV'S PERCEIVED SPEC (what the dev understood "
                        "it must build - specification alignment, Specine "
                        "arXiv:2509.01313). Check the code against BOTH the "
                        "original stories/design AND this perceived spec, and "
                        "call out any misalignment between them:\n"
                        + spec_path.read_text(encoding="utf-8")[:3000],
                    }
                )
        if stage == "build":
            messages[0]["content"] += (
                " Implement the sprint backlog now. If a code review or test "
                "failure follows, address its findings."
            )
            if self._spec_align_on():
                # Specification alignment (M105): Specine, Tian & Chen,
                # arXiv:2509.01313 (ICSE'26) - LLMs misperceive the input
                # spec; making the dev restate its PERCEIVED spec before
                # coding measurably lifts Pass@1, on small models too.
                messages[0]["content"] += (
                    " Before any code, restate your PERCEIVED SPEC: a markdown "
                    "section with the exact heading '## PERCEIVED SPEC' listing "
                    "the requirements you perceive from the sprint backlog and "
                    "design - functional bullets, edge cases, and explicitly "
                    "what is OUT of scope. Then write the code."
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
            gate_report_path = state.dir / "07b-static-gate.md"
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
        if stage == "build" and self._task_decomp_on():
            # Least-to-most (M55): decompose once per run, then reuse the
            # saved plan on every fix round instead of paying a call per
            # attempt.
            decomp_path = state.dir / DECOMP_FILE
            if decomp_path.exists():
                decomp = decomp_path.read_text(encoding="utf-8")
            else:
                decomp = self._run_task_decomposition(
                    state,
                    self.config.model_for("scrum_master"),
                    self.config.temperature_for("scrum_master"),
                )
            if decomp:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "TASK PLAN - implement the subtasks in this exact "
                            "order, each one fully working before the next "
                            "(least-to-most decomposition):\n" + decomp
                        ),
                    }
                )
        if self._code_map_on():
            want_map = stage in ("review", "qa") or (
                stage == "build" and bool(_artifact_text(state, "review"))
            )
            if want_map:
                code_map = build_map(state.dir / "deliverable")
                if code_map:
                    messages.append({"role": "user", "content": code_map})
                    (state.dir / "05b-code-map.md").write_text(
                        code_map, encoding="utf-8"
                    )
                    n_files = code_map.count(".py:") + code_map.count(".js:") \
                        + code_map.count(".ts:") + code_map.count(".php:") \
                        + code_map.count(".dart:") + code_map.count(".jsx:") \
                        + code_map.count(".tsx:")
                    self._activity(
                        state,
                        f"خريطة الكود اتحدثت ({n_files} ملفات) وأُضيفت لسياق "
                        f"{STAGE_TITLES_AR[stage]}",
                    )
        live_path = state.dir / "10-live.json"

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

        competition = stage == "build" and self._candidate_count() > 1
        try:
            if stage == "design" and self._design_debate_on():
                output, model = self._run_design_debate(
                    state, messages, model, temperature
                )
            elif stage == "review" and self._review_cove_on():
                output, model = self._run_cove_review(
                    state, messages, model, temperature
                )
            elif competition:
                output, model = self._run_competition(
                    state, messages, model, temperature
                )
            elif stage == "build" and self._dev_count() > 1:
                output, model = self._run_dev_team(state, messages, model, temperature)
            else:
                output, model = self._chat_with_fallback(
                    state, role_key, model, messages, temperature, on_chunk=on_chunk
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._static_gate_on()
            ):
                output, model = self._run_draft_gate(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._file_expansion_on()
            ):
                output, model = self._run_file_expansion(
                    state, output, messages, model, temperature
                )
            if stage == "build" and not competition and self._self_refine_on():
                output, model = self._run_self_refine(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._targeted_verification_on()
            ):
                output, model = self._run_targeted_verification(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._traceability_on()
            ):
                output, model = self._run_build_traceability_gate(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._dependency_check_on()
            ):
                output, model = self._run_dependency_check(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._interface_grounding_on()
            ):
                output, model = self._run_interface_grounding(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._security_steering_on()
            ):
                output, model = self._run_security_steering(
                    state, output, messages, model, temperature
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._security_checklist_on()
            ):
                output, model = self._run_security_checklist(
                    state, output, messages, model, temperature, role_key
                )
            if (
                stage == "build"
                and not competition
                and self._dev_count() == 1
                and self._stub_check_on()
            ):
                output, model = self._run_stub_check(
                    state, output, messages, model, temperature, role_key
                )
            if stage == "design" and self._traceability_on():
                output, model = self._run_traceability_gate(
                    state, output, messages, model, temperature
                )
            if stage == "qa" and self._traceability_on():
                output, model = self._run_qa_traceability_gate(
                    state, output, messages, model, temperature
                )
            if stage == "qa" and self._test_presence_on():
                output, model = self._run_test_presence_check(
                    state, output, messages, model, temperature, role_key
                )
            if stage == "qa" and self._test_depth_on():
                output, model = self._run_test_depth_check(
                    state, output, messages, model, temperature, role_key
                )
            if stage == "delivery" and self._readme_check_on():
                output, model = self._run_readme_check(
                    state, output, messages, model, temperature
                )
            if stage == "report" and self._report_grounding_on():
                output, model = self._run_report_grounding(
                    state, output, messages, model, temperature
                )
            if stage == "report" and self._known_gaps_on():
                output = self._append_known_gaps(state, output)
            rec.model = model
            if self._validate_outputs():
                output, model = self._validate_and_retry(
                    state, stage, role_key, output, model, messages,
                    temperature, on_chunk, rec, competition,
                )
        finally:
            live_path.unlink(missing_ok=True)
        if stage == "research":
            output += format_sources_ar(research_sources, research_provider)
            output += format_market_ar(market_results, market_provider)
        if stage == "research":
            self._save_assumptions(state, output)
        if stage == "research" and self._business_canvas_on():
            self._run_business_canvas(
                state, output, model, temperature,
                market_results=market_results, market_provider=market_provider,
            )
        rec.finished_at = time.time()
        for entry in self.llm.usage_log[usage_mark:]:
            rec.tokens_prompt += int(entry.get("prompt_tokens", 0))
            rec.tokens_completion += int(entry.get("completion_tokens", 0))
        state.save()
        return output

    def _dev_count(self) -> int:
        from .config import int_setting

        return int_setting(self.config.raw.get("pipeline") or {}, "dev_count", 1, minimum=1)

    # -- candidate competition (M39) -----------------------------------------
    # Technique: multiagent debate (Du et al., 2023, arXiv:2305.14325) with
    # LLM-as-a-Judge scoring (survey: arXiv:2412.05579). N dev agents solve
    # the same build independently, optionally critique each other, then the
    # reviewer role judges them on an explicit rubric and picks the winner.
    # Cost is honest: roughly N+1 build calls worth of tokens/time.
    CANDIDATE_CAP = 8  # deliberate code-level ceiling; local models first

    def _candidate_count(self) -> int:
        raw = self.config.raw.get("pipeline", {}).get("candidates", 1)
        try:
            count = int(raw)
        except (TypeError, ValueError):
            return 1
        return max(1, min(count, self.CANDIDATE_CAP))

    def _business_canvas_on(self) -> bool:
        # M99: business model canvas (MaRGen, arXiv:2508.01370) - on by
        # default; pipeline config `business_canvas: false` skips it.
        return bool(self.config.raw.get("pipeline", {}).get("business_canvas", True))

    def _run_business_canvas(
        self,
        state: RunState,
        research_output: str,
        model: str,
        temperature: float,
        market_results: Optional[List[dict]] = None,
        market_provider: str = "",
    ) -> None:
        # Multi-agent business analysis (MaRGen, Koshkin et al.,
        # arXiv:2508.01370): right after the technical research, the
        # researcher drafts the business of the product idea itself in
        # Arabic - segments, problem, value, channels, revenue, costs,
        # competitors, MVP scope. Later stages read it via _context.
        role = ROLE_BY_KEY["researcher"]
        messages: List[Message] = [
            {"role": "system", "content": role.system_prompt},
            {
                "role": "user",
                "content": (
                    f"CLIENT IDEA:\n{state.idea}\n\nRESEARCH NOTE:\n"
                    + research_output[:4000]
                    + "\n\nWrite the BUSINESS MODEL CANVAS for this idea, in "
                    "Arabic, as markdown with exactly these sections: "
                    "شرائح العملاء، المشكلة، القيمة المقترحة، القنوات، "
                    "نموذج الإيرادات، محركات التكلفة، المنافسون، نطاق الـ MVP. "
                    "Be specific to THIS idea; no generic filler."
                    + (MOSCOW_PROMPT if self._moscow_on() else "")
                    + (INVESTOR_PROMPT if self._investor_view_on() else "")
                ),
            },
        ]
        if state.client:
            messages.append(
                {"role": "user", "content": "CLIENT PROFILE:\n" + state.client}
            )
        grounded = bool(market_results)
        if grounded:
            # M100: retrieval-grounded competitors (RAG, Lewis et al.,
            # arXiv:2005.11401 - same grounding the memory store uses): the
            # المنافسون section names the competitors the live search
            # actually returned instead of the model's parametric memory.
            messages.append(
                {
                    "role": "user",
                    "content": format_market_for_prompt(market_results, market_provider)
                    + "\n\nGround the المنافسون (competitors) section in THESE "
                    "live results: name the real competitors found above with "
                    "what makes each one a threat. Do not invent competitors "
                    "when real ones are listed here.",
                }
            )
        try:
            canvas, _model_used = self._chat_with_fallback(
                state, "researcher", model, messages, temperature
            )
        except LLMError:
            # an auxiliary artifact must never sink the run (M71 posture)
            self._activity(
                state, "كانفس البيزنس: الموديل مردّش - الجولة مكملة من غيره"
            )
            return
        if not canvas.strip():
            return
        if self._number_grounding_on():
            sources = "\n".join(
                [state.idea, state.client or "", research_output]
                + [
                    f"{r.get('title', '')} {r.get('snippet', '')} {r.get('content', '')}"
                    for r in (market_results or [])
                    if isinstance(r, dict)
                ]
            )
            canvas, n_flagged = flag_ungrounded_numbers(canvas, sources)
            if n_flagged:
                self._activity(
                    state,
                    f"الكانفس: {n_flagged} رقم مش موجود في الفكرة ولا البحث "
                    "اتعلّم «تقدير غير مصدَّر»",
                )
        self._save_artifact(state, "research", CANVAS_FILE, canvas)
        self._lift_investor_view(state, canvas)
        self._audit_moscow(state, canvas)
        if grounded:
            self._activity(
                state,
                f"الباحث كتب كانفس البيزنس للفكرة (01a) - المنافسون من "
                f"{len(market_results)} نتائج بحث حقيقية",
            )
        else:
            self._activity(state, "الباحث كتب كانفس البيزنس للفكرة (01a)")

    def _known_gaps_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("known_gaps", True))

    def _append_known_gaps(self, state: RunState, output: str) -> str:
        # M114: the client report always discloses what the run's OWN
        # records show is unfinished. Overstated task success is the most
        # common unfaithful-report type in real coding-agent work
        # (arXiv:2611.25760, 37.24% of 435 sampled reports had at least one
        # unfaithful claim), and failed attempts or open risks vanish from
        # reports so a supervisor never hears of them (CTXGAP,
        # arXiv:2610.20003). Our adaptation is deterministic and zero-call:
        # the gaps come from run files, not from the model, and are
        # appended under a fixed heading; neither paper's detector or
        # rewrite method is used, so their numbers do not transfer.
        gaps = known_gaps(state)
        if not gaps or KNOWN_GAPS_HEADING in output:
            return output
        self._activity(state, f"التقرير: اتضاف قسم حدود معروفة ({len(gaps)})")
        return (
            output.rstrip()
            + f"\n\n{KNOWN_GAPS_HEADING}\n"
            + "\n".join(f"- {g}" for g in gaps)
            + "\n"
        )

    A11Y_FILE = "08c-a11y-audit.md"

    def _run_a11y_audit(self, state: RunState) -> None:
        # M118: local accessibility lint of delivered HTML (a11y.py,
        # arXiv:2503.15885). Report-only; no HTML means no file.
        if not bool(self.config.raw.get("pipeline", {}).get("a11y_audit", True)):
            return
        findings = a11y_audit(state.dir / "deliverable")
        target = state.dir / self.A11Y_FILE
        if not findings:
            target.unlink(missing_ok=True)
            return
        lines = ["# فحص إتاحة الواجهة (HTML)", ""]
        lines += [f"- {p}: {f}" for p, f in findings[:40]]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._activity(state, f"فحص الإتاحة: {len(findings)} ملاحظة في واجهة HTML (08c)")

    def _number_grounding_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("number_grounding", True))

    def _moscow_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("moscow", True))

    def _audit_moscow(self, state: RunState, canvas: str) -> None:
        # M113: count the MoSCoW tags the model put on the MVP scope and
        # record it (transparency, never blocking).
        if not self._moscow_on():
            return
        counts = moscow_counts(canvas)
        if not sum(counts.values()):
            self._activity(state, "ترتيب نطاق الـ MVP: الموديل ما وسمش بنود بـ MUST/SHOULD/COULD")
            return
        self._activity(
            state,
            "ترتيب نطاق الـ MVP (MoSCoW): "
            f"{counts['MUST']} MUST، {counts['SHOULD']} SHOULD، {counts['COULD']} COULD",
        )

    def _investor_view_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("investor_view", True))

    def _lift_investor_view(self, state: RunState, canvas: str) -> None:
        # M111: lift the investor case and the riskiest-assumption test out
        # of the canvas into 01c-investor-view.md. Tolerant: a model that
        # skipped the sections just means no file (logged).
        if not self._investor_view_on():
            return
        view = extract_investor_view(canvas)
        if not view:
            self._activity(state, "رؤية المستثمر: الموديل ما كتبش الأقسام دي")
            return
        self._save_artifact(state, "research", INVESTOR_FILE, view)
        verdict = investor_verdict(view)
        self._activity(
            state,
            "رؤية المستثمر اتكتبت (01c)"
            + (f" - الحكم: {verdict}" if verdict else ""),
        )

    DOCSTRING_FILE = "08b-docstring-audit.md"
    SUGGESTIONS_FILE = "suggestions.json"

    def _run_suggestions(self, state: RunState) -> None:
        # M110: after delivery the reviewer proposes modifications to what
        # was built and the CLIENT approves or rejects each one in the app
        # (human approval gate, as in HULA, Takerngsaksiri et al.,
        # arXiv:2411.12924). Nothing is applied automatically: approved
        # items only become 09-approved-changes.md and, on request, the
        # brief of a follow-up run (the user-request -> clarified spec ->
        # new functionality loop of ReqEvolve, Fahim & Ferrari,
        # arXiv:2609.10590, adapted: ours is a plain follow-up run, not
        # runtime self-evolution). Capped at 5 items because showing
        # fewer, likelier-useful suggestions is the point of CDHF (Mozannar
        # et al., arXiv:2306.04930); its warning that using acceptance as a
        # reward degrades quality is why decisions are NOT fed back into
        # prompts. pipeline.suggestions: false opts out.
        if not bool(self.config.raw.get("pipeline", {}).get("suggestions", True)):
            return
        readme_path = state.dir / "deliverable" / "README.md"
        readme = (
            readme_path.read_text(encoding="utf-8")[:3000]
            if readme_path.exists()
            else ""
        )
        role = ROLE_BY_KEY["reviewer"]
        messages: List[Message] = [
            {"role": "system", "content": role.system_prompt},
            {
                "role": "user",
                "content": (
                    f"CLIENT IDEA:\n{state.idea}\n\nDELIVERED FILES:\n"
                    f"{_deliverable_listing(state)}\n\nDELIVERY README:\n"
                    f"{readme}\n\nIMPROVEMENT PROPOSALS: propose 3 to 5 "
                    "concrete modifications to the delivered product that "
                    "the client may approve or reject (an improvement or a "
                    "missing piece). Write in Arabic, one per line, exactly "
                    "in this format and nothing else:\n"
                    "- [HIGH|MED|LOW] short title :: one-sentence reason"
                ),
            },
        ]
        try:
            text, _m = self._chat_with_fallback(
                state,
                "reviewer",
                self.config.model_for("reviewer"),
                messages,
                self.config.temperature_for("reviewer"),
            )
        except LLMError:
            self._activity(state, "اقتراحات التعديل: الموديل مردّش - الجولة مكملة")
            return
        items = parse_suggestions(text)
        if not items:
            self._activity(state, "اقتراحات التعديل: مفيش اقتراحات مقروءة")
            return
        (state.dir / self.SUGGESTIONS_FILE).write_text(
            json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._activity(
            state, f"الموديل اقترح {len(items)} تعديل - في انتظار موافقتك في صفحة الجولة"
        )

    def _run_docstring_audit(self, state: RunState) -> None:
        # M109: docstring completeness audit. DocAgent (Yang et al.,
        # arXiv:2504.08725) scores generated documentation on Completeness
        # (missing parameter/return descriptions are the first failure it
        # names). We ship only that criterion as a local, model-free check
        # over the delivered code (ast); the paper's multi-agent generation
        # is NOT used. Reports gaps, changes nothing, never blocks a run.
        if not bool(self.config.raw.get("pipeline", {}).get("docstring_audit", True)):
            return
        import ast

        root = state.dir / "deliverable"
        if not root.is_dir():
            return
        total = documented = complete = 0
        gaps: List[str] = []
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(root).as_posix()
            if rel.startswith("tests/") or "/tests/" in rel or path.name.startswith("test_"):
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, ValueError, OSError):
                continue
            for node in ast.walk(tree):
                if not isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                ):
                    continue
                if node.name.startswith("_"):
                    continue
                total += 1
                doc = ast.get_docstring(node)
                if not doc:
                    gaps.append(f"- {rel}:{node.lineno} `{node.name}`: بدون docstring")
                    continue
                documented += 1
                if isinstance(node, ast.ClassDef):
                    complete += 1
                    continue
                names = [
                    a.arg
                    for a in node.args.args + node.args.kwonlyargs
                    if a.arg not in ("self", "cls")
                ]
                miss = [n for n in names if n not in doc]
                if miss:
                    gaps.append(
                        f"- {rel}:{node.lineno} `{node.name}`: الـ docstring "
                        f"مش بتذكر: {', '.join(miss)}"
                    )
                else:
                    complete += 1
        if not total:
            return
        report = (
            "# فحص اكتمال التوثيق (docstrings)\n\n"
            f"- عام (public): {total}\n"
            f"- موثّق: {documented}\n"
            f"- موثّق بالكامل (كل المعاملات مذكورة): {complete}\n\n"
        )
        report += ("## الفجوات\n" + "\n".join(gaps[:40]) + "\n") if gaps else "مفيش فجوات.\n"
        self._save_artifact(state, "delivery", self.DOCSTRING_FILE, report)
        self._activity(
            state,
            f"فحص التوثيق: {complete}/{total} دوال وكلاسات موثّقة بالكامل (08b)",
        )

    ASSUMPTIONS_FILE = "01b-assumptions.md"

    def _clarify_on(self) -> bool:
        # M108: on by default; pipeline config `clarify: false` skips it.
        return bool(self.config.raw.get("pipeline", {}).get("clarify", True))

    def _save_assumptions(self, state: RunState, research_output: str) -> None:
        # ClarifyGPT (Mu et al., arXiv:2310.10996): lift the researcher's
        # open questions + assumptions into their own artifact so the
        # client sees what the team guessed. Tolerant of small models
        # that skip the section.
        if not self._clarify_on():
            return
        import re

        m = re.search(
            r"^## OPEN QUESTIONS AND ASSUMPTIONS\s*\n(.+?)(?:\n## |\Z)",
            research_output,
            re.M | re.S,
        )
        if not m or not m.group(1).strip():
            self._activity(
                state, "الباحث ما كتبش الأسئلة المفتوحة والافتراضات - الجولة مكملة"
            )
            return
        body = "## OPEN QUESTIONS AND ASSUMPTIONS\n" + m.group(1).strip() + "\n"
        self._save_artifact(state, "research", self.ASSUMPTIONS_FILE, body)
        self._activity(
            state, "الأسئلة المفتوحة والافتراضات اتسجلت (01b) - راجعها لو فيها غلط"
        )

    def _metamorphic_on(self) -> bool:
        # M107: on by default; pipeline config `metamorphic_tests: false`.
        return bool(
            self.config.raw.get("pipeline", {}).get("metamorphic_tests", True)
        )

    def _audit_metamorphic(self, state: RunState, qa_output: str) -> None:
        # Count the relation tests the QA actually wrote (M107). Honest
        # reporting either way - a small model that writes none is told on.
        if not self._metamorphic_on():
            return
        n = qa_output.count("# METAMORPHIC")
        if n:
            self._activity(
                state, f"اختبارات العلاقات (ميتامورفيك): {n} اختبار في نتيجة الـ QA"
            )
        else:
            self._activity(
                state, "الـ QA ما كتبش اختبارات علاقات (ميتامورفيك) - مسجّل للشفافية"
            )

    PERCEIVED_SPEC_FILE = "04c-perceived-spec.md"
    PRODUCT_FIT_FILE = "05p-product-fit.md"

    def _spec_align_on(self) -> bool:
        # M105: on by default; pipeline config `spec_align: false` skips it.
        return bool(self.config.raw.get("pipeline", {}).get("spec_align", True))

    def _save_perceived_spec(self, state: RunState, build_output: str) -> None:
        # Specine (Tian & Chen, arXiv:2509.01313): keep the dev's restated
        # perceived spec as an artifact; the reviewer checks alignment
        # against it. Tolerant: small models sometimes skip the section,
        # and the run simply continues without it.
        if not self._spec_align_on():
            return
        import re

        m = re.search(
            r"^## PERCEIVED SPEC\s*\n(.+?)(?:\n## |\Z)",
            build_output,
            re.M | re.S,
        )
        if not m or not m.group(1).strip():
            self._activity(
                state, "المبرمج ما كتبش المواصفة المدركة - الجولة مكملة من غيرها"
            )
            return
        spec = "## PERCEIVED SPEC\n" + m.group(1).strip() + "\n"
        self._save_artifact(state, "build", self.PERCEIVED_SPEC_FILE, spec)
        self._activity(
            state, "المواصفة المدركة اتكتبت (04c) - المراجع هيفحص المحاذاة"
        )

    def _product_fit_on(self) -> bool:
        # M101: on by default; pipeline config `product_fit: false` skips it.
        return bool(self.config.raw.get("pipeline", {}).get("product_fit", True))

    def _run_product_fit(self, state: RunState) -> None:
        # M101: post-build product-fit check - requirements traceability
        # extended from user stories to the business scope (ReqToCode,
        # arXiv:2603.13999): the reviewer compares what actually got built
        # with the canvas's MVP scope and records, in Arabic, what is in
        # scope, what got built outside it, and what the MVP is missing.
        if not self._product_fit_on():
            return
        canvas = _canvas_text(state)
        if not canvas:
            return  # no canvas this run: skip quietly
        readme_path = state.dir / "deliverable" / "README.md"
        readme = (
            readme_path.read_text(encoding="utf-8")[:3000]
            if readme_path.exists()
            else ""
        )
        role = ROLE_BY_KEY["reviewer"]
        messages: List[Message] = [
            {"role": "system", "content": role.system_prompt},
            {
                "role": "user",
                "content": (
                    f"CLIENT IDEA:\n{state.idea}\n\nBUSINESS MODEL CANVAS "
                    f"(the MVP scope is defined here):\n{canvas}\n\n"
                    f"DELIVERED FILES:\n{_deliverable_listing(state)}\n\n"
                    f"DELIVERY README:\n{readme}\n\n"
                    "Compare the delivered product with the MVP scope in the "
                    "canvas and write the PRODUCT FIT CHECK in Arabic, as "
                    "markdown with exactly these sections: داخل نطاق الـ MVP، "
                    "خارج النطاق (حاجات اتبنت ومش في الـ MVP)، ناقص من الـ "
                    "MVP، وملخص الحكم (ينتهي بـ Fit: YES أو PARTIAL أو NO). "
                    "If the canvas tags MVP lines [MUST]/[SHOULD]/[COULD], a "
                    "missing [MUST] line means Fit cannot be YES."
                ),
            },
        ]
        try:
            fit, _model_used = self._chat_with_fallback(
                state,
                "reviewer",
                self.config.model_for("reviewer"),
                messages,
                self.config.temperature_for("reviewer"),
            )
        except LLMError:
            self._activity(
                state, "فحص ملاءمة المنتج: الموديل مردّش - الجولة مكملة من غيره"
            )
            return
        if not fit.strip():
            return
        self._save_artifact(state, "delivery", self.PRODUCT_FIT_FILE, fit)
        self._activity(state, "فحص ملاءمة المنتج لنطاق الـ MVP اتكتب (05p)")

    def _debate_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("debate", False))

    # -- stage-output validation (M40) --------------------------------------
    # Technique: Reflexion (Shinn et al., 2023, arXiv:2303.11366). Stage
    # outputs are checked against explicit structural criteria; failures go
    # back to the role as feedback and the stage retries, bounded. Whatever
    # remains after the last retry is kept AND recorded - never hidden.
    VALIDATE_RETRY_CAP = 4

    def _validate_outputs(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("validate_outputs", True))

    # -- per-language code map (M41) ----------------------------------------
    # Grounding: RepoGraph (ICLR 2025, arXiv:2410.14684) + the aider
    # repo-map pattern - agents navigate the codebase through a compact
    # structural map instead of reading raw files. Pure-python v1.
    def _code_map_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("code_map", True))

    def _security_audit_on(self) -> bool:
        # M161: the entry-point security audit (wukala/audit.py). Pure local
        # read of the deliverable, zero model calls here; the model-assisted
        # verification is the explicit `wukala audit` command.
        # pipeline.security_audit: false opts out.
        return bool(self.config.raw.get("pipeline", {}).get("security_audit", True))

    def _run_security_audit(self, state: RunState) -> None:
        """Write 11-security-audit.md for the current deliverable. Never
        blocks or fails a run, never edits the deliverable."""
        from . import audit

        deliv = state.dir / "deliverable"
        if not deliv.is_dir():
            return
        try:
            result = audit.run_audit(deliv)
            audit.write_outputs(result, state.dir)
            self._activity(state, audit.summary_line(result))
        except Exception as exc:  # noqa: BLE001 - an audit bug must not fail a run
            self._activity(
                state, f"الفحص الأمني اتخطى: حصل خطأ ({type(exc).__name__}) - الجولة كملت عادي"
            )

    def _static_gate_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("static_gate", True))

    def _run_memory_on(self) -> bool:
        return bool(self.config.raw.get("pipeline", {}).get("run_memory", True))

    def _validate_retries(self) -> int:
        raw = self.config.raw.get("pipeline", {}).get("validate_retries", 2)
        try:
            n = int(raw)
        except (TypeError, ValueError):
            return 2
        return max(0, min(n, self.VALIDATE_RETRY_CAP))

    def _run_competition(
        self, state: RunState, base_messages: List[Message], model: str, temperature: float
    ) -> str:
        """N independent solutions, optional cross-critique, judged winner."""
        count = self._candidate_count()
        self._activity(
            state,
            f"مناظرة البناء بدأت: {count} متسابقين "
            f"(التكلفة ≈ {count + 1} أضعاف البناء العادي)",
        )
        cand_dir = state.dir / "candidates"
        cand_dir.mkdir(parents=True, exist_ok=True)
        outputs: List[str] = []
        for i in range(1, count + 1):
            self._activity(state, f"المتسابق {i}/{count} بيشتغل...")
            out, model = self._chat_with_fallback(
                state, "dev", model, base_messages, temperature
            )
            outputs.append(out)
            (cand_dir / f"candidate-{i}.md").write_text(out, encoding="utf-8")
            self._activity(state, f"المتسابق {i} خلّص حلّه")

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
                    state, "dev", model, critique_messages, temperature
                )
                (cand_dir / f"debate-{i}.md").write_text(critique, encoding="utf-8")
            self._activity(state, "جولة المناظرة خلصت — كل متسابق علّق على زمايله")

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
            state, "reviewer", model, judge_messages, temperature
        )
        (cand_dir / "judge-verdict.md").write_text(verdict, encoding="utf-8")

        import re as _re

        match = _re.search(r"WINNER:\s*(\d+)", verdict)
        winner = int(match.group(1)) if match else 0
        if not 1 <= winner <= count:
            winner = 1
            self._activity(
                state, "حكم المناظرة ماختارش رقم واضح — المتسابق 1 اتختار افتراضياً"
            )
        scores = _re.search(r"SCORES:[^\n]*", verdict)
        self._activity(
            state,
            f"الحكم اختار المتسابق {winner} من {count}"
            + (f" — {scores.group(0)}" if scores else ""),
        )
        header = (
            f"Competition build: {count} candidates, judge picked candidate "
            f"{winner}. Full verdict in candidates/judge-verdict.md; all "
            "candidates kept under candidates/."
        )
        return header + "\n\n" + outputs[winner - 1], model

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
        stack_suffix = self._stack_suffix(state)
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
                    '{\"path\": \"relative/path\", \"description\": \"one line\"} '
                    "covering every file the team must write. No prose."
                    + (
                        " The build has TWO parts: a "
                        + state.stack
                        + " backend (JSON API) and a "
                        + state.stack_frontend
                        + " "
                        + self._second_team_label(state)
                        + " - plan files for both, backend files first."
                        if state.stack_frontend
                        else ""
                    )
                ),
            },
        ]
        plan_text, model = self._chat_with_fallback(
            state, "dev", model, plan_messages, temperature
        )
        plan = _parse_file_plan(plan_text)
        dev_count = self._dev_count()
        if len(plan) < 2:
            self.progress("file plan unusable; falling back to a single dev")
            return self._chat_with_fallback(
                state, "dev", model, base_messages, temperature
            )

        back_profile = (
            profile_for(state.stack, api=state.stack_api) if state.stack else None
        )
        back_roster = (
            list(back_profile.members)
            if back_profile and back_profile.members
            else []
        )
        front_roster = (
            list(profile_for(state.stack_frontend).members)
            if state.stack_frontend
            else []
        )
        # one merged roster, backend members first (M49): file routing then
        # prefers the backend member on .py/.php paths and backend-style
        # dirs, the frontend member otherwise - so "api" inside src/api.js
        # never steals a React file into a Django bucket
        roster = back_roster + front_roster
        back_count = len(back_roster)
        if roster:
            # route every planned file to its responsible member over the
            # full roster; unmatched files round-robin across matched members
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
                        # client-side extensions always stay with the second
                        # team, even under backend-looking dirs (M50: a
                        # flutter models/ dir must never route to Django)
                        if path_l.endswith(
                            (".kt", ".kts", ".dart", ".jsx", ".tsx", ".swift")
                        ):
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
                    # (tie resolved above)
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
            # cap active members at dev_count: smallest buckets merge into
            # the remaining members (they still own the responsibility)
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
            roster = "، ".join(
                f"{m.title_ar} ({len(buckets[i])} ملف)"
                for i, m in enumerate(members)
                if i < len(buckets)
            )
            self._activity(state, f"فريق البناء: {roster}")

        contract_text = ""
        if front_roster:
            cpath = state.dir / "04b-api-contract.md"
            if cpath.exists():
                contract_text = cpath.read_text(encoding="utf-8")

        results: List[Optional[str]] = [None] * len(buckets)
        errors: List[Optional[BaseException]] = [None] * len(buckets)

        def work(
            i: int,
            files: List[dict],
            map_snapshot: str = "",
            is_frontend: bool = False,
        ) -> None:
            assignment = "\n".join(f"- {f['path']}: {f.get('description', '')}" for f in files)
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
                    state, "dev", model, messages, temperature
                )
            except BaseException as exc:  # noqa: BLE001 - surfaced to the caller
                errors[i] = exc

        if self._code_map_on():
            # Live map build (M43, user steering 1:49 AM): members run
            # SEQUENTIALLY; each member's finished files join a growing map
            # that feeds the NEXT member's prompt, so later members write
            # against interfaces that actually exist (imports, signatures).
            # Ollama serializes requests anyway, so no wall-clock cost on
            # the default local setup. Seeded from any prior build round.
            written: Dict[str, str] = {}
            prior = state.dir / "deliverable"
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
                    target = state.dir / "deliverable" / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8")
                self._activity(
                    state,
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
        root = deliv.resolve()
        for rel, content in files:
            target = deliv / rel
            try:
                # M128: a file "a" followed by "a/b" (or a symlink) must not
                # crash the run or write outside the deliverable.
                if not target.resolve().is_relative_to(root):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
            except OSError:
                continue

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


    _SKIP_DEFAULT = (
        "SKIPPED: automated test execution is OFF by default. Running the tests "
        "means running AI-generated code, so this tool never executes them on "
        "your machine unless you deliberately enable it. The QA verdict above "
        "is the agent reading the code, not an executed result. To enable: set "
        'pipeline.run_tests to true and pipeline.test_runner to "docker" '
        '(isolated container, no network) - or "host" only after reviewing the '
        "risk, which also needs pipeline.allow_host_execution: true.\n"
    )

    def _maybe_run_tests(self, state: RunState) -> tuple:
        """Returns (outcome, log): outcome is passed | failed | skipped.

        Executing generated tests is executing generated code, so the default
        is to skip honestly rather than pass silently.
        """
        pipe = self.config.raw.get("pipeline", {})
        if not pipe.get("run_tests", False):
            return "skipped", self._SKIP_DEFAULT
        runner = pipe.get("test_runner", "none")
        if runner == "docker":
            return self._run_tests_docker(state, pipe)
        if runner == "host":
            if not pipe.get("allow_host_execution", False):
                return "skipped", (
                    'SKIPPED: test_runner is "host" but pipeline.allow_host_execution '
                    "is not true. Host execution runs AI-generated code with your "
                    "user's full filesystem and network permissions; set the flag "
                    "only if you understand and accept that.\n"
                )
            return self._run_tests_host(state, pipe)
        return "skipped", (
            f'SKIPPED: pipeline.test_runner is {runner!r}; expected "docker" or "host".\n'
        )

    # The docker isolation flags live here in code, never in the config.
    # pipeline.test_command only replaces what runs INSIDE the container
    # (everything after the image name); it cannot touch the docker run
    # flags, because docker parses flags only before the image name.
    _DOCKER_IMAGE = "python:3.11-slim"
    _DOCKER_DEFAULT_CMD = ["python", "-m", "unittest", "discover", "-s", ".", "-p", "test_*.py"]
    # M82: sandbox resource caps and hardening flags, pinned in code
    # like every other docker flag (OWASP Docker Security Cheat Sheet,
    # RULE #2 unprivileged user, RULE #3 --cap-drop ALL +
    # no-new-privileges, RULE #7 limit resources; Docker's own resource
    # constraints docs). A runaway generated test - infinite loop,
    # fork bomb, memory eater - must never take the host down with it
    # (CWE-770 on the tool itself). Declined plainly: an explicit
    # seccomp profile (docker's default profile already restricts
    # syscalls; a custom one breaks legitimate test code), and --init
    # (extra daemon dependency; the timeout force-remove below owns
    # cleanup).
    _DOCKER_LIMITS = [
        "--memory", "512m",      # OOM kills the container, not the host
        "--cpus", "2",           # CPU cap: a spin loop costs 2 cores max
        "--pids-limit", "256",   # fork-bomb cap
        "--cap-drop", "ALL",     # no linux capabilities at all
        "--security-opt", "no-new-privileges",  # no setuid escalation
        "--user", "65534:65534",  # nobody: unprivileged inside
    ]

    def _run_tests_docker(self, state: RunState, pipe: dict) -> tuple:
        docker = shutil.which("docker")
        if not docker:
            return "skipped", (
                'SKIPPED: test_runner is "docker" but docker was not found on PATH. '
                "Install Docker or switch test_runner.\n"
            )
        deliv = (state.dir / "deliverable").resolve()
        from .config import int_setting

        timeout = int_setting(pipe, "test_timeout", 300, minimum=1)
        container_cmd = pipe.get("test_command")
        if not container_cmd:
            container_cmd = self._DOCKER_DEFAULT_CMD
        elif isinstance(container_cmd, str):
            container_cmd = shlex.split(container_cmd)
        container_cmd = [str(arg) for arg in container_cmd]
        name = f"wukala-test-{state.dir.name}"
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
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except FileNotFoundError as exc:
            return "skipped", f"SKIPPED: could not start the docker runner ({exc}).\n"
        except subprocess.TimeoutExpired:
            # M82: killing the docker CLI does NOT stop the container -
            # a timed-out test would keep spinning forever. Force-remove
            # the named container (best effort).
            try:
                subprocess.run(
                    [docker, "rm", "-f", name],
                    capture_output=True,
                    timeout=30,
                )
            except Exception:
                pass
            return "failed", (
                "test run timed out; the container was force-removed\n"
            )
        log = proc.stdout + proc.stderr
        if "Ran 0 tests" in log:
            return "skipped", log + "\n(no automated tests found in the deliverable)\n"
        return ("passed" if proc.returncode == 0 else "failed"), log

    def _run_tests_host(self, state: RunState, pipe: dict) -> tuple:
        """Host execution: generated code runs with this user's permissions.

        Only reachable when run_tests AND allow_host_execution are both true.
        """
        deliv = state.dir / "deliverable"
        from .config import int_setting

        timeout = int_setting(pipe, "test_timeout", 300, minimum=1)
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
                timeout=timeout,
            )
            log = proc.stdout + proc.stderr
            if "Ran 0 tests" in log:
                return "skipped", log + "\n(no automated tests found; QA verdict only)\n"
            return ("passed" if proc.returncode == 0 else "failed"), log
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            return "skipped", f"could not execute tests ({exc}); QA verdict only\n"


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



_SUGGESTION_RE = re.compile(
    r"^\s*(?:[-*\u2022]|\d+[.)])\s*(?:\[\s*([A-Za-z]+)\s*\])?\s*(.+?)\s*(?:::\s*(.+))?$"
)


def parse_suggestions(text: str, limit: int = 6) -> List[dict]:
    """Parse the reviewer's proposal lines into pending suggestions (M110).
    Tolerant: lines that do not look like a list item are ignored."""
    items: List[dict] = []
    for line in (text or "").splitlines():
        m = _SUGGESTION_RE.match(line)
        if not m:
            continue
        prio = (m.group(1) or "MED").upper()
        if prio not in ("HIGH", "MED", "LOW"):
            prio = "MED"
        title = m.group(2).strip()
        if len(title) < 3:
            continue
        items.append(
            {
                "id": f"s{len(items) + 1}",
                "priority": prio,
                "title": title[:160],
                "reason": (m.group(3) or "").strip()[:300],
                "status": "pending",
            }
        )
        if len(items) >= limit:
            break
    return items
