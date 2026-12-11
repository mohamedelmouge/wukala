"""Command line interface.

  wukala run "فكرة العميل"      start a run (add --provider mock to try with no GPU)
  wukala run --resume <run_id>  continue a failed/interrupted run
  wukala list                   list runs
  wukala show <run_id>          show a run's stage status
  wukala roles                  list the Scrum roles and their configured models
  wukala doctor                 check the model server is reachable and list models
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import ConfigError, load_config
from .llm import LLMError, MockLLM, OpenAICompatibleClient
from .pipeline import Pipeline, STAGE_TITLES_AR, run_manifest
from .roles import ROLES
from .state import list_runs


def _make_llm(args, config):
    if getattr(args, "provider", "openai") == "mock":
        return MockLLM()
    from .direct import make_client

    return make_client(config)


def _archives_path() -> Path:
    return Path("runs").parent / "wukala.archives.json"


def _load_archives() -> list:
    import json

    try:
        return json.loads(_archives_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save_archives(archives: list) -> None:
    import json

    _archives_path().write_text(
        json.dumps(archives, ensure_ascii=False), encoding="utf-8"
    )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="wukala")
    parser.add_argument("--config", help="path to config JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="start or resume a run")
    p_run.add_argument(
        "--stack",
        help="force a tech team (django, react, node, laravel, flutter, flask, fastapi, python)",
    )
    p_run.add_argument("idea", nargs="?", help="the client's idea")
    p_run.add_argument("--resume", metavar="RUN_ID", help="resume an existing run")
    p_run.add_argument(
        "--provider",
        choices=["openai", "mock"],
        default="openai",
        help="openai = your model server (Ollama/vLLM); mock = offline demo",
    )

    p_list = sub.add_parser("list", help="list runs")
    p_list.add_argument("--status", choices=["running", "done", "failed", "canceled"])
    p_list.add_argument("--q", help="filter by idea or note text")
    p_list.add_argument("--archived", action="store_true", help="show only archived runs")
    p_archive = sub.add_parser("archive", help="archive/unarchive a run (hidden from default list)")
    p_archive.add_argument("run_id")
    p_search = sub.add_parser("search", help="search inside run artifacts")
    p_search.add_argument("query")
    p_search.add_argument("--limit", type=int, default=50)
    p_search.add_argument("--archived", action="store_true", help="also search archived runs")
    p_export = sub.add_parser("export", help="zip a whole run folder")
    p_export.add_argument("run_id")
    p_export.add_argument("--out", help="output zip path (default: wukala-export-<run_id>.zip)")
    p_cleanup = sub.add_parser("cleanup", help="delete old failed/canceled runs (dry-run by default)")
    p_cleanup.add_argument("--days", type=int, default=30, help="age threshold in days (default 30)")
    p_cleanup.add_argument("--yes", action="store_true", help="actually delete (default: only show what would go)")
    sub.add_parser("stats", help="aggregate stats across all runs")
    p_digest = sub.add_parser("digest", help="markdown digest of recent runs")
    p_digest.add_argument("--days", type=int, default=7, help="window in days (default 7)")
    p_digest.add_argument("--out", help="write the markdown to this file")
    p_digest.add_argument("--client", help="only runs for this client name")
    p_serve = sub.add_parser("serve", help="minimal web UI")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--provider", choices=["openai", "mock"], default="openai")
    p_serve.add_argument("--legacy", action="store_true", help="use the old stdlib backend instead of Django")
    p_serve.add_argument("--django", action="store_true", help=argparse.SUPPRESS)  # accepted alias, now the default
    p_show = sub.add_parser("show", help="show one run")
    p_show.add_argument("run_id")
    sub.add_parser("roles", help="list roles and their models")
    p_init = sub.add_parser("init", help="first-run setup: probe Ollama, pick a model, write config")
    p_init.add_argument("--base-url", help="Ollama server URL (default http://127.0.0.1:11434)")
    p_init.add_argument("--model", help="model name to use for every role")
    p_init.add_argument("--force", action="store_true", help="overwrite an existing config file")
    p_init.add_argument("--no-probe", action="store_true", help="skip the Ollama reachability check")
    p_bench = sub.add_parser(
        "bench", help="score a finished run against a single-prompt baseline from the same model"
    )
    p_bench.add_argument("run_id")
    p_bench.add_argument("--provider", choices=["openai", "mock"], default="openai")
    p_audit = sub.add_parser(
        "audit",
        help="security audit of a delivered project: entry points, per-door checks, "
        "verified findings, proposed patches (never applied)",
    )
    p_audit.add_argument("run_id", nargs="?", help="audit this run's deliverable/")
    p_audit.add_argument("--path", help="audit any project folder instead of a run")
    p_audit.add_argument("--out", help="where to write the report (default: the run folder, or ./wukala-audit)")
    p_audit.add_argument("--no-model", action="store_true", help="skip the model verification pass")
    p_audit.add_argument("--provider", choices=["openai", "mock"], default="openai")
    sub.add_parser("doctor", help="check the model server")
    p_rules = sub.add_parser(
        "rules", help="the login/logout rules, the part->rules map, or the exact block a stage gets"
    )
    p_rules.add_argument("area", nargs="?", help="Password | Session | Login | Logout | Access | Reset | Errors | Tests | rule id")
    p_rules.add_argument("--map", action="store_true", help="print the part -> rules map")
    p_rules.add_argument("--for", dest="idea", metavar="IDEA", help="show the block the pipeline would inject for this idea")
    p_rules.add_argument("--stack", default="", help="django | flask | fastapi | node | ... (adds stack notes)")
    p_rules.add_argument("--stage", default="build", choices=["design", "build", "review", "qa"])
    p_rules.add_argument(
        "--vendored",
        action="store_true",
        help="the vendored front-end skills and the tools that are not rules (M164)",
    )
    p_rules.add_argument(
        "--budget",
        type=int,
        default=None,
        help="max characters of vendored text in the block (default 6000)",
    )
    sub.add_parser("remote-enable", help="show the third-party/cost warning and record explicit consent for the remote API")
    p_smoke = sub.add_parser(
        "smoke", help="real end-to-end check on YOUR model server: one tiny idea, full pipeline, per-stage timings"
    )
    p_smoke.add_argument("--idea", help="override the built-in tiny idea")
    p_smoke.add_argument(
        "--fast", action="store_true",
        help="flip the quality extras off (debate, CoVe, voting, self-refine, expansion) for a quick check",
    )
    p_smoke.add_argument(
        "--provider", choices=["openai", "mock"], default="openai",
        help="openai = your model server (Ollama/vLLM); mock = offline demo",
    )
    p_setup = sub.add_parser("setup", help="install python libs + pull Ollama models (one-time)")
    p_setup.add_argument("--no-pip", action="store_true", help="skip the pip install step")
    p_setup.add_argument("--no-direct", action="store_true", help="skip installing llama-cpp-python (direct GGUF backend)")
    p_setup.add_argument("--no-pull", action="store_true", help="skip the ollama pull step")
    p_setup.add_argument("--model", action="append", help="model to pull (repeatable); defaults to the config's models")

    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"NOT OK: {exc}", file=sys.stderr)
        return 2

    if args.command == "setup":
        from .setupenv import configured_models, run_setup

        cfg_raw = getattr(config, "raw", {}) if config else {}
        models = args.model or configured_models(cfg_raw)
        def _confirm_pull(wanted):
            # M88: never download gigabytes unannounced. On a terminal,
            # ask first; anywhere else (scripts, CI) keep the explicit
            # flags: --no-pull skips, --model picks.
            if not sys.stdin.isatty():
                return True
            print("setup هينزّل الموديلات دي من النت (ممكن تكون كبيرة):")
            for name in wanted:
                print("  -", name)
            ans = input("ماشي؟ [y/N] ").strip().lower()
            return ans in ("y", "yes", "نعم", "اه", "أه", "ايوه")

        results = run_setup(
            models=models,
            install_python_libs=not args.no_pip,
            pull_models=not args.no_pull,
            install_direct=not args.no_direct,
            confirm=_confirm_pull,
        )
        return 0 if all("فشل" not in v and "مش متسطب" not in v and "مش موجود" not in v
                        for v in results.values()) else 1

    if args.command == "bench":
        from .bench import run_bench
        from .state import RunState

        llm = _make_llm(args, config)
        try:
            st = RunState.load(Path("runs") / args.run_id)
        except (OSError, ValueError):
            print("مش لاقي الجولة")
            return 1
        try:
            print(run_bench(llm, config, st.idea, st.dir))
        except LLMError as exc:
            # M160: the baseline needs one real model call; when the server
            # is down the user got a Python traceback instead of the fix.
            print(f"المقارنة محتاجة رد من الموديل على البرومبت الواحد، والاتصال فشل: {exc}")
            print("اتأكد إن الخادم شغّال: python3 -m wukala doctor")
            return 1
        return 0

    if args.command == "audit":
        from . import audit

        if args.path:
            root = Path(args.path)
            out_dir = Path(args.out) if args.out else Path("wukala-audit")
        elif args.run_id:
            run_dir = Path("runs") / args.run_id
            root = run_dir / "deliverable"
            out_dir = Path(args.out) if args.out else run_dir
        else:
            print("لازم تديني run_id أو --path لمجلد المشروع")
            return 1
        if not root.is_dir():
            print(f"مش لاقي المجلد ده: {root}")
            return 1
        llm = None
        model = ""
        if not args.no_model:
            try:
                llm = _make_llm(args, config)
                model = config.model_for("reviewer")
            except Exception:  # noqa: BLE001 - no model is a degraded audit, not a failure
                llm = None
        result = audit.run_audit(root, llm=llm, model=model)
        if result.files_scanned == 0:
            print("المجلد ده مفيهوش ملفات كود أقدر أفحصها.")
            return 1
        report = audit.write_outputs(result, out_dir)
        print(audit.summary_line(result))
        if result.model_note:
            print(result.model_note)
        for f in result.findings[:8]:
            print(f"  {f.id} [{f.severity}] {f.path}:{f.line}  {f.title_ar}")
        print(f"التقرير: {report}")
        return 0

    if args.command == "init":
        from .initwiz import run_init

        return run_init(
            config.path,
            base_url=args.base_url,
            model=args.model,
            force=args.force,
            no_probe=args.no_probe,
        )

    if args.command == "run":
        if not args.resume and not args.idea:
            p_run.error("give an idea, or --resume a run id")
        llm = _make_llm(args, config)
        pipe = Pipeline(config, llm, progress=lambda m: print(m, flush=True))
        try:
            state = (
                pipe.resume(args.resume)
                if args.resume
                else pipe.start(args.idea, stack=args.stack or "")
            )
        except LLMError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print()
        print(run_manifest(state))
        return 0 if state.status == "done" else 1

    if args.command == "serve":
        if args.legacy:
            from .web import serve

            serve(config, args.provider, args.host, args.port, Path("runs"))
        else:
            from .dj.runner import serve_django

            serve_django(config, args.provider, args.host, args.port, Path("runs"))
        return 0

    if args.command == "cleanup":
        from .cleanup import delete_runs, find_stale_runs

        try:
            stale = find_stale_runs(Path("runs"), days=args.days)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not stale:
            print(f"no failed/canceled runs older than {args.days} days")
            return 0
        for r in stale:
            print(f"{r['id']}  {r['status']:8s}  {r['idea'][:60]}")
        if not args.yes:
            print(f"\n{len(stale)} run(s) would be deleted. Re-run with --yes to delete.")
            return 0
        removed = delete_runs(Path("runs"), [r["id"] for r in stale])
        print(f"deleted {removed} run(s)")
        return 0

    if args.command == "export":
        import zipfile as _zipfile

        run_dir = Path("runs") / args.run_id
        if not (run_dir / "state.json").exists():
            print(f"error: no run named {args.run_id}", file=sys.stderr)
            return 1
        out = args.out or f"wukala-export-{args.run_id}.zip"
        with _zipfile.ZipFile(out, "w", _zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(run_dir.rglob("*")):
                if (
                    path.is_file() and not path.is_symlink()
                    and "__pycache__" not in path.parts
                    and ".pytest_cache" not in path.parts
                ):
                    zf.write(path, f"{args.run_id}/{path.relative_to(run_dir).as_posix()}")
        print(f"wrote {out}")
        return 0

    if args.command == "search":
        from .search import search_artifacts

        try:
            matches = search_artifacts(
                Path("runs"), args.query, limit=args.limit,
                include_archived=args.archived,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if not matches:
            print("no matches")
            return 0
        for m in matches:
            print(f"{m['run_id']}  {m['file']}:{m['line_no']}  {m['snippet']}")
        return 0

    if args.command == "archive":
        archives = _load_archives()
        if args.run_id in archives:
            archives = [a for a in archives if a != args.run_id]
            archived = False
        else:
            archives.append(args.run_id)
            archived = True
        _save_archives(archives)
        print("archived" if archived else "unarchived")
        return 0

    if args.command == "list":
        from .state import RunState

        archived_ids = _load_archives()
        rows = []
        for run_id in list_runs():
            if args.archived != (run_id in archived_ids):
                continue
            try:
                state = RunState.load(Path("runs") / run_id)
            except (OSError, ValueError, TypeError):
                continue  # M143: skip an unreadable run
            if args.status and state.status != args.status:
                continue
            if args.q:
                q = args.q.lower()
                note = ""
                try:
                    note = (state.dir / "note.txt").read_text(encoding="utf-8").lower()
                except OSError:
                    pass
                if q not in state.idea.lower() and q not in note:
                    continue
            rows.append(f"{run_id}  {state.status:8s}  {state.idea[:60]}")
        print("\n".join(rows) if rows else "no runs yet")
        return 0

    if args.command == "stats":
        from .state import RunState

        total = done = failed = running = canceled = tokens = 0
        durations = []
        for run_id in list_runs():
            try:
                state = RunState.load(Path("runs") / run_id)
            except (OSError, ValueError, TypeError):
                continue  # M143: skip an unreadable run
            total += 1
            if state.status == "done":
                done += 1
            elif state.status == "failed":
                failed += 1
            elif state.status == "running":
                running += 1
            elif state.status == "canceled":
                canceled += 1
            tokens += sum(
                r.tokens_prompt + r.tokens_completion for r in state.stages.values()
            )
            finished = [r.finished_at for r in state.stages.values() if r.finished_at]
            if state.status == "done" and finished:
                durations.append(max(finished) - state.created_at)
        decided = done + failed
        print(f"total runs: {total} (done {done}, failed {failed}, running {running}, canceled {canceled})")
        if decided:
            print(f"success rate: {100 * done // decided}%")
        print(f"total tokens: {tokens}")
        if durations:
            print(f"avg run duration: {sum(durations) / len(durations):.0f}s")
        return 0

    if args.command == "digest":
        from .digest import build_digest

        try:
            md = build_digest(Path("runs"), days=args.days, client=args.client)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        if args.out:
            Path(args.out).write_text(md, encoding="utf-8")
            print(f"wrote {args.out}")
        else:
            print(md, end="")
        return 0

    if args.command == "show":
        from .state import RunState

        state = RunState.load(Path("runs") / args.run_id)
        print(run_manifest(state))
        return 0

    if args.command == "roles":
        for role in ROLES:
            model = config.model_for(role.key)
            print(f"{role.key:13s} {role.title_ar:14s} {role.title:15s} model={model}")
        return 0

    if args.command == "smoke":
        from .smoke import SMOKE_IDEA, run_smoke

        llm = MockLLM() if args.provider == "mock" else None
        return run_smoke(
            config, llm=llm, idea=args.idea or SMOKE_IDEA, fast=args.fast
        )

    if args.command == "rules":
        from . import rules

        if args.map:
            print(rules.map_text())
            return 0
        if args.vendored:
            from .rules import vendored

            print(vendored.index_text())
            problems = vendored.verify()
            if problems:
                print(
                    "\nمشاكل في المحتوى المستعار:\n- " + "\n- ".join(problems),
                    file=sys.stderr,
                )
                return 1
            return 0
        if args.idea:
            block = rules.block_for(
                args.stack, args.idea, args.stage, vendor_budget=args.budget
            )
            if not block:
                print("الفكرة دي مفيهاش أجزاء متغطية بالقواعد، فمفيش قواعد بتتحمّل.", file=sys.stderr)
                return 0
            print(block)
            print(
                f"[{len(block)} chars, ~{len(block) // 4} tokens, stage {args.stage}]",
                file=sys.stderr,
            )
            return 0
        if args.area:
            body = rules.text_for(args.area, args.stack)
            if not body:
                print(
                    "مفيش قواعد بالاسم ده. المتاح: " + ", ".join(rules.areas()),
                    file=sys.stderr,
                )
                return 1
            print(body)
            return 0
        for area in rules.areas():
            ids = [r.id for r in rules.by_area(area)]
            print(f"{area} ({len(ids)}): " + ", ".join(ids))
        hint = '--map للخريطة، أو --for "فكرتك" --stage build تشوف البلوك بالظبط.'
        print(hint, file=sys.stderr)
        return 0

    if args.command == "remote-enable":
        from .remote import enable

        return 0 if enable(config) else 1

    if args.command == "doctor":
        from .remote import doctor_lines

        for line in doctor_lines(config, ROLES):
            print(line)
        from .direct import list_ollama_models, wants_direct

        if wants_direct(config):
            found = list_ollama_models(config.raw.get("endpoint", {}).get("models_dir"))
            print(f"الموديل المباشر (الافتراضي): {len(found)} GGUF model(s) found (بدون سيرفر Ollama):")
            for name, blob in sorted(found.items()):
                print(f"  - {name}  ({blob.stat().st_size // 2**20} MB)")
            from .direct import resolve_model

            for r in ROLES:
                if config.model_for(r.key).startswith("remote:"):
                    continue  # M130: lives at the provider, nothing local to resolve
                try:
                    resolve_model(config.model_for(r.key), config.raw.get("endpoint", {}).get("models_dir"))
                except LLMError as exc:
                    print(f"warning ({r.key}): {exc}")
                    break
            try:
                import llama_cpp  # noqa: F401
                print("llama-cpp-python: OK")
            except (ImportError, OSError) as exc:
                # M137: a blocked native dll (OSError) is as graceful as a
                # missing package: say it in Arabic and move on to Ollama.
                print(
                    f"llama-cpp-python مش شغال ({exc.__class__.__name__}) - الأداة هتكمل بسيرفر Ollama. "
                    "لو عايز الوضع المباشر سطّب نسخة متوافقة: pip install -U llama-cpp-python"
                )
            return 0
        client = OpenAICompatibleClient(config.base_url, api_key=config.api_key)
        try:
            models = client.list_models()
        except LLMError as exc:
            print(f"NOT OK: {exc}", file=sys.stderr)
            return 1
        print(f"OK: {config.base_url} reachable, {len(models)} model(s):")
        for m in models:
            print(f"  - {m}")
        missing = [r.key for r in ROLES if config.model_for(r.key) not in models and not config.model_for(r.key).startswith("remote:")]
        if missing and models:
            print("warning: configured model not pulled yet for roles: " + ", ".join(missing))
        from .speed import advice_ar, classify, fetch_ps

        try:
            for line in advice_ar(classify(fetch_ps(config.base_url))):
                print("GPU: " + line)
        except Exception:
            print("GPU: مقدرتش أقرا /api/ps (مش Ollama؟). شغّل `ollama ps` وبص على عمود PROCESSOR.")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
