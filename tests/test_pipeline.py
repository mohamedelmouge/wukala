import json

from wukala.config import load_config
from wukala.llm import MockLLM
from wukala.pipeline import STAGES, Pipeline, run_manifest


def make_pipeline(tmp_path, llm=None, monkeypatch=None):
    if monkeypatch:
        monkeypatch.delenv("WUKALA_MODEL", raising=False)
        monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
        monkeypatch.chdir(tmp_path)
    cfg = load_config(tmp_path / "missing.json")
    return Pipeline(cfg, llm or MockLLM(), runs_root=tmp_path / "runs")


def test_full_run_produces_tested_deliverable(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق لتتبع المصاريف اليومية")

    assert state.status == "done"
    for stage, _ in STAGES:
        assert state.stages[stage].status == "done", stage

    deliverable = state.dir / "deliverable"
    assert (deliverable / "main.py").exists()
    assert (deliverable / "tests" / "test_main.py").exists()
    assert (deliverable / "README.md").exists()

    # every stage saved an artifact and the state file round-trips
    assert (state.dir / "01-research.md").exists()
    assert (state.dir / "09-client-report-ar.md").exists()  # Arabic client report
    reloaded = type(state).load(state.dir)
    assert reloaded.status == "done"
    assert reloaded.idea == state.idea


def test_each_stage_uses_its_configured_model(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(
        json.dumps(
            {
                "models": {"planner": "planner-model", "coder": "coder-model"},
                "roles": {
                    "researcher": {"model": "planner"},
                    "po": {"model": "planner"},
                    "scrum_master": {"model": "planner"},
                    "architect": {"model": "planner"},
                    "dev": {"model": "coder"},
                    "reviewer": {"model": "coder"},
                    "qa": {"model": "coder"},
                    "devops": {"model": "planner"},
                },
            }
        )
    )
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(cfg_file), mock, runs_root=tmp_path / "runs")
    state = pipe.start("idea")

    models_by_stage = {stage: state.stages[stage].model for stage, _ in STAGES}
    assert models_by_stage["build"] == "coder-model"
    assert models_by_stage["research"] == "planner-model"
    assert models_by_stage["delivery"] == "planner-model"


def test_review_rejection_loops_back_to_dev(tmp_path, monkeypatch):
    reviews = []

    def responder(system, messages):
        # CoVe (M54): the REVISED review carries the gating verdict
        user = "\n".join(m["content"] for m in messages if m["role"] == "user")
        if "Role key: reviewer" in system and "VERIFICATION RESULTS" in user:
            # verdict voting (M57) with ESC early-stopping (M74,
            # arXiv:2401.10480): two agreeing samples end a round, so a
            # round is 2 revise calls; reject the whole first round,
            # approve after
            reviews.append(1)
            if len(reviews) <= 2:
                return "Found a bug.\n\nVerdict: CHANGES REQUESTED: fix input validation"
            return "Looks good now.\n\nVerdict: APPROVED"
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, llm=MockLLM(responder), monkeypatch=monkeypatch)
    state = pipe.start("idea")
    assert state.status == "done"
    assert len(reviews) == 4  # 2 votes per round after ESC early stop (M74)
    assert state.stages["build"].attempts == 2


def test_run_fails_after_max_review_rounds(tmp_path, monkeypatch):
    builds = []

    def responder(system, messages):
        if "Role key: reviewer" in system:
            return "Still broken.\n\nVerdict: CHANGES REQUESTED: nope"
        if "Role key: dev" in system:
            # evolve cosmetically but never fix: the round cap, not the
            # fix-loop stabilizer (M73), is what stops this run
            builds.append(1)
            return (
                "```path:main.py\n"
                f"def main():\n    print('attempt {len(builds)}')\n"
                "```\n"
            )
        return MockLLM._default_response(system, messages)

    pipe = make_pipeline(tmp_path, llm=MockLLM(responder), monkeypatch=monkeypatch)
    state = pipe.start("idea")
    assert state.status == "failed"
    assert state.stages["build"].attempts == 3  # initial + 2 review rounds


