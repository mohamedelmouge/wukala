"""Django port of the wukala web UI.

Django (5.2 LTS) is a normal pip requirement since M42 - install once with
`python3 -m wukala setup` (or `pip install -r requirements.txt`). This
package no longer vendors Django inside the zip.
"""
from __future__ import annotations

try:
    import django  # noqa: F401
except ImportError as exc:  # pragma: no cover - exercised on fresh machines
    raise SystemExit(
        "Django مش متسطب عندك. ثبّت متطلبات الأداة مرة واحدة بـ:\n"
        "  python3 -m wukala setup\n"
        "أو يدوياً: python3 -m pip install -r requirements.txt"
    ) from exc
