"""M132: the login/logout rules, the map that picks them, and the checks
that catch a generated file breaking one."""
import subprocess
import sys

import pytest

from wukala import rules
from wukala.staticgate import auth_rule_findings, csrf_form_findings

ALL_PARTS_IDEA = (
    "app with login, logout, signup, password reset, roles and permissions, "
    "sessions, admin panel"
)


def test_every_rule_is_complete_and_unique():
    ids = [r.id for r in rules.RULES]
    assert len(ids) == len(set(ids))
    for rule in rules.RULES:
        assert rule.text and rule.why and rule.verify, rule.id
        assert rule.stages, rule.id
        assert set(rule.stages) <= {"design", "build", "review", "qa"}, rule.id
        assert rule.area in rules.AREAS, rule.id


def test_map_covers_every_area_and_every_rule():
    mapped = {p.area for p in rules.PARTS}
    # every area with rules has a part; a part may also carry only vendored
    # skills (M164: Frontend, Marketing copy, Design extraction)
    assert set(rules.AREAS) <= mapped
    for rule in rules.RULES:
        assert any(p.area == rule.area for p in rules.PARTS), rule.id


def test_idea_without_accounts_loads_no_auth_rules():
    assert rules.block_for("django", "تطبيق لتتبع المصاريف اليومية", "build") == ""
    # M164: a landing page is a front-end part now, so it loads the vendored
    # design skills - but never an auth rule.
    bakery = rules.block_for("node", "a landing page for a bakery", "design")
    assert "VENDORED SKILLS" in bakery
    assert not any(p.id.startswith("accounts.") for p in rules.parts_for("a landing page"))
    assert "Password:" not in bakery and "Session:" not in bakery


def test_map_loads_only_the_parts_the_idea_names():
    login_only = [p.id for p in rules.parts_for("app with login")]
    assert "accounts.login" in login_only
    assert "accounts.reset" not in login_only
    assert "accounts.logout" not in login_only

    with_reset = [p.id for p in rules.parts_for("app with login and password reset")]
    assert "accounts.reset" in with_reset

    arabic = [p.id for p in rules.parts_for("تطبيق فيه تسجيل دخول وصلاحيات")]
    assert "accounts.login" in arabic and "accounts.access" in arabic


def test_map_shrinks_the_build_prompt():
    login_only = rules.block_for("django", "app with login", "build")
    everything = rules.block_for("django", ALL_PARTS_IDEA, "build")
    assert login_only and everything
    assert len(login_only) <= 0.85 * len(everything), (len(login_only), len(everything))
    qa = rules.block_for("django", ALL_PARTS_IDEA, "qa")
    assert "auth.tests.logout" in qa and "auth.password.hash" not in qa
    design = rules.block_for("django", ALL_PARTS_IDEA, "design")
    assert "auth.session.store" in design and "auth.password.hash" not in design


def test_stack_notes_and_unknown_stack():
    django = rules.block_for("django", "app with login", "build")
    assert "set_password/check_password" in django
    assert "SESSION_COOKIE_HTTPONLY" in django
    node = rules.block_for("node", "app with login", "build")
    assert "No stack-specific notes for node" in node
    assert "auth.login.csrf" in node


BAD_PY = {
    "plaintext_password_compare": "if u.password == request.POST['password']:\n    pass\n",
    "password_in_session": "request.session['password'] = raw\n",
    "insecure_session_cookie": "SESSION_COOKIE_HTTPONLY = False\n",
    "role_from_client": "if request.POST.get('role') == 'admin':\n    show_panel()\n",
    "credentials_in_url": "return redirect('/login?user=x&password=' + pw)\n",
    "logout_no_invalidation": (
        "@app.route('/logout')\n"
        "def logout():\n"
        "    resp = redirect('/')\n"
        "    resp.delete_cookie('sid')\n"
        "    return resp\n"
    ),
    "login_error_distinguishes_users": (
        "if not User.objects.filter(username=u).exists():\n"
        "    return msg('no such user')\n"
        "if not check_password(p, h):\n"
        "    return msg('wrong password')\n"
    ),
}


@pytest.mark.parametrize("check,body", sorted(BAD_PY.items()))
def test_each_rule_check_fires_on_the_broken_pattern(check, body):
    found = auth_rule_findings("app.py", body)
    assert check in [f.check for f in found], [f.check for f in found]
    finding = next(f for f in found if f.check == check)
    assert "rule auth." in finding.message  # the dev repair prompt names the rule


def test_rule_checks_stay_quiet_on_code_that_follows_the_rules():
    good = (
        "def login_view(request):\n"
        "    u = authenticate(request, username=name, password=raw)\n"
        "    if u is None:\n"
        "        return generic_error()\n"
        "    login(request, u)\n"
        "    return redirect('/home')\n"
        "def logout_view(request):\n"
        "    logout(request)\n"
        "    return redirect('/')\n"
    )
    assert auth_rule_findings("app.py", good) == []
    assert auth_rule_findings(
        "settings.py",
        "SESSION_COOKIE_HTTPONLY = True\nSESSION_COOKIE_SECURE = True\n"
        "SESSION_COOKIE_SAMESITE = 'Lax'\n",
    ) == []