def test_resume_skips_completed_stages(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)

    def stop_at_build(system, messages):
        if "Role key: dev" in system:
            raise RuntimeError("simulated crash")
        return MockLLM._default_response(system, messages)

    # self-refine (M56) would add dev calls after the resume; pinned off
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"self_refine": False}}))
    cfg = load_config(cfg_file)
    try:
        Pipeline(cfg, MockLLM(stop_at_build), runs_root=tmp_path / "runs").start("idea")
        assert False, "should have raised"
    except RuntimeError:
        pass

    run_id = next((tmp_path / "runs").iterdir()).name
    good = MockLLM()
    state = Pipeline(cfg, good, runs_root=tmp_path / "runs").resume(run_id)
    assert state.status == "done"
    # stages before build were not re-run: only one research/product/... call each
    systems = [c["messages"][0]["content"] for c in good.calls]
    assert sum("Role key: po." in s for s in systems) == 0
    assert sum("Role key: dev." in s for s in systems) == 1


def test_manifest_lists_all_stages(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("idea")
    manifest = run_manifest(state)
    for stage, _ in STAGES:
        assert stage in manifest
    assert "done" in manifest


def make_pipeline_with_rounds(tmp_path, rounds, monkeypatch):
    import json as _json

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(
        _json.dumps({"pipeline": {"max_review_rounds": rounds}}), encoding="utf-8"
    )
    cfg = load_config(cfg_path)
    return Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs")


def _always_reject(system, messages):
    if "Role key: reviewer" in system:
        return "Still broken.\n\nVerdict: CHANGES REQUESTED: nope"
    if "Role key: dev" in system:
        # evolve cosmetically but never fix: the round cap, not the
        # fix-loop stabilizer (M73), is what stops these runs
        _always_reject.builds += 1
        return (
            "```path:main.py\n"
            f"def main():\n    print('attempt {_always_reject.builds}')\n"
            "```\n"
        )
    return MockLLM._default_response(system, messages)


_always_reject.builds = 0


def test_max_review_rounds_zero_fails_on_first_rejection(tmp_path, monkeypatch):
    pipe = make_pipeline_with_rounds(tmp_path, 0, monkeypatch)
    pipe.llm = MockLLM(_always_reject)
    state = pipe.start("idea")
    assert state.status == "failed"
    assert state.stages["build"].attempts == 1


def test_max_review_rounds_custom_limit(tmp_path, monkeypatch):
    cfg_path = tmp_path / "wukala.config.json"
    import json as _json

    cfg_path.write_text(
        _json.dumps({"pipeline": {"max_review_rounds": 3}}), encoding="utf-8"
    )
    cfg = load_config(cfg_path)
    pipe = Pipeline(cfg, MockLLM(_always_reject), runs_root=tmp_path / "runs")
    state = pipe.start("idea")
    assert state.status == "failed"
    assert state.stages["build"].attempts == 4  # initial + 3 rounds


def test_max_review_rounds_config_defaults_and_clamps(tmp_path, monkeypatch):
    import json as _json

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    default_cfg = load_config(tmp_path / "missing.json")
    assert default_cfg.max_review_rounds == 2

    cfg_path = tmp_path / "wukala.config.json"
    cfg_path.write_text(_json.dumps({"pipeline": {"max_review_rounds": 99}}))
    assert load_config(cfg_path).max_review_rounds == 10
    cfg_path.write_text(_json.dumps({"pipeline": {"max_review_rounds": "junk"}}))
    assert load_config(cfg_path).max_review_rounds == 2


def test_model_timeout_fails_run_cleanly_and_resumes(tmp_path, monkeypatch):
    """M92: a model timeout must surface as a failed, resumable run with a
    clear Arabic message - never a silently dead worker thread."""
    from wukala.llm import LLMError

    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    monkeypatch.delenv("WUKALA_BASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)

    def timed_out(system, messages):
        if "Role key: dev" in system:
            raise LLMError("model server at http://x:1 failed: timed out")
        return MockLLM._default_response(system, messages)

    # self-refine (M56) would add dev calls after the resume; pinned off
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"self_refine": False}}))
    cfg = load_config(cfg_file)
    state = Pipeline(cfg, MockLLM(timed_out), runs_root=tmp_path / "runs").start("idea")
    assert state.status == "failed"
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فشلت التشغيلة" in log
    assert "استكمال الجولة" in log

    resumed = Pipeline(cfg, MockLLM(), runs_root=tmp_path / "runs").resume(state.run_id)
    assert resumed.status == "done"


