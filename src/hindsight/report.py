"""PR outcomes from GitHub, grouped by the harness version stamped on each PR's commits."""

import html
import re
import statistics
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import BaseModel, TypeAdapter

from hindsight.stamp import TRAILER_ID, TRAILER_MODEL, parse_trailer_lines

MIN_PRS = 20
ABANDONED_AFTER = timedelta(days=14)
REVERT_WINDOW = timedelta(days=14)
Z_95 = statistics.NormalDist().inv_cdf(0.975)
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


def wilson(k: int, n: int) -> tuple[float, float]:
    """Wilson score 95% interval for k successes in n trials."""
    p = k / n
    centre = (p + Z_95**2 / (2 * n)) / (1 + Z_95**2 / n)
    half = Z_95 * ((p * (1 - p) / n + Z_95**2 / (4 * n * n)) ** 0.5) / (1 + Z_95**2 / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def median_iqr(values: list[float]) -> str:
    if not values:
        return "n/a"
    if len(values) == 1:
        return f"{values[0]:.1f}"
    q1, q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    return f"{q2:.1f} ({q1:.1f}–{q3:.1f})"


def rate(k: int, n: int) -> str:
    if n == 0:
        return "n/a"
    low, high = wilson(k, n)
    return f"{k}/{n} ({low:.0%}–{high:.0%})"


def pr_type(title: str) -> str:
    match = CONVENTIONAL_RE.match(title)
    kind = match.group(1).lower() if match else ""
    return "feature" if kind == "feat" else "fix" if kind == "fix" else "chore" if kind in CHORE_TYPES else "unknown"


@dataclass(frozen=True)
class Group:
    harness_id: str
    model: str
    prs: list[PullRequest]


@dataclass(frozen=True)
class Exclusion:
    number: int
    reason: str


def stamps(pr: PullRequest) -> set[tuple[str, str]]:
    found = set()
    for node in pr.commits.nodes:
        trailers = parse_trailer_lines(node.commit.message.rsplit("\n\n", 1)[-1])
        if TRAILER_ID in trailers:
            found.add((trailers[TRAILER_ID], trailers.get(TRAILER_MODEL, "unknown")))
    return found


def group_prs(prs: list[PullRequest]) -> tuple[list[Group], list[Exclusion], int]:
    """Groups by (harness, model) in order of first PR; returns groups, exclusions, unstamped count."""
    groups: dict[tuple[str, str], list[PullRequest]] = {}
    excluded: list[Exclusion] = []
    unstamped = 0
    for pr in sorted(prs, key=lambda p: p.createdAt):
        # shortcut: a PR past 100 commits or reviews is excluded, not paged; page them if that happens often.
        if pr.commits.totalCount > 100 or pr.reviews.totalCount > 100:
            excluded.append(Exclusion(pr.number, "over 100 commits or reviews"))
            continue
        found = stamps(pr)
        if not found:
            unstamped += 1
        elif len(found) > 1 or next(iter(found))[0].startswith("mixed"):
            excluded.append(Exclusion(pr.number, "mixed harness"))
        else:
            groups.setdefault(next(iter(found)), []).append(pr)
    return [Group(h, m, ps) for (h, m), ps in groups.items()], excluded, unstamped


def reverted(pr: PullRequest, base: list[BaseCommit]) -> bool:
    if pr.mergedAt is None:
        return False
    shas = {n.commit.oid for n in pr.commits.nodes} | ({pr.mergeCommit.oid} if pr.mergeCommit else set())
    window = pr.mergedAt + REVERT_WINDOW
    return any(c.committedDate <= window and any(s in shas for s in REVERT_RE.findall(c.message)) for c in base)


COLUMNS = [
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


def group_row(group: Group, previous: Group | None, base: list[BaseCommit], now: datetime) -> list[str]:
    prs = group.prs
    merged = [p for p in prs if p.mergedAt]
    closed = [p for p in prs if p.state == "CLOSED"]
    open_prs = [p for p in prs if p.state == "OPEN"]
    abandoned = [p for p in open_prs if now - p.updatedAt > ABANDONED_AFTER]
    size = statistics.median(p.additions + p.deletions for p in prs)
    types = [pr_type(p.title) for p in prs]
    notes = []
    if len(prs) < MIN_PRS:
        notes.append(f"not enough data (n<{MIN_PRS})")
    if previous and size < statistics.median(p.additions + p.deletions for p in previous.prs) / 2:
        notes.append("PRs under half the previous version's size")
    return [
        group.harness_id,
        group.model,
        str(len(prs)),
        rate(len(merged), len(prs)),
        str(len(closed)),
        str(len(abandoned)),
        str(len(open_prs) - len(abandoned)),
        median_iqr([sum(r.state == "CHANGES_REQUESTED" for r in p.reviews.nodes) for p in prs]),
        median_iqr(
            [sum(r.comments.totalCount for r in p.reviews.nodes) * 100 / max(1, p.additions + p.deletions) for p in prs]
        ),
        median_iqr([(p.mergedAt - p.createdAt).total_seconds() / 3600 for p in prs if p.mergedAt]),
        median_iqr(
            [
                sum(
                    1
                    for n in p.commits.nodes
                    if n.commit.statusCheckRollup and n.commit.statusCheckRollup.state in ("FAILURE", "ERROR")
                )
                for p in prs
            ]
        ),
        rate(sum(reverted(p, base) for p in merged), len(merged)),
        f"{size:.0f}",
        "/".join(str(types.count(t)) for t in ("feature", "fix", "chore", "unknown")),
        "; ".join(notes),
    ]


def build_rows(groups: list[Group], base: list[BaseCommit], now: datetime) -> list[list[str]]:
    return [group_row(g, groups[i - 1] if i else None, base, now) for i, g in enumerate(groups)]


def render_markdown(repo: str, since: str, rows: list[list[str]], excluded: list[Exclusion], unstamped: int) -> str:
    lines = [
        f"# Hindsight report: {repo} since {since}",
        "",
        "Rows are in order of each version's first PR. Compare a row only with the one above it.",
        "Medians show the interquartile range in brackets; rates show a Wilson 95% interval.",
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
        *("| " + " | ".join(r) + " |" for r in rows),
        "",
        f"PRs without a harness stamp (not Claude-assisted or not stamped): {unstamped}",
        f"Excluded: {len(excluded)}" + "".join(f"\n- #{e.number}: {e.reason}" for e in excluded),
        "",
    ]
    return "\n".join(lines)


def render_html(repo: str, since: str, rows: list[list[str]], excluded: list[Exclusion], unstamped: int) -> str:
    head = "".join(f"<th>{html.escape(c)}</th>" for c in COLUMNS)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(v)}</td>" for v in r) + "</tr>" for r in rows)
    items = "".join(f"<li>#{e.number}: {html.escape(e.reason)}</li>" for e in excluded)
    title = html.escape(f"Hindsight report: {repo} since {since}")
    return (
        f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
        "<style>body{font:14px system-ui;margin:2rem}table{border-collapse:collapse}"
        "th,td{border:1px solid #ccc;padding:4px 8px;text-align:left}</style></head><body>"
        f"<h1>{title}</h1><p>Rows are in order of each version's first PR. Compare a row only with the one above it. "
        "Medians show the interquartile range in brackets; rates show a Wilson 95% interval.</p>"
        f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
        f"<p>PRs without a harness stamp: {unstamped}</p><p>Excluded: {len(excluded)}</p><ul>{items}</ul>"
        "</body></html>\n"
    )
