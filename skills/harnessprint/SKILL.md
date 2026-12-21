---
name: harnessprint
description: Run the Harnessprint report on PR outcomes and session telemetry per Claude Code harness version and explain it, set up a harness experiment, or install the commit hook. Use when the user asks whether a CLAUDE.md, skill or settings change helped, wants to A/B test a harness change, or asks for the Harnessprint report.
---

# Harnessprint

Run commands from the measured repository's root. `HS` below is `uv run --project "${CLAUDE_PLUGIN_ROOT}" harnessprint`; if the user cloned Harnessprint, prefer `uv run --project <clone> harnessprint` for `install`, since the hook records that Python path.

- Commit hook, once per clone: `HS install`.
- Session telemetry: `HS enable-telemetry`, then the user keeps `HS collect` running in a terminal. New sessions export to it.
- Report: `HS report --since <YYYY-MM-DD> --out .harnessprint`.
- One commit's harness: `HS show <commit>`.

## Setting up an experiment

Write the variant as factual statements ("This repository requires a test for every behaviour change.") in `.claude/harnessprint/<arm>.md`, then `.claude/harnessprint/experiment.json`:

```json
{"name": "<experiment>", "primary": "<metric>", "arms": {"control": null, "<arm>": ".claude/harnessprint/<arm>.md"}}
```

Ask the user which single metric decides the experiment before writing `primary`; the README lists the allowed names. To separate content from length, offer a `placebo` arm of similar length with irrelevant text. One arm must be `control`. Commit both files. A branch keeps the arm of its first stamped commit, so tell the user to check out the PR's branch before starting Claude on existing work. Change nothing else in the harness while it runs; aim for 20 PRs or 20 sessions with telemetry per arm.

## Explaining the report

Four tables: PRs by harness version, PR comparisons, sessions on this machine, session comparisons.

- A version row is one harness on one model, in order of first PR. Compare it only with the version the comparisons table pairs it with: during an experiment, the row above may be the other arm.
- A comparison gives B − A with a 95% interval. An interval spanning zero means the data does not separate them; say so plainly.
- "not enough data" means fewer than 20 per group. Draw no conclusion from those numbers.
- Experiment rows ("<experiment>: control → <arm>") ran in the same weeks, so they are stronger evidence than version-to-version rows.
- Lead with the row marked (primary). Call any other separated row a lead to follow up, not a finding.
- Lines changed, hours to merge, session cost and active minutes are ratios: ×0.60 means B is 0.6 times A, and an interval spanning ×1.00 does not separate them.
- Means are not adjusted for PR size. Report the "Lines changed" row beside them: if it moved, part of any other difference may come from PR size.
- "PRs under half the previous version's size" means easier work; any gain may come from that.
- Session tables cover only this machine.

Describe results per harness, never per person; the report holds no per-person data.
