"""Third-party front-end skills, vendored verbatim (M164).

Ten free GitHub tools the user asked wukala to actually use when it designs
and builds a client's front end. What they really are decides where each one
lands:

* rules (skill packs) - the instruction files are copied here byte for byte
  from the pinned upstream commit, and the rules map loads the relevant ones
  for the design/build/review stages. Nothing is rewritten: the upstream text
  is the rule text.
* tools and services (a CLI, an MCP server, a list of free tiers, a component
  archive) - they are registered in TOOLS with what they are and how to reach
  them. wukala does not vendor their code.

Provenance for every vendored file is in ``vendor/SOURCES.json``: repository,
commit, path, license, byte size and sha256. ``verify()`` re-checks the
checksums, so a hand-edited or truncated file is caught instead of being
quietly sent to a model.

Licensing (checked at the pinned commit):

* Apache-2.0: impeccable, stitch-skills, agent-browser
* MIT: hallmark, ui-ux-pro-max, marketingskills, design-extract, galaxy
* transitions.dev: custom license. Use, modify and ship inside your own
  projects is allowed, including by a coding agent working for you; the one
  restriction is redistributing the transitions library itself as a competing
  product. wukala ships only that project's skill text, never the CSS
  library, and carries the license file next to it.
* free-for-dev: no license file at all, so nothing is copied from it. It is
  reachable as a link only.

Refresh: see ``vendor/README.md``.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VENDOR_DIR = Path(__file__).resolve().parent / "vendor"
SOURCES_FILE = VENDOR_DIR / "SOURCES.json"

# How much vendored text one stage may carry. A small local model has a few
# thousand tokens of context; a 39 KB skill file would eat all of it. Each
# entry is cut at the budget with an explicit marker (never silently), and
# the full file stays on disk with its upstream URL in the prompt.
DEFAULT_BUDGET = 6000

DESIGN = ("design",)
DESIGN_BUILD = ("design", "build")
DESIGN_BUILD_REVIEW = ("design", "build", "review")

UI_TRIGGERS = (
    r"(?i)\bui\b|\bux\b|front.?end|interface|screen|website|web app|landing|"
    r"dashboard|component|design system|style guide|theme|layout|typograph|"
    r"واجهة|تصميم|داشبورد|لوحة تحكم|لوحة معلومات|مؤشرات|صفحة|موقع|متجر|شاشة|مكونات|ثيم|تنسيق|خط"
)
MOTION_TRIGGERS = (
    r"(?i)animat|transition|motion|micro.?interaction|hover|skeleton|shimmer|"
    r"أنيميشن|انيميشن|حركة|انتقال|تأثير|هوفر"
)
COPY_TRIGGERS = (
    r"(?i)\bcopy\b|copywrit|headline|tagline|landing page|hero|cta|call to action|"
    r"conversion|\bcro\b|seo|marketing|newsletter|pricing page|"
    r"نصوص|إعلان|اعلان|تسويق|عنوان|كوبي|تحويل|صفحة هبوط"
)
EXTRACT_TRIGGERS = (
    r"(?i)redesign|existing site|current site|brand|design tokens|extract|audit the design|"
    r"إعادة تصميم|موقع موجود|هوية|ألوان الموقع|الوان الموقع|استخراج"
)


@dataclass(frozen=True)
class Vendored:
    """One upstream skill file, copied verbatim, and when it is worth loading."""

    id: str
    tool: str
    title: str
    area: str
    stages: Tuple[str, ...]
    triggers: str
    entry: str            # path inside vendor/<tool>/
    repo: str
    commit: str
    license: str

    @property
    def path(self) -> Path:
        return VENDOR_DIR / self.tool / self.entry

    @property
    def url(self) -> str:
        return f"{self.repo}/blob/{self.commit}/{self.entry}"


REGISTRY: Tuple[Vendored, ...] = (
    Vendored(
        "frontend.impeccable", "impeccable", "Impeccable: the design bar",
        "Frontend", DESIGN_BUILD_REVIEW, UI_TRIGGERS,
        ".claude/skills/impeccable/SKILL.md",
        "https://github.com/pbakaus/impeccable",
        "39ae24459df910d1edbfc313ffe4ca2e5e1c53d4", "Apache-2.0",
    ),
    Vendored(
        "frontend.impeccable.floor", "impeccable", "Impeccable: the craft floor",
        "Frontend", DESIGN_BUILD_REVIEW, UI_TRIGGERS,
        ".claude/skills/impeccable/reference/craft-floor.md",
        "https://github.com/pbakaus/impeccable",
        "39ae24459df910d1edbfc313ffe4ca2e5e1c53d4", "Apache-2.0",
    ),
    Vendored(
        "frontend.hallmark", "hallmark", "Hallmark: the anti-AI-slop floor",
        "Frontend", DESIGN_BUILD_REVIEW, UI_TRIGGERS,
        "skills/hallmark/SKILL.md",
        "https://github.com/Nutlope/hallmark",
        "04977e15f3dfd6ee4b74c887dac3eb52665d6c92", "MIT",
    ),
    Vendored(
        "frontend.uiuxpro.design", "ui-ux-pro-max", "UI UX Pro Max: design system",
        "Frontend", DESIGN_BUILD, UI_TRIGGERS,
        ".claude/skills/design/SKILL.md",
        "https://github.com/nextlevelbuilder/ui-ux-pro-max-skill",
        "b423bd51c526f17ba85c9f1f68a9d67e3be98c70", "MIT",
    ),
    Vendored(
        "frontend.uiuxpro.styling", "ui-ux-pro-max", "UI UX Pro Max: UI styling",
        "Frontend", DESIGN_BUILD, UI_TRIGGERS,
        ".claude/skills/ui-styling/SKILL.md",
        "https://github.com/nextlevelbuilder/ui-ux-pro-max-skill",
        "b423bd51c526f17ba85c9f1f68a9d67e3be98c70", "MIT",
    ),
    Vendored(
        "frontend.stitch.code_to_design", "stitch-skills",
        "Stitch: code to design (needs the Stitch MCP)",
        "Frontend", DESIGN, UI_TRIGGERS,
        "plugins/stitch-design/skills/code-to-design/SKILL.md",
        "https://github.com/google-labs-code/stitch-skills",
        "7a82e1be1659aa5c1f3d99fdb5b4b34f4664e71a", "Apache-2.0",
    ),
    Vendored(
        "frontend.stitch.react_dashboard", "stitch-skills",
        "Stitch: React + Vite dashboard build (needs the Stitch MCP)",
        "Frontend", DESIGN_BUILD, UI_TRIGGERS,
        "plugins/stitch-build/skills/react-vite-dashboard/SKILL.md",
        "https://github.com/google-labs-code/stitch-skills",
        "7a82e1be1659aa5c1f3d99fdb5b4b34f4664e71a", "Apache-2.0",
    ),
    Vendored(
        "motion.transitions", "transitions.dev",
        "Transitions.dev: the transition library skill",
        "Motion", DESIGN_BUILD, MOTION_TRIGGERS,
        "skills/transitions-dev/SKILL.md",
        "https://github.com/Jakubantalik/transitions.dev",
        "0216a76779c8832d94ccc70de281a8314280a74a", "custom (see LICENSE)",
    ),
    Vendored(
        "motion.transitions.polish", "transitions.dev",
        "Transitions.dev: the motion polish pass",
        "Motion", DESIGN_BUILD, MOTION_TRIGGERS,
        "skills/transitions-polish/SKILL.md",
        "https://github.com/Jakubantalik/transitions.dev",
        "0216a76779c8832d94ccc70de281a8314280a74a", "custom (see LICENSE)",
    ),
    Vendored(
        "copy.marketing.copywriting", "marketingskills",
        "Marketing Skills: copywriting",
        "Marketing copy", DESIGN_BUILD, COPY_TRIGGERS,
        "skills/copywriting/SKILL.md",
        "https://github.com/coreyhaines31/marketingskills",
        "b985a4d730746020a35e0cc5b40b41ce09b296d4", "MIT",
    ),
    Vendored(
        "copy.marketing.cro", "marketingskills",
        "Marketing Skills: conversion rate optimisation",
        "Marketing copy", DESIGN_BUILD, COPY_TRIGGERS,
        "skills/cro/SKILL.md",
        "https://github.com/coreyhaines31/marketingskills",
        "b985a4d730746020a35e0cc5b40b41ce09b296d4", "MIT",
    ),
    Vendored(
        "designextract.extract", "design-extract",
        "designlang: extract a site's design system (needs the CLI)",
        "Design extraction", DESIGN, EXTRACT_TRIGGERS,
        "commands/extract.md",
        "https://github.com/Manavarya09/design-extract",
        "795aac2f28ae9a7957307f22f8181997edc73ea6", "MIT",
    ),
    Vendored(
        "designextract.grade", "design-extract",
        "designlang: grade a page against the design rules (needs the CLI)",
        "Design extraction", DESIGN_BUILD_REVIEW, EXTRACT_TRIGGERS,
        "commands/grade.md",
        "https://github.com/Manavarya09/design-extract",
        "795aac2f28ae9a7957307f22f8181997edc73ea6", "MIT",
    ),
)

AREAS: Tuple[str, ...] = tuple(dict.fromkeys(v.area for v in REGISTRY))


@dataclass(frozen=True)
class Tool:
    """A repo that is not a rule pack: a CLI, an MCP server, a list, a library."""

    id: str
    name: str
    kind: str
    what: str
    reach: str
    license: str
    vendored: bool
    why_not_vendored: str = ""
    opt_in: bool = False   # runs only on one delivery, after an explicit yes


TOOLS: Tuple[Tool, ...] = (
    Tool(
        "agent-browser", "Agent Browser", "cli",
        "Native Rust CLI that drives a headless Chrome one command at a time: "
        "snapshot the page as text with refs, then click/type by ref.",
        "npm install -g agent-browser && agent-browser install",
        "Apache-2.0", False,
        "It is a program, not a rule: wukala calls it if it is installed "
        "instead of copying its source.",
    ),
    Tool(
        "design-extract", "designlang", "cli + mcp",
        "Reads a live site's design system (colour, type, spacing, radii, "
        "motion) and emits tokens, a Tailwind theme, CSS variables or an MCP "
        "server for the agent.",
        "npx designlang (see vendor/design-extract/commands/)",
        "MIT", True,
    ),
    Tool(
        "stitch", "Google Stitch", "mcp service",
        "Design generation service. The skills need the Stitch MCP server and "
        "an API key at stitch.googleapis.com/mcp.",
        "MCP server + X-Goog-Api-Key (stitch.withgoogle.com)",
        "Apache-2.0", True,
    ),
    Tool(
        "galaxy", "Uiverse Galaxy", "library",
        "Over 3000 community UI elements (buttons, cards, loaders, toggles) as "
        "plain HTML/CSS, MIT.",
        "https://github.com/uiverse-io/galaxy (or uiverse.io to browse)",
        "MIT", False,
        "Thousands of files: a reference to browse, not text to paste into a "
        "prompt.",
    ),
    Tool(
        "bla", "BLA - Blind LLM Agents", "cli + mcp",
        "Counter-REA defence for a build you are shipping: injects inert decoy "
        "code, opaque predicates, honey source maps and canary metadata so an "
        "automated reverse-engineering agent burns its context on the wrong "
        "answers. Hardened functions run extra code on every call and the "
        "artifact can grow many times over, so it changes what the client "
        "receives.",
        "npx -y bla-agents@3.8.1 harden . --dry-run  (then harden ., then "
        "harden . --apply; harden . --restore undoes it)",
        "MIT", False,
        "It is a program, and its own agent skill would tell a model to run "
        "it by itself. Protection is a change to the delivered product, so it "
        "stays a rule plus a human decision, never a vendored instruction.",
        opt_in=True,
    ),
    Tool(
        "free-for-dev", "free-for.dev", "list",
        "A list of SaaS/PaaS/IaaS free tiers, useful when a build needs a "
        "host, a database or a queue without a card.",
        "https://free-for.dev",
        "none (no license file in the repo)", False,
        "No license file means no permission to copy it; wukala links to it "
        "and never vendors the text.",
    ),
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sources() -> Dict[str, Dict[str, object]]:
    """SOURCES.json keyed by "<tool>/<path>"; raises on a broken file."""
    if not SOURCES_FILE.exists():
        raise FileNotFoundError(
            f"ملف مصادر المحتوى المستعار مش موجود: {SOURCES_FILE}. "
            "المهارات المستعارة محتاجة الملف ده عشان الإسناد والترخيص."
        )
    try:
        data = json.loads(SOURCES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"ملف المصادر {SOURCES_FILE} مش مقروء: {exc}") from exc
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"ملف المصادر {SOURCES_FILE} مفيهوش قايمة entries.")
    out: Dict[str, Dict[str, object]] = {}
    for row in entries:
        if not isinstance(row, dict):
            continue
        key = f"{row.get('tool', '')}/{row.get('path', '')}"
        out[key] = row
    return out


def verify() -> List[str]:
    """Every vendored file exists and still matches its recorded sha256."""
    problems: List[str] = []
    sources = _sources()
    for item in REGISTRY:
        row = sources.get(f"{item.tool}/{item.entry}")
        if row is None:
            problems.append(f"{item.id}: مفيش سطر في SOURCES.json لـ {item.entry}")
            continue
        path = item.path
        if not path.is_file():
            problems.append(f"{item.id}: الملف مش موجود ({path})")
            continue
        want = str(row.get("sha256", ""))
        got = _sha256(path)
        if want and got != want:
            problems.append(f"{item.id}: الملف اتغير عن النسخة المستعارة ({item.entry})")
        if str(row.get("commit", "")) != item.commit:
            problems.append(f"{item.id}: الكوميت في السجل مش مطابق للمسجل في الكود")
        if str(row.get("license", "")) != item.license:
            problems.append(f"{item.id}: الترخيص في السجل مش مطابق")
    return problems


def matched(stage: str, areas: List[str], text: str = "") -> List[Vendored]:
    """The vendored skills for these rule areas at this stage."""
    wanted = {(a or "").strip().lower() for a in areas}
    out: List[Vendored] = []
    for item in REGISTRY:
        if stage not in item.stages:
            continue
        if wanted and item.area.lower() not in wanted:
            continue
        out.append(item)
    return out


def _read(item: Vendored) -> Optional[str]:
    try:
        return item.path.read_text(encoding="utf-8")
    except OSError:
        return None


def block_for(stage: str, areas: List[str], budget: int = DEFAULT_BUDGET) -> str:
    """The vendored skills for a stage, bounded, each cut visibly.

    A file that cannot be read is reported as a line in the block, never
    dropped: a silently missing rule is worse than a noisy one."""
    items = matched(stage, areas)
    if not items:
        return ""
    try:
        remaining = max(int(budget), 0)
    except (TypeError, ValueError):
        remaining = DEFAULT_BUDGET
    lines: List[str] = [
        "VENDORED SKILLS - the following text is copied verbatim from the "
        "upstream projects named on each heading. Follow it as written; do not "
        "paraphrase it into something weaker."
    ]
    # A file that drifted from its recorded checksum, or a broken source
    # record, is said out loud in the prompt: attribution is part of the
    # license these skills ship under (M163 licensing rules).
    try:
        problems = verify()
    except (FileNotFoundError, ValueError) as exc:
        return f"VENDORED SKILLS: مش قادر أتحقق من المصادر ({exc})"
    for problem in problems:
        lines.append(f"PROVENANCE WARNING: {problem}")
    for item in items:
        text = _read(item)
        header = (
            f"\n### [{item.id}] {item.title}\n"
            f"source: {item.url} | license: {item.license}"
        )
        if text is None:
            lines.append(header + "\n(missing on disk: the file could not be read)")
            continue
        body = text.strip()
        if remaining <= 0:
            lines.append(
                header
                + f"\n({len(body)} characters, not loaded: this stage's budget is "
                "already used - read the file at the source URL if you need it)"
            )
            continue
        if len(body) > remaining:
            cut = body[:remaining].rstrip()
            lines.append(
                header
                + f"\n(first {len(cut)} of {len(body)} characters - the rest is at "
                "the source URL)"
                + "\n\n"
                + cut
            )
            remaining = 0
        else:
            lines.append(header + "\n\n" + body)
            remaining -= len(body)
    return "\n".join(lines).strip()


def index_text() -> str:
    """One line per vendored skill, for `wukala rules --vendored`."""
    lines = ["vendored skills (copied verbatim; loaded by area and stage)"]
    for item in REGISTRY:
        size = "missing"
        try:
            size = f"{item.path.stat().st_size} bytes"
        except OSError:
            pass
        lines.append(
            f"- [{item.id}] {item.title} | area: {item.area} | stages: "
            f"{', '.join(item.stages)} | {size} | {item.license} | {item.url}"
        )
    lines.append("")
    lines.append("tools and services (not rules)")
    for tool in TOOLS:
        vend = "vendored" if tool.vendored else "link only"
        extra = f" | why not: {tool.why_not_vendored}" if tool.why_not_vendored else ""
        gate = " | OFF by default: per-delivery opt-in" if tool.opt_in else ""
        lines.append(
            f"- [{tool.id}] {tool.name} ({tool.kind}, {tool.license}, {vend}): "
            f"{tool.what} | reach: {tool.reach}{gate}{extra}"
        )
    return "\n".join(lines)
