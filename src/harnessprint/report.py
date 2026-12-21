"""PR outcomes from GitHub, grouped by the harness version stamped on each PR's commits."""

import html
import math
import re
import statistics
import subprocess
from collections.abc import Callable, Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import BaseModel, TypeAdapter

from harnessprint.harness import Experiment
from harnessprint.stamp import TRAILER_ARM, TRAILER_ID, TRAILER_MODEL, parse_trailer_lines
from harnessprint.stats import MIN_GROUP, interval, median_iqr, newcombe, rate, welch_difference

ABANDONED_AFTER = timedelta(days=14)
REVERT_WINDOW = timedelta(days=14)
REVERT_RE = re.compile(r"This reverts commit ([0-9a-f]{40})")
CONVENTIONAL_RE = re.compile(r"^(\w+)(\([^)]*\))?!?:")
CHORE_TYPES = {"chore", "docs", "refactor", "test", "ci", "build", "perf", "style"}

PR_QUERY = """
query($q: String!, $endCursor: String) {
  search(query: $q, type: ISSUE, first: 50, after: $endCursor) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      number title state createdAt updatedAt mergedAt additions deletions
      mergeCommit { oid }
      commits(first: 100) { totalCount nodes { commit { oid message statusCheckRollup { state } } } }
      reviews(first: 100) { totalCount nodes { state comments { totalCount } } }
    } }
  }
}
"""

HISTORY_QUERY = """
query($owner: String!, $name: String!, $since: GitTimestamp!, $endCursor: String) {
  repository(owner: $owner, name: $name) { defaultBranchRef { target { ... on Commit {
    history(first: 100, since: $since, after: $endCursor) {
      pageInfo { hasNextPage endCursor }
      nodes { message committedDate }
    }
  } } } }
}
"""


class GitHubError(RuntimeError):
    """A gh call failed or returned data of an unexpected shape."""


class Rollup(BaseModel):
    state: str


class Commit(BaseModel):
    oid: str
    message: str
    statusCheckRollup: Rollup | None


class CommitNode(BaseModel):
    commit: Commit


class Count(BaseModel):
    totalCount: int


class CommitConnection(Count):
    nodes: list[CommitNode]


class Review(BaseModel):
    state: str
    comments: Count


class ReviewConnection(Count):
    nodes: list[Review]


class Oid(BaseModel):
    oid: str


class PullRequest(BaseModel):
    number: int
    title: str
    state: str
    createdAt: datetime
    updatedAt: datetime
    mergedAt: datetime | None
    additions: int
    deletions: int
    mergeCommit: Oid | None
    commits: CommitConnection
    reviews: ReviewConnection


class BaseCommit(BaseModel):
    message: str
    committedDate: datetime


class SearchResult(BaseModel):
    nodes: list[PullRequest]


class SearchData(BaseModel):
    search: SearchResult


class SearchPage(BaseModel):
    data: SearchData


class History(BaseModel):
    nodes: list[BaseCommit]


class HistoryTarget(BaseModel):
    history: History


class BranchRef(BaseModel):
    target: HistoryTarget


class HistoryRepository(BaseModel):
    defaultBranchRef: BranchRef


class HistoryData(BaseModel):
    repository: HistoryRepository


class HistoryPage(BaseModel):
    data: HistoryData


class RepoView(BaseModel):
    nameWithOwner: str


