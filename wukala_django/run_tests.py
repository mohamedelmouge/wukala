"""Run the whole suite in three slices.

One `pytest tests` run is far past the 120-second limit a single command has
here, and even the old two-slice split crept up on 70 seconds per slice as the
suite grew. This splits the files alphabetically into `--slices` parts (three
by default), runs pytest once per slice and reports the total - the same tests,
in commands that each finish comfortably.

    python3 run_tests.py                # three slices
    python3 run_tests.py --slices 2     # the old two-slice split
    python3 run_tests.py -q             # extra pytest flags are passed through
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_SLICES = 3


def _split(names: list[str], parts: int) -> list[list[str]]:
    """Balanced, order-preserving slices of a file list."""
    parts = max(1, parts)
    size, extra = divmod(len(names), parts)
    slices, start = [], 0
    for i in range(parts):
        end = start + size + (1 if i < extra else 0)
        if end > start:
            slices.append(names[start:end])
        start = end
    return slices


def main(argv: list[str]) -> int:
    parts = DEFAULT_SLICES
    if "--slices" in argv:
        i = argv.index("--slices")
        try:
            parts = int(argv[i + 1])
        except (IndexError, ValueError):
            print("--slices needs a number")
            return 2
        argv = argv[:i] + argv[i + 2 :]

    files = sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))
    if not files:
        print("no test files found")
        return 1
    slices = _split(files, parts)
    failed = 0
    for i, names in enumerate(slices, 1):
        cmd = [sys.executable, "-m", "pytest", *[f"tests/{n}" for n in names], *argv]
        print(f"--- slice {i}/{len(slices)}: {len(names)} files", flush=True)
        rc = subprocess.run(cmd, cwd=ROOT).returncode
        if rc != 0:
            failed += 1
    print("all slices passed" if not failed else f"{failed} slice(s) failed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
