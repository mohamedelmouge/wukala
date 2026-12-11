# Vendored front-end skills

The files in this directory are copied **verbatim** from the upstream
projects below. They are not edited here: an upstream change is pulled by
copying the new file and updating `SOURCES.json` (repo, commit, path, license,
bytes, sha256). `wukala rules --vendored` prints the list and fails if any file
no longer matches its recorded checksum.

| tool | upstream | license | what is copied |
|---|---|---|---|
| impeccable | https://github.com/pbakaus/impeccable | Apache-2.0 | `.claude/skills/impeccable/SKILL.md`, `reference/craft-floor.md`, `reference/critique-rubric.md` |
| hallmark | https://github.com/Nutlope/hallmark | MIT | `skills/hallmark/SKILL.md`, `references/gates.md` |
| ui-ux-pro-max | https://github.com/nextlevelbuilder/ui-ux-pro-max-skill | MIT | `.claude/skills/design/SKILL.md`, `.claude/skills/ui-styling/SKILL.md` |
| marketingskills | https://github.com/coreyhaines31/marketingskills | MIT | `skills/copywriting/SKILL.md`, `skills/cro/SKILL.md` |
| stitch-skills | https://github.com/google-labs-code/stitch-skills | Apache-2.0 | `plugins/stitch-design/skills/code-to-design/SKILL.md`, `plugins/stitch-build/skills/react-vite-dashboard/SKILL.md` |
| transitions.dev | https://github.com/Jakubantalik/transitions.dev | custom (see `transitions.dev/LICENSE`) | `skills/transitions-dev/SKILL.md`, `skills/transitions-polish/SKILL.md` |
| design-extract | https://github.com/Manavarya09/design-extract | MIT | `commands/extract.md`, `commands/grade.md`, `commands/verify.md` |

Each project's own LICENSE file sits next to its files.

## What is NOT copied, and why

- **free-for-dev** (https://github.com/ripienaar/free-for-dev): the repository
  has no license file, so nothing is copied. It is linked in
  `wukala/rules/vendored.py:TOOLS` and nothing else.
- **galaxy** (https://github.com/uiverse-io/galaxy, MIT): over 3000 UI elements.
  MIT allows copying, but thousands of files are a reference to browse, not
  prompt text. Linked only.
- **agent-browser** (https://github.com/vercel-labs/agent-browser, Apache-2.0):
  a Rust CLI, not a rule pack. Linked only.
- The full skill packs of the projects above: only the entry files (and the
  floor/gates files) are copied, because a prompt cannot hold a whole pack. The
  pinned commit in `SOURCES.json` means any other file can be pulled later
  from the exact version these came from.

## Refreshing

```bash
# 1. list the new commit for a repo
git ls-remote https://github.com/pbakaus/impeccable HEAD

# 2. copy the file from that commit, without cloning the whole repo
git clone --depth 1 --filter=blob:none --no-checkout https://github.com/pbakaus/impeccable /tmp/impeccable
git -C /tmp/impeccable cat-file blob HEAD:.claude/skills/impeccable/SKILL.md \
  > wukala/rules/vendor/impeccable/.claude/skills/impeccable/SKILL.md

# 3. update the commit, bytes and sha256 for that entry in SOURCES.json,
#    and the commit in wukala/rules/vendored.py

# 4. prove it
python3 -m wukala rules --vendored
python3 -m pytest tests/test_frontend_rules.py -q
```

## How much of it reaches a model

Only the skills whose area matches the parts of the idea, and only at the
stages listed for each skill (`design`, `build`, `review`). One stage carries at
most `rules.vendor_budget` characters (default 6000) of vendored text; a file
over the budget is cut with a visible marker naming how much was loaded, the
total size and the upstream URL. `"rules": {"vendor_budget": 0}` turns the
vendored text off and leaves the URLs.
