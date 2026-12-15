# Hindsight Phase 0 plan

Scope: harness fingerprinting plus a PR outcome report, per [PROPOSAL.md](PROPOSAL.md). Every method below is either a published standard or an API behaviour checked against its source on 2026-12-15. Where the proposal and a source disagree, the source wins and the change is listed under "Changes from the proposal".

## Verified facts the design rests on

| Question | Answer | Source |
| --- | --- | --- |
| Can a Claude Code hook set a Git AI `custom_attributes` value per session? | **No.** Git AI reads `custom_attributes` from its config file plus the `GIT_AI_CUSTOM_ATTRIBUTES` env var, and its post-commit step copies that one map onto every session in the commit. A per-session harness ID cannot be expressed. | git-ai `src/config.rs` `build_custom_attributes`, `src/authorship/post_commit.rs` lines 433-444; standard v3.0.0 §1.2 ("from configuration") |
| Which hook event is "session start"? | `SessionStart`, matchers `startup`, `resume`, `clear`, `compact`, `fork`. Input carries `session_id`, `cwd`, `source`, and an optional `model`. | code.claude.com/docs/en/hooks#sessionstart |
| How does a hook get the project directory? | `CLAUDE_PROJECT_DIR` env var (directory the session started in). `cwd` in the JSON input is the current directory. | hooks#reference-scripts-by-path |
| How does a git hook learn a commit came from a Claude session? | A SessionStart hook writes `export` lines to `CLAUDE_ENV_FILE`; every Bash command Claude runs later, including `git commit`, inherits them. | hooks#persist-environment-variables |
| Model changes mid-session | `PostModelSwitch` fires after `/model` or a fallback, but needs Claude Code 2.1.251+. On 2.1.224 `claude plugin validate` rejects it, so Phase 0 records the model at session start only. | hooks#postmodelswitch; local validate |
| What files shape the agent? | CLAUDE.md, `.claude/CLAUDE.md`, CLAUDE.local.md, AGENTS.md, `.claude/rules/**`, skills, commands, subagents, output styles, at project and user scope, plus managed CLAUDE.md. | code.claude.com/docs/en/memory (audit scope, load order) |
| Enabled plugins and their versions | `claude plugin list --json` returns `id`, `version`, `scope`, `enabled`, `installPath`. Works on 2.1.224 but is **not in the CLI reference page**, so it is treated as unstable. | local run; docs/en/cli-reference (absent) |
| Plugin layout | `.claude-plugin/plugin.json`, `hooks/hooks.json` (wrapped in a top-level `"hooks"` key), `skills/` at plugin root. | docs/en/plugins/manifest-reference |
| Git notes survive rebase or push? | Not by default. `notes.rewriteRef` has no default, notes refs are not pushed or fetched unless configured, and a GitHub squash merge creates a new commit with no note. | git-scm.com/docs/git-notes, CONFIGURATION |
| Trailers | `git interpret-trailers` parses `Key: value` lines in the last paragraph; they travel with the commit through push, rebase and amend. | git 2.50.1, local check |
| Review "changes requested" | Review `state` enum: `PENDING`, `COMMENTED`, `APPROVED`, `CHANGES_REQUESTED`, `DISMISSED`. | GitHub GraphQL schema `PullRequestReviewState` (introspected) |
| PR commit list limit | 250 commits per PR on the pulls endpoint. | docs.github.com/en/rest/pulls/pulls |
| Revert detection | `git revert` writes `This reverts commit <full sha>.` in the body. | git 2.50.1, local check |

## Hashing rules

All hashes are SHA-256 over raw file bytes, no newline or encoding normalisation, so any `sha256sum` reproduces them.

- **Component hash** uses Go's `dirhash.Hash1` algorithm (golang.org/x/mod/sumdb/dirhash): one line per file, `<sha256 hex>  <relative path>\n`, sorted by byte order, then SHA-256 of the summary, printed as `h1:<base64>`. Equivalent to `sha256sum $(find . -type f | sort) | sha256sum`. A single file is a one-line directory.
- **Harness ID** is the same Hash1 summary computed over components instead of files (`<component hash>  <component name>\n`), shown as `h_` plus the first 12 hex chars. This needs no JSON canonicalisation, so RFC 8785 is not required.
- Files are read from the working tree, since that is what the agent loaded. Paths containing a newline raise an error (Hash1 forbids them).

## Manifest

