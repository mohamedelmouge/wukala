"""M49: team composition (user steering 3:18 AM - "اعمل الاتنين").

One run can staff TWO teams when the idea names a backend framework and a
frontend framework: the backend team switches to API mode (Django drops its
templates member, gains a DRF member), the architect ends the design with
an API contract, and that contract feeds every frontend member's prompt.
"""
import json
import re

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import Pipeline, extract_contract
from wukala.stacks import detect_api_mode, detect_stacks, profile_for


def make_pipeline(tmp_path, monkeypatch, llm, cfg_data):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps(cfg_data))
    return Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs")


def test_detect_stacks_composition():
    assert detect_stacks("جانجو باك اند مع ريأكت فرونت") == ["django", "react"]
    assert detect_stacks("node api with a react dashboard") == ["node", "react"]
    # single-stack ideas keep today's exact behaviour
    assert detect_stacks("موقع جانجو لإدارة المهام") == ["django"]
    assert detect_stacks("ريأكت") == ["react"]
    assert detect_stacks("") == ["python"]
    assert detect_stacks("فلاسك ودجانجو") == ["django"]  # registry order wins


def test_detect_api_mode():
    assert detect_api_mode("جانجو باك اند بس")
    assert detect_api_mode("django REST API for mobile")
    assert detect_api_mode("backend for the app")
    assert detect_api_mode("بدون واجهة")
    # "capital" contains "api" but must never flip the mode
    assert not detect_api_mode("capital city guide")
    assert not detect_api_mode("موقع عادي لعرض الصور")


def test_django_api_roster():
    api = profile_for("django", api=True)
    keys = [m.key for m in api.members]
    assert keys == ["models", "api", "tests"]
    assert "templates" not in keys
    assert "API MODE" in api.prompt_suffix
    # base roster untouched, profiles without an API roster build unchanged
    assert [m.key for m in profile_for("django").members] == [
        "models", "views", "templates", "tests",
    ]
    assert profile_for("flask", api=True) is profile_for("flask")


def test_extract_contract_unit():
    text = "DESIGN\n```contract\nGET /api/habits/ -> list\n```\nafter"
    assert extract_contract(text) == "GET /api/habits/ -> list"
    assert extract_contract("no block here") == ""


def _compose_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "TWO-TEAM BUILD" in user_text:
        return (
            "TECHNICAL DESIGN\n"
            "```contract\n"
            "GET /api/habits/ -> list of habits\n"
            "POST /api/habits/ {name} -> habit\n"
            "```"
        )
    if "FILE PLAN REQUEST" in user_text:
        return json.dumps(
            [
                {"path": "habits/models.py", "description": "django models"},
                {"path": "habits/serializers.py", "description": "drf serializers"},
                {"path": "src/components/Board.jsx", "description": "react component"},
                {"path": "src/api.js", "description": "frontend data fetching"},
            ]
        )
    if "YOUR ASSIGNED FILES" in user_text:
        assigned = re.findall(
            r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M
        )
        return "\n".join(f"```path:{p}\n# {p}\nVALUE = '{p}'\n```" for p in assigned)
    return MockLLM._default_response(system, messages)


def _member_calls(llm):
    calls = []
    for c in llm.calls:
        user_text = "\n".join(
            m["content"] for m in c["messages"] if m["role"] == "user"
        )
        if "YOUR ASSIGNED FILES" in user_text:
            assigned = re.findall(
                r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M
            )
            system = next(
                m["content"] for m in c["messages"] if m["role"] == "system"
            )
            calls.append((assigned, user_text, system))
    return calls


