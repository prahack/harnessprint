"""Local OTLP/HTTP JSON receiver for Claude Code metrics, kept as per-session sums with no identity attributes."""

import json
import math
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from pydantic import BaseModel, ValidationError

from harnessprint.harness import Experiment
from harnessprint.report import EXPLORATORY_NOTE, Table, mark_primary, previous_versions
from harnessprint.stamp import Session
from harnessprint.stats import MIN_GROUP, interval, median_iqr, welch_difference

DELTA = 1
METRICS_PATH = "/v1/metrics"
TELEMETRY_ENV = {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_METRICS_PROTOCOL": "http/json",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "http://localhost:4318/v1/metrics",
    "OTEL_METRICS_INCLUDE_ACCOUNT_UUID": "false",
}


class TelemetryError(ValueError):
    """An OTLP payload this receiver cannot sum correctly."""


class AnyValue(BaseModel):
    stringValue: str | None = None


class KeyValue(BaseModel):
    key: str
    value: AnyValue


class DataPoint(BaseModel):
    attributes: list[KeyValue] = []
    asDouble: float | None = None
    asInt: int | None = None


class Sum(BaseModel):
    aggregationTemporality: int
    dataPoints: list[DataPoint]


class Metric(BaseModel):
    name: str
    sum: Sum | None = None


class ScopeMetrics(BaseModel):
    metrics: list[Metric] = []


class Resource(BaseModel):
    attributes: list[KeyValue] = []


class ResourceMetrics(BaseModel):
    resource: Resource = Resource()
    scopeMetrics: list[ScopeMetrics] = []


class MetricsRequest(BaseModel):
    resourceMetrics: list[ResourceMetrics] = []


class SessionTelemetry(BaseModel):
    cost_usd: float
    tokens: float
    active_seconds: float
    commits: float
    lines: float
    edits_accepted: float
    edits_rejected: float


EMPTY = SessionTelemetry(cost_usd=0, tokens=0, active_seconds=0, commits=0, lines=0, edits_accepted=0, edits_rejected=0)
SUMMED = {
    "claude_code.cost.usage": "cost_usd",
    "claude_code.token.usage": "tokens",
    "claude_code.active_time.total": "active_seconds",
    "claude_code.commit.count": "commits",
    "claude_code.lines_of_code.count": "lines",
}
EDIT_DECISION = "claude_code.code_edit_tool.decision"


def attribute(attributes: list[KeyValue], key: str) -> str | None:
    return next((a.value.stringValue for a in attributes if a.key == key), None)


def field_for(metric: str, point: DataPoint) -> str | None:
    if metric in SUMMED:
        return SUMMED[metric]
    if metric == EDIT_DECISION:
        decision = attribute(point.attributes, "decision")
        return {"accept": "edits_accepted", "reject": "edits_rejected"}.get(decision or "")
    return None


def sums_by_session(request: MetricsRequest) -> dict[str, dict[str, float]]:
    """Adds up Claude Code delta counters per `session.id`; every other attribute is dropped here."""
    sums: dict[str, dict[str, float]] = {}
    for resource in request.resourceMetrics:
        resource_session = attribute(resource.resource.attributes, "session.id")
        for metric in (m for scope in resource.scopeMetrics for m in scope.metrics):
            if metric.sum is None or not metric.name.startswith("claude_code."):
                continue
            if metric.sum.aggregationTemporality != DELTA:
                raise TelemetryError(
                    f"{metric.name}: aggregationTemporality {metric.sum.aggregationTemporality}, expected delta (1); "
                    "unset OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE"
                )
            for point in metric.sum.dataPoints:
                session = attribute(point.attributes, "session.id") or resource_session
                field = field_for(metric.name, point)
                if session is None or field is None:
                    continue
                value = point.asDouble if point.asDouble is not None else float(point.asInt or 0)
                sums.setdefault(session, {})
                sums[session][field] = sums[session].get(field, 0.0) + value
    return sums


