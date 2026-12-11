"""Run the whole suite in two slices.

One `pytest tests` run is around 110 seconds, which is close enough to the
120-second limit a single command has here that it would start failing for the
wrong reason. This splits the files alphabetically down the middle and runs
pytest twice, then reports the total - the same tests, in two commands.

    python3 run_tests.py            # both slices
    python3 run_tests.py -q         # extra pytest flags are passed through
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main(argv: list[str]) -> int:
    files = sorted(p.name for p in (ROOT / "tests").glob("test_*.py"))
    if not files:
        print("no test files found")
        return 1
    half = (len(files) + 1) // 2
    slices = [files[:half], files[half:]]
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
