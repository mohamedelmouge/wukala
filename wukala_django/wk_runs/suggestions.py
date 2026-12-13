"""The client's approval gate on the reviewer's improvement proposals (M110).

The engine writes `suggestions.json` after delivery with every item
`pending`. Nothing is applied on its own: the client approves or rejects each
item on the run page, approved items become `09-approved-changes.md`, and the
brief of a follow-up run is built from them (the user-request -> clarified
spec -> new functionality loop of ReqEvolve, Fahim & Ferrari, arXiv:2609.10590,
adapted: ours is a plain follow-up run, not runtime self-evolution).

Decisions are never fed back into prompts (CDHF, Mozannar et al.,
arXiv:2306.04930 - using acceptance as a reward degrades quality).

Model-free and file-backed: the JSON next to the run's other artifacts is the
only state, so a run that was copied or restored keeps its decisions.
"""
from __future__ import annotations

import json
from pathlib import Path

from .gates.suggestions import SUGGESTIONS_FILE

APPROVED_FILE = "09-approved-changes.md"
STATUSES = ("pending", "approved", "rejected")
ACTIONS = {"approve": "approved", "reject": "rejected", "reset": "pending"}

HEADING = "## تعديلات موافق عليها (من اقتراحات المراجع)"


def _path(run) -> Path:
    return Path(run.dir) / SUGGESTIONS_FILE


def load(run) -> list[dict]:
    """The run's suggestions, or [] when it has none or the file is junk."""
    path = _path(run)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    items: list[dict] = []
    for row in raw:
        if not isinstance(row, dict) or not row.get("title"):
            continue
        status = row.get("status") if row.get("status") in STATUSES else "pending"
        items.append(
            {
                "id": str(row.get("id") or f"s{len(items) + 1}"),
                "priority": str(row.get("priority") or "MED"),
                "title": str(row.get("title")),
                "reason": str(row.get("reason") or ""),
                "status": status,
            }
        )
    return items


def _save(run, items: list[dict]) -> None:
    path = _path(run)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def decide(run, suggestion_id: str, action: str) -> list[dict] | None:
    """Approve, reject or reset one item. None when the item is unknown.

    An approved item is written to `09-approved-changes.md` on every change,
    so the file always mirrors the decisions; rejecting every item removes
    the file again rather than leaving an empty heading behind.
    """
    status = ACTIONS.get(action)
    if status is None:
        raise ValueError(f"unknown action {action!r}")
    items = load(run)
    found = False
    for item in items:
        if item["id"] == suggestion_id:
            item["status"] = status
            found = True
            break
    if not found:
        return None
    _save(run, items)
    write_approved_changes(run, items)
    return items


def approved(items: list[dict]) -> list[dict]:
    return [i for i in items if i["status"] == "approved"]


def write_approved_changes(run, items: list[dict] | None = None) -> Path | None:
    """`09-approved-changes.md` from the approved items, or no file at all."""
    items = load(run) if items is None else items
    approved_items = approved(items)
    path = Path(run.dir) / APPROVED_FILE
    if not approved_items:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        return None
    lines = [HEADING, ""]
    for item in approved_items:
        reason = f" — {item['reason']}" if item["reason"] else ""
        lines.append(f"- [{item['priority']}] {item['title']}{reason}")
    lines.append("")
    lines.append("التعديلات دي موافق عليها من العميل ومحدش طبقها لوحده - الجولة الجديدة هي اللي تنفذها.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        # a run folder that was deleted by hand must not 500 the page; the
        # decisions are still in suggestions.json
        return None
    return path


def followup_idea(run, items: list[dict] | None = None) -> str:
    """The brief of the follow-up run: the original idea plus the approved
    changes, in Arabic, with nothing invented beyond what was approved."""
    items = load(run) if items is None else items
    approved_items = approved(items)
    if not approved_items:
        return ""
    lines = [
        "نسخة معدّلة من التشغيلة " + str(run.run_id) + ".",
        "",
        "الفكرة الأصلية:",
        str(run.idea or "").strip(),
        "",
        "التعديلات المطلوبة (العميل وافق عليها):",
    ]
    for item in approved_items:
        reason = f" — {item['reason']}" if item["reason"] else ""
        lines.append(f"- {item['title']}{reason}")
    lines.append("")
    lines.append(
        "اعمل النسخة الجديدة على أساس التسليم اللي قبلها، ونفّذ التعديلات دي "
        "من غير ما تكسر أي حاجة شغالة."
    )
    return "\n".join(lines)