def test_business_canvas_written_and_feeds_later_stages(tmp_path, monkeypatch):
    # M99: business model canvas (MaRGen, arXiv:2508.01370) - the
    # researcher writes the business of the idea itself after the
    # research note, and stages subscribed to research read it.
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("فكرة لتطبيق توصيل أكل")

    assert state.status == "done"
    canvas = state.dir / "01a-business-canvas.md"
    assert canvas.exists() and canvas.read_text(encoding="utf-8").strip()

    po_calls = [
        c
        for c in mock.calls
        if "Role key: po" in c["messages"][0]["content"]
    ]
    assert any(
        "BUSINESS MODEL CANVAS"
        in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in po_calls
    )


def test_business_canvas_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"business_canvas": False}}))
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(cfg_file), mock, runs_root=tmp_path / "runs")
    state = pipe.start("فكرة")
    assert state.status == "done"
    assert not (state.dir / "01a-business-canvas.md").exists()


def test_canvas_competitors_grounded_in_live_market_results(tmp_path, monkeypatch):
    # M100: when the live market search returned results, the canvas
    # prompt carries them and asks for the المنافسون section to name
    # them (retrieval-grounded generation, RAG arXiv:2005.11401).
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("فكرة لتطبيق توصيل أكل")
    assert state.status == "done"

    calls_before = len(mock.calls)
    market_results = [
        {
            "title": "Acme Food Delivery",
            "url": "https://acme.example",
            "snippet": "Acme delivers food in Cairo",
        }
    ]
    pipe._run_business_canvas(
        state,
        "research note",
        "m",
        0.2,
        market_results=market_results,
        market_provider="duckduckgo",
    )
    assert len(mock.calls) == calls_before + 1
    user_text = "\n".join(
        m["content"] for m in mock.calls[-1]["messages"] if m["role"] == "user"
    )
    assert "Acme Food Delivery" in user_text
    assert "المنافسون" in user_text
    assert (state.dir / "01a-business-canvas.md").exists()


def test_product_fit_written_against_canvas(tmp_path, monkeypatch):
    # M101: after delivery, the reviewer compares the deliverable with
    # the canvas MVP scope and writes 05p-product-fit.md (ReqToCode
    # traceability extended to business scope, arXiv:2603.13999).
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("فكرة لتطبيق توصيل أكل")

    assert state.status == "done"
    fit = state.dir / "05p-product-fit.md"
    assert fit.exists() and fit.read_text(encoding="utf-8").strip()
    fit_calls = [
        c
        for c in mock.calls
        if "PRODUCT FIT CHECK"
        in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
    ]
    assert len(fit_calls) == 1
    user_text = "\n".join(
        m["content"] for m in fit_calls[0]["messages"] if m["role"] == "user"
    )
    assert "BUSINESS MODEL CANVAS" in user_text
    assert "MVP" in user_text


def test_product_fit_skipped_without_canvas(tmp_path, monkeypatch):
    # canvas off -> product-fit check has nothing to compare against
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"business_canvas": False}}))
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(cfg_file), mock, runs_root=tmp_path / "runs")
    state = pipe.start("فكرة")
    assert state.status == "done"
    assert not (state.dir / "05p-product-fit.md").exists()


def test_product_fit_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"product_fit": False}}))
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(cfg_file), mock, runs_root=tmp_path / "runs")
    state = pipe.start("فكرة")
    assert state.status == "done"
    assert not (state.dir / "05p-product-fit.md").exists()


