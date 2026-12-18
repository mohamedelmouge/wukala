# wukala_django - the Django-first rebuild: what is done, what is next

The original tool stays where it is (`wukala/`, branch `master` = GitHub
`main`), untouched and working. This project is the rebuild on Django:
every subsystem is a Django app, and the original version is the spec.
"Done" here means: ported with the same behaviour and a test that proves
it. Everything else is listed as missing, not assumed.

## Apps

| App | What it owns |
| --- | --- |
| `config` | settings, urls, wsgi |
| `wk_core` | config file + model client + parsers (`config.py`, `llm.py`, `parse.py`) |
| `wk_teams` | the nine roles and the tech-stack teams (`roles.py`, `stacks.py`) |
| `wk_runs` | runs/stages/artifacts/events as models, the pipeline engine, gates, management commands, admin |
| `wk_web` | the Arabic UI (templates), login, access middleware |

## MOVED (same code, now a module inside its app)

These were taken from the original package as-is, because their logic is
the spec and rewriting it from memory would silently change behaviour.
Only the imports changed.

- `wk_core/config.py` <- `wukala/config.py` (default config path still the
  repo-root `wukala.config.json`)
- `wk_core/llm.py` <- `wukala/llm.py`
- `wk_core/parse.py` <- `wukala/parse.py`
- `wk_teams/roles.py` <- `wukala/roles.py`
- `wk_teams/stacks.py` <- `wukala/stacks.py`
- `wk_runs/validate.py` <- `wukala/validate.py` (import path only)
- `wk_core/scholar.py` <- `wukala/scholar.py` (live literature search)
- `wk_core/market.py` <- `wukala/market.py` (live web/market search)
- `wk_runs/gates/staticgate.py` <- `wukala/staticgate.py` (AST analysis; the
  test-depth gate uses its shallow-test scan, the static gate comes later)
