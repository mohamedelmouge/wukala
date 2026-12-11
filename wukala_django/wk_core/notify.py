"""Webhook notifications when a run finishes (ported from wukala/notify.py).

The user points the tool at any http(s) endpoint they own (an automation
bridge, a Discord/Slack incoming hook, their own backend) and wukala POSTs a
JSON summary the moment a run reaches a final state. Delivery happens on a
daemon thread and every error is swallowed: a dead webhook must never break a
run.

The original took a RunState; here it takes the Run row and sums the same
per-stage tokens.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from urllib.parse import urlparse

VALID_EVENTS = ("done", "failed", "canceled")


def valid_webhook_url(url: str) -> bool:
    """Only plain http(s) URLs may be targeted."""
    try:
        parts = urlparse(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def webhook_url_problem(url: str) -> str:
    """Why this webhook URL may not be used, or "" when it is fine.

    http is refused unless the host is the machine itself: a webhook carries
    the run's idea and client name, so anything leaving the machine goes over
    https. A local bridge on 127.0.0.1 never leaves it.
    """
    try:
        parts = urlparse(url)
    except ValueError:
        return "العنوان مش صالح"
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return "لازم يبدأ بـ https:// (أو http:// على الجهاز نفسه)"
    if parts.scheme == "http" and (parts.hostname or "").lower() not in LOOPBACK_HOSTS:
        return "http ممنوع لعنوان خارج الجهاز - استخدم https"
    return ""


def validate_notifications(payload) -> tuple[dict, str]:
    """Check a notifications block before it is written. Returns (clean, error).

    The rules are the original's: a plain http(s) URL and known event names.
    Anything else is refused with a message that says which field is wrong.
    """
    if not isinstance(payload, dict):
        return {}, "الصيغة غلط: لازم JSON فيه notifications"
    unknown = set(payload) - {"webhook_url", "webhook_events", "webhook_timeout"}
    if unknown:
        return {}, "مفتاح مش معروف: " + ", ".join(sorted(unknown))
    clean: dict = {}
    url = str(payload.get("webhook_url") or "").strip()
    if url:
        problem = webhook_url_problem(url)
        if problem:
            return {}, "webhook_url: " + problem
    clean["webhook_url"] = url
    events = payload.get("webhook_events")
    if events is not None:
        if not isinstance(events, list) or not all(isinstance(e, str) for e in events):
            return {}, "webhook_events: لازم لستة من الأحداث"
        bad = [e for e in events if e not in VALID_EVENTS]
        if bad:
            return {}, "webhook_events: أحداث مش معروفة (" + ", ".join(bad) + ") - المتاح: " + ", ".join(VALID_EVENTS)
        clean["webhook_events"] = list(events)
    if "webhook_timeout" in payload:
        try:
            timeout = float(payload["webhook_timeout"])
        except (TypeError, ValueError):
            return {}, "webhook_timeout: لازم رقم بالثواني"
        if not 0 < timeout <= 60:
            return {}, "webhook_timeout: لازم بين 0 و60 ثانية"
        clean["webhook_timeout"] = timeout
    return clean, ""


def build_payload(run) -> dict:
    tokens = sum(s.tokens_prompt + s.tokens_completion for s in run.stages.all())
    return {
        "event": "run_finished",
        "run_id": run.run_id,
        "idea": run.idea,
        "client": run.client_name,
        "status": run.status,
        "tokens": tokens,
        "finished_at": time.time(),
    }


def fire_webhook(url: str, payload: dict, timeout: float = 5) -> None:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()


def notify_run_finished(config, run):
    """Fire the configured webhook for a finished run, if any.

    Returns the delivery thread (or None when nothing was sent) so tests and
    callers can wait on delivery without blocking the pipeline.
    """
    cfg = config.raw.get("notifications") or {}
    url = str(cfg.get("webhook_url") or "").strip()
    if not url or not valid_webhook_url(url):
        return None
    events = cfg.get("webhook_events") or ["done", "failed"]
    if run.status not in events:
        return None
    try:
        timeout = float(cfg.get("webhook_timeout", 5))
    except (TypeError, ValueError):
        timeout = 5
    payload = build_payload(run)

    def send():
        try:
            fire_webhook(url, payload, timeout=timeout)
        except Exception:
            pass

    thread = threading.Thread(target=send, daemon=True)
    thread.start()
    return thread