def telemetry_path(state: Path, session_id: str) -> Path:
    return state / "telemetry" / f"{session_id}.json"


def load_telemetry(state: Path, session_id: str) -> SessionTelemetry | None:
    path = telemetry_path(state, session_id)
    return SessionTelemetry.model_validate_json(path.read_text()) if path.is_file() else None


def ingest(state: Path, body: bytes) -> int:
    """Adds one OTLP export to the per-session files; returns how many sessions it touched."""
    try:
        request = MetricsRequest.model_validate_json(body)
    except ValidationError as error:
        raise TelemetryError(f"not an OTLP JSON ExportMetricsServiceRequest: {error}") from error
    sums = sums_by_session(request)
    for session_id, fields in sums.items():
        current = load_telemetry(state, session_id) or EMPTY
        updated = current.model_copy(update={k: getattr(current, k) + v for k, v in fields.items()})
        path = telemetry_path(state, session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated.model_dump_json(indent=2) + "\n")
    return len(sums)


def log(event: str, fields: dict[str, object]) -> None:
    print(json.dumps({"event": event, **fields}), file=sys.stderr, flush=True)


def serve(state: Path, port: int) -> None:
    """Receives OTLP/HTTP JSON metrics on localhost until interrupted."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != METRICS_PATH:
                self.reply(404, {"error": f"only {METRICS_PATH} is served"})
                return
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self.reply(415, {"error": "set OTEL_EXPORTER_OTLP_METRICS_PROTOCOL=http/json"})
                return
            body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
            try:
                sessions = ingest(state, body)
            except TelemetryError as error:
                log("export_rejected", {"error": str(error)})
                self.reply(400, {"error": str(error)})
                return
            log("export_received", {"sessions": sessions, "bytes": len(body)})
            self.reply(200, {})

        def reply(self, status: int, payload: dict[str, str]) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = HTTPServer(("127.0.0.1", port), Handler)
    log("listening", {"endpoint": f"http://localhost:{port}{METRICS_PATH}", "state": str(state)})
    server.serve_forever()


def enable_telemetry(repo: Path) -> Path:
    """Merges the telemetry env vars into the repo's .claude/settings.local.json; refuses to change a set value."""
    path = repo / ".claude" / "settings.local.json"
    settings = json.loads(path.read_text()) if path.is_file() else {}
    if not isinstance(settings, dict):
        raise TelemetryError(f"{path} is not a JSON object")
    env = settings.setdefault("env", {})
    clashes = {k: env[k] for k, v in TELEMETRY_ENV.items() if k in env and env[k] != v}
    if clashes:
        raise TelemetryError(f"{path} already sets {clashes}; change them by hand")
    env.update(TELEMETRY_ENV)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n")
    return path


def local_sessions(state: Path, project: Path, since: datetime) -> list[tuple[str, Session]]:
    """Sessions this machine stamped in the project since the date, oldest first."""
    found = []
    for path in sorted((state / "sessions").glob("*.json")):
        session = Session.model_validate_json(path.read_text())
        if session.project == str(project) and datetime.fromisoformat(session.started_at) >= since:
            found.append((path.stem, session))
    return sorted(found, key=lambda item: item[1].started_at)


def rejection_share(t: SessionTelemetry) -> float | None:
    decided = t.edits_accepted + t.edits_rejected
    return t.edits_rejected / decided if decided else None


SESSION_COLUMNS = [
    "Harness",
    "Sessions",
    "With telemetry",
    "Cost USD /session",
    "Active min /session",
    "Tokens /session",
    "Commits /session",
    "Edit rejection share /session",
    "Note",
]