- `wk_runs/audit.py` <- `wukala/audit.py` (the M161 entry-point audit)
- `wk_runs/bench.py` <- `wukala/bench.py` (one-prompt baseline comparison)
- `wk_runs/smoke.py` <- `wukala/smoke.py` (real end-to-end check on the
  user's server; only the state access changed, from RunState to the Run row)
- `wk_runs/a11y.py` <- `wukala/a11y.py`
- `wk_core/remote.py` <- `wukala/remote.py` (remote-role warnings for doctor)

## WRITTEN FRESH

- `wk_runs/models.py` - Run / Stage / Artifact / Event. The database is the
  source of truth for run state; the run folder still holds the files a
  person opens (artifacts, deliverable), because that is what gets zipped,
  audited and shipped.
- `wk_runs/engine.py` - the nine-stage pipeline: context subscriptions,
  stack suffix, client profile, validate-and-retry, model fallback chain,
  review->build loop, CANCEL, build snapshots, honest tests-skipped log,
  Arabic activity log. Gates are a plug-in registry (`GATES`), not methods.
- `wk_runs/services.py` - starting a run from the web layer (background
  thread, run row created first so the page has an id).
- `wk_runs/management/commands/` - `wukala_run`, `wukala_runs`,
  `wukala_serve`, `parity`, `wukala_audit`, `wukala_bench`, `wukala_smoke`,
  `wukala_doctor` (same flags as the old CLI subcommands, plus `--config`).
- `wk_runs/gates/security_audit.py` - the audit that runs itself after QA
  and writes 11-security-audit.md/.json; never blocks or fails a run.
- `wk_runs/admin.py` - readable admin for runs, stages, artifacts, events.
- `wk_web/` - login (throttled), access middleware (staff-only, per-run
  ownership, 404 for someone else's run), Arabic RTL templates, admin.
- `wk_runs/gates/` - the gate plug-ins: `report_gaps` (the report's "known
  gaps" section), `research_sources` (live sources for research/product and
  the sources block on the note), `clarify` (open questions + assumptions,
  01b), `readme_check` (08a, with the one bounded repair), `test_depth`
  (07c, shallow tests sent back once).

## Tests

`python3 -m pytest tests -q` -> 419 passed, 0 skipped (about 45-115s: every
review round now runs the CoVE calls and the verdict vote, as the original
does).
No pytest-django dependency: `tests/conftest.py` configures Django, migrates
a temp sqlite once, and gives a `db` fixture that wipes the wukala tables.

Ported with the same assertions: `test_config.py`, `test_llm.py`,
`test_parse.py`, `test_scholar.py`, `test_market.py`, `test_readme_check.py`,
`test_testdepth.py`, `test_audit.py`, `test_bench.py`, `test_smoke.py`,
`test_cove.py`, `test_vote.py`, `test_debate.py`, `test_runmem.py`,
`test_memcards.py`, `test_buildmem.py`, `test_qa_traceability.py`,
`test_testpresence.py`, `test_traceability.py`, `test_build_traceability.py`, `test_stubcheck.py`, `test_targeted_verification.py`, and
the detection/tag/fallback/failure parts of `test_stacks.py`.

Two adaptations, both in the test harness rather than in the assertions:
`test_audit.py` drives the management command instead of `wukala.cli.main`
(a small argv adapter returning the same exit codes), and the run folder
comes from settings rather than the current directory.

New: `test_engine.py` (a real run end to end, cancel, review loop,
validation retry, resume, ownership), `test_auth.py` (login required,
401/403/404 rules, lockout, logout), `test_parity.py`.

## The parity harness

    python3 manage.py parity "فكرة العميل" [--keep]

Runs the original engine (imported from the repo root, unmodified) and the
Django engine on the same idea with the mock model in temp folders, then
compares stage states and artifact files. Exit code 0 only when every core
artifact exists in both with identical content.

Current state: all nine stages end in the same state, and all ten core
artifacts (01-research, 02-product, 03-sprint, 04-design, 05-build-log,
06-review, 07-qa, 08-test-results, 09-client-report-ar, deliverable/README)
are byte-identical, and the extra-artifact list is now EMPTY: every file the
original engine writes - business canvas, code map, decomposition,
self-refine, dependency check, security steering/checklist, product fit, CoVe
review (`06a`), verdict votes (`06b`), design debate (`04a`), API contract
(`04b`), docstring audit, report grounding, security audit, memory card
(`09`) - is written by both engines with the same content.

Both engines run with live search off by default so the comparison is about
the pipeline; `--live` compares with the network on.

## Still missing (the todo list, in rough order)

Gates (each one is a file the original engine writes that this one does not
yet):

- [x] design debate (`04a-design-debate.md`) and the API contract
      (`04b-api-contract.md`) - batch 10: two independent architects, one
      exchange round, a lead merge, the strict consensus early-stop, and the
      contract block saved for the frontend team. The stage's own architect
      call IS architect A's proposal (a pre-hook adds the variant suffix), so
      the debate costs 5 calls as before, not 6
- [x] business canvas / investor view (`01a`, `01c`) - batch 4:
      `wk_runs/gates/business_canvas.py` (canvas prompt, MoSCoW tag prompt,
      investor + riskiest-assumption prompt, the local unsourced-number
      tagger, the investor view lifted to 01c, the MoSCoW count); the
      canvas is injected into later stages' context after the research
      note, as before; `business_canvas`/`moscow`/`investor_view`/
      `number_grounding` config switches all honoured
- [x] research sources note + live literature/web search (`scholar`, `market`)
- [x] open questions and assumptions (`01b`) - clarify, writing
      `01b-assumptions.md` (renamed from `01b-open-questions.md` in batch 48
      so the artifact name matches the original)
- [x] memory: cards, retrieval, build-stage retrieval (`09-memory-card.md`) -
      batch 11: `wk_runs/runmem.py` moved unchanged (tf-idf cosine over past
      runs' artifacts, cards before raw passages, bounded block), a pre-hook
      on research/product/sprint/design/build, the build stage querying by
      idea + stack + design, and the distilled card written at the end of a
      run; `pipeline.run_memory` and `pipeline.memory_cards` both honoured
- [x] code map (`05b`) - batch 5: `wk_runs/codemap.py` moved unchanged plus a
      pre-stage hook that adds the map to build/review/qa and writes 05b;
      `pipeline.code_map: false` opts out
- [x] task decomposition (`05d`) - batch 6: one scrum-master call per run,
      the plan saved and reused on every build attempt (fix rounds included).
      The original's `test_plan_is_reused_across_fix_rounds` forced the
      second attempt with three verdict votes per round; that test is ported
      unchanged now that the vote is in (batch 9), with the rejection made
      unanimous so the majority actually rejects
- [x] build self-refine (`05e`) - batch 5: the guided critique schema, the
      no-problems path skipping the rewrite, the prose fallback; registered
      after the draft gate, as before. `test_self_refine_skipped_during_competition`
      was skipped until candidate competition landed; it runs now (batch 20)
- [x] build file expansion (skeleton-of-thought) - batch 18:
      `wk_runs/gates/file_expansion.py`: every drafted file of 30+ lines (cap
      6) is rewritten in its own dev call and the build is reassembled; short
      files stay as drafted; skipped for dev teams and off with
      `pipeline.file_expansion: false`. It does write `05f-file-expansion.md`
      (the earlier note that it left no artifact was wrong)
- [x] static gate + draft gate (`07b`, `05m`) - batch 3: execution-free
      analysis on the draft (bounded redraft, never fails a run) and after
      QA (errors send the run back to the dev, findings fed to the build
      prompt, `MAX_FIX_ROUNDS` = 3); `pipeline.static_gate: false` opts out
- [x] security steering + checklist (`05k`, `05o`) - batch 7: the local
      analyzer (eval/exec, os.system, pickle, yaml.load, shell=True,
      verify=False, JS eval) with one steering call, and Mohamed's 7-point
      OWASP posture scan with one bounded repair and its Arabic summary. The
      report stage's context now carries the security gate results too, as the
      original did
- [x] traceability chain (`04c`, `05h`, `07a`) - batches 12/13: design,
      build and QA each prove every tagged backlog item is traced, with one
      targeted revision on drift and zero calls when coverage is complete
- [x] stub check (`05n`) - batch 14: `wk_runs/gates/stub_check.py`, the
      local AST scan for empty bodies with one bounded dev repair, registered
      last in the build chain
- [x] dependency check (`05i`) - ported in an earlier batch as
      `wk_runs/gates/dependency_check.py` (named-set policy against the
      design, one targeted repair, `05i-dependency-check.md`); the checklist
      line above was stale
- [x] interface grounding (`05j`) - batch 18:
      `wk_runs/gates/interface_grounding.py`: every interface the design
      declares as a `- name(...)` bullet must be defined in the code (def,
      class, function or plain assignment all count), drift costs one
      targeted repair, zero calls when the build conforms, and whatever stays
      undefined is recorded in `05j-interface-grounding.md` without blocking
      the run; `pipeline.interface_grounding: false` opts out
- [x] targeted verification (`05g`) - batch 15:
      `wk_runs/gates/targeted_verification.py` with `wk_runs/verifq.py` moved
      over; localized yes/no questions on bug-prone AST nodes, one repair of
      the flagged files only
- [x] QA test depth (`07c`)
- [x] QA: test presence and traceability (`07a`, `07d`) - batch 12:
      `wk_runs/gates/qa_traceability.py` (every backlog id must be cited in
      the QA's TEST TRACEABILITY section, one targeted revision when it is
      not, zero calls when it is; Yang et al., arXiv:2505.02015) and
      `wk_runs/gates/qa_test_presence.py` (a verdict with no test file at all
      gets one bounded repair; Petrovic et al., arXiv:2102.11378). Both
      registered before the test-depth gate, as in the original
- [x] QA metamorphic tests (`07`) - batch 48: `wk_runs/gates/metamorphic.py`.
      The QA is told to write relation tests (idempotence, inverse,
      permutation, monotonicity) and to mark each with `# METAMORPHIC`; a
      deterministic audit counts the markers into the activity log and
      records their absence honestly. Zero extra calls,
      `pipeline.metamorphic_tests: false` turns both halves off (Wang & Zhu,
      arXiv:2406.06864)
- [x] review: chain-of-verification, verdict votes (`06a`, `06b`) -
      batch 9: `wk_runs/gates/{cove,verdict,verdict_votes}.py`. The reviewer
      drafts, plans verification questions, answers them from the code, and
      the corrected review is the stage artifact; the final call is sampled
      `pipeline.verdict_votes` times (default 3, 1..5, kept odd) at 0.7 and
      the majority verdict gates the build, with early stopping once the
      remaining samples cannot change it. `pipeline.review_verification:
      false` opts out of both (the original tied the vote to the CoVE path)
- [x] specification alignment (`04c`) - batch 48:
      `wk_runs/gates/spec_align.py`. The dev restates its PERCEIVED SPEC
      before coding, the restatement is saved as `04c-perceived-spec.md`, and
      the reviewer gets it as its own message and is told to call out any
      misalignment with the original stories/design. Tolerant when the model
      skips the section, `pipeline.spec_align: false` turns both halves off
      (Specine, arXiv:2509.01313)
- [x] README link check (`08a`) - feeds the report's known gaps
- [x] product fit, docstring audit, a11y audit (`05p`, `08b`, `08c`) -
      batch 4: `wk_runs/gates/{product_fit,docstring_audit,a11y_audit}.py`
      as delivery post-gates; the ast docstring check and the HTML lint
      stay model-free, product fit is one reviewer call against the canvas
      and is skipped when there is no canvas
- [x] report known-gaps section (deterministic)
- [x] security audit after QA (`11-security-audit.md/.json`)
- [x] report grounding (`09a`) - batch 3: phantom-file check on the client
      report, one bounded reporter repair, never blocks; the pure check is
      `wk_runs/gates/report_grounding.py:phantom_report_paths`
- [x] suggestions and the follow-up run - batch 48 for the engine half
      (`wk_runs/gates/suggestions.py`: the reviewer proposes 3-5 modifications
      after delivery, parsed tolerantly into `suggestions.json`, capped,
      nothing applied, decisions never fed back into prompts), batch 49 for
      the gate: `wk_runs/suggestions.py` (load/decide/reset, tolerant of a
      junk file), `09-approved-changes.md` written from the approved items and
      removed again when none are left, the follow-up brief built from them
      only, `GET /api/runs/<id>/suggestions`, `POST
      /api/runs/<id>/suggestions/<sid>`, `POST /api/runs/<id>/followup`, and
      the approve/reject card on the run page (ReqEvolve, arXiv:2609.10590;
      HULA, arXiv:2411.12924)
- [x] test execution: docker + host (with the pinned flags and the double opt-in) -
      batch 45, `wk_runs/testrunner.py` plus the runner tests
- [x] parallel dev team (`dev_count`) and candidate competition - batches
      20/22: `dev_count > 1` plans the files with a lead dev, routes them over
      the stack roster (backend members first), builds them one member at a
      time with a growing code map, and reassembles; `candidates > 1` runs the
      judged competition. Role rosters came with the stack profiles
- [x] resume/state details - batch 50: `10-live.json` is the original's
      payload exactly (`{stage, role_ar, text}`, rewritten on every chunk and
      removed when the stage ends, which the new test reads from inside the
      chunk callback), and stage timing is the original's arithmetic (epoch
      floats for the stamps, `round(finished - started, 1)` per stage, run
      duration = last finish - created_at), asserted in
      `tests/test_live_stream.py`

### Batch 8 (M164) - hosted providers (NVIDIA NIM)

- [x] `wk_core/providers.py`: provider table (built-in `nvidia`, extendable
      from the config's `providers` section), `<provider>:<model>` routing
      that never mistakes an Ollama `name:tag` for a provider,
      `ProviderClient` (key from an env var name only, https-or-loopback,
      sliding-window rate limiter, `Retry-After`, backoff retries, clear
      missing-key / rejected-key / quota / unknown-model errors) and
      `ProviderRouter` (local by default, `remote:` still handled, consent
      gate reused from `wk_core/remote.py`)
- [x] `wk_runs/services.py:build_llm` now wraps the local client with the
      router - the `remote:` prefix was never wired into the Django engine
      before this batch; a config with no `providers` and no `remote.base_url`
      gets the plain client back unchanged
- [x] `wukala_provider` command: `list`, `check <name>`, `enable`
- [x] `wukala_doctor`: provider lines (base_url, key presence, rpm, roles)
      and provider-prefixed models are no longer reported as "not pulled"
- [x] `tests/test_providers.py` (21 tests): naming, routing, consent,
      per-role selection, key handling, limiter, 429/Retry-After, 401, 404,
      timeout, a real loopback round trip, doctor lines, `build_llm` wiring,
      and the engine still logging a fallback when the provider fails
- [x] the original 645 tests: all 645 accounted for - every original test
      file has a counterpart except the five that test the old repo's own
      experimental Django app (out of scope, listed at the end)

Subsystems:

- [x] `audit` (M161) as a management command + its tests
- [x] `bench` and `smoke` as management commands + their tests
- [x] `doctor`: server/remote lines, the direct-GGUF branch and the GPU
      advice are all ported (`wk_core/direct.py`, `wk_core/speed.py`,
      `wukala_doctor` prints `بايثون:` and `GPU:` lines), and `test_doctor.py`'s
      two `/api/doctor` assertions live in `tests/test_api_doctor.py`
- [x] rules maps (`wukala/rules/`) as a wk_teams module - batch 16:
      `wk_teams/rules/` carries all 27 files byte-for-byte (the two M163 areas
      Motion and Licensing included, with the ui.motion part's
      `also=("Licensing",)` link), `VENDOR_DIR` still resolves from `__file__`,
      `wk_runs/gates/base_rules.py` injects the block before design/build/
      review/qa, and `manage.py wukala_rules` reproduces the old
      `python3 -m wukala rules` output (`--map`, `--for`, `--stack`, `--stage`,
      or an area name)
- [x] ops: ideas inbox, clients, queue, schedules, pins, archives - in
      (batch 26) as models + `wk_runs/ops.py` + `manage.py wukala_tick`, and
      on screen (batch 28) as Arabic pages. Cleanup is in too (batch 29).
      The memory card and the competitor grounding are artifacts
      (`09-memory-card.md`, the canvas's المنافسون section); the old build had
      no separate page for either, so nothing is missing here
- [x] the JSON API (`/api/...`) with the same shapes as before - two slices in
      (batch 24: runs list, run detail, log, file, export, download, cancel,
      digest; batch 25: POST /api/runs, live, diff, stats, health, search;
      batch 26: queue, schedules, ideas, clients, pin, archive;
      batch 27: doctor, onboarding, config). The API surface is complete:
      every endpoint in the original's docstring now answers
- [x] client reports/digest exports - `09-client-report-ar.md`, `/api/digest`,
      `/api/runs/<id>/export` (the whole run) and `/api/runs/<id>/download`
      (the deliverable alone)
- [x] `python3 -m wukala ...` as a thin entry point onto the management
      commands - in (batch 27) as `manage.py wukala <command>`, which forwards
      to the management command behind each name and names the ones it does
      not carry yet instead of ignoring them. The `python3 -m` spelling itself
      would collide with the old package on sys.path, so the Django side keeps
      `manage.py`
- [x] the original 645 tests: ported file by file, with a written reason for
      any that cannot be ported (five files, the old experimental Django app)

### Batch 9 - review: chain-of-verification + verdict votes (06a, 06b)

- [x] `wk_runs/gates/cove.py`: the draft review is followed by a
      "VERIFICATION PLANNING" call, an independent fact-checking call that
      answers each question from the code (a separate system prompt, so it
      cannot just re-agree with the review), and the revise messages; the
      whole Q&A trail is written to `06a-review-verification.md`
- [x] `wk_runs/gates/verdict_votes.py`: the gating verdict is sampled
      `pipeline.verdict_votes` times (default 3, clamped 1..5, kept odd) at
      `VOTE_TEMPERATURE` = 0.7, the majority wins, and sampling stops once
      the unsampled votes cannot change the majority (ESC). Tally and every
      sample go to `06b-verdict-votes.md`; the Arabic activity line says how
      many samples ran and whether ESC fired. `verdict_votes: 1` restores the
      single guided call and writes no 06b, as before
- [x] `wk_runs/gates/verdict.py`: the guided `VERDICT_SCHEMA`
      (APPROVED / CHANGES REQUESTED + feedback), the guided suffix, and the
      prose fallback when a server rejects `response_format`
- [x] both switches added to the default config: `review_verification: true`
      and `verdict_votes: 3`
- [x] `tests/test_cove.py` (2 tests) and `tests/test_vote.py` (6 tests),
      same assertions as the original: the verified review overrides a wrong
      draft, the trail is auditable, the vote beats one noisy sample, a
      majority rejection sends the build back, ESC stops at two agreeing
      samples / still takes the third on a split / scales to five votes
- [x] `tests/test_decomp.py`: the rejection in the plan-reuse test is now
      unanimous (3 samples), because a single sample no longer decides
- [x] still open from the review stage: nothing - the two artifacts are now
      byte-identical between the engines

### Batch 10 - design debate (04a) and the API contract (04b)

- [x] `wk_runs/gates/design_debate.py`: proposal A, proposal B, one exchange
      round each, then the lead's merged design as the stage output; the
      transcript goes to `04a-design-debate.md` (Du et al., arXiv:2305.14325)
- [x] consensus early-stop: `designs_agree` demands an identical contract,
      identical declared interfaces and token Jaccard >= 0.9, so a real
      divergence keeps the full debate (ReConcile, arXiv:2309.13007). Agreeing
      at the proposal stage skips both the exchange and the merge; agreeing
      after the exchange skips only the merge
- [x] the stage call is architect A: a pre-hook appends the variant suffix to
      the architect prompt and keeps the plain one in ctx, so no call is
      wasted (the original replaced the design call with the debate; this
      costs the same 5 architect calls)
- [x] `wk_runs/gates/api_contract.py`: the ```contract block becomes
      `04b-api-contract.md` when the project has a frontend team, else the
      activity log says the team works from the code map (M49)
- [x] `wk_core/parse.py`: `extract_contract` moved from the original pipeline
- [x] `tests/test_debate.py` (7 tests), same assertions: the debate shapes the
      design and keeps the transcript, `design_debate: false` restores one
      call, the jaccard basics, the strictness of the agreement test, both
      consensus paths, and the full debate on disagreement
- [x] `manage.py parity`: 04a and 04b are now byte-identical too; the only
      original-only file left is `09-memory-card.md`

### Batch 11 - cross-run memory: retrieval and the memory card (09)

- [x] `wk_runs/runmem.py` <- `wukala/runmem.py`, moved unchanged: paragraph
      chunking, tf-idf cosine over a shared Arabic/Latin vocabulary, at most
      two passages per artifact, cards before raw passages, and the hard
      prompt-block cap (Lewis et al., arXiv:2005.11401)
- [x] `wk_runs/gates/memory.py`: a pre-hook adds the retrieved block to
      research, product, sprint, design and build (the build query is idea +
      stack + design text, Voyager's skill library, arXiv:2305.16291), and
      `write_card` distils the finished run into `09-memory-card.md` with one
      reporter call (GraphRAG-style, arXiv:2404.16130). A failed card call
      logs and returns; it never breaks a finished run
- [x] config defaults: `run_memory: true`, `memory_cards: true`
- [x] `tests/test_runmem.py` (9), `tests/test_memcards.py` (3),
      `tests/test_buildmem.py` (3), same assertions as the original
- [x] `manage.py parity`: no original-only artifacts remain. Every file the
      original engine writes, this engine writes with the same content

### Batch 12 - QA gates: test presence (07d) and traceability (07a)

- [x] `wk_runs/gates/qa_traceability.py`: `backlog_ids` reads the tagged
      stories from the sprint backlog, `qa_trace_ids` reads only the ids
      between the TEST TRACEABILITY marker and the Verdict line; missing
      coverage costs one QA revision, complete coverage costs zero calls, and
      the outcome lands in `07a-qa-traceability.md`. A run is never blocked
- [x] `wk_runs/gates/qa_test_presence.py`: when the QA output carries files
      but no test file, one bounded repair writes real tests and the file
      blocks are spliced back so the Verdict line survives; `07d-test-presence.md`
      records what happened. Zero calls when tests exist
- [x] `wk_core/parse.py`: `has_test_file` + `TEST_FILE_RE` moved over (py, js,
      ts, go test naming)
- [x] both switches honoured: `pipeline.traceability`, `pipeline.test_presence`
- [x] `tests/test_qa_traceability.py` (4), `tests/test_testpresence.py` (5),
      same assertions as the original
- [x] registration order matches the original: traceability, then presence,
      then test depth

### Batch 13 - the traceability chain: design (04c) and build (05h)

- [x] `wk_runs/gates/design_traceability.py`: every tagged backlog item must
      be traced in the design to a file or interface; one targeted architect
      revision on drift, zero calls when coverage is complete, outcome in
      `04c-traceability.md` (ReqToCode, arXiv:2603.13999). Runs after the
      design debate, so the merged design is what gets traced
- [x] `wk_runs/gates/build_traceability.py`: the dev must end the build with a
      BUILD TRACEABILITY section; only ids inside that section count, so a
      stray `#3` in a code comment cannot fake coverage; one targeted dev
      revision otherwise, outcome in `05h-build-traceability.md` (R2Code,
      arXiv:2604.22432). Registered after self-refine, as in the original
- [x] both honour `pipeline.traceability`, which also switches the QA gate
- [x] `tests/test_traceability.py` (5), `tests/test_build_traceability.py` (6),
      same assertions as the original

### Batch 14 - stub-function check (05n)

- [x] `wk_runs/gates/stub_check.py`: a body that is `pass`, `...`, a bare
      `return` or `raise NotImplementedError` defines the name but does
      nothing, and with execution off nothing downstream catches it. The
      check reuses `stub_functions` from `staticgate.py` (already ported),
      sends the stubs back to the dev once, splices the repaired files in and
      records the outcome in `05n-stub-check.md`; remaining stubs are logged,
      never blocked (SonarQube S1186 / pylint W0107 - M80)
- [x] registered last in the build gate chain, as in the original, and honours
      `pipeline.stub_check`
- [x] `tests/test_stubcheck.py` (5), same assertions as the original: the
      stub variants, real code never flagged (dunder, abstractmethod, test
      files, broken syntax, JS), one repair that reaches the deliverable, no
      fire on implemented code, and the off switch

### Batch 15 - targeted verification questions (05g)

- [x] `wk_runs/verifq.py` <- `wukala/verifq.py`, moved with one import path
      change: a stdlib AST walk finds bug-prone nodes (mutable default
      arguments, bare excepts, `== None`, unclosed files), capped at five
      questions per build
- [x] `wk_runs/gates/targeted_verification.py`: the dev answers one localized
      yes/no question per node, a NO repairs only the files it flagged, and
      the questions, answers and repaired files land in
      `05g-targeted-verification.md` (Chain of Targeted Verification
      Questions, Nguyen et al., arXiv:2405.13932). Zero calls on clean code;
      registered right after self-refine, as in the original; honours
      `pipeline.targeted_verification`
- [x] `tests/test_targeted_verification.py` (7), same assertions as the
      original, including the M160 guard that a null byte or over-deep
      nesting skips that file instead of crashing the scan

### Batch 16 - the rules maps (`wukala/rules/`)

- [x] `wk_teams/rules/` <- `wukala/rules/` (27 files, byte-for-byte):
      `__init__.py` (839 lines), `vendored.py` and `vendor/` with
      `SOURCES.json`, the per-repo LICENSE files and the upstream skill text.
      `VENDOR_DIR` is built from `__file__`, so nothing needed rewriting
- [x] `wk_runs/gates/base_rules.py`: a pre-hook on design, build, review and
      qa that calls `block_for(run.stack, run.idea, stage)` and writes the
      Arabic activity line `قواعد الأجزاء المتطابقة اتضافت لمرحلة …`; it
      honours `pipeline.base_rules` (on by default, as the original injects
      the block unconditionally) and sits after `code_map` in
      `wk_runs/gates/__init__.py`
- [x] `manage.py wukala_rules` reproduces `python3 -m wukala rules`: `--map`
      prints the part -> rules map, `--for IDEA --stack S --stage STAGE`
      prints the block plus the same `[N chars, ~N tokens, stage S]` note on
      stderr, an area name prints that area's rules, and the two Arabic
      fallbacks (no covered parts, no rules by that name) are unchanged
- [x] `tests/test_auth_rules.py` (23), `tests/test_frontend_rules.py` (19),
      `tests/test_licensing_rules.py` (6) - the original assertions kept; the
      two CLI tests now drive the management command instead of shelling out
      to `python -m wukala`, and the pipeline test still checks that rules,
      not copyable source, reach the prompt and that `base_rules: false` turns
      the injection off (verified failing with the switch off)

### Batch 17 - the two build-loop memories (M73 + M51)

- [x] fix-loop stabilizer (M73, "If It's Not Buggy, Don't Fix It",
      arXiv:2609.10123) in `wk_runs/engine.py`: every build output is
      fingerprinted by the files it emitted (prose around the fences is
      ignored, so a reworded but code-identical build counts as identical);
      two identical consecutive builds mean the loop is stuck and a build
      equal to the one two rounds ago means it oscillates, so the run fails
      fast with the reason named in `05l-fix-loop.md` and in the Arabic
      activity log instead of burning to the round cap. Checked only on a
      rejection path (review, static gate, failing tests) - the verdict is
      never weakened
- [x] reflexion memory (M51, Shinn et al., arXiv:2303.11366): after a
      rejected review, static-gate errors or failing tests the dev role
      writes 2-4 lessons into `05c-reflections.md`, and every later build
      attempt reads ALL of them ("LESSONS FROM YOUR TEAM'S PREVIOUS FAILED
      ATTEMPTS"). Advisory: a failed reflection call never breaks the run,
      and the happy path pays no extra call
- [x] the failing-tests branch now honours the fix-round cap like the
      original (`static_gate.MAX_FIX_ROUNDS`, Arabic "الاختبارات لسه فاشلة
      بعد أقصى عدد محاولات إصلاح"), which the Django loop was missing - it
      used to loop back to the dev with no bound
- [x] `tests/test_fixloop_stabilizer.py` (6) and `tests/test_reflexion.py`
      (3), original assertions kept, including the two that pin the round
      cap and the stabilizer apart; `test_engine.py`'s round-cap test now
      evolves the build cosmetically so it still tests the cap, not the
      stabilizer

### Batch 18 - interface grounding (M69) and file expansion (M59)

- [x] `wk_runs/gates/interface_grounding.py` (De-Hallucinator, Eghbali &
      Pradel, arXiv:2401.01701): the design's interface list is the
      project-specific API reference, so the build is grounded in it locally.
      Only `- name(...)` bullets count (prose and `- GET /path` never match),
      a def/class/function/assignment counts as a definition, one repair
      iteration when something is missing, zero model calls when the build
      conforms, and `05j-interface-grounding.md` records each interface as
      defined or MISSING. Registered right after the dependency check, as in
      the original
- [x] `wk_runs/gates/file_expansion.py` (skeleton-of-thought, Ning et al.,
      arXiv:2307.15337): files of 30+ lines in the draft (capped at 6) are
      each rewritten in their own dev call and the build output is
      reassembled; short files stay untouched, dev teams skip it, and
      `pipeline.file_expansion: false` opts out. Registered before self-refine,
      as in the original
- [x] `pipeline.interface_grounding` and `pipeline.file_expansion` added to the
      config defaults (both on), matching the original's defaults
- [x] `tests/test_interface_grounding.py` (5) and `tests/test_expansion.py`
      (3), original assertions kept; the design-interface helper is called as
      `interface_grounding.design_interfaces`, the module form of the
      original's `Pipeline._design_interfaces`

### Batch 19 - output validation (M40) and the deliverable path guards (M128)

- [x] `wk_runs/validate.py` was already the original module (import path only);
      what was missing was the switch and the tests. `pipeline.validate_outputs:
      false` is now honoured (it was read nowhere, so the flag did nothing) and
      it is in the config defaults, on
- [x] `tests/test_validation.py` (11), original assertions kept: the corrective
      retry fixing a verdict-less review, the bounded retries that keep the best
      attempt and record the remaining failures, the retry that turns prose into
      a `path:` block, the flag that disables it, the structural unit checks, the
      user-story quality gate (M115, "Can LLMs Generate User Stories and Assess
      Their Quality?", arXiv:2507.15157) and the M141 rule that validation
      accepts `CHANGES_REQUESTED` the same way the parser does
- [x] `tests/test_deliverable_paths.py` (2): the `extract_files` sanitizer that
      renames `.git/`, `.ssh/` and `.hg/` paths, and the writer that survives a
      file-then-directory conflict and cannot write through a symlink out of the
      deliverable. The original's third test (export/download zips skipping
      symlinks) drove the old dev server; the Django side needs its own
      download/export test once that surface is ported, so it is not claimed here

### Batch 20 - candidate competition (M39)

- [x] `wk_runs/engine.py`: `pipeline.candidates` (default 1, capped at 8) runs
      N independent dev builds of the same task, each saved as
      `candidates/candidate-N.md`; with `pipeline.debate: true` every candidate
      critiques the others (`candidates/debate-N.md`); the reviewer role then
      judges them on an explicit rubric (correctness, completeness against the
      sprint backlog, code structure, test quality) and writes
      `candidates/judge-verdict.md`. The winning candidate's output is what the
      run builds on, prefixed with a header naming the winner. Multiagent
      debate, Du et al., arXiv:2305.14325; LLM-as-a-Judge survey,
      arXiv:2412.05579
- [x] an unclear or out-of-range WINNER line falls back to candidate 1 with the
      original Arabic activity line, and the SCORES line is echoed into the log
- [x] a competition is validated and recorded but never re-run: the validate
      step gets `competition=True`, so the log says "ملاحظات تحقق مسجلة بدون
      إعادة" instead of burning N more builds on a wording issue
- [x] the build gates are skipped during a competition, as in the original
      (a competition is its own quality mechanism) - the pre-hooks still run,
      so rules, the code map and memory still shape every candidate
- [x] `tests/test_competition.py` (5) with the original assertions, and
      `test_self_refine_skipped_during_competition` unskipped: the Django suite
      now has no skipped tests

### Batch 21 - guided verdict and client retry coverage

- [x] `tests/test_guided_verdict.py` (4): the review verdict is sampled under
      the JSON schema the model server enforces at decoding time (Outlines,
      Willard & Louf, arXiv:2307.09702), so a small model cannot lose the
      verdict to formatting; a JSON rejection still reconstructs an exact
      `Verdict:` line, prose replies fall back to the classic parser, and the
      parse variants (fenced JSON, unknown verdict, plain text) are pinned.
      Early stopping is asserted too: two agreeing votes end the round, so the
      third of the default 3 is never sampled (arXiv:2401.10480)
- [x] `tests/test_retry.py` (9): the OpenAI-compatible client's retry ladder -
      transient URL errors, 429/5xx, timeouts, dropped connections, no retry on
      a client error, the give-up message that names the config fix, the
      timeout hint, the default of no timeout, and the 404 that names the model
      and the fix
- [x] both files are pure coverage: the code they exercise was ported in
      earlier batches, so nothing in production changed here

### Batch 22 - the parallel dev team (`dev_count`)

- [x] `wk_runs/engine.py`: `pipeline.dev_count` (default 1) splits the build
      across several dev agents. A lead dev turns the design into a JSON file
      plan (`_parse_file_plan`, tolerant of prose around the array); files are
      routed over the stack roster's members, backend members first, with the
      client-side extensions and backend-style paths resolved as the original
      did; the active members are capped at `dev_count` and the smallest
      buckets merge. An unusable plan falls back to a single dev
- [x] members run one at a time with the growing code map, so a later member
      writes against interfaces that already exist; with `pipeline.code_map:
      false` they run in threads instead. A member's exception propagates and
      the run fails, and `resume` picks it up
- [x] the gates that repair or trace one whole build output are skipped for a
      dev team, exactly as the original skipped them: static gate, file
      expansion, targeted verification, build traceability, dependency check,
      interface grounding, security steering, security checklist, stub check.
      Self-refine still runs, as before
- [x] a validation retry on a dev-team build re-runs the team, not one dev
- [x] `pipeline.dev_count` added to the config defaults (1)
- [x] `tests/test_parallel.py` (5): the tolerant plan parser, the split and
      merge over three planned files, the unusable-plan fallback, a member
      crash that fails the run and still resumes, and `dev_count: 1` keeping
      the single-dev path

### Batch 23 - the period digest, plus the live-map and cancel tests

- [x] `wk_runs/digest.py` <- `wukala/digest.py`, rewritten against the run
      rows instead of `state.json`: the same Arabic report (period, summary,
      success rate, total tokens, average duration of a successful run, the
      per-client table, the run list and the failed-runs section), the same
      client filter (exact, case-insensitive), the same `days >= 1` guard, and
      the optional `note.txt` still read from the run folder. No LLM calls
- [x] `tests/test_digest.py` (10): the empty window, counts and totals, the
      window cut-off, the per-client table, no table when every run has no
      client, notes plus the failed section, the days guard, the client filter
      and its case-insensitivity, and the tolerant rendering of an odd row.
      The original's web-API tests (`/api/digest`) are not ported: they drove
      the old dev server and belong with the JSON API
- [x] `tests/test_livemap.py` (3): a later team member sees the earlier
      members' interfaces in the live code map, the map seeds from the prior
      build round, and `map_from_sources` sorts and labels its output
- [x] `tests/test_cancel.py` (1): the CANCEL marker stops a run at the next
      stage boundary, the finished stage stays done, and the Arabic log line
      is written. The original's cancel-endpoint test is left for the JSON API
- [x] counting note: the batch-22 report said the suite was 400 because
      `test_parallel.py` was counted in both slices; the real number then was
      395, and it is 519 now

### Batch 24 - the JSON API, first slice

- [x] `wk_web/api.py` + `wk_web/urls.py`: the endpoints the tool's own client
      talks to, with the original payload shapes -
      `GET /api/runs` (q and status filters, the run summary shape),
      `GET /api/runs/<id>` (summary + the nine stages with titles, tokens and
      durations + the deliverable list + the report flag),
      `GET /api/runs/<id>/log`, `GET /api/runs/<id>/file?p=` (path-guarded,
      binary files answered with the Arabic note), `GET /api/runs/<id>/export`
      (whole run folder), `GET /api/runs/<id>/download` (deliverable only),
      `POST /api/runs/<id>/cancel` (404 unknown, 409 when the run is not
      running, otherwise the CANCEL marker) and `GET /api/digest?days=&client=`
- [x] both zips skip symlinks, `__pycache__` and `.pytest_cache`, which is the
      original's rule and the test that could not be ported in batch 19
- [x] the security posture is the middleware's, not the views': staff-only,
      superuser-only for `/api/digest`, 404 (never 403) for someone else's run,
      and the cross-site guard on every state-changing call. No endpoint can
      read or write pipeline config
- [x] `tests/test_api.py` (10): the 401 for anonymous callers, the list shape
      and its filters, owner scoping, the detail payload, the file reader with
      its traversal guard and the binary answer, the log, the export zip
      skipping a symlink out of the deliverable, the deliverable-only download,
      the cancel guards, and the digest with its 400 on a bad window

### Batch 25 - the JSON API, second slice

- [x] `POST /api/runs` (and `GET /api/runs` on the same URL, like the
      original): a JSON body with `idea`, optional `client_name` and `stack`,
      201 `{"id": ...}`, 400 on malformed JSON or a missing idea. It starts the
      run through the same `start_run_background` the web form uses, so the
      Arabic log lines and the owner stamp are identical
- [x] `GET /api/runs/<id>/live`: whatever `10-live.json` holds while a stage is
      mid-call, `{"stage": null}` when nothing is live, and a null stage rather
      than a 500 on a half-written file
- [x] `GET /api/runs/<id>/diff?attempt=`: a unified diff between one build
      attempt and the one before it, taken from `snapshots/` (the last attempt
      diffs against `deliverable/`), 400 for an attempt outside the recorded
      range, 404 when the snapshot folder is gone, and the Arabic truncation
      note past 40k characters
- [x] `GET /api/stats`: total, completed, failed, running, success rate over
      decided runs only, total tokens, and the average duration of finished
      runs - all scoped to the runs the caller may see
- [x] `GET /api/health`: the provider, the endpoint and the model list when the
      model server answers; `reachable: false` (not a 500) when it does not;
      `mock` when `WUKALA_PROVIDER` is `mock` or the config has no base URL
- [x] `wk_runs/search.py` + `GET /api/search?q=&limit=`: `wukala/search.py`
      ported onto the database - case-insensitive substring search over every
      run's text artifacts, newest run first, skipping `state.json`,
      `snapshots/`, binary files and anything over 512 KB, with 400 on a bad
      limit
- [x] `tests/test_api.py` (16, up from 10): the start endpoint (201, 400 on
      bad JSON, 400 on a missing idea, and that it really starts the run), the
      live file and its absent case, the diff with its attempt guards, stats
      with its counts and its superuser-only rule, health in mock mode and with
      an unreachable server, and search with its Arabic query, its empty
      `q` and its bad limit
- [x] counting note: 396 in the main slice plus 29 in the four slow files, and
      `pytest --collect-only` agrees at 425
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 26 - ops: clients, ideas, queue, schedules, pins, archives

- [x] `wk_runs/models.py` + `0002`: `Client` (name, company, notes, templates,
      the `brief` the pipeline gets), `Idea` (the inbox), `QueueItem`,
      `Schedule` (once or repeating), and `pinned`/`archived` on `Run`. The
      original kept six JSON files next to the runs root with a lock each; the
      database holds the rows now, so a transaction replaces the lock and a
      crash cannot leave a half-written file
- [x] `wk_runs/ops.py`: `wukala/ops.py` ported onto the models - client save /
      delete / brief, idea add / delete / start, enqueue / dequeue /
      `pump_queue` / `settle_queue`, schedule save / delete /
      `fire_due_schedules`, `toggle_pin` / `toggle_archive`. The serialisers
      keep the original keys and epoch-float times, because the pages read them
- [x] queue semantics kept: one run at a time, a bad stack refused at enqueue
      (M146) with the known stacks listed, and only a still-queued item can be
      cancelled. The original updated its item from a callback in the run
      thread; here `settle_queue` reconciles from the run rows, which is the
      same end state and survives a restart mid-run
- [x] schedule semantics kept: `in_minutes` fires once and disables itself,
      `every_minutes` must be 1-10080 and re-arms from the fire time, and a
      fire enqueues the idea with its client
- [x] `wk_web/api.py` + urls: `GET|POST /api/clients`, `/api/ideas`,
      `/api/queue`, `/api/schedules` (one URL each, method-switched, as
      before), `POST /api/clients/<id>/delete`, `/api/ideas/<id>/delete`,
      `/api/ideas/<id>/start`, `/api/queue/<id>/delete`,
      `/api/schedules/<id>/delete`, `/api/runs/<id>/pin`,
      `/api/runs/<id>/archive`. Every guard matches the original: 400 for bad
      JSON or a missing field, 404 for an unknown id, 409 for an idea already
      started or a queue item no longer queued
- [x] runs list now carries the real `pinned`/`archived`, hides archived runs
      by default, shows only them with `?archived=only`, and puts pinned runs
      first. `POST /api/runs` accepts `client_id` and hands the run the
      client's brief, as the original did
- [x] `manage.py wukala_tick` (one beat, or `--loop --every N`) replaces the
      original's 15-second scheduler thread: fire due schedules, settle the
      queue, start the next idea
- [x] `wk_runs/db.py`: `ensure_schema` now runs pending migrations instead of
      only looking for the run table. Without it a database created by batch
      25 kept the old columns and `parity` died on "no column named pinned"
- [x] `tests/test_ops_api.py` (20): the 401 and the staff-only 403, client
      create / update-in-place / list / delete / name required, the client
      brief reaching the run, the inbox with its newest-first order and its
      400s, idea start plus its 409s, queue add with its shape, stack
      validation, one-at-a-time, cancel only when queued, settle marking done
      and failed and starting the next, schedule save / list / delete and its
      three 400s, a one-shot firing once and disabling while a repeating one
      re-arms, pin ordering, archive hiding and `?archived=only`, owner scoping
      on pin and archive, and the tick command
- [x] counting note: 396 in the main slice plus 49 in the five slow files,
      `pytest --collect-only` agrees at 445
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0 after the migration:
      nine stages equal, ten core artifacts byte-identical, nothing
      original-only

### Batch 27 - doctor, onboarding, read-only config, the entry point

- [x] `GET /api/doctor`: `wukala/web.py`'s `_doctor` - provider, endpoint,
      reachable, how many models the server offers, the runs folder and
      whether it is writable (probed with a temporary file), free disk in MB,
      how many queue items are waiting and how many schedules are enabled
- [x] `GET /api/onboarding`: the first-run checklist with live status - config
      file, model endpoint, model pulled, first run, first successful delivery,
      first client - with the original's Arabic hints and its `demo` mode for
      the mock provider
- [x] `GET /api/config`: models, roles and their models, the endpoint, and the
      pipeline switches reported read-only (`run_tests`, `test_runner`,
      `dev_count`) plus the config path. There is no POST and a POST answers
      405: Mohamed's rule is that a web form must never be able to change how
      code gets executed, and the original was read-only here too
- [x] `_health_payload()` shared by `/api/health`, `/api/doctor` and
      `/api/onboarding`, so the three pages cannot disagree about whether the
      server is up
- [x] `manage.py wukala <command>`: the original CLI's words mapped onto the
      management commands (run, list, show, doctor, rules, bench, audit, smoke,
      serve, parity, provider, tick). An unknown command raises with the list
      of what exists; a command the original had and this build does not carry
      yet (search, export, stats, digest, cleanup, archive, init, setup, roles,
      remote-enable) says so and points at the API endpoint that does answer
- [x] the entry point hands its own stdout/stderr to the command it calls, so
      output lands where the caller pointed it
- [x] `tests/test_api_doctor.py` (12): the doctor payload with its queue and
      schedule counts and a writable runs folder, an unreachable server
      reported as `reachable: false` with no models, doctor and config
      superuser-only, onboarding 401 for an anonymous caller, the six steps and
      their order in demo mode, progress reflected from a done run and a client
      row, the no-config no-server case with its Arabic hints, the config shape
      and its 405 on POST, `wukala list` printing byte-for-byte what
      `wukala_runs` prints, `wukala show` forwarding to `--show`, an unknown
      command, a not-yet command, and the bare `wukala` listing the commands
- [x] counting note: 396 in the main slice plus 61 in the six slow files,
      `pytest --collect-only` agrees at 457
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only
- [x] `manage.py wukala list` against the real project database lists the runs
      the parity command made, so the entry point works outside the tests

### Batch 28 - the ops pages on screen

- [x] six Arabic pages in the same template family as the run pages, in the
      header nav: `app/queue/`, `app/schedules/`, `app/ideas/`, `app/clients/`,
      `app/onboarding/` for staff, and `app/doctor/` for a superuser (added to
      the middleware's superuser list, like `/app/stats/`)
- [x] queue: add with idea, client and stack; the table shows the state pill,
      the client and a link to the run, and a cancel button only on a row that
      is still queued; the count of what is waiting is stated in words
- [x] schedules: add once (`in_minutes`) or repeating (`every_minutes`), the
      table shows the interval, the next fire, the last fire and whether it is
      still armed, and the page says out loud that the schedule is checked by
      `manage.py wukala_tick`
- [x] ideas: add to the inbox, start an idea straight from the row (and land
      on its run), delete; a started idea links to its run instead of offering
      to start again
- [x] clients: create, edit in place (`?edit=<id>`), delete; templates are a
      textarea, one per line, which is how the original's form behaved
- [x] doctor and onboarding: the same payloads the API returns, rendered as
      tables - `_doctor_payload()` and `_onboarding_payload()` were split out
      of the API views so the page and the endpoint cannot drift apart
- [x] every form is a plain POST with a CSRF token; the same-origin guard in
      the middleware covers them, and no page can write pipeline config
- [x] `tests/test_ops_pages.py` (14): login required and staff-only, the queue
      page listing and adding, a bad stack refused with the message on the
      page, cancelling from the page, schedules add and delete with the
      1-10080 error shown, ideas add and start (landing on the run) and delete,
      clients create / edit / delete with the templates textarea and the
      name-required error, the doctor page superuser-only, the onboarding page's
      six labels, the nav links, and CSRF on the forms
- [x] looked at the rendered pages, not just the tests: queue, schedules,
      clients and onboarding were rendered in a headless browser and read as
      images - RTL order, the Arabic labels, the pills, the button only where
      it belongs, and nothing overlapping. Screenshots of the queue and
      schedules pages went to the parent, never to the user
- [x] counting note: 396 in the main slice plus 75 in the seven slow files,
      `pytest --collect-only` agrees at 471
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 29 - cleanup, export buttons, Arabic dates

- [x] `wk_runs/cleanup.py`: `wukala/cleanup.py` ported onto the rows -
      `find_stale_runs(days, statuses, now)` lists failed/canceled runs older
      than the window (running and done are never listed, and a window under a
      day is refused), `delete_runs` removes the folder and then the row, so
      stages, artifacts and events go with it. One locked folder is skipped
      instead of aborting the rest, and a run whose folder is still there keeps
      its row - a row pointing at nothing would be worse than a leftover
- [x] `manage.py wukala_cleanup --days N --yes`: dry-run by default with the
      same lines the original printed, and `manage.py wukala cleanup` now
      forwards to it (it was on the entry point's "not yet" list)
- [x] `app/cleanup/` page, superuser-only like the doctor: the days window,
      the rows that would go, and one button that says how many runs it will
      take and that they cannot come back
- [x] the run page has the two export buttons the original's UI had: the whole
      run folder as a zip, and the deliverable alone when there is one, both
      through the API endpoints that already existed. The client report is
      linked from the same card
- [x] `wk_web/templatetags/ar_dates.py`: `ar_date` and `ar_datetime` print
      `10 ديسمبر 2026 - 15:20` instead of `2026-12-10 15:20`. Twelve month
      names written out rather than switching the project locale, which would
      have changed number formats on every page. Digits stay Western, like the
      run ids and the token counts beside them. Applied to the run list, the
      run page, schedules and ideas; the filter also takes epoch seconds, which
      is the shape the cleanup rows carry
- [x] file names and run ids are isolated with `direction: ltr` so Arabic
      around them cannot flip their hyphens (`01-research.md` was rendering as
      `research.md-01`)
- [x] `tests/test_cleanup.py` (13): the stale window with done and running
      runs excluded, a bad window refused, delete removing folder and row but
      not a done run, a missing folder, the command dry by default and with
      `--yes`, the command with nothing to do, the entry point forwarding,
      the page superuser-only, the page listing then deleting, the days window,
      the date filter's two formats and its empty case, the pages showing
      Arabic months instead of ISO, and the export buttons on the run page
- [x] looked at the rendered cleanup page and run page: the dates read in
      Arabic order, the export buttons render as buttons, the file names and
      the run id read left-to-right, the delete button is the only loud thing
      on the cleanup page
- [x] counting note: 396 in the main slice plus 88 in the eight slow files,
      `pytest --collect-only` agrees at 484
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 30 - the original's ops tests, ported assertion for assertion

- [x] `tests/test_queue_schedules.py` (8): `tests/test_queue.py` and
      `tests/test_schedules.py` moved over with their own assertions - an
      enqueued idea really runs to done through the mock pipeline and its run
      carries the idea, the queue starts one item at a time with a run each,
      a finished item cannot be cancelled (409) while a queued one can, the
      schedule CRUD with its 201 / 200 / 404 chain, the three 400s, a one-shot
      firing into the queue and disabling itself (and not firing twice), a
      repeating schedule re-arming from the fire time, and a schedule that is
      not due yet staying put
- [x] `tests/test_ops_original.py` (12): `test_pins.py`, `test_archive.py`,
      `test_ideas.py` and `test_clients.py` the same way - pin toggling and
      pinned-first ordering, an unknown pin 404, archive hiding a run from the
      default list and `?archived=only` showing it, the flag in the summary,
      archive 404, archive persisting and combining with `q` and `status`,
      the CLI `archive` / `list --archived` round trip, the ideas add / list /
      delete, text required, start launching a run with the client's name and
      refusing a second start, and the client CRUD with its start-a-run case
- [x] the run queue now tells its item when the run finishes
      (`start_run_background(on_done=...)`), which is what the original's
      callback did; `settle_queue` stays as the reconciliation the tick runs,
      so a missed callback costs one tick instead of a stuck item
- [x] `pump_queue` is single-flight behind a lock, like the original's
      `pump_lock`: without it a finishing run's callback and the tick could
      both pick the same queued item and start two runs for it
- [x] the queue, the inbox and the schedules carry an owner, so a run started
      from any of them is visible to the person who started it (the original
      had no owners at all; Django scopes runs by owner)
- [x] `manage.py wukala_archive <run_id>` prints `archived` / `unarchived`,
      `wukala_runs --archived` lists only archived runs and hides them
      otherwise, and the entry point forwards `archive` instead of calling it
      missing
- [x] the "database was empty" line the commands print now says the database
      needed migrating, which is what `ensure_schema` actually checks
- [x] counting note: 397 in the main slice plus 108 in the ten slow files,
      `pytest --collect-only` agrees at 505
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

That concurrency window is fixed in batch 31: the engine's writes retry a
locked database, and the three-item test now runs the real pipeline.

### Batch 31 - writes that survive a locked sqlite database

- [x] `wk_runs/dbsafe.py`: `write(call, attempts, base_delay, max_delay)` and
      `is_lock_error`. It retries only sqlite's lock and busy errors, for a
      bounded time, and lets every other database error through untouched - a
      constraint violation must still fail loudly
- [x] `wk_runs/engine.py` sends every run status save, every stage save, the
      activity rows, the run's create and full save, and the artifact upserts
      through it. A run finishing in its thread and the next one starting from
      that thread's callback overlap for an instant, and the writer that lost
      that race used to lose the write and mark a perfectly good run failed
- [x] the three-item queue test runs the real mock pipeline again (it had been
      reduced to a faked start because of exactly this), and it passed eight
      runs in a row alone and six runs of the whole queue/ops pair; before the
      fix it failed roughly once in four to six
- [x] `tests/test_dbsafe.py` (5): the lock markers, a locked write that
      succeeds on the third attempt, a non-lock OperationalError not retried, a
      write that gives up after the last attempt, and an IntegrityError passing
      straight through
- [x] counting note: 397 in the main slice plus 113 in the eleven slow files,
      `pytest --collect-only` agrees at 510
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0 after the wrapping:
      nine stages equal, ten core artifacts byte-identical, nothing
      original-only

### Batch 32 - notes, export, stage timings: four more original files

- [x] `POST /api/runs/<id>/note` (`wukala/web.py`'s note handler): set the
      note, clear it with an empty string, 404 for an unknown run, 400 for bad
      JSON, 500 when the file cannot be written. The note is `note.txt` in the
      run folder, as before, so the list summary, the run detail and `q=`
      search all see it
- [x] a note box on the run page, saving through the same rule
- [x] `manage.py wukala_export <run_id> [--out]` prints `wrote ...`, zips the
      whole run folder, skips `__pycache__` and `.pytest_cache`, and refuses an
      unknown run with `no run named ...`; the entry point forwards `export`
      instead of calling it missing
- [x] `tests/test_run_lifecycle.py` (9): `test_notes.py` (the round trip and
      the summary, search matching the note, the 404), `test_stage_timing.py`
      (every stage done, a duration that matches its own timestamps),
      `test_export.py` (the zip's contents and its Arabic filename header, the
      404, the command with `--out` and its unknown-run error, caches skipped)
      and `test_state.py`'s intent
- [x] `test_state.py` needed translating rather than copying: it guards
      `state.json` against a half-written save, and Django keeps the run's
      state in the database, so that file no longer exists. The test keeps the
      rule - a failed write must not destroy what was already there - on the
      one file the run folder still owns, and says so in its docstring
- [x] counting note: 397 in the main slice plus 122 in the twelve slow files,
      `pytest --collect-only` agrees at 519
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 33 - two teams, scripted model, live streaming: three real gaps

The last batch's note said these two files needed plumbing rather than a copy.
Half of that was wrong and half of it was worse than expected: `MockLLM` already
took a responder and already replayed its answer in chunks (it came over with
`wk_core/llm.py`), but three things the original engine does were missing here,
and the ported tests found all three.

- [x] `wk_runs/gates/api_contract.py` now has a design-stage PRE hook, not just
      the post gate that saves the file. The architect was never told the run
      has two teams or that it must end with a ```contract block, so the block
      was only there when a model volunteered it. The instruction is the
      original's wording, verbatim, including "mobile app team" for the mobile
      tier - that string is what the mobile design prompt is asserted on
- [x] the two-team activity lines were invented in this build
      ("فريق تاني: ... (API مشترك)") instead of the original's three lines
      ("فريق الواجهة"/"فريق الموبايل: ... تشغيلة بفريقين" and
      "وضع API: الفريق الخلفي بيرجّع JSON بس (من غير قوالب)"). Restored
      verbatim; the activity log is a user-facing artifact and it is compared
      against the original's
- [x] `10-live.json` was written during a stage and never removed, so a
      finished run kept claiming a stage was "writing now" on every poll. The
      original clears it in a `finally`; this engine now does the same around
      the model call, so a crash mid-stage clears it too
- [x] `tests/test_compose_teams.py` (8, from `test_compose.py`): stack
      composition, API mode detection, the Django API roster (no templates
      member, DRF member, `flask` untouched), `extract_contract`, a full
      two-team Django+React run (contract artifact, `API CONTRACT` reaching
      only the frontend members, plan request naming both parts, the log), a
      single-stack run that stays single, mobile composition strings, and a
      full Django+Android run (`.kt` files routed to the mobile team)
- [x] `tests/test_live_stream.py` (6, from `test_live_diff.py`): the snapshot
      saved per review round and its diff against the current build, MockLLM
      replaying chunks, the OpenAI client parsing SSE, `/api/runs/<id>/diff`
      returning the file diffs, a bad attempt getting 400, and
      `/api/runs/<id>/live` serving the partial output
- [x] the one assertion that could not survive: `test_compose.py` reads
      `state.json` for the composition. There is no such file here (the
      parent's decision, batch 32), so the ported tests assert the Run row's
      `stack_frontend`/`stack_api` instead and say so in their docstring
- [x] counting note: the whole suite now finishes in one call -
      `pytest tests` is 533 passed in 77s, so the slice arithmetic is retired.
      `pytest --collect-only` agrees at 533
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 34 - the entry point, stats, and the doctor's missing GPU advice

Five more original files, and the port closed two gaps that were written down
here as "not ported yet": the GPU advice and `stats`.

- [x] `wk_core/speed.py` (ported verbatim from `wukala/speed.py`): `classify`
      (gpu / partial / cpu from `size` vs `size_vram`), `advice_ar` in the
      original's Arabic, `fetch_ps` against Ollama's `/api/ps`, and
      `normalize_base`, which used to live in the setup wizard
- [x] `wukala_doctor` now prints the GPU lines after the model list, exactly as
      `python3 -m wukala doctor` did: `GPU: <advice>` per loaded model, and the
      original's Arabic fallback line when `/api/ps` cannot be read (a server
      that is not Ollama gets an answer, not a traceback)
- [x] `wukala_stats` (new command): the original's four lines -
      `total runs: N (done a, failed b, running c, canceled d)`,
      `success rate: P%`, `total tokens: T`, `avg run duration: Ss` - counted
      from the Run and Stage rows, archived runs included, `--archived` for
      just those. It is wired into the `wukala` dispatcher and removed from the
      NOT_YET table, so `manage.py wukala stats` now reaches it
- [x] `wukala_runs --q` searched only the idea. The original searched the idea
      and the note together, so a note-only match listed nothing. The filter
      now reads `note.txt` the same way (this is the bug the ported test caught)
- [x] `wukala_serve` takes the original's two flags: `--django` is accepted as
      the default it already is, and `--legacy` names the stdlib server as the
      reference that is not shipped instead of failing with an argparse error
- [x] `README.md` gained the fast-profile block: every key in `smoke.FAST_FLAGS`
      with what it saves, so the budget doc and the code cannot drift apart
- [x] `tests/test_cli_commands.py` (15): `test_cli.py` (list with `--status`
      and `--q` including the note, the stats lines, the entry point reaching
      stats, bench against a dead server giving the Arabic message and the
      doctor hint, doctor's GPU lines, doctor surviving a failed speed probe),
      `test_serve_default.py` (3, see the translation below), `test_speed.py`
      (2, verbatim), `test_packaging.py` (2, see below), `test_budget_doc.py`
      (2, on README.md)
- [x] translations, each marked in the file: `serve` had two servers to pick
      between and this build ships one, so `--legacy` is named as missing;
      packaging tested pyproject's console script and this build's entry point
      is `manage.py` (the test runs `manage.py wukala help` as a subprocess);
      the blocked-llama.dll test had no direct-GGUF branch to block here, so
      the same rule - a probe that fails says so in Arabic and does not crash
      doctor - is asserted on `/api/ps`
- [x] patch discipline: with the GPU block removed the two doctor tests fail,
      with `wukala_stats` moved away the two stats tests fail, with the old
      `--q` filter back the list test fails; each file was restored and
      compared byte for byte afterwards
- [x] counting note: 548 passed in one run (was 533)
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 35 - search and stats, and one more real gap

- [x] `search_artifacts` ignored the archive flag: a run he put away still
      turned up in a search. The original skipped archived runs unless asked.
      It now takes `include_archived` (default off), and `/api/search` accepts
      `?archived=1` the way the run list already did
- [x] `tests/test_search_stats.py` (12): `test_search.py` (5 - matches across
      runs newest-first with file and line number, case-insensitive inside
      code, state.json and snapshots/ and binary files skipped, archived runs
      hidden unless asked, limit plus the two ValueErrors), the two
      `/api/search` routes (a hit and the empty-query 400), `test_run_search.py`
      (3 - `q` over the idea text, `status=done`/`failed`, the two combined),
      `test_stats.py` (2 - the empty payload key for key, and two completed
      runs giving 100% with tokens and a duration)
- [x] translations, marked in the file: the original wrote a state.json into
      the run folder and asserted it is not searched - here the run's state is
      in the database, so the test writes that file itself to stand for a
      folder copied from the old tool; and `/api/search` and `/api/stats` are
      superuser-only in this build, so those tests log in as one
- [x] patch discipline: with the archived filter removed,
      `test_archived_runs_excluded_unless_asked` fails; restored and compared
- [x] counting note: 560 passed in one run (was 548), 104 seconds - the suite
      is close to the 120-second wall a single bash call has, so the next batch
      that adds slow API runs may have to go back to two slices
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 36 - first-run setup: init and setup are real commands now

`init` and `setup` were both in the dispatcher's NOT_YET table. They are ported,
so `manage.py wukala init` and `manage.py wukala setup` now do the work.

- [x] `wk_core/initwiz.py` (ported verbatim): `probe_ollama` against `/api/tags`,
      `build_config` with the same safe defaults (`run_tests` false,
      `test_runner` none, `allow_host_execution` false), `write_config` through
      a temp file and a rename so a failed `--force` cannot truncate a working
      config, and `run_init` with the single-model autopick, the menu, the
      "not a number" answer instead of a traceback, and the `--force` refusal
- [x] `normalize_base` moved to `initwiz` and `speed` imports it, which is where
      the original kept it; the copy batch 34 left in `speed` is gone
- [x] `wk_core/setupenv.py` (ported): `pip_command`, `configured_models`
      (default + per-role + fallbacks, `remote:` names skipped), and `run_setup`
      with the Arabic status per step, the failure tail, and the ask before a
      multi-GB pull
- [x] `wukala_init` and `wukala_setup` management commands, wired into the
      dispatcher; `digest` is now the NOT_YET example the old test used, and
      that test was updated to name it
- [x] one deliberate difference, stated in `setupenv.py` and in the batch notes:
      the direct-GGUF backend (llama-cpp-python) is not ported, so `setup` does
      not install it. The step says so and Ollama carries on. Installing a
      package nothing uses would be worse than the gap
- [x] `tests/test_setup_wizard.py` (23): `test_init.py` (11 - normalize, probe
      with a stub Ollama, the unreachable probe, the safe defaults, the
      overwrite refusal and `--force`, the written config loading, the end to
      end run, the single-model autopick, a non-number menu answer, the menu
      pick, and the temp-file guard), `test_setupenv.py` (8 - requirements,
      configured models, pip then pull, Ollama missing, a failed pull reported
      not raised, and the three confirm paths), plus the unported-direct step
      and both commands reached through the entry point
- [x] the original's `test_run_setup_reports_failure_without_raising` asserts
      the warning marker in the line; this build prints ❌ for a failed pull and
      ⚠️ only for the summary, so the test asserts the ❌ line. The behaviour
      (never raise, report in Arabic) is unchanged
- [x] counting note: 583 passed in one run (was 560), 95 seconds
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 37 - the direct GGUF backend comes back

The parent's call: parity means the direct backend returns rather than staying a
named gap, and its own tests define the behaviour. Done that way - ported from
`test_direct.py` and `test_setup_direct.py`, not invented.

- [x] `wk_core/direct.py` (ported verbatim from `wukala/direct.py`):
      `list_ollama_models` and `resolve_model` reading Ollama's manifests and
      blobs (or a .gguf path), `DirectClient` with one loaded model cached
      behind a lock and chunked streaming, `wants_direct` (explicit
      WUKALA_BACKEND / endpoint.backend wins, else loopback means direct), and
      `make_client`/`_make_local` with the once-only Arabic warning
- [x] the import is lazy in both directions: importing `wk_core.direct` never
      touches llama_cpp, and `DirectClient.__init__` is the only place that
      does - so a machine without the package, or a Windows policy that blocks
      the dll (OSError), gets an LLMError in Arabic and the Ollama fallback,
      never a traceback and never a suggestion to weaken the policy
- [x] `wk_runs/services.build_llm` builds the local client through
      `make_client`, so every run started from the web or the queue uses direct
      when it can; the fallback warning goes to the log, not stdout
- [x] `wk_core/setupenv.py` gets its direct step back verbatim: `cuda_tag`
      (newest wheel tag at or below the driver's CUDA version),
      `llama_cpp_command` (prebuilt wheel index, no compiler),
      `detect_cuda_tag`, `llama_cpp_installed`, `llama_cpp_loadable` (an actual
      import, because find_spec lies when the dll is blocked), the honest
      "installed but the system refuses to load it" answer, and no reinstall in
      that case. A failed install is a soft skip, never a failed setup
- [x] `wukala_doctor` gets the original's direct branch back: the GGUF models
      it found with their sizes, a warning per role whose model does not
      resolve, and `llama-cpp-python: OK` or the Arabic hint - and it exits 0
      either way. The Ollama branch (reachability, GPU advice) is unchanged
- [x] `tests/test_direct.py` (8, ported): blob discovery and name resolution,
      in-process chat plus chunked streaming and the one-model cache, the
      fallback when the library is missing, direct-by-default for a local
      endpoint and Ollama for a remote one, the once-only warning, the
      blocked-dll OSError path, `DirectClient` raising LLMError rather than
      OSError, and bad numeric endpoint values falling back to defaults
- [x] `tests/test_setup_direct.py` (6, ported): the CUDA tag ladder, the wheel
      command, a failed install being soft, the installed-but-blocked case
      skipping pip, the ready case, and `llama_cpp_loadable` treating OSError
      like ImportError
- [x] the blocked-llama doctor test from `test_cli.py` is restored in
      `tests/test_cli_commands.py` now that the branch exists; the two doctor
      tests that check the Ollama branch now pin `endpoint.backend: ollama`
      explicitly, because a loopback config defaults to direct
- [x] counting note: 598 passed in one run (was 583), 109 seconds
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 38 - webhook notifications, and the suite split in two

- [x] `wk_core/notify.py` (ported from `wukala/notify.py`): `valid_webhook_url`
      (http/https only), `build_payload` (event, run, idea, client, status,
      tokens summed over the stages, finished_at), `fire_webhook`, and
      `notify_run_finished` with the event filter, the configurable timeout,
      and delivery on a daemon thread whose every error is swallowed
- [x] fired from the one place the original fired it: after the run's thread
      ends in `wk_runs/services.py`, which covers a fresh run, a resume, and the
      crash path - never from inside the pipeline, so a dead endpoint can never
      touch a run
- [x] `/api/config` reports the `notifications` block (`webhook_url`,
      `webhook_events`) next to the pipeline's read-only view
- [x] `tests/test_webhooks.py` (6): the URL rules, the payload shape, a real
      receiver getting exactly one POST with the run's own status, the event
      filter sending nothing for an unsubscribed state, a dead endpoint leaving
      the run unharmed, and the config view exposing the block
- [x] one translation, and it is the security rule rather than a shortcut: the
      original's `/api/config` accepted a POST that wrote the notifications
      block. This build's config endpoint is read-only for every field, so the
      ported test asserts the block appears on GET and that a write gets 405.
      Whether notifications should be writable from the web is the user's
      decision, not something this port takes on its own
- [x] the suite is split before it breaks: `python3 run_tests.py` runs the same
      tests as two pytest commands (alphabetical halves, 278 and 326 tests, 39s
      and 44s) and reports the total, so no single command is near the
      120-second wall any more
- [x] counting note: 604 passed across the two slices (was 598)
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 39 - the webhook becomes the one writable field

The parent's call: make the notifications block writable, with superuser only,
the original's validation, and a log entry naming who pointed the webhook where.

- [x] `POST /api/config` accepts exactly one shape: `{"notifications": {...}}`.
      Any other key, or any extra key beside notifications, is refused whole
      with a message naming what is allowed - so `run_tests`, `models` and the
      rest stay unreachable from a web form, which is the rule that mattered
- [x] superuser only. The path is already in the middleware's superuser list, so
      a staff user gets 403 before the view runs
- [x] validation in `wk_core/notify.py:validate_notifications`, per field, each
      with its own Arabic message: the URL scheme and host, the event names
      against `VALID_EVENTS`, the timeout as a number between 0 and 60, and
      unknown keys. A refused write touches nothing - the file is not opened
- [x] one deliberate tightening over the original, and it is the security rule
      rather than a guess: the original's `valid_webhook_url` accepted plain
      http to any host. A webhook carries the idea and the client name, so http
      is now allowed only when the host is the machine itself (127.0.0.1,
      localhost, ::1) - which is where a local bridge lives and what the
      original's own tests used. Everything else must be https. Strict https
      everywhere is a one-line change if the user prefers it
- [x] `ConfigChange` (new model, migration `0004`): at, user, key, summary with
      the host and the URL. Written on every accepted change, shown newest-first
      in `/api/config` as `config_changes`, and read-only in the admin
- [x] the config file is written by merging the notifications block into what is
      already there and replacing the file by rename, so no other key can be
      lost and a crash cannot leave a half-written config
- [x] `tests/test_webhooks.py` (12, was 6): setting the webhook as a superuser
      and reading it back, the log entry naming the user and the host, six
      refused values each with its message and nothing written, the local http
      bridge accepted, three attempts to write other config keys refused, and a
      non-superuser getting 403
- [x] counting note: 610 passed across the two slices (was 604); slice 1 278 in
      60s, slice 2 332 in 54s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 40 - the last two terminal words: search and digest

The parent's call: a feature with no command in front of it is not parity for a
user who works from the CLI, so these came before the remaining test files.

- [x] `wukala_search` - the original's `wukala search`: `query` positional,
      `--limit` (50), `--archived`; one line per match
      `<run_id>  <file>:<line>  <snippet>`, `no matches` when nothing hits, and
      exit 1 with the message on stderr for an empty query or a bad limit
- [x] `wukala_digest` - the original's `wukala digest`: `--days` (7),
      `--client`, `--out`; the markdown on stdout, or `wrote <path>` when
      `--out` is given, and exit 1 for a bad window
- [x] `roles` and `remote-enable` are real words too: `wukala roles` prints the
      roster line for line (`<key> <title_ar> <title> model=<model>`), and
      `remote-enable` forwards to `wukala provider enable`, which is where the
      third-party warning and consent live. With those two, the dispatcher's
      NOT_YET table is empty - every word the original CLI had reaches work
- [x] `tests/test_cli_search_digest.py` (10): the search line format, no
      matches, the empty-query exit, the limit and archived behaviour, the
      digest markdown, `--out` writing the file, the client filter, the bad
      window exit, both commands through `manage.py wukala`, and the roster
- [x] the one test that asserted a NOT_YET word (`digest` was the example) now
      asserts the unknown-word path, which names what does exist
- [x] counting note: 620 passed across the two slices (was 610); slice 1 284 in
      33s, slice 2 336 in 53s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 41 - the UI design rules and the auth rules he sent, wired into runs

Two requests from him in one batch («لا حطه ف وكاله» and «وحط ده كمان»), both
built the same way: the rules live in the rules map so the prompts carry them,
a mechanical check catches what a pattern can see, and a pipeline run with a
scripted mock model proves the rules reach the artifact.

UI / dashboard (area "Dashboard", part `ui.dashboard`, also pulled in by every
frontend part):
- [x] six rules: no decorative gradients, one primary metric marked
      `data-primary`, 1px borders and shadows only for things that float, no
      icon-tile decoration, every number carries its period, tabular numerals
- [x] `wk_runs/gates/ui_rules.py`: `ui_findings` over the deliverable's frontend
      files (gradient outside a chart, more than two box-shadows, icon tiles,
      metrics with no period, no tabular-nums, primary count not exactly one),
      a post gate on build and QA writing `07c-ui-rules.md`, and a review hook
      that puts the findings in the reviewer's own prompt so a rejection names
      the rule
- [x] the engine's repair prompt now also reads `07c-ui-rules.md`, so a fix
      round is told which rule ids the page broke

Auth (areas Password, Login, Session):
- [x] four rules: `auth.password.argon2` (Argon2id, bcrypt as fallback, never a
      raw password), `auth.login.verify_and_limit` (verify against the store and
      rate-limit attempts), `auth.token.short_lived` (10-30 minutes, rotating
      refresh), `auth.session.vs_jwt` (the tradeoff taught in full: a session
      revokes instantly, a JWT lives until expiry unless revocation is built)
- [x] `auth_flow_findings` in the static gate: a fast hash of a password, a
      login route with no limiter, and a day-scale token with no rotation, each
      naming its rule id; they land in the run's `05o-security-checklist.md`
- [x] `tests/test_ui_rules.py` (9) and `tests/test_auth_flow_rules.py` (7): the
      rules are real and reachable in the build and design prompts, the checks
      fire on a page and a module that break them, a clean page and a clean auth
      module produce nothing, the reviewer is told the rule ids, and two full
      pipeline runs (one per area) ship the compliant artifact and flag the bad
      one
- [x] counting note: 636 passed across the two slices (was 620); slice 1 291 in
      24s, slice 2 345 in 50s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 42 - onboarding, client templates, and the remote provider's guarantees

Three more original test files. All three were already implemented, so this
batch is the port itself and the proof that the behaviour held.

- [x] `tests/test_onboarding_clients.py` (6): `test_onboarding.py` - the
      six-step checklist in demo mode (endpoint and model pass without Ollama),
      the same checklist after the config file, a client and a finished run
      exist (all done, done_count == total), and the openai branch with a closed
      port failing the endpoint and model steps with the Ollama hint - plus
      `test_client_templates.py`: templates trimmed and empties dropped, kept
      when an edit omits them, cleared by an explicit empty list, capped at
      twelve of 300 characters, and a non-list value resetting to empty
- [x] `tests/test_remote_consent.py` (12): `test_remote.py` - the key read only
      from the environment and never stored, plain http refused off the machine
      but allowed on loopback, routing by the `remote:` prefix with consent,
      a config with no remote section staying a plain local client, doctor
      warning about cost and privacy and flagging a literal key without echoing
      it, a remote call blocked without consent, the consent phrase having to
      match exactly, setup never pulling a `remote:` model, a BOM-prefixed
      config and a `"remote": null` section both surviving `enable`, and doctor
      not resolving a remote role's model against the local machine
- [x] one translation, marked in the file: the original's
      `test_ui_api_cannot_switch_a_role_to_remote` asserted that the ops config
      write refused a role moving to `remote:`. Here the config API is
      read-only apart from the notification webhook, which is the stricter
      version of the same rule; the ported test points at
      `test_other_config_keys_stay_unwritable`, which proves it
- [x] counting note: 654 passed across the two slices (was 636); slice 1 295 in
      32s, slice 2 359 in 46s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 43 - framework maps and the web layer's own security

Two more original files, and the security one found a live bug.

- [x] `tests/test_framework_maps.py` (8, ported as-is): Django models and
      routes, FastAPI and Flask endpoints, React components and Express routes,
      Laravel routes and models, Flutter widgets (and a plain class staying a
      plain class), Kotlin activities and composables (no duplicated generic
      lines), the Android team's detection and `#أندرويد` tag with nine stacks,
      and a map that stays under 5000 characters and says `truncated`
- [x] `tests/test_security_review.py` (7, ported): a cross-site write refused
      before it reaches the view (Origin, `Origin: null`, cross-site and
      same-site fetch metadata) with the config file untouched, same-origin and
      header-less clients still working, the pages carrying `frame-ancestors
      'none'`, `script-src 'self'` and `X-Frame-Options: DENY`, a real
      per-install secret key, the run-file route refusing a sibling folder and a
      traversal, and the reset-flow checks flagging the video's mistakes (a
      `random` code, a token from `random`, an MD5 password hash, a plaintext
      token with no expiry) while passing good code
- [x] the bug it found: `/api/runs/<id>/file?p=a%00b` raised ValueError inside
      `Path.resolve()` and answered 500. A null byte, or any path the OS
      refuses, is a bad request, not a server error - it now answers 404, and
      the artifact view in `wk_web/views.py` has the same guard. Proven by
      reverting the guard: the ported test fails without it
- [x] counting note: 669 passed across the two slices (was 654); slice 1 303 in
      33s, slice 2 366 in 43s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 44 - the Windows resume race, and role-scoped context

Triggered by his Windows report: two threads resumed the same run at once, both
wrote `state.json.tmp`, and the second rename died with WinError 32.

- [x] the same two-resume race existed here. `wk_runs/services.py` now claims a
      run id before its thread starts and releases it in the thread's `finally`,
      so a second resume of a run that is executing raises `RunBusy` instead of
      starting it twice. The key is the run id, not a global lock, so different
      runs still execute in parallel - and the resume button now says that in
      Arabic instead of silently doing nothing
- [x] `state.json` cannot collide here because it is not written at all: the
      run's status, stages, artifacts and events are rows (`wk_runs/models.py`),
      and every status write goes through `wk_runs/dbsafe.py`, which retries
      sqlite's lock and busy errors. That is the equivalent guard, and it is
      already tested (`tests/test_dbsafe.py`)
- [x] `wk_core/fsutil.py:replace_with_retry`: every temp-then-rename in the
      build (config write from init, remote consent, bench report, audit report,
      the notifications write) now retries a Windows sharing violation
      (WinError 32/33) six times over about a second. Any other permission
      error is raised on the first attempt - a real denial must not be papered
      over
- [x] `tests/test_run_concurrency.py` (6): a second resume of a running run is
      refused and the id frees when it finishes, two different runs still run in
      parallel, the rename retries a sharing violation and gives up on a
      persistent one, a non-Windows permission error is not retried, and setting
      the webhook survives one locked rename
- [x] `tests/test_context_subscriptions.py` (2, ported from `test_subscribe.py`):
      each role reads only the artifacts it consumes (architect, dev, reviewer,
      qa), the reporter still gets the whole run, and the reviewer's prompt stays
      under 2500 characters on a small mock run
- [x] patch discipline: removing the claim makes both lock tests fail, removing
      the retry makes the two rename tests fail; both files were restored and
      compared byte for byte
- [x] counting note: 677 passed across the two slices (was 669); slice 1 305 in
      34s, slice 2 372 in 43s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only

### Batch 45 - the test runner: docker with pinned flags, host behind a second opt-in

The last functional gap in the engine. `pipeline.run_tests: true` used to skip
with a note saying the runner was not ported; now it runs.

- [x] `_maybe_run_tests` is the original's, decision for decision: no
      `run_tests` means skip with the honest "this would execute AI-generated
      code" note; `docker` runs isolated; `host` needs `allow_host_execution`
      as well and otherwise skips saying what that flag means; any other runner
      name skips naming what was expected
- [x] docker: the image, the default in-container command, the isolation flags
      (`--network none`, `--read-only`, `--tmpfs /tmp:rw,noexec`), the resource
      and hardening caps (`--memory 512m`, `--cpus 2`, `--pids-limit 256`,
      `--cap-drop ALL`, `--security-opt no-new-privileges`, `--user
      65534:65534`) and the read-only deliverable mount all live in code.
      `pipeline.test_command` can only replace what runs after the image name,
      so a config cannot drop the isolation
- [x] a timed-out container is force-removed by name (`docker rm -f
      wukala-test-<run>`), because killing the docker CLI does not stop it
- [x] host: pytest first, falling back to unittest when pytest is missing, with
      the timeout honoured and "Ran 0 tests" reported as skipped rather than
      passed
- [x] `tests/test_testrunner.py` (10, ported assertion for assertion): a
      failing QA verdict looping back to the dev and passing, the round cap
      failing the run after four build attempts, green tests recorded, the stock
      config skipping without executing, host without its flag skipping, docker
      missing skipping, the pinned flags surviving a `--privileged` custom
      command, the default command, a string test_command, and the timeout
      force-removing the container
- [x] counting note: 687 passed across the two slices (was 677); slice 1 317 in
      35s, slice 2 370 in 46s
- [x] `manage.py parity "تطبيق عادات بسيط"` still exits 0: nine stages equal,
      ten core artifacts byte-identical, nothing original-only
- [x] `tests/test_web_parity.py` (24, ported from `test_web.py`'s 19): the run
      list and detail shapes, the file route with three traversal attempts and
      a null byte, an unknown run, POST starting a run and POST without an idea,
      health in mock mode, the activity log and a log with non-UTF-8 bytes,
      tokens and durations, the config view with the stricter write rule, the
      resume and delete guards, the deliverable zip, four unusable bodies,
      a corrupt leftover state.json, an unknown stack at enqueue, half-filled
      rows across list/search/stats/digest, and the page's own delete form
- [x] the two endpoints that port needed: `POST /api/runs/<id>/resume` (409
      unless the run failed, 409 when it is already executing) and
      `POST /api/runs/<id>/delete` (409 while running, removes row and folder)
- [x] Python range checked on real interpreters: 3.14.10 and 3.15.2 both run
      the whole suite; `wukala_doctor` prints the running version and the
      tested range, and the README says what to do above 3.15
- [x] counting note: 713 passed across the two slices (was 689)
- [x] `tests/test_pipeline_parity.py` (21, ported from `test_pipeline.py`'s
      37: the other 16 names already live in `test_delivery_gates.py`): a full
      run's tested deliverable, per-stage model routing, the review rejection
      loop, the round cap at zero/custom/default, a model timeout failing
      cleanly and resuming, resume skipping finished stages, the manifest, the
      01b assumptions lift and its toggle, the 04c perceived spec reaching the
      reviewer and its toggle, the metamorphic instruction and audit and its
      toggle, `parse_suggestions`, the suggestions file and its toggle, and the
      known-gaps toggle
- [x] features that port needed: `spec_align` (04c), `metamorphic`,
      `suggestions` (engine half) and the `known_gaps` switch
- [x] counting note: 734 passed across the two slices (was 713)
- [x] `tests/test_suggestions_gate.py` (9, written fresh - the original's
      approval screen was in its experimental Django app, out of scope): a
      tolerant load, approve writing 09-approved-changes.md, reject-all
      removing it again, unknown item and action, a follow-up brief carrying
      only approved items, the three API endpoints with their 400/404/409, the
      page card and its buttons, and no card when there is nothing to decide
- [x] counting note: 743 passed across the two slices (was 734)
- [x] config surface: 20 `pipeline` switches were read by the code but were
      missing from `DEFAULTS`, so a generated config never listed them.
      Added with the values the code already assumed, and `wukala init` now
      writes the full `pipeline` block instead of six keys
- [x] `tests/test_config_surface.py` (3): every switch the code reads exists in
      `DEFAULTS`, every default agrees with the code's own fallback, and a
      generated config lists them
- [x] README: an API table (every route, method and purpose) and a config
      reference (endpoint/models/roles/providers/notifications, the numeric
      `pipeline` keys, the on/off switches, the safety keys), so the tool can
      be tuned without reading the source
- [x] counting note: 748 passed across the two slices (was 743)
- [x] Windows text safety - batch 51: `wk_core/console.py` sets
      `errors="replace"` on stdout/stderr when the stream is on a legacy code
      page (called from `manage.py` before anything prints and from
      `CoreConfig.ready`), so the Arabic lines with ✅/🎉 that commands print
      cannot end a finished command with a UnicodeEncodeError. The child
      processes we read back (host test runner, docker runner, semgrep,
      pip-audit) are decoded as UTF-8 with replacement and the host runner
      passes `PYTHONIOENCODING`/`PYTHONUTF8` so the child writes UTF-8 too
- [x] `tests/test_windows_encoding.py` (5): the cp1256 write really does raise
      before hardening, survives after it with the Arabic intact, hardening is
      idempotent and leaves UTF-8 and plain streams alone, both streams are
      covered, and the host runner's call carries the UTF-8 kwargs without
      mutating the parent's environment
- [x] counting note: 753 passed across the two slices (was 748)
- [x] Windows path safety - batch 52: `wk_core/fsutil.py` gained
      `safe_rel_path` (drops the characters Windows forbids, strips trailing
      dots and spaces, suffixes the reserved device names before the
      extension - `aux.py` -> `aux_.py`) and `rmtree_retry` (clears the
      read-only attribute and retries briefly, so a run folder holding one
      locked file can still be deleted). `_write_code_files` now sanitizes
      every generated path, skips a second file that differs only by case
      (Windows ignores case), and writes an activity line for a renamed,
      duplicated or unwritable file instead of swallowing the error. The three
      delete paths (run page, API, cleanup) and the build snapshot use the
      retrying delete
- [x] `tests/test_windows_paths.py` (9): ordinary paths untouched, reserved
      names, forbidden characters, trailing dots and empty segments, a real
      run writing `aux_.py`, the case collision keeping the first file and
      saying so, a write failure that reaches the log, and a read-only file
      that still gets deleted
- [x] counting note: 762 passed across the two slices (was 753)
- [x] long paths on Windows - batch 53: `wk_core/fsutil.py:fit_windows_path`
      shortens a generated path only when `base/rel` would pass 240 characters,
      walking from the deepest segment upwards once each and keeping a short
      hash so two long names never collide (and the extension survives). The
      writer calls it after `safe_rel_path` and logs the change. POSIX and any
      path that fits come back untouched, so the parity comparison is
      unaffected
- [x] `tests/test_windows_paths.py` (5 more, 14 total): a path that fits is
      untouched, POSIX is never shortened, a too-long path lands under the
      limit with its extension and shape intact, two long names stay distinct,
      and the engine integration writes the shortened name and says so in the
      log
- [x] counting note: 767 passed across the two slices (was 762)
- [x] self-review of the batch 46-53 modules, four real bugs found and fixed -
      batch 54:
      (a) the Windows case-collision rule also skipped an *identical* path
      repeated in one answer, so a dev that showed `main.py` and then its fixed
      version lost the fix; identical paths overwrite again (last wins, as
      before) and only genuinely different names are kept-first,
      (b) a resumed run re-ran delivery and overwrote `suggestions.json`,
      wiping the client's approvals; the gate now refuses to touch a file that
      already holds a decision,
      (c) a run folder deleted by hand made the approval write raise - it is
      now a quiet None, and a vanished folder means "no suggestions", not a 500,
      (d) a `ValueError` from the pipeline on the follow-up endpoint was a 500;
      it is a 400 (API) or a message (page), as `POST /api/runs` already did
- [x] four tests for those (one per bug) in `test_windows_paths.py` and
      `test_suggestions_gate.py`
- [x] counting note: 770 passed across the two slices (was 767)
- [x] self-review of the run plumbing, three real bugs found and fixed -
      batch 55:
      (a) a run that finished instantly could deadlock the queue pump: the
      finish callback re-enters `pump_queue` while the pump holds its lock, and
      a plain `threading.Lock` there stops the queue for the life of the
      process. It is an `RLock` now,
      (b) `pump_queue` marked its item "running" after starting the run, so a
      fast run's "done" was overwritten and the item looked stuck until the
      next reconcile; the item is marked before the start,
      (c) `services._threads` kept one dead `Thread` object per run forever;
      finished workers are pruned on each start
- [x] `tests/test_queue_race.py` (3): an instant run leaves its item done, two
      instant runs do not deadlock the pump (guarded by a 10-second wait, so a
      regression fails instead of hanging), and finished threads are dropped
- [x] counting note: 773 passed across the two slices (was 770)
- [x] probing the API with hostile input - batch 56, corrected: one real bug
      found and fixed, one change withdrawn. A body over Django's upload limit
      came back as an HTML 400 page while every other refusal is JSON, so a
      JSON client crashed on it; `_raw_body` catches `RequestDataTooBig` and the
      API answers 400 with `{"error": ...}`. Django's own limit is untouched and
      still does the refusing. A 20,000-character idea ceiling and a truncation
      backstop were added in the same batch and then removed: the original build
      had no such limit, and Mohamed's requirement is the same features, so the
      rebuild does not get to narrow an input the original accepted
- [ ] open question for Mohamed, not implemented: a very long idea (200,000
      characters was accepted and stored in testing) goes into every stage's
      prompt, so one pasted document can fill the model's context on every
      call. A cap would be a new safeguard, not parity - it needs his yes, and
      it should be opt-in (a config switch) rather than a silent behaviour
      change
- [x] `tests/test_api_limits.py` (4): the oversized body is JSON, a body under
      the limit still starts a run while one over it is refused by Django, a
      200,000-character idea is still accepted through the API exactly as the
      original accepted it, and the start form accepts it too
- [x] counting note: 777 passed across the two slices (was 773)
- [x] docs accuracy, and the contracts around the endpoints I probed - batch 57:
      the README's API table I wrote in batch 50 was missing six routes
      (`/api/runs/start` and the delete/start sub-routes of the queue,
      schedules, ideas and clients). Added, and
      `tests/test_readme_api_table.py` now compares the table against
      `wk_web/urls.py` in both directions, so a route cannot ship undocumented
      or a row survive a deleted route
- [x] `tests/test_ops_tolerance.py` (5): the original's asymmetry kept on
      purpose - a non-numeric schedule interval is a one-shot, a negative one is
      refused, a schedule accepts a stack the queue would refuse (the original
      validated at enqueue only), an empty idea is refused on both, and search
      refuses an empty query but accepts an odd one. Pinned so nobody "fixes"
      these into a divergence later
- [x] probed and found already correct, now recorded: `/api/runs/<id>/diff`
      matches the original line for line (400 for an out-of-range attempt, 404
      when a snapshot is missing, a 40,000-character cap with the Arabic
      marker), the artifact route serves binary and refuses traversal, and
      digest/export/download behave on odd data
- [x] counting note: 784 passed across the two slices (was 777)
- [x] a broken check no longer loses the run - batch 58: injecting a gate that
      raises showed the exception walking out of `Pipeline.start`, so one bug in
      one gate (or an unexpected shape in a model's output) threw away a run
      whose stage output was already in hand. Gates, post gates and hooks are
      now each wrapped: a check that breaks is skipped, named in the activity
      log (`فحص <module> وقع (<Error>) - الجولة مكملة من غيره`) and the run
      continues - the same guard the original's inline checks had
- [x] `tests/test_gate_failures.py` (4): a raising gate, post gate and hook each
      leave the run done with its artifact, and the log names the module
- [x] counting note: 788 passed across the two slices (was 784). Slice timings
      drifted up (47s + 61s); if one slice ever passes ~90s the split needs a
      third slice, not a longer timeout
- [x] fail-open review of batch 58's guards - batch 59. The blanket guard was
      wrong for the checks that decide whether the work is acceptable, so they
      are now split:
      REQUIRED (a crash fails the run, never a pass): `cove`, `verdict`,
      `verdict_votes`, `qa_traceability`, `qa_test_presence` - the review
      verdict and the checks that a build has tests at all. The activity log
      says `فحص مطلوب وقع (<name>, <Error>) - التشغيلة اتوقفت بدل ما تعدّيه من
      غير فحص`
      ADVISORY (skipped, run continues): everything else, and a skipped check is
      now written into the client report's known gaps
      (`فحص <name> وقع واتخطى - محتاج مراجعة يدوية`), so a missing artifact can
      never look like a clean result
- [x] a second fail-closed hole found while reviewing: an exception leaving the
      engine left the Run row at "running" forever - the dashboard showed a live
      run and a resume was refused. `_execute` now marks the row failed with the
      reason before re-raising
- [x] verified, not assumed: an unparseable reviewer answer is not a pass -
      `verdict_passed` needs the text to start with APPROVED, so a mumbling
      review loops back to the dev and the run fails at the round cap. A test
      holds it
- [x] `tests/test_gate_failures.py` (8, was 4): a required check crashing stops
      the run with the explicit line, the required set is pinned and excludes
      the advisory checks, an advisory crash reaches the client report, and an
      unparseable verdict is never an approval
- [x] counting note: 792 passed across the two slices (was 788)
- [x] review of the advisory checks for fail-open visibility - batch 60. Two
      places where an unverified thing is recorded in the run folder and the
      activity log but never reaches the client report. Both are the original's
      behaviour too, so they are written down as open questions rather than
      changed:
      (1) untraced backlog items: `qa_traceability` writes MISSING lines into
      `07a-qa-traceability.md` and logs them, but `known_gaps` does not read
      07a, so a report can go out without mentioning that a story has no test.
      The original's `known_gaps` does not read 07a either,
      (2) a security audit that crashed: `security_audit` catches its own error
      and logs "الفحص الأمني اتخطى", and `11-security-audit.json` is simply
      absent - nothing tells the report that the audit did not run. Same in the
      original
- [x] checked and already fail-closed, no change needed: the static gate says
      "not installed - skipped (optional tool)" rather than clean; an
      unparseable review verdict is not an approval (tested in batch 59); a
      required check that crashes stops the run
- [x] `tests/test_gate_failures.py` (9): a run stopped by a required check is
      resumable - before batch 59 the row stayed "running" and a resume was
      refused, which the test now pins
- [x] counting note: 793 passed across the two slices (was 792)
- [x] the suite outgrew two slices - batch 61: the second slice reached 68s,
      close enough to the 120-second command limit to fail for the wrong reason.
      `run_tests.py` now splits into three slices (`--slices N` keeps the old
      behaviour), 244 + 240 + 313 tests in 29s + 42s + 50s. The three must be
      run as three separate commands here; the wrapper in one command exceeds
      the limit
- [x] `tests/test_pages_smoke.py` (4): every page renders on an empty database,
      every page renders with half-filled rows (the original's M158 bug - null
      idea, timestamps, token counts), a run page renders for a half-filled run,
      and an unknown run is 404 rather than 500. Probed first, then kept
- [x] probed and found sound, no change: the schedule tick (a one-shot disables
      itself, a recurring one moves forward, both inside one transaction), the
      digest's date window (epoch arithmetic, so timezone-independent), and
      every page under odd data
- [x] counting note: 797 passed across the three slices (was 793)

## Ideas Mohamed sent in, not yet picked

- 14 Dec: a Facebook reel (7lol.online) listing ten trending GitHub projects
  that give a coding assistant a team - a designer, a video editor, a 3D
  artist, a researcher of the last 30 days, a project manager that asks and
  plans before delivering, a reviewer that annotates a plan line by line, an
  accountant for subscriptions, "hands" that drive desktop programs, a Slack
  supervisor, and a mobile dashboard for the whole thing. He said "add this to
  the agency". Wukala already runs the same shape: researcher, product owner,
  sprint, architect, dev, reviewer (with verification and voting), QA,
  delivery, reporter, a memory card, a digest, approved-change suggestions and
  an Arabic dashboard. What it does NOT have, in the order I would build it if
  he picks one:
  1. cost accounting next to the token counts (the video's "accountant")
  2. a Slack supervisor (the webhook exists; Slack needs his app credentials)
  3. a line-by-line annotation view for a plan, not just code findings
  Out of scope for a code agency: the video editor and the 3D artist. "Hands"
  that drive desktop programs already exist here as host test execution,
  behind two explicit opt-ins, and stay off by default.

## What is still not ported - the countable end

Asked for so parity has an end rather than a moving target. Counted against the
original at `~/wukala` (branch master, 645 tests).

Modules in `wukala/` with no counterpart here (0 of 31 as of batch 38):
- nothing. `notify.py` - webhook notifications when a run reaches a final state
  - was the last one and is ported. Everything else has a counterpart:
  a11y, audit, bench, cleanup, cli, codemap, config, digest, direct, initwiz,
  llm, market, ops, parse, pipeline, remote, roles, runmem, scholar, search,
  setupenv, smoke, speed, stacks, staticgate, validate, verifq, web and state
  all have one (state became the Run/Stage rows).

CLI words still in the dispatcher's NOT_YET table (0 as of batch 40):
- nothing. `search` and `digest` are real commands now, and `roles` and
  `remote-enable` forward to the commands that do their work.

Original test files with no counterpart (0 as of batch 48):
- `test_pipeline.py` (37) is ported as of batch 48 as
  `tests/test_pipeline_parity.py` (21 tests); its other 16 names already
  existed in `test_delivery_gates.py`. `test_web.py` (19) is ported as of batch 46:
  `tests/test_web_parity.py` keeps its URLs and payload shapes, with three
  translations marked in the file - no SPA bundle to fetch, the config API is
  read-only except the webhook, and the rows (not state.json) are the truth.
  That batch also added what the original had and this build did not:
  `POST /api/runs/<id>/resume` and `POST /api/runs/<id>/delete`, plus the
  delete button on the run page.
  `test_testrunner.py` is done as of batch 45, and its runner is now a real
  feature rather than a skip.
  `test_pipeline.py` is the soft one: 16 of its 37 test names appear verbatim
  in the engine and gate tests, and the rest are behaviour its own gates cover,
  so it needs a pass rather than a port.
  Covered elsewhere, not missing: `test_doctor.py`'s two `/api/doctor`
  assertions live in `test_api_doctor.py` (same payload keys, same schedule
  count).
  Out of scope on purpose: `test_dj_runsdb.py` (58), `test_django_company.py`
  (5), `test_django_insights.py` (4), `test_django_runs.py` (8) and
  `test_django_skeleton.py` (3) test the old repo's own experimental Django
  app, which this project replaces rather than ports.

Features rather than tests:
- page-level parity is not itemised because the original UI is one bundled
  React app (`wukala/static/app.js`) with no separate routes; the artifacts
  behind its screens - memory card, market/competitors, digest - are ported.

So: 0 modules, 0 terminal commands, 0 original test files and 0 half-ported
features stand between here and parity. What is left is not a missing piece of
the rebuild but the real-model path, which is unproven until the NVIDIA key
comes back.

### Batch 62 - any OpenAI-compatible local server, not just Ollama

Mohamed sent a second reel (a page promoting Magnitude, `magnitudedev/magnitude`,
Apache-2.0: a local inference engine that spreads a model across GPU, RAM and
SSD and whose docs say anything else works through the OpenAI-compatible API)
and said "ركب ده علي الوكاله". What was actually missing was not a new engine:
the pipeline already talks `/v1/chat/completions`. Two things assumed Ollama.

- [x] `wk_core/initwiz.py`: `probe_openai` reads `/v1/models` (tolerant of a
      non-list `data`, of rows without an `id`, and of a non-JSON body), and
      `run_init` tries it after Ollama instead of stopping at "run ollama serve".
      The failure message now names both cases.
- [x] the load-bearing part: a loopback `base_url` means the direct GGUF
      backend, so a config written for a non-Ollama server would never have
      reached it. `build_config`/`write_config` take a `backend`, and the
      wizard writes `endpoint.backend: "openai"` only when the server is not
      Ollama. An Ollama config keeps its exact old shape (asserted).
- [x] `tests/test_any_openai_server.py` (7): the probe's URL and parsing, junk
      answers, the fallback, Ollama still preferred, nothing listening still a
      clear failure, the written config reaching the server (`wants_direct` is
      false and `make_client` builds the HTTP client), and the unchanged
      Ollama shape. All 6 new-behaviour tests fail on the pre-change file
      (stash flip) and pass after.
- [x] README: a section on pointing the agency at Magnitude / LM Studio / vLLM
      / llama.cpp's server, why `endpoint.backend` matters there, and what
      `doctor` can and cannot read on a non-Ollama server.

Recorded, not built: the two reels. The first (`7lol.online`, ten AI-team
projects) is a content idea with no grounded capability attached; the second
(Magnitude) is the offline/GPU story the direct backend already covers. Both
are Mohamed's call, not an inference to act on.

### Batch 63 - fresh-context design review (04d), from the third reel

Third reel from Mohamed (Aerotix page, "الـ AI مش هيكتب كود غلط تاني"), asking
to add it to the agency. Identified outside the reel: it promotes two open
projects used together - **EGM / Elephant-Goldfish** (`google/elephant-goldfish-model`,
egm.dev: an Elephant drafts the spec with full project context, then Goldfish
reviewers read the *document only* in fresh zero-context sessions and report
gaps before any code) and **Superpowers** (`obra/superpowers`: brainstorm,
spec, plan with exact paths and verification steps, subagent-driven build,
red/green TDD, code review, finish branch).

What the agency already had: design before code (design stage), two
architects debating the design (04a), requirement traceability in the design
(04c), perceived-spec alignment at build (04c), review rounds with sampled
verdicts, TDD/QA gates. What it did not have is EGM's actual mechanism: a
reviewer with **no** drafting context. Both debating architects hold the
brief, so a gap they filled from memory never becomes text.

- [x] `wk_runs/gates/design_review.py`: one call on the finished design (after
      the traceability revision), a system prompt that states it has no other
      context, and a user message containing the design text and nothing
      else - no brief, no backlog, no debate, no earlier turns. Asks for
      numbered findings (severity, the place, the question the document must
      answer), capped at 12, `NO FINDINGS` when it is clear enough to build
      from. Designs over 12,000 characters are reviewed truncated and the
      artifact says so.
- [x] recorded as `04d-design-review.md` with the model used, the design size
      and the finding count; activity line either way. Advisory: it never
      blocks a run, and a crash is skipped through the existing advisory path
      (not added to `REQUIRED_CHECK_MODULES`).
- [x] `pipeline.design_review` (default true) in the config defaults and in
      the config comments; `smoke --fast` style opt-out available.
- [x] `tests/test_design_review.py` (7): the artifact and its count, the
      isolation property (exactly two messages, and the backlog, the debate
      and the brief text are absent), NO FINDINGS as a clean review, the flag
      off, truncation, an empty design costing nothing, other stages
      untouched. The three engine-level tests fail when the gate is
      unregistered (stash flip) and pass with it.

Not built, on purpose: EGM's resolve step, where findings are fed back into
the design and each one is fixed, contested or escalated before the build.
Wukala runs without a human in the middle, so the findings are recorded for
the person reading the deliverable instead of silently rewriting the design.
Superpowers' plan-with-exact-paths step is already covered by the lead dev's
JSON file plan plus the traceability gate; its worktree/branch-per-task flow
has no equivalent and is not wanted in a single-run tool.

Idea record (all three reels, still Mohamed's call, nothing inferred from
them): 1) `7lol.online`, ten AI-team projects; 2) Magnitude, offline GPU/RAM/
SSD local models (batch 62 made any OpenAI-compatible server work); 3) this
one, EGM + Superpowers (batch 63 built the part that was genuinely missing).

### Batch 64 - the five data-display rules, from the dashboard reel

Fourth reel (Hamza Jilani, UI/UX), sent with "ضيف ده" and, when asked where,
"الاتنين" - so it goes into wukala as well as warsha. The caption is the
content: five things that break a dashboard once real data arrives, not styling
taste.

1. a long name clipped mid-word ("عبدالرحمن بن عبدالعزيز…") - show first and
   family, full value on hover
2. 1,284,950.75 overflowing a card - abbreviate to millions, drop the decimals
3. sales falling while the badge is green - red for bad, green for good
4. 12/08 - August or December? - write the month's name
5. a first day of zeros and NaN% - say what the first step is

wukala already had the dashboard rules area and the UI gate (`07c-ui-rules.md`,
batch with the Dec 11 reel), so this extends both halves rather than adding a
new mechanism.

- [x] five rules in `wk_teams/rules` (area Dashboard), so design, build, review
      and QA prompts carry them: `ui.date_month_name`,
      `ui.empty_state_first_run`, `ui.kpi_abbreviate`, `ui.delta_colour`,
      `ui.names_not_clipped`.
- [x] five mechanical checks in `wk_runs/gates/ui_rules.py`, each on what the
      page will actually show: a numeric-only slash date with no month name
      near it; a literal NaN/Infinity/undefined% on the page (with `isNaN` and
      `Number.NaN` in code excluded); a thousands-separated two-decimal figure
      inside a metric element; a down arrow or negative delta within 200
      characters of a success/green style (checked on the markup, because the
      colour is a class, not visible text); an ellipsis rule or truncate class
      on a name element with no title attribute anywhere.
- [x] `tests/test_ui_data_rules.py` (12) and the Dashboard rule-set assertion
      in `tests/test_ui_rules.py` updated. The bad-page fixture still yields
      exactly the original six ids, so the new checks add no false positives on
      the existing page. Seven of the new tests fail with the checks stashed
      and pass with them.

Limit worth knowing: the name check only proves that a title attribute exists
somewhere on the page, not that it holds the full name, and the delta check
reads the 200 characters around the arrow, so a page that puts its colour far
from the figure slips through. Both are the reviewer's job; the gate catches
the common shape.

Idea record now four reels: 7lol.online (ten AI-team projects), Magnitude
(batch 62), EGM + Superpowers (batch 63), this dashboard one (batch 64).

### Batch 65 - the designer, the models screen, and a one-click start

His answer to the company reel was one word: "اعمل المصمم بس" - the designer
only - plus two questions that turn out to be the real delivery problem: how
he changes the models, and how he starts the thing. He does not use a terminal,
so both are clicks now.

**The designer (04e)**
- `wk_teams/roles.py` gains a tenth role, `designer` / المصمم, with an output
  contract of its own: screens, layout per screen, states (loading, empty,
  error, success, with the exact text), the component inventory, the type and
  spacing scale with real values, colour tokens with hex, and Arabic/RTL.
- `wk_runs/gates/ui_spec.py`: on the design stage the designer reads the
  technical design plus the Dashboard rules block and writes 04e-ui-spec.md,
  then one critic pass over that spec records numbered findings. Both calls
  use the normal fallback chain (designer role, reviewer role), so a small
  model that fails falls through like every other stage.
- Skipped when the build has no interface: no frontend stack and no UI words in
  the design. The word list is deliberately narrow - "Data & interfaces" in a
  CLI design must not count, which a test pins.
- The build hook hands the spec to the developer, so the interface is decided
  once instead of silently by the dev. The technical design (04-design.md) is
  untouched: a test asserts the spec text never appears in it, and parity still
  reports the core artifacts identical.
- Advisory: never blocks, and an unnumbered critique is recorded as
  "unnumbered answer", not as a clean review (same rule as 04d).
- `pipeline.ui_spec` (default true). `tests/test_ui_spec.py` (9).

**The models screen (`/app/models/`)**
- One row per role (including the new designer), a list of the models the
  server actually offers, the current model, a save button and a test button
  that sends one small prompt and reports the reply time.
- Superuser only, and the middleware now treats the path like `/app/doctor/`.
- Saving writes only `models` and `roles`, merged into the file's own JSON (not
  into load_config's defaults, which would have materialised every default into
  his file), atomically, and records a ConfigChange with who did it. The
  execution switches are unreachable from this page and a test proves a POST
  that names them changes nothing.
- `tests/test_models_page.py` (10).

**`wukala.bat` - double-click start**
- Finds `py -3` or `python`, says so and opens the download page when neither
  exists, creates `.venv` on first run, installs Django from requirements.txt,
  opens the browser, and runs `manage.py wukala_serve` with stdin from `nul` so
  the first-user step never asks a question: it creates `admin` and prints a
  one-time password into the window instead.
- The launcher sits at the top of the download, not inside `wukala_django/`: it
  steps into that folder itself, so after unzipping the ZIP he double-clicks
  one file in the folder he lands in.
- `.venv/` added to .gitignore.
- Verified here as far as a Linux box allows: the exact command it ends with
  (`manage.py wukala_serve < /dev/null`) migrates, starts, and serves the login
  page on the port. The batch file itself is unrun - no Windows in this
  sandbox - so its quoting and the `chcp 65001` Arabic output are the parts to
  watch on his machine.

README: a Windows section and a models-screen section, both click-only.
