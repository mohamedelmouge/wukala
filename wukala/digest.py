"""Period digest: a markdown report of what the company shipped.

Generated from the persisted run states only - no LLM calls, so it is
instant and free. Used by the CLI (`wukala digest`) and the web API
(GET /api/digest?days=N).
"""

from __future__ import annotations

import time
from pathlib import Path

from .state import RunState, list_runs

STATUS_AR = {
    "done": "ناجحة",
    "failed": "فاشلة",
    "running": "شغالة",
    "canceled": "ملغية",
}


def _fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}ث"
    minutes, sec = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}د {sec}ث"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}س {minutes}د"


def build_digest(
    runs_root: Path,
    days: int = 7,
    now: float | None = None,
    client: str = "",
) -> str:
    """Markdown digest of runs created in the last `days` days.

    With `client`, only runs for that client name (exact, case-insensitive).
    """
    if days < 1:
        raise ValueError("days must be >= 1")
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    client = client.strip().lower()

    runs = []
    for run_id in list_runs(runs_root):
        try:
            state = RunState.load(runs_root / run_id)
        except (OSError, ValueError, TypeError):
            continue  # M143: one unreadable run must not kill the whole report
        # M158: a state.json with a null or wrong-typed field (idea,
        # created_at, a stage's token counts) used to kill the whole report
        # with AttributeError/TypeError - the M143 class, one level deeper.
        try:
            created_at = float(state.created_at)
        except (TypeError, ValueError):
            created_at = 0.0
        if created_at < cutoff:
            continue
        if client and (state.client_name or "").strip().lower() != client:
            continue
        tokens = 0
        for rec in state.stages.values():
            try:
                tokens += int(rec.tokens_prompt or 0) + int(rec.tokens_completion or 0)
            except (TypeError, ValueError):
                continue
        finished = [
            rec.finished_at
            for rec in state.stages.values()
            if isinstance(rec.finished_at, (int, float))
        ]
        duration = (max(finished) - created_at) if finished else None
        if duration is not None and duration < 0:
            duration = None  # mixed or hand-edited timestamps: no duration
        note = ""
        try:
            note = (state.dir / "note.txt").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        runs.append(
            {
                "id": run_id,
                "idea": str(state.idea or ""),
                "status": str(state.status or ""),
                "created_at": created_at,
                "client_name": state.client_name or "بدون عميل",
                "tokens": tokens,
                "duration": duration,
                "note": note,
            }
        )

    start = time.strftime("%Y-%m-%d", time.localtime(cutoff))
    end = time.strftime("%Y-%m-%d", time.localtime(now))
    title = f"# تقرير وكالة — آخر {days} يوم"
    if client:
        title += f" — عميل: {client}"
    lines = [title, "", f"الفترة: من {start} إلى {end}", ""]

    if not runs:
        lines.append("مفيش تشغيلات في الفترة دي لسه.")
        return "\n".join(lines) + "\n"

    done = sum(1 for r in runs if r["status"] == "done")
    failed = sum(1 for r in runs if r["status"] == "failed")
    decided = done + failed
    total_tokens = sum(r["tokens"] for r in runs)
    durations = [r["duration"] for r in runs if r["status"] == "done" and r["duration"] is not None]
    avg = (sum(durations) / len(durations)) if durations else None

    lines += [
        "## الملخص",
        "",
        f"- إجمالي التشغيلات: {len(runs)}",
        f"- ناجحة: {done} · فاشلة: {failed} · شغالة دلوقتي: {sum(1 for r in runs if r['status'] == 'running')}",
        f"- نسبة النجاح: {round(100 * done / decided)}%" if decided else "- نسبة النجاح: -",
        f"- إجمالي التوكنز: {total_tokens}",
        f"- متوسط وقت التشغيلة الناجحة: {_fmt_duration(avg)}",
        "",
    ]

    clients: dict[str, list] = {}
    for r in runs:
        clients.setdefault(r["client_name"], []).append(r)
    if not client and (len(clients) > 1 or (clients and "بدون عميل" not in clients)):
        lines += ["## حسب العميل", "", "| العميل | التشغيلات | ناجحة | توكنز |", "|---|---|---|---|"]
        for name, rows in sorted(clients.items(), key=lambda kv: -len(kv[1])):
            lines.append(
                f"| {name} | {len(rows)} | {sum(1 for r in rows if r['status'] == 'done')} | {sum(r['tokens'] for r in rows)} |"
            )
        lines.append("")

    lines += ["## التشغيلات", ""]
    for r in sorted(runs, key=lambda r: -r["created_at"]):
        day = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created_at"]))
        status = STATUS_AR.get(r["status"], r["status"])
        idea = r["idea"].strip().splitlines()[0][:80] if r["idea"].strip() else r["id"]
        line = f"- `{day}` **{status}** — {idea} ({_fmt_duration(r['duration'])}, {r['tokens']} توكن)"
        if r["note"]:
            line += f"\n  - ملاحظة: {r['note'].splitlines()[0][:120]}"
        lines.append(line)

    failed_runs = [r for r in runs if r["status"] == "failed"]
    if failed_runs:
        lines += ["", "## الفاشل — محتاج عين", ""]
        for r in failed_runs:
            idea = r["idea"].strip().splitlines()[0][:80] if r["idea"].strip() else r["id"]
            lines.append(f"- {idea} (`{r['id']}`)")

    return "\n".join(lines) + "\n"