| Component name | Files | Stored as |
| --- | --- | --- |
| `project:CLAUDE.md:<path>` | every CLAUDE.md and `.claude/CLAUDE.md` in the repo | Hash1 per file |
| `project:AGENTS.md:<path>` | every AGENTS.md | Hash1 per file |
| `project:rules` | `.claude/rules/**` | Hash1 |
| `project:skill:<name>` | `.claude/skills/<name>/**` | Hash1 per skill |
| `project:agent:<name>` | `.claude/agents/<name>.md` | Hash1 per file |
| `project:commands`, `project:output-styles` | `.claude/commands/**`, `.claude/output-styles/**` | Hash1 each |
| `project:settings` | `.claude/settings.json`, `.mcp.json` | Hash1 |
| `plugin:<id>` | the enabled plugin's `installPath` | Hash1 of the folder (content, not the version string) |
| `personal` | `~/.claude/CLAUDE.md`, `~/.claude/rules`, `~/.claude/skills`, `~/.claude/agents`, `~/.claude/commands`, `~/.claude/output-styles`, `CLAUDE.local.md` (root and beside each CLAUDE.md or AGENTS.md), `.claude/settings.local.json` | **one** Hash1, nothing else recorded |

Model ID and Claude Code version are recorded beside the harness ID but are **not part of it**. The report groups by harness ID and splits a group when the model changes, so a model upgrade is never read as a harness change.

## Capture flow

State lives in `$XDG_STATE_HOME/hindsight` (`~/.local/state/hindsight` by the XDG Base Directory spec), not `CLAUDE_PLUGIN_DATA`, which Claude Code deletes on uninstall.

1. `SessionStart` hook runs `hindsight stamp session`: computes the manifest, writes it to `manifests/<harness_id>.json`, writes harness ID, model and Claude Code version to `sessions/<session_id>.json`, and appends `export HINDSIGHT_SESSION=<session_id>` to `CLAUDE_ENV_FILE`.
2. Git `prepare-commit-msg` hook runs `hindsight stamp commit`. With no `HINDSIGHT_SESSION` it exits 0 and writes nothing (a human commit). Otherwise it recomputes the harness ID; if it differs from the session start, the commit is marked mixed.
3. It appends the trailer with `git interpret-trailers --in-place --trailer "Harness-Id: …"`.

`hindsight install` writes the git hook into `git rev-parse --git-path hooks`. It raises if a `prepare-commit-msg` hook already exists rather than overwrite it.

## Report

`hindsight report --since <date>` reads PRs with one paged GraphQL query through `gh api graphql` (search API, so at most 1000 PRs per run) and joins them to harness IDs through each PR's commits. A PR whose commits carry two harness IDs is "mixed" and excluded.

| Metric | Definition |
| --- | --- |
| Outcome | `MERGED`, `CLOSED` unmerged, or abandoned (open, no update for 14 days at report time) |
| Review rounds | count of reviews with state `CHANGES_REQUESTED` |
| Review comments per 100 lines | review comment count × 100 / (additions + deletions) |
| Time to merge | `mergedAt − createdAt`, merged PRs only |
| CI failures before merge | PR commits whose `statusCheckRollup.state` is `FAILURE` or `ERROR` |
| Revert within 14 days | a later commit on the base branch whose body contains `This reverts commit <sha>` for a commit of this PR |

Comparison: each harness version only against the one before it. Every row shows n, PR size median, and the feature/fix/chore split (from conventional-commit prefix of the PR title, else "unknown"). Under 20 PRs prints "not enough data". Statistics per D2.

Output: Markdown and a single static HTML file per run. Never per person: author fields are not requested from the API.

## Changes from the proposal

- Git AI `custom_attributes` is dropped as a storage option; the source shows it is static config.
- The manifest adds AGENTS.md, `.claude/rules`, `.claude/commands`, `.mcp.json` and `CLAUDE.local.md`, which the Claude Code memory docs list as instruction sources and the proposal missed.
- Plugins are hashed by content, since `version` is often a git SHA prefix and the list command is undocumented.
- The proposal's "follow-up fix on the same files within 14 days" has no standard definition; Phase 0 measures reverts only (D3).

## Decisions

- **D1 storage**: commit trailer `Harness-Id: h_…`, written by `prepare-commit-msg`. It survives push, rebase and squash-merge text, and the report reads it from the GitHub API without a local clone. The full manifest stays in the local state directory. Rejected: a note under `refs/notes/harness`, which needs push, fetch and rewrite config on every machine and is lost on GitHub squash merge. A mixed commit carries `Harness-Id: mixed h_start h_now`.
- **D2 statistics**: Wilson 95% score interval on rates, median and IQR on durations and counts, standard library only. Rejected: Fisher exact and Mann-Whitney U, which add scipy and invite over-reading at n≈20.
- **D3 quality after merge**: reverts only. Rejected: the same-files heuristic, which counts routine later edits as fixes.

## Not verified

- The message GitHub's web "Revert" button writes (believed `Reverts owner/repo#N`); to be checked against a real revert PR before the parser relies on it.
- `claude --version` being on `PATH` inside a hook; if absent, the version field is left empty and the report shows "unknown".