def test_perceived_spec_lifted_and_checked_by_reviewer(tmp_path, monkeypatch):
    # M105: specification alignment (Specine, arXiv:2509.01313) - the dev
    # restates its perceived spec before coding; it is lifted into
    # 04c-perceived-spec.md and the reviewer checks alignment against it.
    def responder(system, messages):
        if "Role key: dev" in system:
            return (
                "## PERCEIVED SPEC\n"
                "- تطبيق يتتبع المصاريف اليومية\n"
                "- خارج النطاق: تقارير PDF\n\n"
                "```path:main.py\n"
                "def main():\n"
                "    print('hi')\n\n"
                "if __name__ == '__main__':\n"
                "    main()\n"
                "```\n"
            )
        return MockLLM._default_response(system, messages)

    mock = MockLLM(responder)
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")

    assert state.status == "done"
    spec = state.dir / "04c-perceived-spec.md"
    assert spec.exists()
    assert "يتتبع المصاريف" in spec.read_text(encoding="utf-8")
    reviewer_calls = [
        c for c in mock.calls if "Role key: reviewer" in c["messages"][0]["content"]
    ]
    assert any(
        "PERCEIVED SPEC"
        in "\n".join(m["content"] for m in c["messages"] if m["role"] == "user")
        for c in reviewer_calls
    )


def test_spec_align_instruction_on_build_prompt_and_tolerant_without_section(
    tmp_path, monkeypatch
):
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    dev_systems = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: dev" in c["messages"][0]["content"]
    ]
    assert any("## PERCEIVED SPEC" in s for s in dev_systems)
    # the mock dev skipped the section: no artifact, run still done
    assert not (state.dir / "04c-perceived-spec.md").exists()


def test_spec_align_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"spec_align": False}}))
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(cfg_file), mock, runs_root=tmp_path / "runs")
    state = pipe.start("فكرة")
    assert state.status == "done"
    dev_systems = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: dev" in c["messages"][0]["content"]
    ]
    assert not any("## PERCEIVED SPEC" in s for s in dev_systems)


def test_qa_metamorphic_instruction_and_audit(tmp_path, monkeypatch):
    # M107: metamorphic relation tests for LLM-generated code (Wang &
    # Zhu, arXiv:2406.06864) - the QA is asked for them and whatever it
    # wrote is counted deterministically into the activity log.
    def responder(system, messages):
        if "Role key: qa" in system:
            return (
                "```path:tests/test_main.py\n"
                "def test_example():\n"
                "    assert True\n\n"
                "# METAMORPHIC\n"
                "def test_idempotent():\n"
                "    assert True\n\n"
                "# METAMORPHIC\n"
                "def test_inverse_roundtrip():\n"
                "    assert True\n"
                "```\n\nVerdict: PASS"
            )
        return MockLLM._default_response(system, messages)

    mock = MockLLM(responder)
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")

    assert state.status == "done"
    qa_systems = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: qa" in c["messages"][0]["content"]
    ]
    assert any("METAMORPHIC" in s for s in qa_systems)
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ميتامورفيك" in log and "2 اختبار" in log


def test_qa_metamorphic_audit_records_absence(tmp_path, monkeypatch):
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ما كتبش اختبارات علاقات" in log


def test_metamorphic_tests_can_be_turned_off(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"metamorphic_tests": False}}))
    monkeypatch.chdir(tmp_path)
    mock = MockLLM()
    pipe = Pipeline(load_config(cfg_file), mock, runs_root=tmp_path / "runs")
    state = pipe.start("فكرة")
    assert state.status == "done"
    qa_systems = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: qa" in c["messages"][0]["content"]
    ]
    assert not any("METAMORPHIC" in s for s in qa_systems)


def test_assumptions_lifted_from_research(tmp_path, monkeypatch):
    # M108: requirement clarification (ClarifyGPT, arXiv:2310.10996),
    # non-interactive variant: open questions + assumptions get lifted
    # into 01b-assumptions.md.
    def responder(system, messages):
        if "Role key: researcher" in system:
            return (
                "ملاحظة بحث\n\n"
                "## OPEN QUESTIONS AND ASSUMPTIONS\n"
                "- مين المستخدمين؟ افترضنا: أصحاب محلات\n"
                "- أي منصة؟ افترضنا: ويب\n"
            )
        return MockLLM._default_response(system, messages)

    mock = MockLLM(responder)
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    text = (state.dir / "01b-assumptions.md").read_text(encoding="utf-8")
    assert "أصحاب محلات" in text
    systems = [
        c["messages"][0]["content"]
        for c in mock.calls
        if "Role key: researcher" in c["messages"][0]["content"]
    ]
    assert any("OPEN QUESTIONS AND ASSUMPTIONS" in s for s in systems)


