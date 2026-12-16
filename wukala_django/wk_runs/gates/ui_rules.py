"""The dashboard rules, checked mechanically on the built page (UI review gate).

The rules live in `wk_teams/rules` (area "Dashboard") and reach the design,
build, review and QA prompts through the rules map. Text in a prompt is not
enough on its own: this gate reads the files a build produced and fails the
page when it breaks a rule that a pattern can see.

Only what a pattern can prove is checked. "One metric leads" is checked through
the `data-primary` marker the rule asks for, and an icon-tile row through the
class names the rule names - a rule that needs taste stays with the reviewer.

Findings are written to `07c-ui-rules.md` next to the static gate's report and
appended to that report when it exists, so the same repair pass that fixes
static findings fixes these.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List

FRONTEND_SUFFIXES = (".html", ".htm", ".jinja", ".jinja2", ".j2", ".css", ".scss",
                     ".jsx", ".tsx", ".js", ".vue", ".svelte")

GRADIENT_RE = re.compile(r"(?i)\b(linear|radial|conic)-gradient\(")
SHADOW_RE = re.compile(r"(?i)box-shadow\s*:")
METRIC_RE = re.compile(r"(?i)data-metric|class\s*=\s*[\"'][^\"']*\bmetric\b|"
                       r"\bkpi\b|stat-card")
PERIOD_RE = re.compile(r"(?i)data-period|\bperiod\b|last\s+\d+\s+days|this month|"
                       r"since launch|الفترة|آخر\s+\d+|الشهر ده|من أول")
TABULAR_RE = re.compile(r"(?i)tabular-nums|font-variant-numeric")
PRIMARY_RE = re.compile(r"(?i)data-primary|class\s*=\s*[\"'][^\"']*\bprimary\b")
ICON_TILES_RE = re.compile(r"(?i)icon-tile|icon-grid|tile-grid")
CHART_HINT_RE = re.compile(r"(?i)<svg|chart|data-series|plot")
# Data-display rules (the dashboard reel, Dec 16): what the page shows when the
# real data arrives, not how it is styled.
DATE_SLASH_RE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?![\d/])")
MONTH_NAME_RE = re.compile(
    r"(?i)يناير|فبراير|مارس|أبريل|ابريل|مايو|يونيو|يوليو|أغسطس|اغسطس|سبتمبر|"
    r"أكتوبر|اكتوبر|نوفمبر|ديسمبر|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
)
NAN_RE = re.compile(r"(?<![A-Za-z_.])(?:NaN|-?Infinity|undefined%|null%)(?![A-Za-z_])")
BIG_DECIMAL_RE = re.compile(r"\b\d{1,3}(?:,\d{3})+\.\d{2}\b")
DOWN_RE = re.compile(r"[−\-]\s?\d|▼|↓|انخفض|نزل|هبوط")
SUCCESS_RE = re.compile(r"(?i)success|positive|\bup\b|green|أخضر|زيادة|ارتفاع")
NAME_ELLIPSIS_RE = re.compile(
    r"(?i)([.#][\w-]*(?:name|person|customer|client|student|user|اسم|عميل|طالب)[\w-]*)"
    r"\s*\{[^}]*text-overflow\s*:\s*ellipsis"
)
NAME_TRUNCATE_RE = re.compile(
    r"(?i)<[^>]*class\s*=\s*[\"'][^\"']*(?:name|اسم)[^\"']*truncate[^\"']*[\"'][^>]*>"
)
TITLE_RE = re.compile(r"(?i)\btitle\s*=")


def _markup_text(body: str) -> str:
    """The page with script and style removed but tags kept: a colour lives in
    a class attribute, which the visible text does not carry."""
    return re.sub(r"(?is)<script.*?</script>|<style.*?</style>", " ", body)


def _visible_text(body: str) -> str:
    """The page as a reader sees it: scripts, styles and tags removed."""
    body = re.sub(r"(?is)<script.*?</script>|<style.*?</style>", " ", body)
    return re.sub(r"(?s)<[^>]+>", " ", body)


def _is_frontend(name: str) -> bool:
    return name.lower().endswith(FRONTEND_SUFFIXES)


def _line_of(text: str, needle: str) -> int:
    at = text.lower().find(needle.lower())
    if at < 0:
        return 0
    return text.count("\n", 0, at) + 1


def ui_findings(files: Iterable[tuple[str, str]]) -> List[dict]:
    """One finding per broken rule: {rule, path, line, message, message_ar}."""
    pages = [(p, b) for p, b in files if _is_frontend(p)]
    findings: List[dict] = []
    if not pages:
        return findings

    def add(rule: str, path: str, line: int, message: str, message_ar: str) -> None:
        findings.append(
            {"rule": rule, "path": path, "line": line,
             "message": message, "message_ar": message_ar}
        )

    # ui.no_gradient_decor - a gradient outside a chart is decoration
    for path, body in pages:
        if CHART_HINT_RE.search(body):
            continue
        m = GRADIENT_RE.search(body)
        if m:
            add(
                "ui.no_gradient_decor", path, _line_of(body, m.group(0)),
                "a gradient is used as decoration; a page, card or button is a "
                "flat colour - gradients only encode data inside a chart",
                "فيه جراديانت للزينة - الصفحة والكروت والزرار لون واحد مسطح، "
                "والجراديانت بس جوه الرسم البياني",
            )

    # ui.quiet_surfaces - shadows are for things that float
    shadow_files = [(p, b) for p, b in pages if SHADOW_RE.search(b)]
    shadows = sum(len(SHADOW_RE.findall(b)) for _, b in pages)
    if shadows > 2:
        path, body = shadow_files[0]
        add(
            "ui.quiet_surfaces", path, _line_of(body, "box-shadow"),
            f"{shadows} box-shadow rules: panels are separated by a 1px border "
            "and space, not by a shadow - keep shadows for a menu, a modal or a toast",
            f"{shadows} ظل في الصفحة - الألواح بتتفصل بحد 1px ومسافة، والظل "
            "للقوايم والموالد والتوست بس",
        )

    # ui.no_icon_tiles - a grid of coloured squares is decoration
    for path, body in pages:
        m = ICON_TILES_RE.search(body)
        if m:
            add(
                "ui.no_icon_tiles", path, _line_of(body, m.group(0)),
                "an icon-tile grid is used as decoration; an icon only appears "
                "when it carries meaning the text does not",
                "فيه صف مربعات أيقونات للزينة - الأيقونة تظهر بس لما تضيف معنى "
                "مش موجود في النص",
            )

    metrics = [(p, b) for p, b in pages if METRIC_RE.search(b)]
    if metrics:
        joined = "\n".join(b for _, b in pages)
        # ui.period_label - a number without its window is not a fact
        if not PERIOD_RE.search(joined):
            path, body = metrics[0]
            add(
                "ui.period_label", path, _line_of(body, "metric") or 1,
                "the metrics show no reporting period; every number carries the "
                "window it belongs to (last 7 days, this month, since launch)",
                "الأرقام من غير الفترة بتاعتها - لازم جنب كل رقم الفترة اللي "
                "بيتكلم عنها (آخر 7 أيام، الشهر ده، من أول ما بدأنا)",
            )
        # ui.tabular_numerals - stable widths so rows do not jump
        if not TABULAR_RE.search(joined):
            path, body = metrics[0]
            add(
                "ui.tabular_numerals", path, _line_of(body, "metric") or 1,
                "metric figures are not tabular; set font-variant-numeric: "
                "tabular-nums so values do not shift as they change",
                "أرقام المؤشرات مش بعرض ثابت - اضبط "
                "font-variant-numeric: tabular-nums عشان الصفوف ما تتزحلقش",
            )
        # ui.one_primary - exactly one metric leads. A single element can say
        # it twice (data-primary plus a "primary" class), so the explicit
        # marker wins when any page uses it
        marked = sum(len(re.findall(r"(?i)data-primary", b)) for _, b in pages)
        primaries = marked or sum(len(PRIMARY_RE.findall(b)) for _, b in pages)
        if primaries != 1:
            path, body = metrics[0]
            add(
                "ui.one_primary", path, _line_of(body, "metric") or 1,
                f"{primaries} metrics are marked data-primary; exactly one metric "
                "leads and the rest are secondary",
                f"{primaries} مؤشر متعلم عليه primary - لازم مؤشر واحد بس هو "
                "البطل والباقي ثانوي",
            )
    _data_rules(pages, add)
    return findings


def _data_rules(pages, add) -> None:
    """The five data-display rules: dates, first-run, big figures, deltas, names.

    Each is checked on what the page will actually show, so the finding names a
    real defect in the output rather than a style preference.
    """
    for path, body in pages:
        text = _visible_text(body)

        # ui.date_month_name - 12/08 is August to one reader, December to another
        for m in DATE_SLASH_RE.finditer(text):
            line = text[: m.start()].count("\n")
            around = text[max(0, m.start() - 40) : m.end() + 40]
            if MONTH_NAME_RE.search(around):
                continue
            add(
                "ui.date_month_name",
                path,
                line,
                f"the date «{m.group(0)}» has no month name; write it as "
                "8 ديسمبر or 2026-12-08 so it cannot be read two ways",
                f"التاريخ «{m.group(0)}» من غير اسم الشهر - اكتبه 8 ديسمبر "
                "أو 2026-12-08 عشان ما يتقريش غلط",
            )
            break

        # ui.empty_state_first_run - a first run shows a next step, not NaN
        m = NAN_RE.search(body)
        if m:
            add(
                "ui.empty_state_first_run",
                path,
                _line_of(body, m.group(0)),
                f"«{m.group(0)}» reaches the screen; a day with no data yet "
                "must show a next-step line instead of NaN, Infinity or undefined",
                f"«{m.group(0)}» بيظهر على الشاشة - اليوم اللي لسه مفيش فيه "
                "بيانات لازم يقول الخطوة الجاية بدل NaN أو Infinity",
            )

        # ui.kpi_abbreviate - a card holds 1.28 مليون, not 1,284,950.75
        for metric in METRIC_RE.finditer(body):
            window = body[metric.start() : metric.start() + 400]
            big = BIG_DECIMAL_RE.search(window)
            if big:
                add(
                    "ui.kpi_abbreviate",
                    path,
                    _line_of(body, big.group(0)),
                    f"the card shows {big.group(0)}; abbreviate it "
                    "(1.28 مليون) with no decimals and keep the exact value in "
                    "the table",
                    f"الكارت بيوري {big.group(0)} - اختصره (1.28 مليون) من غير "
                    "هللات، وسيب الرقم المضبوط في الجدول",
                )
                break

        # ui.delta_colour - a fall is never the success colour. Checked on the
        # markup, because the colour is a class, not visible text.
        markup = _markup_text(body)
        for down in DOWN_RE.finditer(markup):
            window = markup[max(0, down.start() - 200) : down.end() + 200]
            if SUCCESS_RE.search(window):
                add(
                    "ui.delta_colour",
                    path,
                    markup[: down.start()].count("\n"),
                    "a falling figure is shown with a success/green style; the "
                    "colour follows whether the change is good, and the sign "
                    "belongs in the text too",
                    "رقم نازل ومتلوّن بلون النجاح - اللون يتبع إذا التغيير كويس "
                    "ولا لأ، والإشارة تتكتب في النص كمان",
                )
                break

        # ui.names_not_clipped - a name is not cut mid-word
        markup_hit = NAME_TRUNCATE_RE.search(body)
        css_hit = NAME_ELLIPSIS_RE.search(body)
        m = None
        if markup_hit and not TITLE_RE.search(markup_hit.group(0)):
            m = markup_hit
        elif css_hit and not TITLE_RE.search(body):
            # the fix the rule names is a title attribute on the clipped value
            m = css_hit
        if m:
            add(
                "ui.names_not_clipped",
                path,
                _line_of(body, m.group(0)),
                "a name is clipped with an ellipsis; show the first and family "
                "name and put the full value in a title attribute",
                "الاسم بيتقص بنقط - اعرض الاسم الأول والعايلة، وحط الاسم كامل "
                "في title",
            )


def format_report(findings: List[dict]) -> str:
    if not findings:
        return "# UI rules (dashboard)\n\nمفيش مخالفة: الصفحة بتحترم قواعد التصميم.\n"
    lines = ["# UI rules (dashboard)", "",
             f"{len(findings)} finding(s):", ""]
    for f in findings:
        lines.append(f"- [{f['rule']}] {f['path']}:{f['line']} {f['message']}")
        lines.append(f"  {f['message_ar']}")
    return "\n".join(lines) + "\n"


def _deliverable_files(run) -> List[tuple[str, str]]:
    root = run.dir / "deliverable"
    if not root.exists():
        return []
    out: List[tuple[str, str]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        try:
            out.append((str(path.relative_to(root)), path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return out


def gate(engine, run, stage, output, messages, model, temperature, ctx=None):
    if stage not in ("build", "qa"):
        return output, model
    files = _deliverable_files(run)
    if not files:
        return output, model
    findings = ui_findings(files)
    report = format_report(findings)
    (run.dir / "07c-ui-rules.md").write_text(report, encoding="utf-8")
    if findings:
        engine._activity(
            run,
            f"قواعد التصميم: {len(findings)} مخالفة في الصفحة (07c-ui-rules.md)",
        )
    else:
        engine._activity(run, "قواعد التصميم: الصفحة سليمة")
    return output, model


def review_hook(engine, run, stage, messages, ctx=None):
    """Show the reviewer what the built page breaks, before it judges.

    The build's post gate can run before the deliverable files are all on
    disk; by review time they are, so the reviewer is the first reader who can
    be told - and a rejection from the reviewer is what sends the page back to
    the developer with the findings attached."""
    if stage != "review":
        return
    files = _deliverable_files(run)
    if not files:
        return
    findings = ui_findings(files)
    if not findings:
        return
    report = format_report(findings)
    (run.dir / "07c-ui-rules.md").write_text(report, encoding="utf-8")
    messages.append(
        {
            "role": "user",
            "content": "UI RULES (dashboard) - the built page breaks these; reject "
            "the change if they still hold:\n" + report,
        }
    )


def register(gates: dict, hooks: dict, post_gates: dict) -> None:
    hooks.setdefault("review", []).append(review_hook)
    for stage in ("build", "qa"):
        post_gates.setdefault(stage, []).append(gate)
