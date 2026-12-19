"""Measure how often the PR comparison table detects effects of known size, and how often it raises false alarms."""

import math
import random
import re
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from harnessprint import report

OUTPUT = Path(__file__).parent.parent / "docs" / "BENCHMARK.md"
GROUP_SIZES = [20, 50, 100, 200, 400]
NULL_TRIALS = 2000
EFFECT_TRIALS = 500
MIXING_PRS = 20_000
MAX_FALSE_ALARM = 0.07
CONSERVATIVE = 0.03
TARGET_POWER = 0.8
START = datetime(2026, 1, 1, tzinfo=UTC)
INTERVAL_RE = re.compile(r"\((×?)([+-]?[\d.]+) to ×?([+-]?[\d.]+)\)")


@dataclass(frozen=True)
class Rates:
    """What one arm's PRs are drawn from: medians for size and hours, means for counts, chances for the rest."""

    merged: float
    lines: float
    rounds: float
    comments_per_100: float
    hours: float
    failing_ci: float
    reverted: float


# Lines, rounds, comments and hours match tests/fixtures/gh_prs.json. That sample has no unmerged PR
# and no failing CI, so merged, failing_ci and reverted are assumptions.
BASE = Rates(merged=0.7, lines=63, rounds=0.27, comments_per_100=0.33, hours=10.6, failing_ci=0.5, reverted=0.05)
LINES_LOG_SD = 2.16
HOURS_LOG_SD = 2.86
COUNT_SHAPE = 0.2

SCENARIOS: dict[str, list[tuple[str, Rates]]] = {
    "Merged": [("70% to 80%", replace(BASE, merged=0.8)), ("70% to 90%", replace(BASE, merged=0.9))],
    "Lines changed": [("25% lower", replace(BASE, lines=47.25)), ("halved", replace(BASE, lines=31.5))],
    "Changes-requested rounds": [("25% lower", replace(BASE, rounds=0.2025)), ("halved", replace(BASE, rounds=0.135))],
    "Review comments /100 lines": [
        ("25% lower", replace(BASE, comments_per_100=0.2475)),
        ("halved", replace(BASE, comments_per_100=0.165)),
    ],
    "Hours to merge": [("25% lower", replace(BASE, hours=7.95)), ("halved", replace(BASE, hours=5.3))],
    "Failing-CI commits": [("25% lower", replace(BASE, failing_ci=0.375)), ("halved", replace(BASE, failing_ci=0.25))],
    "Reverted ≤14d": [("5% to 2.5%", replace(BASE, reverted=0.025)), ("5% to 15%", replace(BASE, reverted=0.15))],
}


def overdispersed_count(rng: random.Random, mean: float) -> int:
    """Gamma-Poisson count: most PRs get none and a few get many, as in the recorded sample."""
    rate = rng.gammavariate(COUNT_SHAPE, mean / COUNT_SHAPE)
    return rng.binomialvariate(1_000_000, min(1.0, rate / 1_000_000))


def commit(rng: random.Random, arm: str, ci: str) -> report.CommitNode:
    message = f"work\n\nHarness-Id: h_{arm}\nHarness-Arm: bench/{arm}"
    oid = f"{rng.getrandbits(160):040x}"
    return report.CommitNode(commit=report.Commit(oid=oid, message=message, statusCheckRollup=report.Rollup(state=ci)))


def make_pr(rng: random.Random, rates: Rates, number: int, arm: str) -> report.PullRequest:
    lines = max(1, round(rng.lognormvariate(math.log(rates.lines), LINES_LOG_SD)))
    merged = rng.random() < rates.merged
    closed_at = START + timedelta(hours=rng.lognormvariate(math.log(rates.hours), HOURS_LOG_SD))
    commits = [commit(rng, arm, "SUCCESS")]
    commits += [commit(rng, arm, "FAILURE") for _ in range(overdispersed_count(rng, rates.failing_ci))]
    comments = overdispersed_count(rng, lines * rates.comments_per_100 / 100)
    reviews = [report.Review(state="COMMENTED", comments=report.Count(totalCount=comments))]
    reviews += [report.Review(state="CHANGES_REQUESTED", comments=report.Count(totalCount=0))] * overdispersed_count(
        rng, rates.rounds
    )
    return report.PullRequest(
        number=number,
        title="feat: x",
        state="MERGED" if merged else "CLOSED",
        createdAt=START,
        updatedAt=closed_at,
        mergedAt=closed_at if merged else None,
        additions=lines,
        deletions=0,
        mergeCommit=report.Oid(oid=f"{rng.getrandbits(160):040x}") if merged else None,
        commits=report.CommitConnection(totalCount=len(commits), nodes=commits),
        reviews=report.ReviewConnection(totalCount=len(reviews), nodes=reviews),
    )