def test_assumptions_tolerant_and_toggle(tmp_path, monkeypatch):
    mock = MockLLM()
    pipe = make_pipeline(tmp_path, llm=mock, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    assert not (state.dir / "01b-assumptions.md").exists()
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ما كتبش الأسئلة المفتوحة" in log

    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"clarify": False}}))
    mock2 = MockLLM()
    pipe2 = Pipeline(load_config(cfg_file), mock2, runs_root=tmp_path / "runs2")
    st2 = pipe2.start("فكرة")
    assert st2.status == "done"
    assert not any(
        "OPEN QUESTIONS AND ASSUMPTIONS" in c["messages"][0]["content"]
        for c in mock2.calls
    )


def test_docstring_audit_counts_gaps(tmp_path, monkeypatch):
    # M109: completeness criterion from DocAgent (arXiv:2504.08725) as a
    # local audit over the delivered code.
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    d = state.dir / "deliverable"
    (d / "lib.py").write_text(
        'def full(a, b):\n    """Add a and b."""\n    return a + b\n\n'
        'def partial(x, y):\n    """Uses x."""\n    return x\n\n'
        "def bare():\n    return 1\n\n"
        "def _private():\n    return 2\n",
        encoding="utf-8",
    )
    pipe._run_docstring_audit(state)
    text = (state.dir / "08b-docstring-audit.md").read_text(encoding="utf-8")
    assert "موثّق بالكامل (كل المعاملات مذكورة): 1" in text
    assert "`bare`" in text and "y" in text
    assert "_private" not in text
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "فحص التوثيق" in log


def test_docstring_audit_toggle_off(tmp_path, monkeypatch):
    monkeypatch.delenv("WUKALA_MODEL", raising=False)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"docstring_audit": False}}))
    monkeypatch.chdir(tmp_path)
    pipe = Pipeline(load_config(cfg_file), MockLLM(), runs_root=tmp_path / "runs")
    state = pipe.start("فكرة")
    assert state.status == "done"
    assert not (state.dir / "08b-docstring-audit.md").exists()


def test_parse_suggestions_tolerant():
    from wukala.pipeline import parse_suggestions

    items = parse_suggestions(
        "مقدمة\n- [HIGH] إضافة بحث :: أسهل في الاستخدام\n2. [weird] ألوان\n* تصدير\n- ab\n"
    )
    assert [i["title"] for i in items] == ["إضافة بحث", "ألوان", "تصدير"]
    assert items[0]["priority"] == "HIGH" and items[1]["priority"] == "MED"
    assert items[0]["reason"] == "أسهل في الاستخدام"
    assert all(i["status"] == "pending" for i in items)
    assert parse_suggestions("") == []


def test_suggestions_written_after_delivery_and_toggle(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    # the mock reviewer answers the proposal call with plain text: the run
    # must complete either way, and the activity log must say what happened
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "اقتراحات التعديل" in log or "اقترح" in log
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"suggestions": False}}))
    pipe2 = Pipeline(load_config(cfg_file), MockLLM(), runs_root=tmp_path / "runs2")
    s2 = pipe2.start("فكرة")
    assert not (s2.dir / "suggestions.json").exists()


def test_extract_investor_view_and_verdict():
    from wukala.pipeline import extract_investor_view, investor_verdict

    canvas = (
        "## شرائح العملاء\n- طلبة\n"
        "## INVESTOR CASE: حجج مع وضد\nFOR: سوق كبير جدا ومفتوح\nAGAINST: منافسة شديدة\nVerdict: pivot\n"
        "## نطاق الـ MVP\n- بحث\n"
        "## RISKIEST ASSUMPTION: الفرضية الأخطر\nالطلبة هيدفعوا. تجربة: ٣٠ حجز مسبق.\n"
    )
    view = extract_investor_view(canvas)
    assert "INVESTOR CASE" in view and "RISKIEST ASSUMPTION" in view
    assert "شرائح العملاء" not in view and "نطاق الـ MVP" not in view
    assert investor_verdict(view) == "PIVOT"
    assert extract_investor_view("## شرائح العملاء\n- طلبة\n") == ""
    assert investor_verdict("") == ""


