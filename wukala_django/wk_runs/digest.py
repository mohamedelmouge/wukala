"""Period digest: a markdown report of what the company shipped.

Ported from the original `wukala/digest.py`. The original read every
`state.json` under the runs root; here the run rows are the source of truth
(status, client, tokens, timings), and only the optional note is read from
the run folder. No LLM calls, so it is instant and free. Same Arabic output
as before.
"""
from __future__ import annotations

import time
from typing import Optional

STATUS_AR = {
    "done": "ناجحة",
    "failed": "فاشلة",
    "running": "شغالة",
    "canceled": "ملغية",
}


def _fmt_duration(seconds: Optional[float]) -> str:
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


def build_digest(days: int = 7, now: Optional[float] = None, client: str = "") -> str:
    """Markdown digest of runs created in the last `days` days.

    With `client`, only runs for that client name (exact, case-insensitive).
    """
    from .models import Run

    if days < 1:
        raise ValueError("days must be >= 1")
    now = time.time() if now is None else now
    cutoff = now - days * 86400
    client = (client or "").strip().lower()

    runs = []
    for run in Run.objects.prefetch_related("stages").all():
        created_at = run.created_at.timestamp() if run.created_at else 0.0
        if created_at < cutoff:
            continue
        if client and (run.client_name or "").strip().lower() != client:
            continue
        stages = list(run.stages.all())
        tokens = 0
        for rec in stages:
            try:
                tokens += int(rec.tokens_prompt or 0) + int(rec.tokens_completion or 0)
            except (TypeError, ValueError):
                continue
        finished = [s.finished_at.timestamp() for s in stages if s.finished_at]
        duration = (max(finished) - created_at) if finished else None
        if duration is not None and duration < 0:
            duration = None
        note = ""
        try:
            note = (run.dir / "note.txt").read_text(encoding="utf-8").strip()
        except OSError:
            pass
        runs.append(
            {
                "id": run.run_id,
                "idea": str(run.idea or ""),
                "status": str(run.status or ""),
                "created_at": created_at,
                "client_name": run.client_name or "بدون عميل",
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
    durations = [
        r["duration"] for r in runs if r["status"] == "done" and r["duration"] is not None
    ]
    avg = (sum(durations) / len(durations)) if durations else None

    lines += [
        "## الملخص",
        "",
        f"- إجمالي التشغيلات: {len(runs)}",
        f"- ناجحة: {done} · فاشلة: {failed} · شغالة دلوقتي: "
        f"{sum(1 for r in runs if r['status'] == 'running')}",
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
                f"| {name} | {len(rows)} | "
                f"{sum(1 for r in rows if r['status'] == 'done')} | "
                f"{sum(r['tokens'] for r in rows)} |"
            )
        lines.append("")

    lines += ["## التشغيلات", ""]
    for r in sorted(runs, key=lambda r: -r["created_at"]):
        day = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created_at"]))
        status = STATUS_AR.get(r["status"], r["status"])
        idea = r["idea"].strip().splitlines()[0][:80] if r["idea"].strip() else r["id"]
        line = (
            f"- `{day}` **{status}** — {idea} "
            f"({_fmt_duration(r['duration'])}, {r['tokens']} توكن)"
        )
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
