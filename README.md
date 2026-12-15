<a id="readme-top"></a>
<div align="center">
  <h3 align="center">Hindsight</h3>
  <p align="center">
    Know which version of your Claude Code setup produced each PR, and how those PRs did.
    <br /><br />
    <a href="docs/PROPOSAL.md">Proposal</a>
    &middot;
    <a href="docs/PLAN.md">Plan and verified facts</a>
    &middot;
    <a href="https://github.com/prahack/hindsight/issues">Issues</a>
  </p>

[![Python][python-shield]][python-url] [![Claude Code plugin][plugin-shield]][plugin-url] [![Status][status-shield]](docs/PROPOSAL.md) [![License: MIT][license-shield]](LICENSE)

</div>

```console
$ hindsight show HEAD
Harness-Id: h_46417d2d1335
Harness-Model: claude-opus-5-5
Harness-Claude-Code: 2.1.224

h_46417d2d1335
  h1:stnGXFvNXCLp6Y4XUgHZwi5rFCIeq9eVOaXRBQjy0rk=  personal
  h1:WYTLblymRn1KS+dDfYDDMyQ68ZM3ZNgouSpnXNwUuiE=  plugin:context7@claude-plugins-official
  h1:TZ8dGhFavV7p3WlmrTVjXQGbWOAkBfD7TQFF2OYPnw4=  project:instructions:CLAUDE.md
  h1:aJFOMQx2EVmcr2tZQkDA5cAg4mxDp/jE64OnkL3w2HA=  project:skill:deploy
```

<details>
<summary>Table of contents</summary>

