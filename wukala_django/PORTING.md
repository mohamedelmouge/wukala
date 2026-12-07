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
  `wukala_serve`, `parity`.
- `wk_runs/admin.py` - readable admin for runs, stages, artifacts, events.
- `wk_web/` - login (throttled), access middleware (staff-only, per-run
  ownership, 404 for someone else's run), Arabic RTL templates, admin.
- `wk_runs/gates/report_gaps.py` - the report's "known gaps" section
  (deterministic, zero model calls).

## Tests

`python3 -m pytest tests -q` -> 58 passed, 1 xfailed.
No pytest-django dependency: `tests/conftest.py` configures Django, migrates
a temp sqlite once, and gives a `db` fixture that wipes the wukala tables.

Ported with the same assertions: `test_config.py`, `test_llm.py`,
`test_parse.py`, and the detection/tag/fallback/failure parts of
`test_stacks.py`.

New: `test_engine.py` (a real run end to end, cancel, review loop,
validation retry, resume, ownership), `test_auth.py` (login required,
401/403/404 rules, lockout, logout), `test_parity.py`.

## The parity harness

    python3 manage.py parity "فكرة العميل" [--keep]

Runs the original engine (imported from the repo root, unmodified) and the
Django engine on the same idea with the mock model in temp folders, then
compares stage states and artifact files. Exit code 0 only when every core
artifact exists in both with identical content. Today it exits 1 and says
exactly what differs - that is the honest state of the port.

## Still missing (the todo list, in rough order)

Gates (each one is a file the original engine writes that this one does not
yet):

- [ ] design debate (`04a-design-debate.md`)
- [ ] business canvas / investor view (`01a`, `01c`)
- [ ] research sources note + live literature/web search (`scholar`, `market`)
- [ ] memory: cards, retrieval, `buildmem` (`09-memory-card.md`)
- [ ] code map, task decomposition, self-refine, file expansion (`05b`, `05d`, `05e`, `05b`)
- [ ] static gate + draft gate (`07b`)
- [ ] security checklist / steering / security audit (`05k`, `05o`, `11-*`)
- [ ] dependency check, traceability, targeted verification, stub check (`05i`, ...)
- [ ] QA: verdict normalization, test depth, test presence, metamorphic
- [ ] review: chain-of-verification, verdict votes (`06a`, `06b`)
- [ ] product fit, docstring audit, a11y audit, README link check (`05p`, `08a`, `08b`, `08c`)
- [ ] report grounding (`09a`)
- [ ] suggestions / follow-up runs
- [ ] test execution: docker + host (with the pinned flags and the double opt-in)
- [ ] parallel dev team (`dev_count`), candidate competition, role rosters
- [ ] resume/state details: `10-live.json` parity, stage timing parity

Subsystems:

- [ ] `audit` (M161) as a management command + its tests
- [ ] `bench`, `smoke`, `doctor` as management commands
- [ ] rules maps (`wukala/rules/`) as a wk_teams module
- [ ] ops: ideas inbox, clients, queue, schedules, pins, archives, search,
      stats, digest, export, cleanup, memory page, competitors
- [ ] the JSON API (`/api/...`) with the same shapes as before
- [ ] client reports/digest exports
- [ ] `python3 -m wukala ...` as a thin entry point onto the management
      commands, so the commands he runs today keep working
- [ ] the original 645 tests: ported file by file, with a written reason for
      any that cannot be ported
