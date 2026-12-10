"""Arabic dates for the tables.

`{{ value|date:"Y-m-d H:i" }}` reads as 2026-12-10 15:20, which is a machine's
order. Django's own `date` filter only gives Arabic month names when the
active locale is Arabic, and switching the whole project's locale to get one
month name would change number formats everywhere. So the twelve month names
live here, explicitly, and the digits stay Western - the same digits the run
ids, the token counts and the code on these pages use.
"""
from __future__ import annotations

from django import template
from django.utils import timezone

register = template.Library()

MONTHS_AR = [
    "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
    "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر",
]


def _local(value):
    if value is None:
        return None
    if isinstance(value, (int, float)):
        # cleanup rows carry epoch seconds, the same shape the original used
        from datetime import datetime, timezone as dt_timezone

        value = datetime.fromtimestamp(value, tz=dt_timezone.utc)
    if timezone.is_aware(value):
        try:
            return timezone.localtime(value)
        except (ValueError, OverflowError):
            return value
    return value


@register.filter
def ar_date(value):
    """10 ديسمبر 2026"""
    value = _local(value)
    if value is None:
        return ""
    return f"{value.day} {MONTHS_AR[value.month - 1]} {value.year}"


@register.filter
def ar_datetime(value):
    """10 ديسمبر 2026 - 15:20"""
    value = _local(value)
    if value is None:
        return ""
    return f"{ar_date(value)} - {value.hour:02d}:{value.minute:02d}"