def test_two_team_run(tmp_path, monkeypatch):
    llm = MockLLM(_compose_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"dev_count": 4}})
    state = pipe.start("جانجو باك اند مع ريأكت فرونت لتتبع العادات")
    assert state.status == "done"
    assert state.stack == "django"
    assert state.stack_frontend == "react"
    assert state.stack_api is True

    # the contract artifact landed and feeds the frontend members
    contract = (state.dir / "04b-api-contract.md").read_text(encoding="utf-8")
    assert "GET /api/habits/" in contract

    calls = _member_calls(llm)
    assert len(calls) == 4
    by_file = {c[0][0]: c for c in calls}
    # routing: python files to backend members, jsx/js to frontend members
    assert "API CONTRACT" not in by_file["habits/models.py"][1]
    assert "API CONTRACT" not in by_file["habits/serializers.py"][1]
    assert "API CONTRACT" in by_file["src/components/Board.jsx"][1]
    assert "GET /api/habits/" in by_file["src/components/Board.jsx"][1]
    assert "API CONTRACT" in by_file["src/api.js"][1]
    # API-mode backend roster: no templates member, DRF member present
    all_systems = " ".join(c[2] for c in calls)
    assert "API MODE" in all_systems
    assert "DRF serializers" in all_systems
    assert "Django templates, template tags" not in all_systems
    # the plan request told the lead dev about both parts
    plan_call = next(
        "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in llm.calls
        if any("FILE PLAN REQUEST" in m["content"] for m in c["messages"])
    )
    assert "TWO parts" in plan_call and "django backend" in plan_call
    # state persisted the composition for resume/UI
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فريق الواجهة" in log and "وضع API" in log
    saved = json.loads((state.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["stack_frontend"] == "react" and saved["stack_api"] is True


def test_single_stack_run_untouched(tmp_path, monkeypatch):
    llm = MockLLM()
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"dev_count": 1}})
    state = pipe.start("تطبيق عادات بسيط")
    assert state.status == "done"
    assert state.stack_frontend == ""
    assert state.stack_api is False
    assert not (state.dir / "04b-api-contract.md").exists()


def test_detect_stacks_mobile_composition():
    # M50 ("ضيف" 3:27 AM): backend + native mobile composes like frontend
    assert detect_stacks("جانجو باك اند مع اندرويد") == ["django", "android"]
    assert detect_stacks("fastapi backend with a flutter app") == ["fastapi", "flutter"]
    # mobile alone stays a single mobile team; react still wins over flutter
    assert detect_stacks("تطبيق اندرويد") == ["android"]
    assert detect_stacks("جانجو مع فلاتر وريأكت") == ["django", "react"]


def _mobile_responder(system, messages):
    user_text = "\n".join(m["content"] for m in messages if m["role"] == "user")
    if "TWO-TEAM BUILD" in user_text:
        return (
            "TECHNICAL DESIGN\n"
            "```contract\n"
            "GET /api/habits/ -> list of habits\n"
            "POST /api/habits/ {name} -> habit\n"
            "```"
        )
    if "FILE PLAN REQUEST" in user_text:
        return json.dumps(
            [
                {"path": "habits/models.py", "description": "django models"},
                {"path": "habits/serializers.py", "description": "drf serializers"},
                {
                    "path": "app/src/main/java/com/habit/MainActivity.kt",
                    "description": "main activity screen",
                },
                {
                    "path": "app/src/main/java/com/habit/data/ApiClient.kt",
                    "description": "api client for the backend",
                },
            ]
        )
    if "YOUR ASSIGNED FILES" in user_text:
        assigned = re.findall(
            r"^- ([\w./]+):", user_text.split("YOUR ASSIGNED FILES:")[1], re.M
        )
        blocks = []
        for p in assigned:
            if p.endswith(".py"):
                blocks.append(f"```path:{p}\n# {p}\nVALUE = '{p}'\n```")
            else:
                blocks.append(f"```path:{p}\n// {p}\n```")
        return "\n".join(blocks)
    return MockLLM._default_response(system, messages)


def test_backend_plus_android_run(tmp_path, monkeypatch):
    llm = MockLLM(_mobile_responder)
    pipe = make_pipeline(tmp_path, monkeypatch, llm, {"pipeline": {"dev_count": 4}})
    state = pipe.start("جانجو باك اند مع تطبيق اندرويد لتتبع العادات")
    assert state.status == "done"
    assert state.stack == "django"
    assert state.stack_frontend == "android"
    assert state.stack_api is True

    # contract wording generalizes to the mobile team
    design_call = next(
        "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in llm.calls
        if any("TWO-TEAM BUILD" in m["content"] for m in c["messages"])
    )
    assert "mobile app team" in design_call
    assert "frontend will call" not in design_call

    # .kt files route to android members even with backend-ish names
    calls = _member_calls(llm)
    assert len(calls) == 4
    by_file = {c[0][0]: c for c in calls}
    api_kt = "app/src/main/java/com/habit/data/ApiClient.kt"
    assert "API CONTRACT" in by_file[api_kt][1]
    assert "GET /api/habits/" in by_file[api_kt][1]
    assert "API CONTRACT" in by_file["app/src/main/java/com/habit/MainActivity.kt"][1]
    assert "API CONTRACT" not in by_file["habits/models.py"][1]
    assert "API CONTRACT" not in by_file["habits/serializers.py"][1]

    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فريق الموبايل" in log and "وضع API" in log
    saved = json.loads((state.dir / "state.json").read_text(encoding="utf-8"))
    assert saved["stack_frontend"] == "android"
