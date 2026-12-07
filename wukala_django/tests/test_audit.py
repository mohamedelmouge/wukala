"""M161: `wukala audit` - the entry-point security audit.

Engineering feature, no paper cited. Fixtures are tiny vulnerable and clean
projects; the model is a scripted fake so the verify-only behaviour (it can
confirm or doubt a finding, never add one, and degrades honestly) is tested
without a real model.
"""
import os
import re
from pathlib import Path

from wk_runs import audit
from django.core.management import call_command
from django.core.management.base import CommandError


def main(argv):
    """Drive the same assertions through the Django management command.

    The original tests called `wukala.cli.main([...])`; the command line
    is now `manage.py wukala_audit`, so this small adapter takes the same
    argv and returns the same exit code (0 ok, 1 refused).
    """
    if argv[:1] == ["--config"]:
        config_path, argv = argv[1], argv[2:]
    else:
        config_path = None
    command, args = argv[0], argv[1:]
    opts, positional = {"config_path": config_path}, []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--no-model":
            opts["no_model"] = True
            i += 1
        elif arg.startswith("--"):
            opts[arg[2:].replace("-", "_")] = args[i + 1]
            i += 2
        else:
            positional.append(arg)
            i += 1
    try:
        call_command("wukala_audit", *positional, **opts)
        return 0
    except CommandError:
        return 1
from wk_core.llm import LLMError

VULN_FLASK = '''
import sqlite3
from flask import Flask, request, jsonify
app = Flask(__name__)
SECRET_KEY = "hunter2hunter2"

@app.route("/login", methods=["POST"])
def login():
    row = check_password(request.form["user"], request.form["password"])
    return jsonify(ok=bool(row))

@app.route("/api/users/<int:id>", methods=["GET"])
def get_user(id):
    return jsonify(User.query.get(id).to_dict())

@app.route("/api/notes", methods=["POST"])
def add_note():
    note = request.form["note"]
    db = sqlite3.connect("x.db")
    db.execute(f"INSERT INTO notes VALUES ('{note}')")
    return "ok"

@app.route("/upload", methods=["POST"])
def upload():
    f = request.files["file"]
    f.save("/var/www/" + f.filename)
    return "saved"
'''

CLEAN_FLASK = '''
import os
from flask import Flask, request, jsonify
from flask_login import login_required, current_user
from flask_limiter import Limiter
app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
limiter = Limiter(app)

@app.route("/login", methods=["POST"])
@limiter.limit("5/minute")
def login():
    return jsonify(ok=check_password(request.form["u"], request.form["p"]))

@app.route("/api/notes/<int:id>", methods=["GET"])
@login_required
def get_note(id):
    return jsonify(Note.query.filter_by(id=id, user_id=current_user.id).first_or_404().to_dict())

@app.route("/api/notes", methods=["POST"])
@login_required
def add_note():
    db.execute("INSERT INTO notes VALUES (?)", (request.form["note"],))
    return "ok"

@app.route("/upload", methods=["POST"])
@login_required
def upload():
    f = request.files["file"]
    ext = f.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED_EXTENSIONS or f.content_length > 1_000_000:
        return "bad", 400
    f.save(os.path.join("/data", secure_filename(f.filename)))
    return "saved"
'''

EXPRESS = '''
const express = require('express');
const app = express();
app.post('/login', (req, res) => {
  const ok = bcrypt.compare(req.body.password, hash);
  res.json({ ok });
});
app.get('/orders/:id', auth, async (req, res) => {
  const o = await Order.findById(req.params.id);
  res.json(o);
});
app.delete('/items/:id', (req, res) => {
  db.query("DELETE FROM items WHERE id = " + req.params.id);
  res.send('ok');
});
'''

DRF = '''
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny
from django.shortcuts import get_object_or_404
class DocView(APIView):
    permission_classes = [AllowAny]
    def get(self, request, pk):
        d = get_object_or_404(Doc, pk=pk)
        return Response(DocSerializer(d).data)
class UserListView(APIView):
    def get(self, request):
        return Response(UserSerializer(User.objects.all(), many=True).data)
'''


