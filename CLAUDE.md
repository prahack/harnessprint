# Hindsight

Stamps each Claude Code session with a harness ID, carries it onto commits as trailers, and reports PR outcomes per harness version. This repo is also the Claude Code plugin that installs the hooks.

- [docs/PROPOSAL.md](docs/PROPOSAL.md): why it exists and the phase gates. Build Phase 0 only.
- [docs/PLAN.md](docs/PLAN.md): every external fact the code relies on, with its source, plus decisions D1 to D3 and the alternatives they beat. Read it before touching hooks, hashing, trailers or GitHub queries.

## Gate

`make check` runs ruff, `mypy --strict`, pytest and `claude plugin validate .`. Run `make hooks` once per clone to turn on `githooks/`.

## Verify, then record

A Claude Code hook event or field, a plugin manifest key, a Git AI behaviour or a GitHub API field gets checked against its source and added to the PLAN.md facts table before code depends on it. The installed Claude Code is 2.1.224; `claude plugin validate .` rejects hook events newer than that, as it did `PostModelSwitch`.

## Contracts

Each of these is read back from commits that already exist, so a change makes old and new data stop matching. Treat a change as a versioned decision in PLAN.md:

- The Hash1 algorithm and the component names in `collect_manifest`. Either change alters every harness ID.
- The trailer keys `Harness-Id`, `Harness-Model`, `Harness-Claude-Code` and the `mixed <start> <now>` form.
- `HINDSIGHT_SESSION`, which the installed git hooks test for.

## Guardrails

- Personal files (`~/.claude/**`, `CLAUDE.local.md`, `settings.local.json`) contribute one combined hash. Their names and contents stay on the machine.
- The report works per harness version. Queries leave out author fields, so no output can rank a person.
- Data leaves the machine only through `gh`, as GitHub queries. Hindsight makes no model API calls.

## Tests

Tests run offline. GitHub data comes from `tests/fixtures/gh_*.json`, recorded from pallets/click with author trailers stripped. Re-record them with `report.gh_graphql_pages` and strip again. `tests/test_stamp.py` puts a stand-in `claude` on `PATH`, because the real binary reads the developer's own plugins.
