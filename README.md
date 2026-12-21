<a id="readme-top"></a>
<div align="center">
  <h3 align="center">Harnessprint</h3>
  <p align="center">
    Know which version of your Claude Code setup produced each PR, and how those PRs did.
    <br /><br />
    <a href="docs/PROPOSAL.md">Proposal</a>
    &middot;
    <a href="docs/PLAN.md">Plan and verified facts</a>
    &middot;
    <a href="https://github.com/prahack/harnessprint/issues">Issues</a>
  </p>

[![Python][python-shield]][python-url] [![Claude Code plugin][plugin-shield]][plugin-url] [![Status][status-shield]](docs/PROPOSAL.md) [![License: Apache 2.0][license-shield]](LICENSE)

</div>

```console
$ git log -1 --format=%B
feat: add hello

Harness-Id: h_a3caddba6c2d
Harness-Claude-Code: 2.1.224

$ harnessprint show HEAD
Harness-Id: h_a3caddba6c2d
Harness-Claude-Code: 2.1.224

h_a3caddba6c2d
  h1:stnGXFvNXCLp6Y4XUgHZwi5rFCIeq9eVOaXRBQjy0rk=  personal  (local, not in the ID)
  h1:dMjxtbIystyq6XN04gMOVr6xwQ7r+mdAXynjZzZWhdo=  plugin:user:context7@claude-plugins-official  (local, not in the ID)
  h1:fugEW1njqp4xbV4HI2dsTdPXULhsKto+Jnu2/00FGlk=  project:instructions:CLAUDE.md
```

<details>
<summary>Table of contents</summary>

