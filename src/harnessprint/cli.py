"""Command line: stamp sessions and commits, show a commit's harness, report PR outcomes."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from harnessprint import report, stamp, telemetry
from harnessprint.harness import HarnessError, git, load_experiment, shared_components, state_dir

app = typer.Typer(no_args_is_help=True)
stamp_app = typer.Typer(no_args_is_help=True, help="Hook entry points.")
app.add_typer(stamp_app, name="stamp")


def required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise HarnessError(f"{name} is not set; this command runs from a Claude Code hook")
    return value


@stamp_app.command("session")
def stamp_session() -> None:
    """SessionStart hook: reads the hook JSON on stdin."""
    hook_input = stamp.SessionStartInput.model_validate_json(sys.stdin.read())
    session = stamp.stamp_session(
        state_dir(),
        hook_input,
        Path(required_env("CLAUDE_PROJECT_DIR")),
        Path.home(),
        Path(required_env("CLAUDE_ENV_FILE")),
    )
    if session is None:
        return
    context = stamp.arm_context(session)
    if context is not None:
        output = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}
        typer.echo(json.dumps(output))


@stamp_app.command("commit")
def stamp_commit(message_file: Path) -> None:
    """prepare-commit-msg git hook."""
    stamp.stamp_commit(state_dir(), message_file, Path.home())


@app.command()
def install() -> None:
    """Install the prepare-commit-msg git hook in the current repository."""
    typer.echo(f"Installed {stamp.install_git_hook(Path.cwd(), sys.executable)}")


@app.command()
def show(commit: str) -> None:
    """Print the harness components recorded for a commit."""
    trailers = stamp.read_trailers(Path.cwd(), commit)
    if stamp.TRAILER_ID not in trailers:
        typer.echo(f"{commit}: no {stamp.TRAILER_ID} trailer (not made in a stamped Claude Code session)")
        raise typer.Exit(1)
    for key in (stamp.TRAILER_ID, stamp.TRAILER_ARM, stamp.TRAILER_MODEL, stamp.TRAILER_CLIENT):
        if key in trailers:
            typer.echo(f"{key}: {trailers[key]}")
    for hid in trailers[stamp.TRAILER_ID].removeprefix("mixed ").split():
        typer.echo(f"\n{hid}")
        components = stamp.load_manifest(state_dir(), hid)
        shared = shared_components(components)
        for name, digest in sorted(components.items()):
            typer.echo(f"  {digest}  {name}{'' if name in shared else '  (local, not in the ID)'}")


@app.command("report")
def report_command(
    since: Annotated[str, typer.Option(help="Earliest PR creation and session start date, YYYY-MM-DD.")],
    out: Annotated[Path, typer.Option(help="Directory for harnessprint-report.md and .html.")],
) -> None:
    """Report PR outcomes from GitHub and this machine's session telemetry, per harness version."""
    start = datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=UTC)
    repo = report.current_repo()
    project = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    grouping = report.group_prs(report.fetch_prs(repo, since))
    experiment = load_experiment(project)
    tables = report.pr_tables(grouping, report.fetch_base_history(repo, since), datetime.now(UTC), experiment)
    tables += telemetry.session_tables(state_dir(), project, start, experiment)
    title = f"Harnessprint report: {repo} since {since}"
    out.mkdir(parents=True, exist_ok=True)
    markdown = report.render_markdown(title, tables)
    (out / "harnessprint-report.md").write_text(markdown)
    (out / "harnessprint-report.html").write_text(report.render_html(title, tables))
    typer.echo(markdown)


@app.command()
def collect(port: Annotated[int, typer.Option(help="Port for the OTLP/HTTP receiver.")] = 4318) -> None:
    """Receive Claude Code telemetry over OTLP/HTTP JSON and keep per-session sums."""
    telemetry.serve(state_dir(), port)


@app.command("enable-telemetry")
def enable_telemetry() -> None:
    """Point this repo's Claude Code sessions at `harnessprint collect`, via .claude/settings.local.json."""
    repo = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    path = telemetry.enable_telemetry(repo)
    typer.echo(f"Wrote telemetry env to {path}; start `harnessprint collect`, then a new Claude Code session.")
    if not git_ignored(repo, path):
        typer.echo(f"Warning: {path} is not gitignored; it is personal and should stay out of commits.")


def git_ignored(repo: Path, path: Path) -> bool:
    return subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=repo, check=False).returncode == 0
