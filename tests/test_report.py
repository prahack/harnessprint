from datetime import UTC, datetime
from pathlib import Path

import pytest

from hindsight import report

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 15, tzinfo=UTC)


def recorded_prs() -> list[report.PullRequest]:
    """Recorded from pallets/click; harness trailers are added here since no public repo carries them yet."""
    prs = report.parse_prs((FIXTURES / "gh_prs.json").read_text())
    for pr in prs:
        stamp = "h_aaaaaaaaaaaa" if pr.number < 3912 else "h_bbbbbbbbbbbb"
        if pr.number == 3920:
            stamp = "mixed h_aaaaaaaaaaaa h_bbbbbbbbbbbb"
        if pr.number != 3906:
            node = pr.commits.nodes[0].commit
            node.message += f"\n\nHarness-Id: {stamp}\nHarness-Model: claude-opus-5-5"
    return prs


def recorded_history() -> list[report.BaseCommit]:
    return report.parse_history((FIXTURES / "gh_history.json").read_text())


def test_wilson_matches_published_value() -> None:
    low, high = report.wilson(8, 10)
    assert (round(low, 4), round(high, 4)) == (0.4902, 0.9433)


def test_report_groups_by_harness_and_flags_small_samples() -> None:
    groups, excluded, unstamped = report.group_prs(recorded_prs())
    assert [(g.harness_id, len(g.prs)) for g in groups] == [("h_aaaaaaaaaaaa", 6), ("h_bbbbbbbbbbbb", 7)]
    assert [e.number for e in excluded] == [3920]
    assert unstamped == 1

    rows = report.build_rows(groups, recorded_history(), NOW)
    assert all("not enough data" in r[-1] for r in rows)
    markdown = report.render_markdown("pallets/click", "2026-11-01", rows, excluded, unstamped)
    assert "| h_bbbbbbbbbbbb | claude-opus-5-5 | 7 | 7/7 (" in markdown


def test_revert_within_window_is_counted() -> None:
    groups, _, _ = report.group_prs(recorded_prs())
    target = groups[1].prs[-1]
    assert target.mergeCommit and target.mergedAt
    revert = report.BaseCommit(
        message=f'Revert "x"\n\nThis reverts commit {target.mergeCommit.oid}.', committedDate=target.mergedAt
    )
    assert report.reverted(target, [revert])
    late = revert.model_copy(update={"committedDate": target.mergedAt.replace(year=target.mergedAt.year + 1)})
    assert not report.reverted(target, [late])


@pytest.mark.parametrize(
    ("title", "kind"),
    [("feat(cli): add x", "feature"), ("fix!: y", "fix"), ("docs: z", "chore"), ("Parser rewrite 2", "unknown")],
)
def test_pr_type_reads_conventional_commit_prefix(title: str, kind: str) -> None:
    assert report.pr_type(title) == kind