def test_canvas_prompt_asks_for_investor_sections_and_toggle(tmp_path, monkeypatch):
    mock_pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = mock_pipe.start("تطبيق مصاريف")
    assert state.status == "done"
    calls = [
        c for c in mock_pipe.llm.calls
        if "BUSINESS MODEL CANVAS for this idea" in "\n".join(m["content"] for m in c["messages"])
    ]
    assert calls and "INVESTOR CASE" in calls[0]["messages"][1]["content"]
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "رؤية المستثمر" in log
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"investor_view": False}}))
    llm = MockLLM()
    p2 = Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs3")
    s2 = p2.start("فكرة")
    assert not (s2.dir / "01c-investor-view.md").exists()
    assert not any(
        "INVESTOR CASE" in "\n".join(m["content"] for m in c["messages"]) for c in llm.calls
    )


def test_moscow_counts_and_prompt_toggle(tmp_path, monkeypatch):
    from wukala.pipeline import moscow_counts

    c = moscow_counts("- [MUST] بحث\n- [must] دخول\n- [ SHOULD ] تقارير\n- [COULD] ألوان\n- بدون وسم")
    assert c == {"MUST": 2, "SHOULD": 1, "COULD": 1}
    assert sum(moscow_counts("").values()) == 0
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    assert any(
        "[MUST]" in c["messages"][1]["content"]
        for c in pipe.llm.calls
        if "BUSINESS MODEL CANVAS for this idea" in "\n".join(m["content"] for m in c["messages"])
    )
    log = (state.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ترتيب نطاق الـ MVP" in log
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"moscow": False}}))
    llm = MockLLM()
    s2 = Pipeline(load_config(cfg_file), llm, runs_root=tmp_path / "runs4").start("فكرة")
    assert not any(
        "[MUST]" in "\n".join(m["content"] for m in c["messages"])
        and "BUSINESS MODEL CANVAS for this idea" in "\n".join(m["content"] for m in c["messages"])
        for c in llm.calls
    )
    log2 = (s2.dir / "00-activity.log").read_text(encoding="utf-8")
    assert "ترتيب نطاق الـ MVP" not in log2


def test_known_gaps_from_run_files(tmp_path, monkeypatch):
    from wukala.pipeline import known_gaps, KNOWN_GAPS_HEADING

    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    (state.dir / "08-test-results.txt").write_text("SKIPPED: off by default\n", encoding="utf-8")
    (state.dir / "05p-product-fit.md").write_text("ملخص\nFit: PARTIAL\n", encoding="utf-8")
    (state.dir / "08a-readme-check.md").write_text("x\n", encoding="utf-8")
    (state.dir / "07b-static-gate.md").unlink(missing_ok=True)
    gaps = known_gaps(state)
    joined = "\n".join(gaps)
    assert "SKIPPED" in joined and "PARTIAL" in joined and "08a-readme-check.md" in joined
    assert "07b" not in joined
    out = pipe._append_known_gaps(state, "تقرير")
    assert KNOWN_GAPS_HEADING in out and out.count(KNOWN_GAPS_HEADING) == 1
    assert pipe._append_known_gaps(state, out) == out  # idempotent
    for f in ("08-test-results.txt", "05p-product-fit.md", "08a-readme-check.md"):
        (state.dir / f).unlink()
    for rec in state.stages.values():
        rec.validation_failures = []
    assert known_gaps(state) == []
    assert pipe._append_known_gaps(state, "تقرير") == "تقرير"


