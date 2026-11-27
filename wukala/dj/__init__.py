"""Django port of the wukala web UI.

Django (5.2 LTS) is vendored in wukala/vendor/ so the tool stays
zero-install: unzip, python3 -m wukala serve, done. No pip step.
Importing this package puts the vendor directory on sys.path.
"""
from __future__ import annotations

import sys
from pathlib import Path

_VENDOR = Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))