def test_post_form_without_csrf_is_flagged():
    bad = '<form method="post" action="/login"><input name="u"></form>'
    assert [f.check for f in csrf_form_findings("login.html", bad)] == [
        "form_post_without_csrf"
    ]
    for good in (
        '<form method="post">{% csrf_token %}<input name="u"></form>',
        '<form method="get"><input name="q"></form>',
    ):
        assert csrf_form_findings("login.html", good) == []


def test_pipeline_injects_rules_into_build_prompt(tmp_path, monkeypatch):
    import json as _json

    from wukala.config import load_config
    from wukala.llm import MockLLM
    from wukala.pipeline import Pipeline

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(tmp_path / "missing.json"), mock, runs_root=tmp_path / "runs")
    state = pipe.start("django app with login and signup for users", stack="django")
    assert state.status == "done"
    texts = ["\n".join(m["content"] for m in c["messages"]) for c in mock.calls]
    assert any("PROJECT RULES" in t and "auth.login.csrf" in t for t in texts)
    # rules, not code to copy: no view or template source is injected
    assert not any("```path:accounts/views.py" in t for t in texts)

    cfg_file = tmp_path / "off.json"
    cfg_file.write_text(_json.dumps({"pipeline": {"base_rules": False}}))
    mock2 = MockLLM()
    pipe2 = Pipeline(load_config(cfg_file), mock2, runs_root=tmp_path / "runs2")
    pipe2.start("django app with login and signup for users", stack="django")
    assert not any(
        "PROJECT RULES" in "\n".join(m["content"] for m in c["messages"]) for c in mock2.calls
    )


def test_rules_cli_prints_the_map_and_a_block():
    map_run = subprocess.run(
        [sys.executable, "-m", "wukala", "rules", "--map"],
        capture_output=True, text=True, timeout=60,
    )
    assert map_run.returncode == 0, map_run.stderr
    assert "accounts.login" in map_run.stdout and "auth.login.csrf" in map_run.stdout

    block = subprocess.run(
        [sys.executable, "-m", "wukala", "rules", "--for", "app with login",
         "--stack", "flask", "--stage", "build"],
        capture_output=True, text=True, timeout=60,
    )
    assert block.returncode == 0, block.stderr
    assert "PROJECT RULES" in block.stdout and "auth.session.rotate" in block.stdout


# ---- M134: the map extends past accounts -------------------------------


def test_non_auth_parts_load_their_own_rules_only():
    uploads = rules.block_for("django", "app for photo uploads", "build")
    assert "files.upload.allowlist" in uploads
    assert "auth.password.hash" not in uploads
    ids = [p.id for p in rules.parts_for("app for photo uploads")]
    assert ids == ["files.upload"]  # auth's always-on parts do not leak in


def test_payments_api_reports_parts():
    pay = rules.block_for("fastapi", "checkout with stripe payments", "build")
    assert "pay.amount.server" in pay and "pay.webhook.signature" in pay
    api = rules.block_for("fastapi", "a REST api with webhooks", "build")
    assert "api.auth.every" in api
    rep = rules.block_for("django", "analytics dashboard with reports and export", "build")
    assert "reports.scope" in rep
    arabic = rules.block_for("django", "تطبيق فيه دفع أونلاين ورفع صور", "build")
    assert "pay.amount.server" in arabic and "files.upload.name" in arabic


def test_mixed_idea_loads_both_and_keeps_always_auth_parts():
    ids = [p.id for p in rules.parts_for("app with login and photo upload")]
    assert "accounts.login" in ids and "files.upload" in ids
    assert "accounts.errors" in ids and "accounts.tests" in ids


def test_qa_sees_non_auth_rules_and_design_sees_decisions():
    qa = rules.block_for("django", "app for photo uploads", "qa")
    assert "files.upload.allowlist" in qa
    design = rules.block_for("django", "checkout with stripe", "design")
    assert "pay.cards.never" in design and "pay.amount.server" not in design


def test_expense_tracker_still_loads_nothing():
    assert rules.parts_for("تطبيق لتتبع المصاريف اليومية") == []


def test_upload_and_payment_checks():
    from wukala.staticgate import upload_payment_findings

    found = upload_payment_findings("views.py", "import os\nos.path.join(MEDIA, f.name)\n")
    assert "upload_path_from_client_name" in [f.check for f in found]
    found = upload_payment_findings("views.py", "amount = request.POST['amount']\ncharge(amount)\n")
    assert "price_from_client" in [f.check for f in found]
    finding = next(f for f in found if f.check == "price_from_client")
    assert "rule pay." in finding.message
    good = "import uuid\nname = f'{uuid.uuid4()}.jpg'\namount = PRICES[plan]\n"
    assert upload_payment_findings("views.py", good) == []