def _w(root, rel, body):
    p = Path(root) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


def checks(result, status=None):
    return {f.check for f in result.findings if status is None or f.status == status}


class FakeLLM:
    def __init__(self, reply="CONFIRMED real", error=None):
        self.reply, self.error, self.calls = reply, error, 0

    def chat(self, model, messages, **kw):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply(self.calls) if callable(self.reply) else self.reply


def test_flask_project_all_classes_found(tmp_path):
    _w(tmp_path, "app.py", VULN_FLASK)
    r = audit.run_audit(tmp_path)
    got = checks(r)
    assert {"login_no_throttle", "idor", "missing_auth", "sqli",
            "upload_unrestricted", "hardcoded_secret"} <= got
    sqli = next(f for f in r.findings if f.check == "sqli")
    assert sqli.severity == "critical" and sqli.line == 20
    assert "db.execute" in sqli.evidence
    assert all(f.id.startswith("SEC-") for f in r.findings)
    assert r.findings[0].severity == "critical"  # sorted by severity


def test_clean_flask_project_has_no_high_findings(tmp_path):
    _w(tmp_path, "app.py", CLEAN_FLASK)
    r = audit.run_audit(tmp_path)
    assert [f for f in r.findings if f.severity in ("critical", "high")] == []


def test_express_entry_points(tmp_path):
    _w(tmp_path, "server.js", EXPRESS)
    r = audit.run_audit(tmp_path)
    assert {"login_no_throttle", "idor", "missing_auth", "sqli"} <= checks(r)
    # /orders/:id has the auth middleware: no missing_auth there
    assert not any(f.check == "missing_auth" and "orders" in f.entry for f in r.findings)
    kinds = {e.route: e.kind for e in r.entries}
    assert kinds["/login"] == "login"


def test_drf_views_explicit_allowany_and_dump(tmp_path):
    _w(tmp_path, "views.py", DRF)
    _w(tmp_path, "serializers.py",
       "class UserSerializer(serializers.ModelSerializer):\n"
       "    class Meta:\n        model = User\n        fields = '__all__'\n")
    r = audit.run_audit(tmp_path)
    assert {"idor", "missing_auth", "bulk_user_dump", "serializer_all_fields"} <= checks(r)
    allow = next(f for f in r.findings if f.check == "missing_auth" and "AllowAny" in f.evidence)
    assert allow.patch and "IsAuthenticated" in allow.patch


def test_secrets_are_masked_and_key_files_flagged(tmp_path):
    _w(tmp_path, "config.txt", "AWS=AKIAABCDEFGHIJKLMNOP\n")
    _w(tmp_path, "deploy/id_rsa", "-----BEGIN RSA PRIVATE KEY-----\nxx\n")
    _w(tmp_path, "app.js", 'const apiKey = "sk_live_abcdef1234567890";\n')
    r = audit.run_audit(tmp_path)
    assert {"secret_in_repo", "private_key_file"} <= checks(r)
    text = audit.render_report(r) + str([f.evidence for f in r.findings])
    assert "AKIAABCDEFGHIJKLMNOP" not in text
    assert "abcdef1234567890" not in text


def test_verifier_drops_a_finding_a_global_mitigation_covers(tmp_path):
    _w(tmp_path, "app.py", "@app.route('/login', methods=['POST'])\ndef login():\n    return check_password(request.form['u'], request.form['p'])\n")
    assert "login_no_throttle" in checks(audit.run_audit(tmp_path))
    _w(tmp_path, "settings.py", "REST_FRAMEWORK = {'DEFAULT_THROTTLE_CLASSES': ['x']}\n")
    r = audit.run_audit(tmp_path)
    assert "login_no_throttle" not in checks(r)
    assert any(f.check == "login_no_throttle" and "throttl" in why for f, why in r.dropped)