1. [About](#about)
2. [How it works](#how-it-works)
3. [What gets fingerprinted](#what-gets-fingerprinted)
4. [Try it on your project](#try-it-on-your-project)
5. [Usage](#usage)
6. [Experiments](#experiments)
7. [Reading the report](#reading-the-report)
8. [Benchmarking the report](#benchmarking-the-report)
9. [Privacy](#privacy)
10. [Limitations](#limitations)
11. [Development](#development)
12. [Status and roadmap](#status-and-roadmap)
13. [Licence and citation](#licence-and-citation)

</details>

## About

Teams keep editing their CLAUDE.md, skills, hooks and settings, and nobody can say whether a change made real pull requests better or worse. Existing tools tune a harness offline, count skill usage, or attribute lines to an agent and model. None of them record which harness was loaded when the code was written.

- **Stamp**: each Claude Code session gets a harness ID, a hash of the setup every developer on the project shares. Every commit the session makes carries it as a git trailer.
- **Experiment**: optionally, sessions are randomly split between two harness variants in the same weeks, so codebase and ticket changes affect both equally.
- **Report**: PR outcomes from GitHub and session telemetry from Claude Code, per harness version and per arm, with 95% intervals on every difference.
- **Decide**: keep, revert or extend the change, and let the next report check it.

It is a Phase 0 probe. If its numbers never change a harness decision, the project stops there; see [the proposal](docs/PROPOSAL.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## How it works

### Capture

```mermaid
sequenceDiagram
    participant CC as Claude Code
    participant HS as harnessprint stamp
    participant State as ~/.local/state/harnessprint
    participant Git as git commit

    CC->>HS: SessionStart hook (session_id)
    HS->>HS: hash shared harness, pick experiment arm
    HS->>State: manifests/h_….json and sessions/<id>.json
    HS-->>CC: export HARNESSPRINT_SESSION via CLAUDE_ENV_FILE, arm text as additionalContext
    CC->>Git: Bash tool runs git commit (env var inherited)
    Git->>HS: prepare-commit-msg hook
    HS->>HS: recompute harness ID, compare with session start
    HS->>Git: Harness-Id, Harness-Arm, Harness-Model, Harness-Claude-Code trailers
```

A commit you make in your own terminal has no `HARNESSPRINT_SESSION`, so the hook exits at once and the commit stays unstamped. If the shared harness changed during the session, the commit is stamped `Harness-Id: mixed <start> <now>` and left out of comparisons. A session outside a git repository is skipped.

The ID lives in a commit trailer because trailers travel with the commit through push, rebase, amend and squash-merge text, and GitHub returns them without a local clone. Git notes were rejected: they need push, fetch and rewrite config on every machine, and a GitHub squash merge drops them.

### Report

```mermaid
flowchart LR
    GH[(GitHub)] -->|gh api graphql| PRs[PRs with commits and reviews]
    GH -->|gh api graphql| Base[Default-branch history]
    OTel[Claude Code OTLP export] -->|harnessprint collect| Tel[Per-session sums]
    PRs --> Group{Trailers}
    Group -->|one ID| Versions[By harness ID + model]
    Group -->|Harness-Arm| Arms[By experiment arm]
    Group -->|none, two IDs, mixed| Out1[Unstamped or excluded]
    Base -->|This reverts commit sha| Versions
    Tel --> Sessions[Sessions by harness and arm]
    Versions & Arms & Sessions --> Report[harnessprint-report.md / .html]
```

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## What gets fingerprinted

```mermaid
flowchart TD
    subgraph Shared["Shared: in the harness ID"]
        A[CLAUDE.md and AGENTS.md files]
        B[.claude/rules, commands, output-styles]
        C[.claude/skills/* one per skill]
        D[.claude/agents/*.md one per agent]
        E[.claude/settings.json + .mcp.json]
        F[Project-scope plugins]
        X[Experiment arm file]
    end
    subgraph Local["Local: manifest only"]
        G[Personal layer, one hash]
        U[User and local-scope plugins]
    end
    Shared --> I[Harness ID h_ + 12 hex]
    M[Model, Claude Code version] -.trailers beside the ID.-> I
```

- **Component hash** is Go's [`dirhash.Hash1`](https://pkg.go.dev/golang.org/x/mod/sumdb/dirhash#Hash1): SHA-256 over sorted `<sha256>  <path>` lines, reproducible with `sha256sum $(find . -type f | sort) | sha256sum`.
- **Harness ID** applies the same summary to the shared components and keeps 12 hex characters. Two developers on the same commit of the repo get the same ID.
- **Personal layer** (`~/.claude/**`, `CLAUDE.local.md`, `.claude/settings.local.json`) and user-scope plugins are hashed into the local manifest only. Putting them in the ID would make every developer's ID unique, so groups would approach individuals and public commits would carry a per-person pseudonym.
- **Model** sits outside the ID; the report starts a new row when the model changes.

Rules and the source behind each are in [docs/PLAN.md](docs/PLAN.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Try it on your project

### Prerequisites

- **Claude Code** 2.1.224 or later, with `claude` on `PATH`
- **[uv](https://docs.astral.sh/uv/)**, which runs the hooks and installs Python 3.12
- **[gh](https://cli.github.com/)**, logged in with access to the project, for the report
- **git** 2.x

### Steps

1. **Clone Harnessprint and build its environment.**

   ```sh
   git clone https://github.com/prahack/harnessprint.git ~/harnessprint
   uv sync --project ~/harnessprint
   ```

2. **Check your PR volume** from inside your project. Divide by four for PRs per week; under about 10 a week, PR comparisons only show large effects, so lean on session telemetry and experiments.

   ```sh
   gh pr list --state merged --search "merged:>=$(date -v-28d +%F)" --limit 500 --json number --jq length
   ```

3. **Install the plugin for this project only.** `--scope local` writes to your project's `.claude/settings.local.json`, so nothing is committed and other projects are untouched.

   ```sh
   claude plugin marketplace add ~/harnessprint --scope local
   claude plugin install harnessprint@harnessprint --scope local
   ```

4. **Install the commit hook**, from the clone so the hook keeps a stable Python path.

   ```sh
   uv run --project ~/harnessprint harnessprint install
   ```

5. **Turn on session telemetry** (optional, recommended). This adds the OTLP settings to `.claude/settings.local.json`; keep the collector running in a spare terminal while you work.

   ```sh
   uv run --project ~/harnessprint harnessprint enable-telemetry
   uv run --project ~/harnessprint harnessprint collect
   ```

6. **Confirm it works.** Start `claude` in the project, ask it to make a small commit, then:

   ```sh
   uv run --project ~/harnessprint harnessprint show HEAD
   ```

   A `Harness-Id` line means the loop works. The first session after install takes about 45 seconds while uv builds the plugin's environment.

7. **Measure.** Write the change you are testing and your prediction in a harness log (one line: date, harness ID, change, expected effect, guardrail). Collect two weeks of baseline, make one change, collect two more, or run an [experiment](#experiments) instead. Then report:

   ```sh
   uv run --project ~/harnessprint harnessprint report --since 2026-12-01 --out .harnessprint
   ```

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Usage

| Command | What it does |
|---|---|
| `harnessprint show <commit>` | Trailers and component hashes behind a commit's harness ID |
| `harnessprint report --since YYYY-MM-DD --out DIR` | Writes `harnessprint-report.md` and `.html`, prints the Markdown |
| `harnessprint install` | Installs the `prepare-commit-msg` git hook |
| `harnessprint enable-telemetry` | Adds Claude Code's OTLP settings to `.claude/settings.local.json` |
| `harnessprint collect [--port 4318]` | Local OTLP/HTTP JSON receiver for Claude Code metrics |
| `harnessprint stamp session` / `stamp commit FILE` | Hook entry points; Claude Code and git call these |

Inside Claude Code, the `harnessprint` skill runs these and explains the result.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Experiments

Before-and-after comparisons mix a harness change with everything else that changed that fortnight. An experiment runs both variants in the same weeks instead.

1. Write the variant as plain facts in a Markdown file, for example `.claude/harnessprint/tests-rule.md`:

   ```markdown
   This repository requires a test for every behaviour change.
   ```

2. Declare the experiment in `.claude/harnessprint/experiment.json`. One arm must be `control`; `null` means nothing is injected. `primary` names the one comparison row the experiment is judged on, chosen before it starts.

   ```json
   {"name": "tests-rule", "primary": "Merged", "arms": {"control": null, "tests-rule": ".claude/harnessprint/tests-rule.md"}}
   ```

   `primary` is one of `Merged`, `Lines changed`, `Changes-requested rounds`, `Review comments /100 lines`, `Hours to merge`, `Failing-CI commits`, `Reverted ≤14d`, `Cost USD`, `Active minutes`, `Edit rejection share`. The last three come from session telemetry, which covers only the machine running the report. Research so far finds harness changes move cost and time more than task success.

3. Commit both files. The first session on a branch is assigned an arm by `sha256("<experiment>:<session_id>") mod arms`. Later sessions inherit the arm from the branch's commits, and a resumed session keeps its own, so a PR built over several sessions stays in one arm. The treatment arm's text reaches Claude as SessionStart `additionalContext`, and commits carry `Harness-Arm: tests-rule/tests-rule`.

4. Check out the PR's branch before starting Claude on existing work. The arm is fixed at session start, so a session started on `main` that then switches to a branch can carry the other arm, and the report excludes that PR as mixed.

To tell the variant's content from its length, add a placebo arm: a file of about the same length with true but irrelevant text, for example `"placebo": ".claude/harnessprint/placebo.md"`. If placebo moves the metric as much as the variant does, the length did it. A third arm needs half again as many PRs.

The report then compares each arm with `control` and marks the primary row. End the experiment by deleting `experiment.json`, and keep the variant by moving its text into CLAUDE.md.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Reading the report

The report has four tables: PRs by harness version, PR comparisons, sessions on this machine, and session comparisons.

| PR column | Definition |
|---|---|
| Merged (95% CI) | Merged out of all, with a [Wilson score interval](https://en.wikipedia.org/wiki/Binomial_proportion_confidence_interval#Wilson_score_interval) |
| Closed / Abandoned / Open | Closed unmerged; open with no update for 14 days; still open |
| Changes-requested rounds | Reviews with state `CHANGES_REQUESTED`, median and interquartile range |
| Review comments /100 lines | Review comments × 100 / (additions + deletions) |
| Hours to merge | `mergedAt − createdAt`, merged PRs only |
| Failing-CI commits | PR commits whose check rollup is `FAILURE` or `ERROR` |
| Reverted ≤14d | Named in a `This reverts commit <sha>` message on the default branch within 14 days of merge |

| Session column | Source |
|---|---|
| Cost USD, Active min, Tokens, Commits | Claude Code's `cost.usage`, `active_time.total`, `token.usage`, `commit.count` per session |
| Edit rejection share | Rejected / (accepted + rejected) Edit, Write and NotebookEdit decisions, per session |

**Comparisons** give the difference B − A with a 95% interval:

- **Pairs**: each harness version against the one before it, and each arm against `control`. During an experiment a version is compared only with the one before it in its own arm. PR version pairs are also kept to one model; arm and session comparisons pool models.
- **Rates** use [Newcombe's hybrid score interval](https://doi.org/10.1002/(SICI)1097-0258(19980430)17:8%3C873::AID-SIM779%3E3.0.CO;2-I), in percentage points.
- **PR counts** compare means with a Welch interval.
- **The primary row** decides an experiment. With no real effect, about a quarter of experiments show at least one other row separating by chance, so treat those rows as leads.
- **Lines changed and hours to merge** are skewed: a few huge PRs would swamp a mean. They show B / A as a ratio of geometric means, from a Welch interval on the logs ([Bland and Altman, BMJ 1996](https://doi.org/10.1136/bmj.312.7039.1153)); ×0.50 is half, and an interval spanning ×1.00 does not separate them.
- **Nothing is adjusted for PR size**, because a harness can change PR size and an adjustment would hide that effect. Lines changed shows whether PR size moved. Read it with review comments /100 lines, which divides by size.
- **Session cost and active minutes** are ratios too, for the same reason.
- **Session means** treat one session as one observation, so a long session with many edits cannot shrink the interval. Sessions on one branch share an arm, so these intervals run somewhat narrow; judge an experiment on its PR rows.
- **Under 20 per group** the row says "not enough data". Passing 20 is not enough to detect most effects: [docs/BENCHMARK.md](docs/BENCHMARK.md) lists the PRs each metric needs.

An interval that spans zero means the data does not separate the two. The report never declares a winner; a difference is a reason to look closer or run an offline replay, not proof.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Benchmarking the report

A report that flags differences by chance, or misses real ones, would mislead the decisions it exists to inform. `make bench` checks the report's statistics against simulated experiments where the true answer is known, and writes the results to [docs/BENCHMARK.md](docs/BENCHMARK.md).

```mermaid
flowchart LR
    Sim[Simulate PRs<br/>known effect or none] --> Report[Report's own<br/>grouping and comparisons]
    Report --> Parse[Parse each printed<br/>95% interval]
    Parse --> FA[False alarms<br/>no effect, interval excludes 0]
    Parse --> Det[Detection<br/>real effect, interval excludes 0]
    FA --> Gate{Any row over 7%?}
    Gate -->|yes| Fail[make bench fails]
```

- **Simulated PRs** match the spread of 15 recorded pallets/click PRs: log-normal lines changed and hours to merge, and overdispersed counts for review rounds, comments and failing-CI commits. The base merge rate (70%), revert rate (5%) and failing-CI rate are assumptions.
- **The code under test is the real code.** Simulated PRs go through `group_prs` and `compare_prs`, and the benchmark reads the intervals from the printed table, so a formatting or rounding bug counts too.
- **False alarms**: 2000 experiments per group size with identical arms. A row should exclude zero about 5% of the time; over 7% fails the benchmark, and the gate blocks the change.
- **Detection**: 500 experiments per effect, at 20, 50, 100, 200 and 400 PRs per arm. The table gives the share that detect the effect and the smallest group that reaches 80%.
- **Mixing**: PRs built over two sessions, checking that sessions inheriting the branch's arm keep large PRs in the comparison.

What the current numbers say:

| Question | Answer |
|---|---|
| Does any single row cry wolf? | No. Every row stays at or under 6.3% with no real effect |
| Will some row separate by chance? | In about a quarter of experiments, which is why one row is named primary in advance |
| PRs per arm to see merge rate go from 70% to 90% | 100 |
| PRs per arm to see merge rate go from 70% to 80% | 400 |
| PRs per arm to see PR size halve | 200 |
| Do multi-session PRs bias the result? | With arm inheritance, no: the reported size drop equals the real one (52%) |

Run `make bench` (about 90 s) after changing `stats.py` or the comparisons in `report.py`, and commit the regenerated `docs/BENCHMARK.md` with the change. The numbers come from simulated PRs shaped like one repository; a repository with a different spread needs different group sizes.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Privacy

- **Personal files** contribute one local hash. Their names and contents never leave the machine, and they are not in the harness ID.
- **No per-person data.** GitHub queries leave out author fields. `harnessprint collect` drops `user.email`, account IDs, `organization.id` and every other attribute before writing, keeping only per-session sums.
- **No uploads, no model calls.** Network traffic is `gh` reading GitHub, and Claude Code sending metrics to `127.0.0.1`.
- **State** stays in `$XDG_STATE_HOME/harnessprint` (default `~/.local/state/harnessprint`).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Limitations

- **Session telemetry is per machine.** The session tables cover sessions stamped and collected on the machine running the report.
- **Plugin installs are copies.** On Claude Code 2.1.224 `claude plugin install` copies this directory into `~/.claude/plugins/cache`, so changes need `claude plugin install harnessprint@harnessprint --scope local` again after a version bump.
- **Model** is recorded only when SessionStart provides it; headless (`-p`) sessions omit it, and mid-session switches need Claude Code 2.1.251.
- **Stamping cost**: about 3.5 s at session start and 2.5 s per Claude commit, mostly `claude plugin list`.
- **Experiments need `origin/HEAD`.** With an `origin` remote and no `origin/HEAD`, session start fails and names the fix: `git remote set-head origin --auto`.
- **Search cap**: at most 1000 PRs per report; PRs with more than 100 commits or reviews are excluded and listed.
- **Git hooks directory**: with `core.hooksPath` set, `install` writes into that directory, and refuses if a `prepare-commit-msg` already exists.
- **Not yet measured**: per-PR code quality change, DORA deployment metrics and code durability. Each is a `TODO` in [docs/PLAN.md](docs/PLAN.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Development

```sh
uv sync
make hooks   # once per clone: pre-commit gate and commit-msg checks
make check   # ruff, mypy --strict, pytest, claude plugin validate
make bench   # about 90 s: false alarm and detection rates, written to docs/BENCHMARK.md
```

- **Layout**: `harness.py` hashes and assigns arms, `stamp.py` runs the hooks and trailers, `report.py` reads GitHub and builds the PR tables, `stats.py` holds the interval estimators, `telemetry.py` is the OTLP receiver and session tables, `cli.py` is the Typer app. The repo root is the plugin and its own marketplace.
- **Tests run offline** against recorded GitHub responses and recorded Claude Code OTLP exports in `tests/fixtures/`; a stand-in `claude` replaces the real binary.
- **Commit subjects** follow `prefix: lowercase summary` with `feat fix docs test refactor build chore`.
- **Contracts** (hash rules, shared prefixes, trailer keys, experiment format) are read back from existing commits; agent-facing rules are in [CLAUDE.md](CLAUDE.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Status and roadmap

```mermaid
flowchart LR
    P0[Phase 0<br/>stamp, experiment, report<br/>one team, 2 to 4 weeks] --> G{One harness<br/>decision changed?}
    G -->|no, or under 20 per group| Stop[Stop]
    G -->|yes| Next[Later phases<br/>see proposal]
```

- [x] Harness fingerprint, shared ID and commit trailers
- [x] Randomized experiment arms through SessionStart context
- [x] PR report with Newcombe and Welch comparisons
- [x] Session telemetry through a local OTLP receiver
- [x] Local marketplace install
- [ ] Per-PR quality change (complexity, static-analysis warnings)
- [ ] DORA metrics from GitHub Deployments
- [ ] Code durability from Git AI
- [ ] Run the probe on one team and apply the Phase 0 gate

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Licence and citation

Distributed under the Apache License 2.0. See [LICENSE](LICENSE). Redistributions and derivative works must carry the attribution in [NOTICE](NOTICE).

To cite Harnessprint, use the "Cite this repository" button on GitHub, which reads [CITATION.cff](CITATION.cff).

[python-shield]: https://img.shields.io/badge/python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[plugin-shield]: https://img.shields.io/badge/Claude_Code-plugin-D97757?style=for-the-badge&logo=claude&logoColor=white
[plugin-url]: https://code.claude.com/docs/en/plugins
[license-shield]: https://img.shields.io/badge/license-Apache_2.0-blue?style=for-the-badge
[status-shield]: https://img.shields.io/badge/status-phase_0_probe-orange?style=for-the-badge
