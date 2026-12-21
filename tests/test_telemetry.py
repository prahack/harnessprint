import json
import socket
import threading
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest

from harnessprint import report, telemetry
from harnessprint.harness import PRIMARY_METRICS, Arm, Experiment
from harnessprint.stamp import Session, save_session

FIXTURES = Path(__file__).parent / "fixtures"
COMMIT_SESSION = "2b0a049b-1899-4978-aa6f-c7888ca3cd2d"
EDIT_SESSION = "136a632a-d349-45a1-8127-e08b1eea33fa"


def recorded_exports() -> list[str]:
    """Claude Code 2.1.224 OTLP/JSON exports from two real sessions, identity attributes stripped."""
    return (FIXTURES / "otlp_metrics.jsonl").read_text().splitlines()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def test_recorded_exports_sum_per_session(tmp_path: Path) -> None:
    for body in recorded_exports():
        telemetry.ingest(tmp_path, body.encode())
    committed = telemetry.load_telemetry(tmp_path, COMMIT_SESSION)
    edited = telemetry.load_telemetry(tmp_path, EDIT_SESSION)
    assert committed and edited
    assert committed.commits == 1 and committed.cost_usd > 0 and committed.tokens > 0
    assert edited.edits_accepted == 1 and edited.edits_rejected == 0


def test_identity_attributes_never_reach_disk(tmp_path: Path) -> None:
    body = next(json.loads(b) for b in recorded_exports() if "claude_code.cost.usage" in b)
    metrics = body["resourceMetrics"][0]["scopeMetrics"][0]["metrics"]
    point = next(m for m in metrics if m["name"] == "claude_code.cost.usage")["sum"]["dataPoints"][0]
    point["attributes"].append({"key": "user.email", "value": {"stringValue": "dev@example.com"}})
    telemetry.ingest(tmp_path, json.dumps(body).encode())
    stored = "".join(p.read_text() for p in (tmp_path / "telemetry").glob("*.json"))
    assert stored and "example.com" not in stored


def test_cumulative_temporality_is_refused(tmp_path: Path) -> None:
    body = recorded_exports()[0].replace('"aggregationTemporality":1', '"aggregationTemporality":2')
    with pytest.raises(telemetry.TelemetryError, match="expected delta"):
        telemetry.ingest(tmp_path, body.encode())


def test_collector_accepts_otlp_json_over_http(tmp_path: Path) -> None:
    port = free_port()
    threading.Thread(target=telemetry.serve, args=(tmp_path, port), daemon=True).start()
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/metrics",
        data=recorded_exports()[-1].encode(),
        headers={"Content-Type": "application/json"},
    )
    for _ in range(50):
        try:
            with urllib.request.urlopen(request, timeout=2) as response:
                assert response.status == 200
                break
        except ConnectionRefusedError:
            threading.Event().wait(0.05)
    assert list((tmp_path / "telemetry").glob("*.json"))


def test_session_tables_group_this_machines_sessions_by_harness(tmp_path: Path) -> None:
    project = tmp_path / "repo"
    for i in range(3):
        sid = f"s{i}"
        arm = Arm(experiment="rule", name="control" if i else "strict", path=None)
        session = Session(
            harness_id="h_aaaaaaaaaaaa",
            project=str(project),
            arm=arm,
            model=None,
            claude_code_version="2.1.224",
            started_at=datetime(2026, 12, 10, tzinfo=UTC).isoformat(),
        )
        save_session(tmp_path, sid, session)
        recorded = json.loads(recorded_exports()[-1])
        for rm in recorded["resourceMetrics"]:
            for sm in rm["scopeMetrics"]:
                for m in sm["metrics"]:
                    for p in m.get("sum", {}).get("dataPoints", []):
                        for a in p["attributes"]:
                            if a["key"] == "session.id":
                                a["value"]["stringValue"] = sid
        telemetry.ingest(tmp_path, json.dumps(recorded).encode())
    sessions, comparisons = telemetry.session_tables(tmp_path, project, datetime(2026, 12, 1, tzinfo=UTC), None)
    assert [r[:3] for r in sessions.rows] == [["h_aaaaaaaaaaaa", "3", "3"]]
    assert comparisons.rows == [
        ["rule: control → strict", "all", "not enough data (n<20 sessions with telemetry)", "2 / 1"]
    ]


def test_session_versions_compare_only_within_their_own_arm(tmp_path: Path) -> None:
    for i, (harness_id, arm) in enumerate([("h_c1", "control"), ("h_s1", "strict"), ("h_c2", "control")]):
        session = Session(
            harness_id=harness_id,
            project=str(tmp_path),
            arm=Arm(experiment="rule", name=arm, path=None),
            model=None,
            claude_code_version="2.1.224",
            started_at=datetime(2026, 12, 10, i, tzinfo=UTC).isoformat(),
        )
        save_session(tmp_path, f"s{i}", session)
    _, comparisons = telemetry.session_tables(tmp_path, tmp_path, datetime(2026, 12, 1, tzinfo=UTC), None)
    assert [r[0] for r in comparisons.rows] == ["h_c1 → h_c2"]


def test_enable_telemetry_refuses_to_overwrite_a_different_value(tmp_path: Path) -> None:
    path = telemetry.enable_telemetry(tmp_path)
    assert json.loads(path.read_text())["env"]["OTEL_EXPORTER_OTLP_METRICS_PROTOCOL"] == "http/json"
    path.write_text(json.dumps({"env": {"OTEL_METRICS_EXPORTER": "console"}}))
    with pytest.raises(telemetry.TelemetryError, match="already sets"):
        telemetry.enable_telemetry(tmp_path)


def test_session_comparison_shows_cost_and_time_as_ratios_and_marks_the_primary() -> None:
    def sessions(cost: float) -> list[telemetry.SessionTelemetry]:
        return [
            telemetry.EMPTY.model_copy(
                update={"cost_usd": cost * (1 + i % 3), "active_seconds": 600.0 + i, "edits_accepted": 3.0}
            )
            for i in range(20)
        ]

    rows = telemetry.session_comparison("rule: control → strict", sessions(1.0), sessions(0.5))
    experiment = Experiment(name="rule", primary="Cost USD", arms={"control": None, "strict": "s.md"})
    marked = report.mark_primary(rows, experiment)
    assert [r[1] for r in marked] == ["Cost USD (primary)", "Active minutes", "Edit rejection share"]
    assert {r[1] for r in rows} <= set(PRIMARY_METRICS)
    assert marked[0][2].startswith("×0.50 (×0.") and marked[1][2].startswith("×1.00 (")