def gh_graphql_pages(query: str, variables: dict[str, str]) -> str:
    """Every page of a paginated query, as the JSON array `gh api --paginate --slurp` prints."""
    args = ["gh", "api", "graphql", "--paginate", "--slurp", "-f", f"query={query}"]
    for key, value in variables.items():
        args += ["-f", f"{key}={value}"]
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise GitHubError(f"gh api graphql {variables} exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def parse_prs(pages: str) -> list[PullRequest]:
    return [pr for page in TypeAdapter(list[SearchPage]).validate_json(pages) for pr in page.data.search.nodes]


def parse_history(pages: str) -> list[BaseCommit]:
    adapter = TypeAdapter(list[HistoryPage])
    return [
        c for page in adapter.validate_json(pages) for c in page.data.repository.defaultBranchRef.target.history.nodes
    ]


def fetch_prs(repo: str, since: str) -> list[PullRequest]:
    return parse_prs(gh_graphql_pages(PR_QUERY, {"q": f"repo:{repo} is:pr created:>={since}"}))


def fetch_base_history(repo: str, since: str) -> list[BaseCommit]:
    owner, name = repo.split("/")
    return parse_history(gh_graphql_pages(HISTORY_QUERY, {"owner": owner, "name": name, "since": f"{since}T00:00:00Z"}))


def current_repo() -> str:
    result = subprocess.run(
        ["gh", "repo", "view", "--json", "nameWithOwner"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise GitHubError(f"gh repo view exited {result.returncode}: {result.stderr.strip()}")
    return RepoView.model_validate_json(result.stdout).nameWithOwner


def pr_type(title: str) -> str:
    match = CONVENTIONAL_RE.match(title)
    kind = match.group(1).lower() if match else ""
    return "feature" if kind == "feat" else "fix" if kind == "fix" else "chore" if kind in CHORE_TYPES else "unknown"


@dataclass(frozen=True)
class Stamp:
    harness_id: str
    model: str
    arm: str | None


@dataclass(frozen=True)
class Group:
    harness_id: str
    model: str
    arm: str | None
    prs: list[PullRequest]


@dataclass(frozen=True)
class Exclusion:
    number: int
    reason: str


@dataclass(frozen=True)
class Grouping:
    versions: list[Group]
    arms: dict[str, list[PullRequest]]
    excluded: list[Exclusion]
    unstamped: int


@dataclass(frozen=True)
class Table:
    title: str
    intro: str
    columns: list[str]
    rows: list[list[str]]


def commit_stamps(pr: PullRequest) -> set[Stamp]:
    found = set()
    for node in pr.commits.nodes:
        trailers = parse_trailer_lines(node.commit.message.rsplit("\n\n", 1)[-1])
        if TRAILER_ID in trailers:
            found.add(Stamp(trailers[TRAILER_ID], trailers.get(TRAILER_MODEL, "unknown"), trailers.get(TRAILER_ARM)))
    return found


def group_prs(prs: list[PullRequest]) -> Grouping:
    """Groups by (harness, model) in order of first PR, and separately by experiment arm."""
    versions: dict[tuple[str, str], Group] = {}
    arms: dict[str, list[PullRequest]] = {}
    excluded: list[Exclusion] = []
    unstamped = 0
    for pr in sorted(prs, key=lambda p: p.createdAt):
        # shortcut: a PR past 100 commits or reviews is excluded, not paged; page them if that happens often.
        if pr.commits.totalCount > 100 or pr.reviews.totalCount > 100:
            excluded.append(Exclusion(pr.number, "over 100 commits or reviews"))
            continue
        found = commit_stamps(pr)
        if not found:
            unstamped += 1
            continue
        stamp = next(iter(found))
        if len(found) > 1 or stamp.harness_id.startswith("mixed"):
            excluded.append(Exclusion(pr.number, "mixed harness"))
            continue
        key = (stamp.harness_id, stamp.model)
        versions.setdefault(key, Group(*key, stamp.arm, [])).prs.append(pr)
        if stamp.arm:
            arms.setdefault(stamp.arm, []).append(pr)
    return Grouping(list(versions.values()), arms, excluded, unstamped)


def reverted(pr: PullRequest, base: list[BaseCommit]) -> bool:
    if pr.mergedAt is None:
        return False
    shas = {n.commit.oid for n in pr.commits.nodes} | ({pr.mergeCommit.oid} if pr.mergeCommit else set())
    window = pr.mergedAt + REVERT_WINDOW
    return any(c.committedDate <= window and any(s in shas for s in REVERT_RE.findall(c.message)) for c in base)


def size(pr: PullRequest) -> int:
    return pr.additions + pr.deletions


def rounds(pr: PullRequest) -> float:
    return float(sum(r.state == "CHANGES_REQUESTED" for r in pr.reviews.nodes))


def comments_per_100(pr: PullRequest) -> float:
    return sum(r.comments.totalCount for r in pr.reviews.nodes) * 100 / max(1, size(pr))


def failing_ci(pr: PullRequest) -> float:
    rollups = (n.commit.statusCheckRollup for n in pr.commits.nodes)
    return float(sum(1 for r in rollups if r and r.state in ("FAILURE", "ERROR")))


def hours_to_merge(pr: PullRequest) -> float:
    if pr.mergedAt is None:
        raise ValueError(f"PR #{pr.number} is not merged")
    return (pr.mergedAt - pr.createdAt).total_seconds() / 3600


VERSION_COLUMNS = [
    "Harness",
    "Model",
    "PRs",
    "Merged (95% CI)",
    "Closed",
    "Abandoned",
    "Open",
    "Changes-requested rounds",
    "Review comments /100 lines",
    "Hours to merge",
    "Failing-CI commits",
    "Reverted ≤14d (95% CI)",
    "Median size (lines)",
    "feature/fix/chore/unknown",
    "Note",
]
COMPARISON_COLUMNS = ["Comparison", "Metric", "Difference B − A (95% CI)", "n A / n B"]


def group_row(group: Group, previous: Group | None, base: list[BaseCommit], now: datetime) -> list[str]:
    prs = group.prs
    merged = [p for p in prs if p.mergedAt]
    open_prs = [p for p in prs if p.state == "OPEN"]
    abandoned = [p for p in open_prs if now - p.updatedAt > ABANDONED_AFTER]
    median_size = statistics.median(size(p) for p in prs)
    types = [pr_type(p.title) for p in prs]
    notes = []
    if len(prs) < MIN_GROUP:
        notes.append(f"not enough data (n<{MIN_GROUP})")
    if previous and median_size < statistics.median(size(p) for p in previous.prs) / 2:
        notes.append("PRs under half the previous version's size")
    return [
        group.harness_id,
        group.model,
        str(len(prs)),
        rate(len(merged), len(prs)),
        str(sum(p.state == "CLOSED" for p in prs)),
        str(len(abandoned)),
        str(len(open_prs) - len(abandoned)),
        median_iqr([rounds(p) for p in prs]),
        median_iqr([comments_per_100(p) for p in prs]),
        median_iqr([hours_to_merge(p) for p in merged]),
        median_iqr([failing_ci(p) for p in prs]),
        rate(sum(reverted(p, base) for p in merged), len(merged)),
        f"{median_size:.0f}",
        "/".join(str(types.count(t)) for t in ("feature", "fix", "chore", "unknown")),
        "; ".join(notes),
    ]


def log_size(pr: PullRequest) -> float:
    return math.log(max(1, size(pr)))


def log_hours(pr: PullRequest) -> float:
    return math.log(max(1 / 3600, hours_to_merge(pr)))


def mean_difference(
    label: str,
    name: str,
    metric: Callable[[PullRequest], float],
    a: list[PullRequest],
    b: list[PullRequest],
    unit: str,
) -> list[str]:
    """Welch interval on the metric; with unit "ratio" the metric is a log and the row shows B / A."""
    counts = f"{len(a)} / {len(b)}"
    if len(a) < 2 or len(b) < 2:
        return [label, name, "n/a", counts]
    return [label, name, interval(*welch_difference([metric(p) for p in a], [metric(p) for p in b]), unit), counts]


def rate_difference(label: str, name: str, k_a: int, n_a: int, k_b: int, n_b: int) -> list[str]:
    if n_a == 0 or n_b == 0:
        return [label, name, "n/a", f"{n_a} / {n_b}"]
    return [label, name, interval(*newcombe(k_a, n_a, k_b, n_b), "pp"), f"{n_a} / {n_b}"]


def compare_prs(label: str, a: list[PullRequest], b: list[PullRequest], base: list[BaseCommit]) -> list[list[str]]:
    if len(a) < MIN_GROUP or len(b) < MIN_GROUP:
        return [[label, "all", f"not enough data (n<{MIN_GROUP} per group)", f"{len(a)} / {len(b)}"]]
    merged_a, merged_b = [p for p in a if p.mergedAt], [p for p in b if p.mergedAt]
    return [
        rate_difference(label, "Merged", len(merged_a), len(a), len(merged_b), len(b)),
        mean_difference(label, "Lines changed", log_size, a, b, "ratio"),
        mean_difference(label, "Changes-requested rounds", rounds, a, b, ""),
        mean_difference(label, "Review comments /100 lines", comments_per_100, a, b, ""),
        mean_difference(label, "Hours to merge", log_hours, merged_a, merged_b, "ratio"),
        mean_difference(label, "Failing-CI commits", failing_ci, a, b, ""),
        rate_difference(
            label,
            "Reverted ≤14d",
            sum(reverted(p, base) for p in merged_a),
            len(merged_a),
            sum(reverted(p, base) for p in merged_b),
            len(merged_b),
        ),
    ]


def mark_primary(rows: list[list[str]], experiment: Experiment | None) -> list[list[str]]:
    """Rows with the running experiment's pre-named primary metric tagged, so the rest read as exploratory."""
    if experiment is None:
        return rows
    prefix = f"{experiment.name}: "
    return [
        [r[0], f"{r[1]} (primary)", *r[2:]] if r[0].startswith(prefix) and r[1] == experiment.primary else r
        for r in rows
    ]


EXPLORATORY_NOTE = (
    "Judge an experiment on the row marked (primary), named in experiment.json before it started. The other rows "
    "are exploratory: with no real effect, about a quarter of experiments show at least one of them separating by "
    "chance (docs/BENCHMARK.md)."
)


def previous_versions(keys: Sequence[Hashable]) -> list[int | None]:
    """For each version, the index of the one before it with the same key, such as its experiment arm."""
    # Arms and models run side by side, so the version just before by date is often not a predecessor.
    last: dict[Hashable, int] = {}
    previous = []
    for i, key in enumerate(keys):
        previous.append(last.get(key))
        last[key] = i
    return previous


def comparison_rows(grouping: Grouping, base: list[BaseCommit], experiment: Experiment | None) -> list[list[str]]:
    """Each version against the one before it in its arm, on the same model, then each arm against its control."""
    rows: list[list[str]] = []
    versions = grouping.versions
    for b, before in zip(versions, previous_versions([(g.arm, g.model) for g in versions]), strict=True):
        if before is not None:
            a = versions[before]
            rows += compare_prs(f"{a.harness_id} → {b.harness_id} ({b.model})", a.prs, b.prs, base)
    for arm, prs in sorted(grouping.arms.items()):
        arm_experiment, _, name = arm.partition("/")
        control = grouping.arms.get(f"{arm_experiment}/control")
        if name != "control" and control is not None:
            rows += compare_prs(f"{arm_experiment}: control → {name}", control, prs, base)
    return mark_primary(rows, experiment)


def pr_tables(grouping: Grouping, base: list[BaseCommit], now: datetime, experiment: Experiment | None) -> list[Table]:
    versions = grouping.versions
    previous = previous_versions([(g.arm, g.model) for g in versions])
    rows = [
        group_row(g, None if before is None else versions[before], base, now)
        for g, before in zip(versions, previous, strict=True)
    ]
    footer = [f"Unstamped PRs (not Claude-assisted or not stamped): {grouping.unstamped}"]
    footer += [f"Excluded #{e.number}: {e.reason}" for e in grouping.excluded]
    return [
        Table(
            "PRs by harness version",
            "Rows are in order of each version's first PR. Medians show the interquartile range; "
            "rates show a Wilson 95% interval. " + " ".join(footer),
            VERSION_COLUMNS,
            rows,
        ),
        Table(
            "PR comparisons",
            "Each version against the one before it in the same experiment arm, on the same model, and each arm "
            "against its control. Rates use Newcombe's interval in percentage points; counts use a Welch interval on "
            "the mean. Lines changed and hours to merge are skewed, so they show B / A as a ratio of geometric "
            "means (×0.50 is half). Nothing is adjusted for PR size, because a harness can change PR size; Lines "
            "changed shows whether it did. "
            "An interval that spans zero, or ×1.00 for a ratio, means the data does not separate the two. "
            + EXPLORATORY_NOTE,
            COMPARISON_COLUMNS,
            comparison_rows(grouping, base, experiment),
        ),
    ]


def render_markdown(title: str, tables: list[Table]) -> str:
    lines = [f"# {title}", ""]
    for table in tables:
        lines += [f"## {table.title}", "", table.intro, ""]
        if table.rows:
            lines += ["| " + " | ".join(table.columns) + " |", "|" + "---|" * len(table.columns)]
            lines += ["| " + " | ".join(r) + " |" for r in table.rows]
        else:
            lines.append("No rows.")
        lines.append("")
    return "\n".join(lines)


def render_html(title: str, tables: list[Table]) -> str:
    parts = [
        (
            f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            "<style>body{font:14px system-ui;margin:2rem}table{border-collapse:collapse;margin-bottom:2rem}"
            "th,td{border:1px solid #ccc;padding:4px 8px;text-align:left}</style></head><body>"
            f"<h1>{html.escape(title)}</h1>"
        )
    ]
    for table in tables:
        head = "".join(f"<th>{html.escape(c)}</th>" for c in table.columns)
        body = "".join("<tr>" + "".join(f"<td>{html.escape(v)}</td>" for v in r) + "</tr>" for r in table.rows)
        parts.append(
            f"<h2>{html.escape(table.title)}</h2><p>{html.escape(table.intro)}</p>"
            + (
                f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
                if table.rows
                else "<p>No rows.</p>"
            )
        )
    parts.append("</body></html>\n")
    return "".join(parts)
