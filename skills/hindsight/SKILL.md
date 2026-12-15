---
name: hindsight
description: Run the Hindsight report on PR outcomes per Claude Code harness version and explain it, or install its git hook. Use when the user asks whether a CLAUDE.md, skill or settings change helped, asks for the Hindsight report, or wants commits stamped with the harness ID.
---

# Hindsight

Commands run from the repository root:

- Install the commit hook once per clone: `uv run --project "${CLAUDE_PLUGIN_ROOT}" hindsight install`. Rerun it after the plugin updates, since the hook records the plugin's Python path.
- Report: `uv run --project "${CLAUDE_PLUGIN_ROOT}" hindsight report --since <YYYY-MM-DD> --out .hindsight`.
- One commit's harness: `uv run --project "${CLAUDE_PLUGIN_ROOT}" hindsight show <commit>`.

## Explaining the report

Each row is one harness version on one model, in order of its first PR. Compare a row only with the row above it.

- Under 20 PRs the row says "not enough data". Say that no conclusion can be drawn, whatever the numbers look like.
- A rate shows a Wilson 95% interval. Where two adjacent rows' intervals overlap, say the data does not separate them.
- Medians show the interquartile range. Name a difference only when the ranges barely overlap and both rows have 20 or more PRs.
- "PRs under half the previous version's size" means the version got easier work; any gain may come from that.
- A model change starts a new row. Do not credit a model change to the harness.
- To see what changed between two versions, run `hindsight show` on a commit from each and compare the component hashes.

Never describe results per person; the report holds none.
