"""Command line: stamp sessions and commits, show a commit's harness, report PR outcomes."""

import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import typer

from hindsight import report, stamp
from hindsight.harness import HarnessError, state_dir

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
    typer.echo(f"Hindsight: harness {session.harness_id}")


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
    for key in (stamp.TRAILER_ID, stamp.TRAILER_MODEL, stamp.TRAILER_CLIENT):
        typer.echo(f"{key}: {trailers.get(key, 'unknown')}")
    for hid in trailers[stamp.TRAILER_ID].removeprefix("mixed ").split():
        typer.echo(f"\n{hid}")
        for name, digest in sorted(stamp.load_manifest(state_dir(), hid).items()):
            typer.echo(f"  {digest}  {name}")


@app.command("report")
def report_command(
    since: Annotated[str, typer.Option(help="Earliest PR creation date, YYYY-MM-DD.")],
    out: Annotated[Path, typer.Option(help="Directory for hindsight-report.md and .html.")],
) -> None:
    """Report PR outcomes per harness version, from GitHub via the gh CLI."""
    datetime.strptime(since, "%Y-%m-%d")
    repo = report.current_repo()
    groups, excluded, unstamped = report.group_prs(report.fetch_prs(repo, since))
    rows = report.build_rows(groups, report.fetch_base_history(repo, since), datetime.now(UTC))
    out.mkdir(parents=True, exist_ok=True)
    markdown = report.render_markdown(repo, since, rows, excluded, unstamped)
    (out / "hindsight-report.md").write_text(markdown)
    (out / "hindsight-report.html").write_text(report.render_html(repo, since, rows, excluded, unstamped))
    typer.echo(markdown)
