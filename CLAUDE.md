# Harnessprint

Stamps each Claude Code session with a harness ID, carries it onto commits as trailers, and reports PR outcomes per harness version. This repo is also the Claude Code plugin that installs the hooks.

- [docs/PROPOSAL.md](docs/PROPOSAL.md): why it exists and the phase gates. Build Phase 0 only.
- [docs/PLAN.md](docs/PLAN.md): every external fact the code relies on, with its source, plus decisions D1 to D10 and the alternatives they beat. Read it before touching hooks, hashing, trailers or GitHub queries.

## Gate

`make check` runs ruff, `mypy --strict`, pytest and `claude plugin validate .`. Run `make hooks` once per clone to turn on `githooks/`.

After changing `stats.py`, or the grouping, metrics or comparisons in `report.py`, run `make bench` (about 90 s) and include the regenerated [docs/BENCHMARK.md](docs/BENCHMARK.md) in the diff. It fails when a row's false alarm rate passes 7%.

## Verify, then record

A Claude Code hook event or field, a plugin manifest key, a Git AI behaviour or a GitHub API field gets checked against its source and added to the PLAN.md facts table before code depends on it. The installed Claude Code is 2.1.224; `claude plugin validate .` rejects hook events newer than that, as it did `PostModelSwitch`.

## Contracts

Each of these is read back from commits that already exist, so a change makes old and new data stop matching. Treat a change as a versioned decision in PLAN.md:

- The Hash1 algorithm, the component names in `collect_manifest`, and `SHARED_PREFIXES`, which decides what the ID covers. Any change alters every harness ID.
- The trailer keys `Harness-Id`, `Harness-Arm`, `Harness-Model`, `Harness-Claude-Code` and the `mixed <start> <now>` form.
- `.claude/harnessprint/experiment.json` and the arm assignment order in `choose_arm` (session, branch, salted hash); changing either reassigns running experiments.
- `HARNESSPRINT_SESSION`, which the installed git hooks test for.

## Guardrails

- Personal files (`~/.claude/**`, `CLAUDE.local.md`, `settings.local.json`) contribute one combined hash. Their names and contents stay on the machine.
- The report works per harness version. Queries leave out author fields, so no output can rank a person.
- Data leaves the machine only through `gh`, as GitHub queries. Harnessprint makes no model API calls.
- `harnessprint collect` binds to 127.0.0.1 and stores per-session sums only; `user.*`, `organization.id` and every other attribute are dropped before anything is written.

## Tests

Tests run offline. GitHub data comes from `tests/fixtures/gh_*.json`, recorded from pallets/click with author trailers stripped; re-record with `report.gh_graphql_pages` and strip again. `tests/fixtures/otlp_metrics.jsonl` holds real Claude Code exports with identity attributes removed; strip `user.*`, `organization.id` and `terminal.type` from any new recording. `tests/test_stamp.py` puts a stand-in `claude` on `PATH`, because the real binary reads the developer's own plugins.