def test_known_gaps_toggle_and_report_section(tmp_path, monkeypatch):
    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    report = (state.dir / "09-client-report-ar.md").read_text(encoding="utf-8")
    from wukala.pipeline import known_gaps, KNOWN_GAPS_HEADING

    assert (KNOWN_GAPS_HEADING in report) == bool(known_gaps(state))
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"known_gaps": False}}))
    s2 = Pipeline(load_config(cfg_file), MockLLM(), runs_root=tmp_path / "runs5").start("فكرة")
    r2 = (s2.dir / "09-client-report-ar.md").read_text(encoding="utf-8")
    assert KNOWN_GAPS_HEADING not in r2


def test_flag_ungrounded_numbers():
    from wukala.pipeline import flag_ungrounded_numbers, UNSOURCED_TAG

    sources = "تطبيق مصاريف للطلبة. السوق فيه 2000000 طالب حسب البحث. السعر 50 جنيه"
    canvas = (
        "## شرائح العملاء\n"
        "- 2,000,000 طالب جامعي\n"
        "- سوق 5 مليون مستخدم\n"
        "- السعر 50 جنيه شهريا\n"
        "- اشتراك 99 جنيه و 30% خصم\n"
        "- في سنة 2026 هنبدأ\n"
        "- ٣ مراحل بس\n"
    )
    out, n = flag_ungrounded_numbers(canvas, sources)
    lines = out.splitlines()
    assert UNSOURCED_TAG not in lines[1]
    assert UNSOURCED_TAG in lines[2]
    assert UNSOURCED_TAG not in lines[3]
    assert lines[4].count(UNSOURCED_TAG) == 1
    assert UNSOURCED_TAG not in lines[5]
    assert UNSOURCED_TAG not in lines[6]
    assert n == 2
    out2, n2 = flag_ungrounded_numbers(out, sources)
    assert out2 == out and n2 == 0
    assert flag_ungrounded_numbers("", "x") == ("", 0)


def test_number_grounding_toggle(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg_file = tmp_path / "c.json"
    cfg_file.write_text(json.dumps({"pipeline": {"number_grounding": False}}))
    s = Pipeline(load_config(cfg_file), MockLLM(), runs_root=tmp_path / "runs6").start("فكرة")
    canvas = (s.dir / "01a-business-canvas.md").read_text(encoding="utf-8")
    from wukala.pipeline import UNSOURCED_TAG

    assert UNSOURCED_TAG not in canvas


def test_a11y_lint_findings():
    from wukala.a11y import lint_html

    bad = (
        "<html><body><img src='a.png'><input id='n' type='text'>"
        "<input type='hidden' name='x'><p>مرحبا بيك في التطبيق</p></body></html>"
    )
    f = lint_html(bad)
    assert any("alt" in x for x in f)
    assert any("label" in x for x in f)
    assert any("lang" in x for x in f)
    assert any("rtl" in x for x in f)
    good = (
        "<html lang='ar' dir='rtl'><body><img src='a.png' alt='x'>"
        "<label for='n'>الاسم</label><input id='n' type='text'>"
        "<label>بريد <input type='email'></label><input type='submit'>"
        "<p>مرحبا بيك في التطبيق</p></body></html>"
    )
    assert lint_html(good) == []
    # partial template: no <html>, so no lang/dir findings
    assert lint_html("<div>مرحبا بيك في التطبيق</div>") == []


def test_a11y_audit_file_and_known_gap(tmp_path, monkeypatch):
    from wukala.pipeline import known_gaps

    pipe = make_pipeline(tmp_path, monkeypatch=monkeypatch)
    state = pipe.start("تطبيق مصاريف")
    d = state.dir / "deliverable"
    (d / "templates").mkdir(exist_ok=True)
    (d / "templates" / "index.html").write_text(
        "<html><body><img src='a.png'></body></html>", encoding="utf-8"
    )
    pipe._run_a11y_audit(state)
    text = (state.dir / "08c-a11y-audit.md").read_text(encoding="utf-8")
    assert "templates/index.html" in text and "alt" in text
    assert any("08c-a11y-audit.md" in g for g in known_gaps(state))
    (d / "templates" / "index.html").write_text(
        "<html lang='ar' dir='rtl'><body></body></html>", encoding="utf-8"
    )
    pipe._run_a11y_audit(state)
    assert not (state.dir / "08c-a11y-audit.md").exists()