1. [About](#about)
2. [How it works](#how-it-works)
3. [What gets fingerprinted](#what-gets-fingerprinted)
4. [Getting started](#getting-started)
5. [Usage](#usage)
6. [Reading the report](#reading-the-report)
7. [Privacy](#privacy)
8. [Limitations](#limitations)
9. [Development](#development)
10. [Status and roadmap](#status-and-roadmap)
11. [Licence](#licence)

</details>

## About

Teams keep editing their CLAUDE.md, skills, hooks and settings, and nobody can say whether a change made real pull requests better or worse. Existing tools tune a harness offline, count skill usage, or attribute lines to an agent and model. None of them record which harness was loaded when the code was written.

Hindsight fills that gap and nothing more:

- **Stamp**: each Claude Code session gets a harness ID, a hash of everything that shapes the agent. Every commit the session makes carries it as a git trailer.
- **Report**: Hindsight reads the PRs from GitHub, groups them by harness ID and model, and shows how each group fared: merge rate, review rounds, review comments, time to merge, CI failures and reverts.
- **Decide**: keep, revert or extend the last harness change, then let the next report check it.

It is a Phase 0 probe for one team over two to four weeks. If its numbers never change a harness decision, the project stops there; see [the proposal](docs/PROPOSAL.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## How it works

### Capture

```mermaid
sequenceDiagram
    participant CC as Claude Code
    participant HS as hindsight stamp
    participant State as ~/.local/state/hindsight
    participant Git as git commit

    CC->>HS: SessionStart hook (session_id, model)
    HS->>HS: hash CLAUDE.md, skills, agents, settings, plugins, personal layer
    HS->>State: manifests/h_….json and sessions/<id>.json
    HS-->>CC: export HINDSIGHT_SESSION=<id> via CLAUDE_ENV_FILE
    CC->>Git: Bash tool runs git commit (env var inherited)
    Git->>HS: prepare-commit-msg hook
    HS->>HS: recompute harness ID, compare with session start
    HS->>Git: Harness-Id, Harness-Model, Harness-Claude-Code trailers
```

A commit you make in your own terminal has no `HINDSIGHT_SESSION`, so the hook exits at once and the commit stays unstamped. If the harness changed during the session, the commit is stamped `Harness-Id: mixed <start> <now>` and left out of comparisons.

The ID lives in a commit trailer because trailers travel with the commit through push, rebase, amend and squash-merge text, and GitHub returns them without a local clone. Git notes were rejected: they need push, fetch and rewrite config on every machine, and a GitHub squash merge drops them.

### Report

```mermaid
flowchart LR
    GH[(GitHub)] -->|gh api graphql| PRs[PRs since date<br/>with commits and reviews]
    GH -->|gh api graphql| Base[Default-branch history]
    PRs --> Group{Trailers on<br/>PR commits}
    Group -->|one ID| Rows[Group by harness ID + model]
    Group -->|none| Unstamped[Counted as unstamped]
    Group -->|two IDs or mixed| Excluded[Excluded with reason]
    Base -->|This reverts commit sha| Rows
    Rows --> Out[hindsight-report.md<br/>hindsight-report.html]
```

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## What gets fingerprinted

```mermaid
flowchart TD
    subgraph Project
        A[CLAUDE.md and AGENTS.md files]
        B[.claude/rules, commands, output-styles]
        C[.claude/skills/* one per skill]
        D[.claude/agents/*.md one per agent]
        E[.claude/settings.json + .mcp.json]
    end
    F[Enabled plugins, by folder content]
    G[Personal layer: one hash only]
    A & B & C & D & E & F & G --> H[Component hashes, h1:…]
    H --> I[Harness ID h_ + 12 hex]
    M[Model and Claude Code version] -.recorded beside, not part of the ID.-> I
```

- **Component hash** is Go's [`dirhash.Hash1`](https://pkg.go.dev/golang.org/x/mod/sumdb/dirhash#Hash1): SHA-256 over sorted `<sha256>  <path>` lines. Anyone can reproduce it with `sha256sum $(find . -type f | sort) | sha256sum`.
- **Harness ID** applies the same summary to the component hashes and keeps the first 12 hex characters.
- **Personal layer** covers `~/.claude/CLAUDE.md`, `~/.claude/{rules,skills,agents,commands,output-styles}`, `CLAUDE.local.md` and `.claude/settings.local.json`. They feed one combined hash, so two developers drifting apart shows up without exposing a file name.
- **Model** sits outside the ID on purpose: the report starts a new row when the model changes, so a model upgrade is never read as a harness gain.

The full rules, with the source behind each one, are in [docs/PLAN.md](docs/PLAN.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Getting started

### Prerequisites

- **Claude Code** 2.1.224 or later, with `claude` on `PATH`
- **[uv](https://docs.astral.sh/uv/)**, which runs the hooks and installs Python 3.12
- **[gh](https://cli.github.com/)**, logged in with access to the repository, for the report
- **git** 2.x

### Install

1. Clone Hindsight:

   ```sh
   git clone https://github.com/prahack/hindsight.git ~/hindsight
   ```

2. Start Claude Code in the repository you want to measure, with the plugin loaded:

   ```sh
   claude --plugin-dir ~/hindsight
   ```

   `--plugin-dir` loads the plugin for that session only. A marketplace entry for a permanent install is not published yet.

3. Install the commit hook once per clone of the measured repository:

   ```sh
   uv run --project ~/hindsight hindsight install
   ```

   It writes `prepare-commit-msg` into the repository's hooks directory and refuses to overwrite an existing one. If you already have that hook, add `hindsight stamp commit "$1"` to it yourself.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Usage

Commands run from the root of the measured repository. Inside Claude Code you can ask for the `hindsight` skill instead, which runs them and explains the result.

| Command | What it does |
|---|---|
| `hindsight show <commit>` | Prints the trailers and the component hashes behind a commit's harness ID |
| `hindsight report --since YYYY-MM-DD --out DIR` | Writes `hindsight-report.md` and `.html` to `DIR` and prints the Markdown |
| `hindsight install` | Installs the `prepare-commit-msg` git hook |
| `hindsight stamp session` / `stamp commit FILE` | Hook entry points; Claude Code and git call these, not you |

```sh
uv run --project ~/hindsight hindsight report --since 2026-12-01 --out .hindsight
```

To see what changed between two harness versions, run `show` on a commit from each and compare the component lines.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Reading the report

Each row is one harness version on one model, in order of its first PR. Compare a row only with the row above it, so that codebase and team changes stay small.

| Column | Definition |
|---|---|
| Merged (95% CI) | Merged PRs out of all, with a [Wilson score interval](https://en.wikipedia.org/wiki/Binomial_proportion_confidence_interval#Wilson_score_interval) |
| Closed / Abandoned / Open | Closed unmerged; open with no update for 14 days; still open |
| Changes-requested rounds | Reviews with state `CHANGES_REQUESTED`, median and interquartile range |
| Review comments /100 lines | Review comments × 100 / (additions + deletions) |
| Hours to merge | `mergedAt − createdAt`, merged PRs only |
| Failing-CI commits | PR commits whose check rollup is `FAILURE` or `ERROR` |
| Reverted ≤14d | Merged PRs whose merge commit or a PR commit is named in a `This reverts commit <sha>` message on the default branch within 14 days |
| Median size, feature/fix/chore | Lines changed, and the conventional-commit type of each PR title |

- **Under 20 PRs** the row says "not enough data". Draw no conclusion from it.
- **Overlapping intervals** mean the data does not separate two versions.
- **"PRs under half the previous version's size"** flags a version that got easier work.

The report shows ranges and never declares a winner. Treat a difference as a reason to run an offline check, not as proof.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Privacy

- **Personal files** contribute one hash. Their names and contents never leave the machine or appear in a manifest.
- **No per-person data.** The GitHub queries leave out author fields, so the report cannot rank anyone.
- **No uploads, no model calls.** The only network traffic is `gh` reading GitHub.
- Manifests stay in `$XDG_STATE_HOME/hindsight` (default `~/.local/state/hindsight`) on the developer's machine.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Limitations

- **Mid-session model switches** are not recorded. The `PostModelSwitch` hook needs Claude Code 2.1.251, and older versions reject the plugin if it is declared. The model is the one at session start.
- **Stamping cost**: about 3.5 s at session start and 2.5 s per Claude commit, mostly `claude plugin list`.
- **Search cap**: the report reads at most 1000 PRs per run, the GitHub search limit. PRs with more than 100 commits or reviews are excluded and listed.
- **Plugin updates** move the plugin's Python path; rerun `hindsight install` after one.
- **Git Hooks directory**: with `core.hooksPath` set (husky, or this repo's `githooks/`), `install` writes into that directory.
- **GitHub's Revert button**: its commit message format has not been checked against a real revert PR.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Development

```sh
uv sync
make hooks   # once per clone: pre-commit gate and commit-msg checks
make check   # ruff, mypy --strict, pytest, claude plugin validate
```

- **Layout**: `src/hindsight/harness.py` hashes, `stamp.py` handles hooks and trailers, `report.py` queries GitHub and computes the table, `cli.py` is the Typer app. The plugin is the repo root: `.claude-plugin/plugin.json`, `hooks/hooks.json`, `skills/hindsight/`.
- **Tests run offline.** GitHub responses are recorded in `tests/fixtures/`, and a stand-in `claude` replaces the real binary.
- **Commit subjects** follow `prefix: lowercase summary` with `feat fix docs test refactor build chore`; `githooks/commit-msg` enforces it.
- **Contracts**: the hash algorithm, component names, trailer keys and `HINDSIGHT_SESSION` are read back from existing commits. Changing one is a versioned decision in [docs/PLAN.md](docs/PLAN.md). Agent-facing rules are in [CLAUDE.md](CLAUDE.md).

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Status and roadmap

```mermaid
flowchart LR
    P0[Phase 0<br/>stamp + report<br/>one team, 2 to 4 weeks] --> G{One harness<br/>decision changed?}
    G -->|no, or under 20 PRs per version| Stop[Stop]
    G -->|yes| Next[Later phases<br/>see proposal]
```

- [x] Harness fingerprint and commit trailers
- [x] PR outcome report, Markdown and HTML
- [x] Claude Code plugin with SessionStart hook and skill
- [ ] Marketplace entry for a permanent install
- [ ] Record model switches once teams run Claude Code 2.1.251+
- [ ] Run the probe on one team and apply the Phase 0 gate

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Licence

Distributed under the MIT License. See [LICENSE](LICENSE).

[python-shield]: https://img.shields.io/badge/python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white
[python-url]: https://www.python.org/
[plugin-shield]: https://img.shields.io/badge/Claude_Code-plugin-D97757?style=for-the-badge&logo=claude&logoColor=white
[plugin-url]: https://code.claude.com/docs/en/plugins
[license-shield]: https://img.shields.io/badge/license-MIT-blue?style=for-the-badge
[status-shield]: https://img.shields.io/badge/status-phase_0_probe-orange?style=for-the-badge
