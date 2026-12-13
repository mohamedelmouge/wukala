"""The README's API table has to match the routes that actually exist.

Written after finding six routes missing from the table I wrote myself
(`/api/runs/start` and the delete/start sub-routes of the queue, schedules,
ideas and clients): documentation drifts from code the moment either moves,
so the table is checked instead of trusted.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _normalize(path: str) -> str:
    """`api/runs/<str:run_id>/file` and `api/runs/<id>/file` are one route."""
    return re.sub(r"<[^>]+>", "<x>", path.strip().strip("`").lstrip("/"))


def _code_routes() -> set[str]:
    text = (ROOT / "wk_web" / "urls.py").read_text(encoding="utf-8")
    return {
        _normalize(path)
        for path in re.findall(r'path\(\s*"([^"]+)"', text)
        if path.startswith("api/")
    }


def _documented_routes() -> set[str]:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    table = text[text.index("## الـ API") : text.index("## الإعدادات")]
    documented = set()
    for line in table.splitlines():
        if not line.startswith("| `"):
            continue
        for path in re.findall(r"`(/api/[^`\s?]*)", line):
            documented.add(_normalize(path))
    return documented


def test_every_route_is_documented():
    missing = sorted(_code_routes() - _documented_routes())
    assert missing == [], f"routes with no README row: {missing}"


def test_every_documented_route_exists():
    extra = sorted(_documented_routes() - _code_routes())
    assert extra == [], f"README rows for routes that do not exist: {extra}"