def reverts(rng: random.Random, rates: Rates, prs: list[report.PullRequest]) -> list[report.BaseCommit]:
    return [
        report.BaseCommit(message=f"This reverts commit {pr.mergeCommit.oid}.", committedDate=pr.mergedAt)
        for pr in prs
        if pr.mergeCommit and pr.mergedAt and rng.random() < rates.reverted
    ]


def separated(cell: str) -> bool:
    """Whether the printed interval excludes zero, which is what a reader of the report acts on."""
    match = INTERVAL_RE.search(cell)
    if match is None:
        raise ValueError(f"no interval in report cell {cell!r}")
    no_effect = 1.0 if match[1] else 0.0
    return float(match[2]) > no_effect or float(match[3]) < no_effect


def trial(rng: random.Random, treatment: Rates, n: int) -> dict[str, bool]:
    """One simulated experiment through the report's own grouping and comparison: metric to 'excludes zero'."""
    control = [make_pr(rng, BASE, i, "control") for i in range(n)]
    treated = [make_pr(rng, treatment, n + i, "treatment") for i in range(n)]
    arms = report.group_prs(control + treated).arms
    base = reverts(rng, BASE, control) + reverts(rng, treatment, treated)
    rows = report.compare_prs("bench", arms["bench/control"], arms["bench/treatment"], base)
    return {metric: separated(cell) for _, metric, cell, _ in rows}


def run_cell(name: str, treatment: Rates, n: int, trials: int) -> list[dict[str, bool]]:
    rng = random.Random(f"{name} {n}")
    return [trial(rng, treatment, n) for _ in range(trials)]


def share(flags: list[bool]) -> float:
    return sum(flags) / len(flags)


def mixing_row(second_session_hashed: float) -> list[str]:
    """Larger PRs take two sessions; the second hashes its own arm with this chance, else inherits the first's."""
    rng = random.Random(f"mixing {second_session_hashed}")
    prs: dict[str, list[report.PullRequest]] = {"control": [], "treatment": []}
    for i in range(MIXING_PRS):
        arm = rng.choice(["control", "treatment"])
        pr = make_pr(rng, BASE if arm == "control" else replace(BASE, lines=BASE.lines / 2), i, arm)
        if report.size(pr) > BASE.lines:
            second = rng.choice(["control", "treatment"]) if rng.random() < second_session_hashed else arm
            pr.commits.nodes.append(commit(rng, second, "SUCCESS"))
        prs[arm].append(pr)
    grouping = report.group_prs(prs["control"] + prs["treatment"])
    actual = median_size(prs["treatment"]) / median_size(prs["control"])
    reported = median_size(grouping.arms["bench/treatment"]) / median_size(grouping.arms["bench/control"])
    excluded = len(grouping.excluded) / MIXING_PRS
    return [f"{second_session_hashed:.0%}", f"{excluded:.0%}", f"{1 - actual:.0%}", f"{1 - reported:.0%}"]


def median_size(prs: list[report.PullRequest]) -> float:
    return statistics.median(report.size(p) for p in prs)


