# Harnessprint Phase 0 plan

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
| Claude Code telemetry | With `CLAUDE_CODE_ENABLE_TELEMETRY=1` Claude Code exports `claude_code.cost.usage`, `token.usage`, `active_time.total`, `commit.count`, `lines_of_code.count` and `code_edit_tool.decision` (`decision` = `accept`/`reject`), each tagged with `session.id`. It also attaches `user.email` and account IDs. Default temporality is delta; `OTEL_EXPORTER_OTLP_METRICS_PROTOCOL=http/json` is supported. | code.claude.com/docs/en/monitoring-usage |
| OTLP/HTTP JSON | Port 4318, path `/v1/metrics`, body `ExportMetricsServiceRequest`; lowerCamelCase keys, int64 as decimal strings, enums as integers (`aggregationTemporality` 1 = delta); receivers ignore unknown fields; success is HTTP 200. | opentelemetry-proto docs/specification.md |
| Injecting text per session | A SessionStart hook's `hookSpecificOutput.additionalContext` lands at the start of the conversation; plain stdout is also added to context. SessionStart reruns on resume. | hooks#add-context-for-claude |
| Local install | A directory with `.claude-plugin/marketplace.json` (`name`, `owner`, `plugins[{name, source}]`) is added with `claude plugin marketplace add <dir>`. The docs say a relative-path plugin is read from that directory; **on 2.1.224 `claude plugin install` copied the whole directory, `.venv` included, to `~/.claude/plugins/cache/harnessprint/harnessprint/<version>`**, so edits need a reinstall. The code follows the observed behaviour. | code.claude.com/docs/en/plugin-marketplaces; local install 2026-12-15 |
| Hook and telemetry session IDs | `claude` is on `PATH` inside the hook (the version trailer was written). The SessionStart `session_id` equals the `session.id` on every exported metric, and exports arrive with temporality 1 (delta). In `-p` mode SessionStart carried no `model`. | live headless sessions on 2.1.224, 2026-12-15 |
| Reading a branch's arm | `git log --format=%(trailers:key=<key>,valueonly)` prints only that trailer's values. `git remote set-head origin --auto` sets `refs/remotes/origin/HEAD`, the remote's default branch. | `git help log`, `git help remote`, git 2.50.1 |
| Arm text reaches Claude | In live sessions the treatment arm answered with the fact its arm file stated; three control sessions said they were not told. | live headless sessions, 2026-12-15 |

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
| `plugin:<scope>:<id>` | the enabled plugin's `installPath` (`project` scope is shared, others personal) | Hash1 of the folder (content, not the version string) |
| `experiment:<name>:<arm>` | the assigned arm's Markdown file, or nothing for a `null` arm | Hash1 |
| `personal` | `~/.claude/CLAUDE.md`, `~/.claude/rules`, `~/.claude/skills`, `~/.claude/agents`, `~/.claude/commands`, `~/.claude/output-styles`, `CLAUDE.local.md` (root and beside each CLAUDE.md or AGENTS.md), `.claude/settings.local.json` | **one** Hash1, nothing else recorded |

Model ID and Claude Code version are recorded beside the harness ID but are **not part of it**. The report groups by harness ID and splits a group when the model changes, so a model upgrade is never read as a harness change.

## Capture flow

State lives in `$XDG_STATE_HOME/harnessprint` (`~/.local/state/harnessprint` by the XDG Base Directory spec), not `CLAUDE_PLUGIN_DATA`, which Claude Code deletes on uninstall.

1. `SessionStart` hook runs `harnessprint stamp session`: computes the manifest, writes it to `manifests/<harness_id>.json`, writes harness ID, model and Claude Code version to `sessions/<session_id>.json`, and appends `export HARNESSPRINT_SESSION=<session_id>` to `CLAUDE_ENV_FILE`.
2. Git `prepare-commit-msg` hook runs `harnessprint stamp commit`. With no `HARNESSPRINT_SESSION` it exits 0 and writes nothing (a human commit). Otherwise it recomputes the harness ID; if it differs from the session start, the commit is marked mixed.
3. It appends the trailer with `git interpret-trailers --in-place --trailer "Harness-Id: …"`.

`harnessprint install` writes the git hook into `git rev-parse --git-path hooks`. It raises if a `prepare-commit-msg` hook already exists rather than overwrite it.

## Report

`harnessprint report --since <date>` reads PRs with one paged GraphQL query through `gh api graphql` (search API, so at most 1000 PRs per run) and joins them to harness IDs through each PR's commits. A PR whose commits carry two harness IDs is "mixed" and excluded.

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

## Evaluation methods (v0.2)

Research on 2026-12-15 against primary sources; each choice names what it beat.