def session_comparison(label: str, a: list[SessionTelemetry], b: list[SessionTelemetry]) -> list[list[str]]:
    if len(a) < MIN_GROUP or len(b) < MIN_GROUP:
        return [[label, "all", f"not enough data (n<{MIN_GROUP} sessions with telemetry)", f"{len(a)} / {len(b)}"]]
    rows = []
    # Skewed like PR hours, so compared as ratios. shortcut: zero is floored at $0.001 and 1 s, which a session
    # with telemetry rarely reaches; revisit if zero-cost sessions show up in real data.
    for name, ya, yb in (
        ("Cost USD", [math.log(max(t.cost_usd, 0.001)) for t in a], [math.log(max(t.cost_usd, 0.001)) for t in b]),
        (
            "Active minutes",
            [math.log(max(t.active_seconds, 1)) for t in a],
            [math.log(max(t.active_seconds, 1)) for t in b],
        ),
    ):
        rows.append([label, name, interval(*welch_difference(ya, yb), "ratio"), f"{len(a)} / {len(b)}"])
    ra = [s for s in map(rejection_share, a) if s is not None]
    rb = [s for s in map(rejection_share, b) if s is not None]
    if len(ra) >= 2 and len(rb) >= 2:
        rows.append(
            [label, "Edit rejection share", interval(*welch_difference(ra, rb), "pp"), f"{len(ra)} / {len(rb)}"]
        )
    return rows


def session_tables(state: Path, project: Path, since: datetime, experiment: Experiment | None) -> list[Table]:
    """Per-harness session telemetry on this machine, plus version comparisons within an arm and arm comparisons."""
    groups: dict[str, list[SessionTelemetry | None]] = {}
    arms: dict[str, list[SessionTelemetry]] = {}
    version_arms: dict[str, str | None] = {}
    for session_id, session in local_sessions(state, project, since):
        telemetry = load_telemetry(state, session_id)
        arm = f"{session.arm.experiment}/{session.arm.name}" if session.arm else None
        groups.setdefault(session.harness_id, []).append(telemetry)
        version_arms.setdefault(session.harness_id, arm)
        if arm and telemetry:
            arms.setdefault(arm, []).append(telemetry)
    rows = []
    for hid, entries in groups.items():
        known = [t for t in entries if t is not None]
        shares = [s for s in map(rejection_share, known) if s is not None]
        rows.append(
            [
                hid,
                str(len(entries)),
                str(len(known)),
                median_iqr([t.cost_usd for t in known]),
                median_iqr([t.active_seconds / 60 for t in known]),
                median_iqr([t.tokens for t in known]),
                median_iqr([t.commits for t in known]),
                median_iqr(shares),
                f"not enough data (n<{MIN_GROUP})" if len(known) < MIN_GROUP else "",
            ]
        )
    with_data = {hid: [t for t in ts if t is not None] for hid, ts in groups.items()}
    hids = list(with_data)
    comparisons = []
    for hid, before in zip(hids, previous_versions(list(version_arms.values())), strict=True):
        if before is not None:
            comparisons += session_comparison(f"{hids[before]} → {hid}", with_data[hids[before]], with_data[hid])
    for arm_key, arm_sessions in sorted(arms.items()):
        arm_experiment, _, name = arm_key.partition("/")
        control = arms.get(f"{arm_experiment}/control")
        if name != "control" and control is not None:
            comparisons += session_comparison(f"{arm_experiment}: control → {name}", control, arm_sessions)
    return [
        Table(
            "Sessions on this machine",
            "From `harnessprint collect`. A session is one observation, so edit rejection is averaged per session first.",
            SESSION_COLUMNS,
            rows,
        ),
        Table(
            "Session comparisons",
            "Welch 95% interval on per-session values. Cost and active minutes are skewed, so they show B / A as a "
            "ratio of geometric means. An interval that spans zero, or ×1.00 for a ratio, means no separation. "
            + EXPLORATORY_NOTE,
            ["Comparison", "Metric", "Difference B − A (95% CI)", "n A / n B"],
            mark_primary(comparisons, experiment),
        ),
    ]