def test_verifier_drops_a_candidate_whose_cited_line_changed(tmp_path):
    body = "def f(request):\n    pass\n"
    f = audit.Finding(
        check="sqli", family="sqli", path="a.py", line=2, severity="high",
        confidence="high", evidence="cursor.execute(f'x {a}')",
    )
    kept, dropped = audit.verify_findings([f], {"a.py": body})
    assert kept == [] and "السطر" in dropped[0][1]


def test_object_level_permission_system_downgrades_idor(tmp_path):
    _w(tmp_path, "views.py", DRF)
    _w(tmp_path, "perms.py", "class P:\n    def has_object_permission(self, r, v, o):\n        return True\n")
    r = audit.run_audit(tmp_path)
    idor = next(f for f in r.findings if f.check == "idor")
    assert idor.status == "downgraded" and idor.confidence == "low"


def test_model_confirms_refutes_and_never_adds(tmp_path):
    _w(tmp_path, "app.py", VULN_FLASK)
    base = audit.run_audit(tmp_path)
    n = len(base.findings)
    r = audit.run_audit(tmp_path, llm=FakeLLM("CONFIRMED yes"), model="m")
    assert r.model_used and len(r.findings) == n
    assert any(f.verified_by == "static+model" for f in r.findings)
    # the model cannot invent: even a loud answer adds nothing
    r2 = audit.run_audit(tmp_path, llm=FakeLLM("CONFIRMED. Also there is a hole in foo.py line 9"), model="m")
    assert len(r2.findings) == n
    # REFUTED downgrades, never deletes
    r3 = audit.run_audit(tmp_path, llm=FakeLLM("REFUTED false alarm"), model="m")
    assert len(r3.findings) == n
    assert any(f.status == "downgraded" and "الموديل" in f.note for f in r3.findings)


def test_model_garbage_or_down_degrades_honestly(tmp_path):
    _w(tmp_path, "app.py", VULN_FLASK)
    base = audit.run_audit(tmp_path)
    garbage = audit.run_audit(tmp_path, llm=FakeLLM("lorem ipsum dolor"), model="m")
    assert not garbage.model_used and "مفهومة" in garbage.model_note
    assert [(f.check, f.status) for f in garbage.findings] == [(f.check, f.status) for f in base.findings]
    down = audit.run_audit(tmp_path, llm=FakeLLM(error=LLMError("refused")), model="m")
    assert "مش متاح" in down.model_note
    assert [f.check for f in down.findings] == [f.check for f in base.findings]
    boom = audit.run_audit(tmp_path, llm=FakeLLM(error=RuntimeError("x")), model="m")
    assert "خطأ" in boom.model_note and len(boom.findings) == len(base.findings)


def test_patches_are_files_never_applied(tmp_path):
    proj = tmp_path / "proj"
    _w(proj, "settings.py", "DEBUG = True\nSECRET_KEY = 'abcdefgh12345678'\n")
    before = (proj / "settings.py").read_text(encoding="utf-8")
    r = audit.run_audit(proj)
    out = tmp_path / "out"
    report = audit.write_outputs(r, out)
    assert (proj / "settings.py").read_text(encoding="utf-8") == before  # untouched
    diffs = sorted(p.name for p in (out / audit.PATCH_DIR).glob("*.diff"))
    assert len(diffs) == 2
    text = "".join((out / audit.PATCH_DIR / d).read_text(encoding="utf-8") for d in diffs)
    assert 'os.environ' in text and "import os" in text
    assert report.name == audit.REPORT_FILE and (out / audit.JSON_FILE).is_file()
    md = report.read_text(encoding="utf-8")
    assert "مبيتطبّقش لوحده" in md and "حدود الفحص" in md and "خريطة نقاط الدخول" in md
    # a re-run clears stale diffs
    _w(proj, "settings.py", "DEBUG = False\n")
    audit.write_outputs(audit.run_audit(proj), out)
    assert list((out / audit.PATCH_DIR).glob("*.diff")) == []