| Method | Source | Use here |
| --- | --- | --- |
| Concurrent randomized arms | METR RCT ([2025](https://metr.org/blog/2025-07-10-early-2025-ai-experienced-os-dev-study/), [2026 update](https://metr.org/blog/2026-02-24-uplift-update/)); Kohavi, Tang and Xu, *Trustworthy Online Controlled Experiments*, ch. 14 | Branches get an arm from their first stamped session, which is assigned by hashing; removes the time confounding of before/after |
| Deterministic salted hash assignment | Kohavi et al.; [Assign Experiment Variants at Scale, 2022](https://arxiv.org/abs/2212.08771) | `sha256("<experiment>:<session_id>") mod k` for a session with no arm of its own or on its branch (D5); experiments stay independent |
| Newcombe hybrid score interval | Newcombe 1998, *Statistics in Medicine* 17:873, method 10 | Difference of two rates; reproduces the published 56/70 vs 48/80 interval (0.0524, 0.3339) |
| Welch interval | Welch 1947, *Biometrika* 34:28 (unequal variances; normal quantile, since each group has 20 or more) | Difference of two means, unadjusted (D6) |
| Ratio of geometric means | Bland and Altman, [*BMJ* 312:1153 (1996)](https://doi.org/10.1136/bmj.312.7039.1153) | Welch interval on log lines and log hours, back-transformed to B / A (D6) |
| Session as unit of analysis | Kohavi et al. ch. 14 (analysis unit = randomization unit) | Edit rejection is averaged per session before comparing, so many edits in one session do not shrink the interval. Sessions that inherit a branch's arm are not independently assigned, so session intervals run somewhat narrow; PR rows are the main result of an experiment |
| Pre-named primary metric | Kohavi, Tang and Xu (multiple testing); `make bench` measured 24% to 28% of no-effect experiments with a chance separation in at least one of seven PR rows | `experiment.json` names one primary metric; other rows are exploratory (D9) |
| Telemetry over OTLP | OpenTelemetry OTLP spec; Claude Code monitoring docs | Session cost, tokens, active time and edit decisions, joined to the harness by `session.id` |

Deferred, each a `TODO` in this plan rather than code:

- TODO(quality-delta): per-PR change in cognitive complexity and static-analysis warnings, the outcome [the RAMP study (arXiv 2608.25241)](https://arxiv.org/abs/2608.25241) found to differ with committed AI configuration. Needs a per-language analyzer run on base and head.
- TODO(dora): change lead time, change fail rate and deployment rework rate per [dora.dev](https://dora.dev/guides/dora-metrics/), once a measured repo deploys through the GitHub Deployments API.
- TODO(durability): share of AI lines rewritten within 30 days, from Git AI's `overriden_lines`.
- TODO(model-switch): `PostModelSwitch` once Claude Code 2.1.251+ is the floor.

## Harness evaluation research (2026-12-18)

Checked against each paper's arXiv abstract; full texts not read. No accepted standard for benchmarking a coding-agent harness exists. The field has offline methods and disclosure proposals:

| Finding | Source | Effect here |
| --- | --- | --- |
| Paired with/without runs on the same tasks are the baseline design; curated skills raised pass rates from 33.9% to 50.5% across 18 model-harness pairs | [SkillsBench, arXiv 2602.12670](https://arxiv.org/abs/2602.12670) | Experiments already pair `control` with each arm |
| A length-matched irrelevant control separates content from prompt length; with it, skills lowered Pass@2 by 1.3% to 4.2% and raised token cost 72% to 394% | [WebDev-Skills-Bench, arXiv 2608.23067](https://arxiv.org/abs/2608.23067) | Placebo arm recipe in the README |
| Context files did not generally raise task success and raised inference cost over 20% | [Gloaguen et al., arXiv 2602.11988](https://arxiv.org/abs/2602.11988) | Success effects are small; cost is the likelier signal |
| Context strategy moved correctness by no more than 10 to 15 pp (equivalence test) | [Khatri, arXiv 2607.27250](https://arxiv.org/abs/2607.27250) | Same |
| AGENTS.md lowered median runtime 28.6% and output tokens 16.6% | [Lulla et al., arXiv 2601.20404](https://arxiv.org/abs/2601.20404) | Cost and active time compared as ratios (D6) |
| File size, position, architecture and conflicts had no detectable effect on instruction adherence over 1,650 sessions | [McMillan, arXiv 2605.10039](https://arxiv.org/abs/2605.10039) | Expect nulls on structural edits |
| One run is not a reliable measure of a configuration; about five repeated runs are needed to compare two | [Wiedmann et al., arXiv 2610.01618](https://arxiv.org/abs/2610.01618) | Applies to a later offline replay, not to PR data |
| A small budgeted task set tracks the full benchmark for repeated baseline-versus-candidate checks | [DeltaSelect, arXiv 2609.19607](https://arxiv.org/abs/2609.19607) | Candidate for the later offline phase |
| Online A/B tests take weeks, so teams use production-derived offline benchmarks | [REAP, arXiv 2604.01527](https://arxiv.org/abs/2604.01527) | The slow loop Harnessprint runs; the reason few others do |
| Harness disclosure: a Harness Card proposal and the ReproEvalCard checklist, neither widely adopted | [arXiv 2605.23950](https://arxiv.org/abs/2605.23950); [ACL 2026 short 22](https://aclanthology.org/2026.acl-short.22/) | The manifest already records the harness by content |
| Committed AI configuration correlates with half the rise in cognitive complexity after agent adoption; observational | [RAMP, arXiv 2608.25241](https://arxiv.org/abs/2608.25241) | TODO(quality-delta) |

**Research gap.** No randomized study found assigns harness variants inside working teams and measures PR outcomes; randomized field trials cover tool access (completion-era Copilot), and harness work is offline or observational. Harnessprint's Phase 0 is that missing design. This rests on searches, not a systematic review.

## Decisions (v0.2)

- **D4 shared harness ID**: `Harness-Id` hashes only shared components (`project:*`, `experiment:*`, project-scope plugins). The personal layer and user-scope plugins stay in the local manifest. Rejected: the full ID in the trailer, which differs per developer, so groups approach individuals and a public commit would carry a stable per-person pseudonym.
- **D5 experiments**: `.claude/harnessprint/experiment.json` names an experiment and its arms; each arm is a Markdown file injected as SessionStart `additionalContext`, or `null` for no injection; one arm must be `control`. Commits carry `Harness-Arm: <experiment>/<arm>`. A session takes the first of: the arm it already had (SessionStart reruns on resume and compaction), the arm on the oldest stamped commit in `origin/HEAD..HEAD`, the salted hash of its ID. A PR built over several sessions therefore stays in one arm. Rejected: hashing every session on its own, which excluded multi-session PRs as mixed and biased the report toward small PRs; hashing the branch name, which is often still `main` when the session starts. Rejected: swapping CLAUDE.md files per session, which races with Claude Code loading them and leaves the working tree dirty.
- **D6 comparisons**: each version against the one before it in the same arm and, for PRs, on the same model (both run side by side, so the previous version by date is often not a predecessor), and each arm against `control`, get a difference with a 95% interval: Newcombe for rates, unadjusted mean difference with a Welch normal interval for counts, and a ratio of geometric means for lines changed, hours to merge, session cost and active minutes. Lines changed has its own row, so an effect on PR size is visible. Both require 20 per group, else "not enough data". No p-values and no winner. Rejected: [CUPED](https://exp-platform.com/cuped/) adjustment by PR size, because CUPED needs a covariate from before the experiment, and a harness can change PR size, so adjusting can hide a real effect. Rejected: plain means for lines and hours, which `make bench` showed detect a halving under 45% of the time at 400 PRs per arm, because a few very large values dominate. Rejected: bootstrap intervals, which add run-to-run noise to a report people compare week to week.
- **D7 telemetry**: `harnessprint collect` is a local OTLP/HTTP JSON receiver that keeps per-session sums of the six metrics above and drops every identity attribute (`user.*`, `organization.id`, `host.*`). The report's session section is per machine. Rejected: running an OpenTelemetry Collector, a second program for one developer to operate.
- **D8 install**: the repo is its own local marketplace (`harnessprint@harnessprint`). Rejected: `--plugin-dir`, which lasts one session.
- **D9 primary metric**: `experiment.json` requires `primary`, one of `harness.PRIMARY_METRICS`, and the report tags that comparison row; the rest are exploratory. Session metrics as primary see only the machine running the report. Rejected: a multiplicity correction such as Bonferroni over every row, which widens the one interval the team cares about to protect rows it does not. Existing experiment files without `primary` stop loading at session start, with an error naming the choices.
- **D10 name**: the project was called Hindsight until 2026-12-19 and is now Harnessprint, because another project already uses that name. The package, CLI, plugin, skill, `HARNESSPRINT_SESSION`, `.claude/harnessprint/` and the state directory were renamed with no compatibility layer. Old stamps stay readable. An arm with a variant file gets a new harness ID when that file moves to `.claude/harnessprint/`, because the hash covers its path; `control` and projects without an experiment keep theirs, unless the plugin is installed at project scope, where its name is in the ID. Arms are matched by experiment name, so an experiment that keeps its name pools PRs from before and after the move. Rejected: also reading the old names, because the only data under them was a sandbox test.

## Not verified

- The message GitHub's web "Revert" button writes (believed `Reverts owner/repo#N`); to be checked against a real revert PR before the parser relies on it.