def markdown_table(columns: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    return [*lines, *("| " + " | ".join(r) + " |" for r in rows), ""]


def render(
    null: dict[int, list[dict[str, bool]]], effects: dict[tuple[str, str], list[float]], mixing: list[list[str]]
) -> str:
    sizes = [str(n) for n in GROUP_SIZES]
    alarm_rows = []
    for metric in SCENARIOS:
        rates = [share([t[metric] for t in null[n]]) for n in GROUP_SIZES]
        verdict = "too many" if max(rates) > MAX_FALSE_ALARM else "conservative" if min(rates) < CONSERVATIVE else "ok"
        alarm_rows.append([metric, *(f"{r:.1%}" for r in rates), verdict])
    any_row = [share([any(t.values()) for t in null[n]]) for n in GROUP_SIZES]
    alarm_rows.append(["Any row", *(f"{r:.1%}" for r in any_row), ""])
    power_rows = []
    for (metric, effect), power in effects.items():
        needed = next((str(n) for n, p in zip(GROUP_SIZES, power, strict=True) if p >= TARGET_POWER), None)
        power_rows.append([metric, effect, *(f"{p:.0%}" for p in power), needed or f"over {GROUP_SIZES[-1]}"])
    return "\n".join(
        [
            "# Report benchmark",
            "",
            (
                "Generated by `make bench`; edit `bench/report_power.py`, not this file. Simulated PRs with a known effect "
                "run through the report's own grouping and comparison code. A row detects an effect when its printed "
                "interval excludes zero, or ×1.00 for a ratio row."
            ),
            "",
            (
                "Lines, review rounds, comments and hours are drawn to match 15 recorded pallets/click PRs. The base merge "
                f"rate ({BASE.merged:.0%}), failing-CI commits ({BASE.failing_ci} per PR), revert rate "
                f"({BASE.reverted:.0%}) and the shape of the count distributions are assumptions. Metrics are drawn "
                "independently, except that comments scale with lines. Another repository's spread will move these numbers."
            ),
            "",
            "## False alarms",
            "",
            (
                f"Share of {NULL_TRIALS} experiments with no real effect where the row excludes zero. The target is 5%. "
                f"Over {MAX_FALSE_ALARM:.0%} fails the benchmark; under {CONSERVATIVE:.0%} is conservative, which misses "
                "effects but does not mislead."
            ),
            "",
            *markdown_table(["Metric", *(f"{s} PRs per arm" for s in sizes), "Verdict"], alarm_rows),
            "## Detection",
            "",
            (
                f"Share of {EFFECT_TRIALS} experiments where the changed metric's own row excludes zero, and the smallest "
                f"tested group that reaches {TARGET_POWER:.0%}."
            ),
            "",
            *markdown_table(
                ["Metric", "Real effect", *(f"{s} PRs per arm" for s in sizes), "PRs per arm needed"], power_rows
            ),
            "## PRs built over two sessions",
            "",
            (
                f"{MIXING_PRS} PRs where the treatment halves PR size and every PR over {BASE.lines:.0f} lines takes two "
                "sessions. 0% is a second session that inherits the branch's arm; 100% is one that hashes its own. In "
                "between are sessions started on `main` before switching to the branch."
            ),
            "",
            *markdown_table(
                ["Second session hashed on its own", "PRs excluded", "Real drop in median size", "Reported drop"],
                mixing,
            ),
        ]
    )


def main() -> int:
    with ProcessPoolExecutor() as pool:
        null_jobs = {n: pool.submit(run_cell, "null", BASE, n, NULL_TRIALS) for n in reversed(GROUP_SIZES)}
        effect_jobs = {
            (metric, effect): [pool.submit(run_cell, f"{metric} {effect}", r, n, EFFECT_TRIALS) for n in GROUP_SIZES]
            for metric, effects in SCENARIOS.items()
            for effect, r in effects
        }
        mixing = list(pool.map(mixing_row, [0.0, 0.25, 1.0]))
        null = {n: job.result() for n, job in null_jobs.items()}
        power = {key: [share([t[key[0]] for t in job.result()]) for job in jobs] for key, jobs in effect_jobs.items()}
    text = render(null, power, mixing)
    OUTPUT.write_text(text)
    print(text)
    failed = [m for m in SCENARIOS for n in GROUP_SIZES if share([t[m] for t in null[n]]) > MAX_FALSE_ALARM]
    if failed:
        print(f"bench: false alarms over {MAX_FALSE_ALARM:.0%} in {sorted(set(failed))}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
