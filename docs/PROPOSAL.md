# Harnessprint — Harness outcome tracking proposal

Dec 14, 2026 · @Prabhanu Gunaweera

## Summary

Build a thin add-on, not a platform. Harnessprint stamps every Claude Code session with a fingerprint of the harness in use (CLAUDE.md, skills, hooks, subagents, settings), then reports how the resulting PRs fared, grouped by harness version. Tagline: *Know which version of your Claude Code setup produced each PR, and how those PRs did.*

Two research passes cut the scope twice. Offline harness tuning on past PRs already exists, and so does team-wide distribution and skill analytics. Per-commit AI attribution exists too: [Git AI](https://github.com/git-ai-project/git-ai) records agent, model and session on every commit. What none of them record is the harness version, so no one can say whether a CLAUDE.md or skill change helped on real work.

The first phase is a 2–4 week probe on one team. If the numbers do not change a single harness decision, the project stops there.

## What research ruled out

Every idea from the earlier drafts is already served. Harnessprint should integrate with these, not rebuild them.

| Idea from earlier drafts | Already done by |
| --- | --- |
| Tune CLAUDE.md and skills on past merged PRs | [RELAI agent-eval-loop](https://github.com/relai-ai/agent-eval-loop), [mdarena](https://github.com/HudsonGri/mdarena), [codeprobe](https://github.com/sjarmak/codeprobe) |
| Prune unused rules and skills | bonsai, ctxcraft, claudectx, Claude Rules |
| Turn PR review comments into rules | promote-cli, ContextBot, pr-learning, pr-war-stories |
| Distribute harness to the whole team | Anthropic [managed settings and org plugin marketplaces](https://code.claude.com/docs/en/plugins/org) |
| Skill usage analytics for a team | Anthropic [Team/Enterprise analytics](https://support.claude.com/en/articles/12883420-view-usage-analytics-for-team-and-enterprise-plans) (top skills, users with skills); Skael activation tracking |
| Versioned private skill registry | JFrog, Cloudsmith, Skael, SkillHub, SkillReg, Google and Alibaba registries |
| Offline A/B of skill versions | Skael `contest`, skill-ab-test, Arize, Uber and PagerDuty in-house setups |
| Per-commit AI attribution (agent, model, session) | [Git AI](https://github.com/git-ai-project/git-ai), Entire, Trace, Origin, whogitit, agentdiff |
| PRs merged with vs without Claude Code | Anthropic [analytics with GitHub integration](https://code.claude.com/docs/en/analytics) |

## The open gap and the probe

The one question nothing answers today: did the last change to our CLAUDE.md or skills make real PRs better or worse? Harnessprint answers it by tagging work with the harness that produced it and reading the outcomes GitHub already records.

*Diagram: Every PR carries the harness version that produced it (Harnessprint probe · stamp, join, report)*

The report is the product; stamping is just how its data gets collected. Each team decision feeds the next harness change, which the next report then checks.

## What gets stamped

Each session gets a **harness ID**: a short SHA-256 of a canonical manifest of everything that shapes the agent. Component hashes are kept too, so two harness IDs can be diffed to show which part changed.

| Component | Recorded as | Why |
| --- | --- | --- |
| Project CLAUDE.md files (root and nested) | Hash per file | The main lever teams edit |
| Project skills (`.claude/skills/**`) | Hash per skill folder | Shows which skill version ran |
| Subagents (`.claude/agents/**`) | Hash per file | Same |
| Project hooks and settings (`.claude/settings.json`) | Hash | Permissions and hooks change behaviour |
| Enabled plugins | Name + version | Plugins carry their own skills |
| Personal layer (`~/.claude/CLAUDE.md`, personal skills) | One hash only, never content | Detects drift between developers without exposing private files |
| Model ID and Claude Code version | Plain text | A model upgrade must not be mistaken for a harness gain |

Capture rules:

- A session-start hook computes the manifest; a post-commit hook attaches the harness ID to each commit the session made.
- Storage, in order of preference: a `custom_attributes` entry on the Git AI session record; otherwise a git note under `refs/notes/harness`; a `Harness: h_3f9a2c` commit trailer only if the team wants it visible in `git log`.
- If the harness changes mid-session, both IDs are recorded and the commit is marked mixed and excluded from comparisons.

## Outcome metrics and decision rules

Outcomes come from GitHub, joined to harness IDs through the commits in each PR. No model calls are needed.

| Metric | Source | Reads as |
| --- | --- | --- |
| Merged, closed unmerged, or abandoned | PR state and `merged_at` | Basic acceptance |
| Review rounds | Count of "changes requested" reviews | Reviewer effort |
| Review comments per 100 changed lines | Review comments, PR size | Effort normalised for size |
| Time from open to merge | PR timestamps | Flow |
| CI failures before merge | Check runs | Quality before review |
| Follow-up fix or revert within 14 days on the same files | Later commits and reverts | Quality after merge |

Comparison rules:

- Compare a harness version only with the version just before it, over similar weeks, so codebase and team changes stay small.
- Report PR size and type (feature, fix, chore) beside every number; a version that only got easy tickets is flagged.
- Show raw counts with every rate. With small samples the report says "not enough data" instead of a winner.

Probe decision after 4 weeks:

- **Stop** if fewer than about 20 Claude-assisted PRs landed per harness version, or if no difference appeared that the team would act on.
- **Continue** if the report led to at least one concrete decision: keep, revert or extend a harness change. [Vercel's evaluation guide](https://vercel.com/i/evaluating-ai-coding-agents) suggests two weeks with three to five engineers on real tickets gives enough data to compare, so a small team can reach this bar.

## Architecture and packaging

Three small pieces, local-first, no server for the probe.

| Piece | What it is | Size estimate |
| --- | --- | --- |
| `harnessprint stamp` | Python script run by a Claude Code session-start hook and a git post-commit hook; writes the manifest and harness ID | \~200 lines |
| `harnessprint report` | CLI that reads harness IDs from git, pulls PR data with the `gh` CLI, and writes a Markdown and HTML report per harness version | \~400 lines |
| Claude Code plugin | Installs the hooks and adds a `harnessprint` skill that runs the report and explains it in plain language | Plugin manifest + one SKILL.md |

Stack: Python 3.12 with uv, Typer for the CLI, SQLite cache for PR data, the `gh` CLI for GitHub. Distribution: a team installs the plugin from a marketplace; for the whole organization, Anthropic's managed settings can force-enable it.

Git AI integration is a stretch goal. If Git AI can take the harness ID as a session `custom_attribute`, Harnessprint writes it there and reuses Git AI's line-level data; if not, Harnessprint keeps its own git note and offers the field upstream.

## Roadmap

*Diagram: Probe first; each phase must earn the next (Roadmap · 4 phases, each with an exit gate)*

Each phase starts only when the previous gate (the diamond) is met. Stopping after Phase 0 is a good outcome if the data never changes a decision.

## Re-validation

Verdict: the gap holds, but it is narrow and easy for others to close, so Harnessprint is worth a cheap probe and not yet a product. Each claim the proposal rests on was checked against what exists on 14 Dec 2026.

| Claim | What was checked | Result |
| --- | --- | --- |
| No tool records the harness version behind a commit | Git AI standard v3.0.0 read in full; Entire, Trace, Origin, whogitit, agentdiff from their READMEs | Holds. Git AI's session record carries agent tool, ID and model plus optional `custom_attributes`; nothing for CLAUDE.md, skills or config. The other tools were checked less deeply |
| No one compares harness versions on real PR outcomes | Anthropic analytics, Git AI Enterprise, Skael, Uber, PagerDuty, Arize | Holds. Anthropic splits by with vs without Claude Code; Git AI Enterprise by agent and model; the rest evaluate offline |
| Teams want this | Feature requests, blog posts, forums | Weak. Demand found is for adjacent things (skill usage, offline evals); none asked for outcome-by-harness directly. The probe is the real test |
| A small team produces enough data | Vercel's agent evaluation guide | Plausible, unproven for this team. Needs about 20 assisted PRs per harness version |
| It is cheap to build | Scope above | Holds: about 600 lines plus a plugin |
| It stays differentiated | Git AI's `custom_attributes` field; Anthropic's analytics roadmap | At risk. Git AI or Anthropic could add a harness field quickly. Plan for this: contribute upstream rather than compete |

What would change the verdict: Git AI or Anthropic shipping a harness dimension (then use theirs and stop), or the probe showing too few PRs per version (then stop).

## Risks and open questions

| Risk | Mitigation |
| --- | --- |
| Git AI or Anthropic adds a harness field | Build on Git AI's format from the start; offer the field upstream; stop if theirs ships |
| Too few PRs per harness version | Change the harness less often during the probe (one change per two weeks); stop at the 4-week gate if still short |
| Differences come from the tickets, not the harness | Compare adjacent versions only; report PR size and type; treat results as a signal for an offline check with RELAI or mdarena, not as proof |
| Developers see it as surveillance | Report per harness version, never per person; hash personal files, never read them; agree on this with the team before the probe |
| Squash merges or rebases drop the stamp | Read harness IDs at PR level from all commits before merge; Git AI already preserves notes through rebases and squashes |

Open questions:

- [ ] How many Claude-assisted PRs does the team merge per week today?
- [ ] Does Git AI let a hook set `custom_attributes` per session, or only from static config?
- [ ] Is the team on a Claude Team or Enterprise plan, so the built-in analytics can serve as a baseline?
- [ ] Will the team agree to a fixed harness-change cadence during the probe?

## Prompt for Claude Code

Export this doc as Markdown, save it as `docs/PROPOSAL.md` in a new empty repo, then paste the prompt below into Claude Code there.

```markdown
Read docs/PROPOSAL.md in full. Build Phase 0 of Harnessprint only: harness fingerprinting plus a PR outcome report. Nothing from later phases.

Before writing code:
1. Read the Git AI standard (git-ai-project/git-ai, specs/git_ai_standard_v3.0.0.md) and its docs on custom_attributes. Tell me whether a Claude Code hook can set a custom attribute per session. If yes, plan to store the harness ID there; if not, plan a git note under refs/notes/harness.
2. Read the Claude Code hooks documentation and confirm which hook events fit "session start" and how a hook gets the project directory.
3. Write docs/PLAN.md: manifest format, hashing rules, storage choice, report layout. Stop and show me.

After I approve:
- Python 3.12, uv, Typer. Commands: `harnessprint stamp`, `harnessprint show <commit>`, `harnessprint report --since <date>`.
- Manifest per the "What gets stamped" section; personal files are hashed, never read into the manifest as text.
- Report per the "Outcome metrics" section, using the gh CLI; print "not enough data" when a version has under 20 PRs.
- A Claude Code plugin folder that installs the hooks and a `harnessprint` skill that runs and explains the report.
- Tests with a fixture git repo and recorded gh responses; no network in tests.

Rules: never upload file contents anywhere; never report per person; no model API calls.
```

## Sources

- [Git AI](https://github.com/git-ai-project/git-ai) and its [standard v3.0.0](https://github.com/git-ai-project/git-ai/blob/main/specs/git_ai_standard_v3.0.0.md)
- [Anthropic: Claude Code analytics](https://code.claude.com/docs/en/analytics)
- [Anthropic: usage analytics for Team and Enterprise](https://support.claude.com/en/articles/12883420-view-usage-analytics-for-team-and-enterprise-plans)
- [Anthropic: manage plugins for your organization](https://code.claude.com/docs/en/plugins/org)
- [Anthropic: server-managed settings](https://code.claude.com/docs/en/server-managed-settings)
- [Skael](https://github.com/skael-dev/skael)
- [RELAI agent-eval-loop](https://github.com/relai-ai/agent-eval-loop)
- [mdarena](https://github.com/HudsonGri/mdarena)
- [PagerDuty: A/B tests on AI agent tooling](https://www.pagerduty.com/eng/evidence-over-anecdotes-running-a-b-tests-on-ai-agent-tooling/)
- [InfoQ: how Uber tests agent skills](https://infoq.com/news/2026/12/uber-agent-skills)
- [Vercel: evaluating AI coding agents](https://vercel.com/i/evaluating-ai-coding-agents)
- [Claude Code issue #39292: org skill usage metrics](https://github.com/anthropics/claude-code/issues/39292)
