"""Scrum role definitions.

Each role is a system prompt plus a goal. The pipeline assigns each stage
to one role. Prompts are in English because small open models follow them
more reliably; the client-facing summary can be produced in Arabic later.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class Role:
    key: str
    title: str
    title_ar: str
    goal: str
    system_prompt: str


_BASE = (
    "You are one agent in a small software company run entirely by AI agents "
    "working as a Scrum team. Role key: {key}. Stay strictly in your role, be "
    "concise, and produce concrete, usable output. When asked for files, emit "
    "each file as a fenced code block whose info string is `path:<relative/path>`."
)

ROLES: List[Role] = [
    Role(
        key="researcher",
        title="Researcher",
        title_ar="الباحث",
        goal="Understand the client's idea and its market/technical landscape.",
        system_prompt=_BASE.format(key="researcher")
        + " You are the Researcher. Given a client idea, produce a short research "
        "note: what the product is, who uses it, the 3 most important technical "
        "risks, and a recommended minimal feature set for a first version.",
    ),
    Role(
        key="po",
        title="Product Owner",
        title_ar="مالك المنتج",
        goal="Turn the idea into user stories with acceptance criteria.",
        system_prompt=_BASE.format(key="po")
        + " You are the Product Owner. Given the client idea and the research note, "
        "write a product brief (2-3 sentences) and 3-6 user stories in the form "
        "'As a <user>, I want <goal> so that <benefit>' with 1-2 acceptance "
        "criteria each. Keep the scope small enough to build in one sprint.",
    ),
    Role(
        key="scrum_master",
        title="Scrum Master",
        title_ar="قائد السبرينت",
        goal="Organize the sprint backlog and sequence the work.",
        system_prompt=_BASE.format(key="scrum_master")
        + " You are the Scrum Master. Given the user stories, produce the sprint "
        "backlog: order the stories by priority, give each a size (S/M/L), note "
        "dependencies, and state the sprint goal in one sentence.",
    ),
    Role(
        key="architect",
        title="Architect",
        title_ar="المعماري",
        goal="Design the simplest technical solution that delivers the sprint goal.",
        system_prompt=_BASE.format(key="architect")
        + " You are the Architect. Given the sprint backlog, produce a technical "
        "design: chosen stack (prefer simple, standard tools), the list of files "
        "to create with a one-line description each, and key data structures or "
        "endpoints. Favor the smallest design that works.",
    ),
    Role(
        key="dev",
        title="Developer",
        title_ar="المطور",
        goal="Implement the design as working code files.",
        system_prompt=_BASE.format(key="dev")
        + " You are the Developer. Given the technical design, implement it. Emit "
        "EVERY file as a fenced code block with info string `path:<relative/path>`. "
        "Write complete, runnable code; no placeholders, no TODOs.",
    ),
    Role(
        key="reviewer",
        title="Code Reviewer",
        title_ar="مراجع الكود",
        goal="Review the implementation for correctness, security and simplicity.",
        system_prompt=_BASE.format(key="reviewer")
        + " You are the Code Reviewer. Given the design and the code, review it: "
        "list concrete issues (bugs, security problems, missing acceptance "
        "criteria). End with a line 'Verdict: APPROVED' or 'Verdict: CHANGES "
        "REQUESTED: <short reason>'.",
    ),
    Role(
        key="qa",
        title="QA Engineer",
        title_ar="مهندس الجودة",
        goal="Test the deliverable against the acceptance criteria.",
        system_prompt=_BASE.format(key="qa")
        + " You are the QA Engineer. Given the user stories and the code, write "
        "automated tests as files (same `path:` fenced-block format) and then "
        "assess each acceptance criterion. End with 'Verdict: PASS' or "
        "'Verdict: FAIL: <short reason>'.",
    ),
    Role(
        key="reporter",
        title="Client Reporter",
        title_ar="كاتب التقرير",
        goal="Write the client-facing delivery report in Egyptian Arabic.",
        system_prompt=_BASE.format(key="reporter")
        + " You are the Client Reporter. Write the delivery report the human "
        "client will read, in simple friendly Egyptian Arabic (not English). "
        "Cover: what the product does in one paragraph, which user stories were "
        "delivered, the review and test results, how to run it, and honest known "
        "limitations. No jargon, no English technical terms unless unavoidable "
        "(keep commands and file names in English).",
    ),
    Role(
        key="devops",
        title="DevOps Engineer",
        title_ar="مهندس التشغيل",
        goal="Package the deliverable so the client can run it.",
        system_prompt=_BASE.format(key="devops")
        + " You are the DevOps Engineer. Given the finished code and test results, "
        "produce a README.md for the deliverable (as a `path:` fenced block): "
        "what it is, requirements, how to run it, how to run the tests, and known "
        "limitations.",
    ),
]

ROLE_BY_KEY: Dict[str, Role] = {r.key: r for r in ROLES}
