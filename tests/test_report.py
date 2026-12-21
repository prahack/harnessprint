from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from harnessprint import report
from harnessprint.harness import PRIMARY_METRICS, Experiment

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


def armed_copies(prs: list[report.PullRequest], arm: str, offset: int) -> list[report.PullRequest]:
    """Recorded PRs renumbered and stamped into one experiment arm, to reach the 20-per-group floor."""
    copies = []
    for i, pr in enumerate(prs * 2):
        copy = pr.model_copy(deep=True, update={"number": offset + i})
        copy.commits.nodes[0].commit.message += f"\n\nHarness-Id: h_{arm[:12]:0<12}\nHarness-Arm: rule/{arm}"
        copies.append(copy)
    return copies


def test_report_groups_by_harness_and_flags_small_samples() -> None:
    grouping = report.group_prs(recorded_prs())
    assert [(g.harness_id, len(g.prs)) for g in grouping.versions] == [("h_aaaaaaaaaaaa", 6), ("h_bbbbbbbbbbbb", 7)]
    assert [e.number for e in grouping.excluded] == [3920]
    assert grouping.unstamped == 1

    versions, comparisons = report.pr_tables(grouping, recorded_history(), NOW, None)
    assert all("not enough data" in r[-1] for r in versions.rows)
    assert comparisons.rows == [
        ["h_aaaaaaaaaaaa → h_bbbbbbbbbbbb (claude-opus-5-5)", "all", "not enough data (n<20 per group)", "6 / 7"]
    ]
    markdown = report.render_markdown("t", [versions, comparisons])
    assert "| h_bbbbbbbbbbbb | claude-opus-5-5 | 7 | 7/7 (" in markdown


def test_identical_arms_compare_to_zero_with_interval_spanning_it() -> None:
    prs = report.parse_prs((FIXTURES / "gh_prs.json").read_text())
    grouping = report.group_prs(armed_copies(prs, "control", 10_000) + armed_copies(prs, "strict", 20_000))
    experiment = Experiment(name="rule", primary="Hours to merge", arms={"control": None, "strict": "s.md"})
    rows = [r for r in report.comparison_rows(grouping, recorded_history(), experiment) if r[0].startswith("rule:")]
    assert [r[1] for r in rows] == [
        "Merged",
        "Lines changed",
        "Changes-requested rounds",
        "Review comments /100 lines",
        "Hours to merge (primary)",
        "Failing-CI commits",
        "Reverted ≤14d",
    ]
    assert {r[1].removesuffix(" (primary)") for r in rows} | {
        "Cost USD",
        "Active minutes",
        "Edit rejection share",
    } == set(PRIMARY_METRICS)
    assert all(r[0] == "rule: control → strict" and r[3] == "30 / 30" for r in rows)
    assert rows[0][2].startswith("+0.0 pp (") and rows[1][2].startswith("×1.00 (") and rows[2][2].startswith("+0.00 (")


def test_versions_compare_only_within_their_own_arm() -> None:
    first, *_ = report.parse_prs((FIXTURES / "gh_prs.json").read_text())
    stamps = [("h_c1", "control"), ("h_s1", "strict"), ("h_c2", "control"), ("h_s2", "strict")]
    prs = []
    for i, (harness_id, arm) in enumerate(stamps):
        small = {"number": i, "createdAt": first.createdAt + timedelta(hours=i), "additions": 100 if i == 0 else 10}
        pr = first.model_copy(deep=True, update=small | {"deletions": 0})
        pr.commits.nodes[0].commit.message += f"\n\nHarness-Id: {harness_id}\nHarness-Arm: rule/{arm}"
        prs.append(pr)
    versions, comparisons = report.pr_tables(report.group_prs(prs), [], NOW, None)
    assert [r[0] for r in comparisons.rows] == [
        "h_c1 → h_c2 (unknown)",
        "h_s1 → h_s2 (unknown)",
        "rule: control → strict",
    ]
    assert [r[0] for r in versions.rows if "half the previous" in r[-1]] == ["h_c2"]


def test_versions_on_alternating_models_compare_within_each_model() -> None:
    first, *_ = report.parse_prs((FIXTURES / "gh_prs.json").read_text())
    prs = []
    for i, (harness_id, model) in enumerate([("h_1", "opus"), ("h_1", "haiku"), ("h_2", "opus"), ("h_2", "haiku")]):
        pr = first.model_copy(deep=True, update={"number": i, "createdAt": first.createdAt + timedelta(hours=i)})
        pr.commits.nodes[0].commit.message += f"\n\nHarness-Id: {harness_id}\nHarness-Model: {model}"
        prs.append(pr)
    rows = report.comparison_rows(report.group_prs(prs), [], None)
    assert [r[0] for r in rows] == ["h_1 → h_2 (opus)", "h_1 → h_2 (haiku)"]


def test_revert_within_window_is_counted() -> None:
    grouping = report.group_prs(recorded_prs())
    target = grouping.versions[1].prs[-1]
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