def test_collect_skips_symlinks_vendor_dirs_and_survives_bad_bytes(tmp_path):
    _w(tmp_path, "node_modules/x/index.js", 'const apiKey = "sk_live_abcdef1234567890";')
    _w(tmp_path, "a.py", "x = 1\x00\n")
    (tmp_path / "bin.py").write_bytes(b"\xff\xfe\x00bad")
    outside = tmp_path.parent / "outside-secret.py"
    outside.write_text("SECRET_KEY = 'zzzzzzzzzzzz'\n", encoding="utf-8")
    try:
        os.symlink(outside, tmp_path / "link.py")
    except OSError:
        pass
    r = audit.run_audit(tmp_path)  # must not raise
    assert not any("node_modules" in f.path or f.path == "link.py" for f in r.findings)


def test_deep_nesting_and_syntax_errors_are_skipped(tmp_path):
    _w(tmp_path, "deep.py", "x = " + "(" * 400 + "1" + ")" * 400 + "\n")
    _w(tmp_path, "broken.py", "def (:\n")
    assert audit.run_audit(tmp_path).findings == []


def test_empty_project_reports_nothing_found_honestly(tmp_path):
    _w(tmp_path, "readme.txt", "hello")
    r = audit.run_audit(tmp_path)
    md = audit.render_report(r)
    assert "مش ضمان" in md and r.findings == []


def test_cli_audit_path_and_missing_inputs(tmp_path, capsys):
    proj = tmp_path / "proj"
    _w(proj, "app.py", VULN_FLASK)
    out = tmp_path / "rep"
    cfg = str(tmp_path / "missing.json")
    assert main(["--config", cfg, "audit", "--path", str(proj), "--out", str(out), "--no-model"]) == 0
    printed = capsys.readouterr().out
    assert "SEC-001" in printed and "الفحص الأمني" in printed
    assert (out / audit.REPORT_FILE).is_file()
    assert main(["--config", cfg, "audit"]) == 1
    assert main(["--config", cfg, "audit", "--path", str(tmp_path / "nope")]) == 1
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["--config", cfg, "audit", "--path", str(empty), "--no-model"]) == 1


def test_cli_audit_run_writes_into_the_run_folder(tmp_path, monkeypatch, settings, capsys):
    # the Django app takes the runs folder from settings instead of the
    # current directory, so the test points it at the same "runs" folder
    monkeypatch.chdir(tmp_path)
    settings.WUKALA_RUNS_DIR = tmp_path / "runs"
    _w(tmp_path, "runs/r1/deliverable/app.py", VULN_FLASK)
    cfg = str(tmp_path / "missing.json")
    assert main(["--config", cfg, "audit", "r1", "--no-model"]) == 0
    assert (tmp_path / "runs" / "r1" / audit.REPORT_FILE).is_file()
    assert (tmp_path / "runs" / "r1" / "deliverable" / "app.py").read_text(encoding="utf-8") == VULN_FLASK


def test_pipeline_writes_the_audit_report_and_flag_turns_it_off(tmp_path, monkeypatch):
    from wk_core.config import load_config
    from wk_core.llm import MockLLM
    from wk_runs.engine import Pipeline

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg = load_config(tmp_path / "missing.json")
    state = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("متجر إلكتروني")
    assert state.status == "done"
    assert (state.dir / audit.REPORT_FILE).is_file()
    assert (state.dir / audit.JSON_FILE).is_file()

    cfg2 = load_config(tmp_path / "missing.json")
    cfg2.raw["pipeline"]["security_audit"] = False
    state2 = Pipeline(cfg2, MockLLM(), runs_root=tmp_path / "runs2").start("حجز مواعيد")
    assert not (state2.dir / audit.REPORT_FILE).exists()


def test_an_audit_crash_never_fails_a_run(tmp_path, monkeypatch):
    from wk_core.config import load_config
    from wk_core.llm import MockLLM
    from wk_runs.engine import Pipeline

    def boom(*a, **k):
        raise RuntimeError("audit bug")

    monkeypatch.setattr(audit, "run_audit", boom)
    cfg = load_config(tmp_path / "missing.json")
    state = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").start("فكرة")
    assert state.status == "done"
