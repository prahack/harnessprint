"""Stamp Claude Code sessions with their harness ID and carry it onto commits as trailers."""

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from hindsight.harness import (
    HarnessError,
    claude_code_version,
    collect_manifest,
    enabled_plugins,
    git,
    harness_id,
)

SESSION_ENV = "HINDSIGHT_SESSION"
TRAILER_ID = "Harness-Id"
TRAILER_MODEL = "Harness-Model"
TRAILER_CLIENT = "Harness-Claude-Code"


class SessionStartInput(BaseModel):
    session_id: str
    source: str
    model: str | None = None


class Session(BaseModel):
    harness_id: str
    project: str
    model: str | None
    claude_code_version: str
    started_at: str


def save_manifest(state: Path, components: dict[str, str]) -> str:
    hid = harness_id(components)
    path = state / "manifests" / f"{hid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(components, indent=2, sort_keys=True) + "\n")
    return hid


def load_manifest(state: Path, hid: str) -> dict[str, str]:
    path = state / "manifests" / f"{hid}.json"
    if not path.is_file():
        raise HarnessError(f"manifest {hid} is not on this machine (looked in {path})")
    return TypeAdapter(dict[str, str]).validate_json(path.read_text())


def session_path(state: Path, session_id: str) -> Path:
    return state / "sessions" / f"{session_id}.json"


def load_session(state: Path, session_id: str) -> Session:
    path = session_path(state, session_id)
    if not path.is_file():
        raise HarnessError(f"session {session_id} has no state file at {path}; did the SessionStart hook run?")
    return Session.model_validate_json(path.read_text())


def save_session(state: Path, session_id: str, session: Session) -> None:
    path = session_path(state, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(session.model_dump_json(indent=2) + "\n")


def current_harness(state: Path, project: Path, home: Path) -> str:
    return save_manifest(state, collect_manifest(project, home, enabled_plugins(project)))


def stamp_session(state: Path, hook_input: SessionStartInput, project_dir: Path, home: Path, env_file: Path) -> Session:
    """SessionStart: fingerprint the harness, record the session, export its ID to Claude's Bash commands."""
    project = Path(git(project_dir, "rev-parse", "--show-toplevel").strip())
    session = Session(
        harness_id=current_harness(state, project, home),
        project=str(project),
        model=hook_input.model,
        claude_code_version=claude_code_version(),
        started_at=datetime.now(UTC).isoformat(),
    )
    save_session(state, hook_input.session_id, session)
    with env_file.open("a") as f:
        f.write(f"export {SESSION_ENV}={hook_input.session_id}\n")
    return session


def commit_trailers(state: Path, session_id: str, home: Path) -> list[str]:
    """Trailers for a commit made in this session; mixed if the harness changed since it started."""
    session = load_session(state, session_id)
    now = current_harness(state, Path(session.project), home)
    hid = session.harness_id if now == session.harness_id else f"mixed {session.harness_id} {now}"
    trailers = [f"{TRAILER_ID}: {hid}", f"{TRAILER_CLIENT}: {session.claude_code_version}"]
    if session.model:
        trailers.append(f"{TRAILER_MODEL}: {session.model}")
    return trailers


def stamp_commit(state: Path, message_file: Path, home: Path) -> list[str]:
    """prepare-commit-msg: add Harness-* trailers when the commit comes from a Claude Code session."""
    session_id = os.environ.get(SESSION_ENV)
    if not session_id:
        return []
    trailers = commit_trailers(state, session_id, home)
    args = ["git", "interpret-trailers", "--in-place", "--if-exists", "replace"]
    for trailer in trailers:
        args += ["--trailer", trailer]
    result = subprocess.run([*args, str(message_file)], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise HarnessError(f"git interpret-trailers exited {result.returncode}: {result.stderr.strip()}")
    return trailers


def read_trailers(repo: Path, commit: str) -> dict[str, str]:
    message = git(repo, "log", "-1", "--format=%B", commit)
    result = subprocess.run(
        ["git", "interpret-trailers", "--parse"], input=message, capture_output=True, text=True, check=False, cwd=repo
    )
    if result.returncode != 0:
        raise HarnessError(f"git interpret-trailers --parse exited {result.returncode}: {result.stderr.strip()}")
    return parse_trailer_lines(result.stdout)


def parse_trailer_lines(text: str) -> dict[str, str]:
    pairs = (line.split(":", 1) for line in text.splitlines() if ":" in line)
    return {k.strip(): v.strip() for k, v in pairs}


HOOK_SCRIPT = """#!/bin/sh
# Installed by hindsight: adds Harness-* trailers to commits made inside a Claude Code session.
[ -n "${env}" ] || exit 0
exec "{python}" -m hindsight stamp commit "$1"
"""


def install_git_hook(repo: Path, python: str) -> Path:
    """Write prepare-commit-msg into the repo's hooks dir; refuse to overwrite an existing hook."""
    hooks = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks").strip())
    hook = hooks / "prepare-commit-msg"
    if hook.exists():
        raise HarnessError(f'{hook} already exists; add `hindsight stamp commit "$1"` to it by hand')
    hooks.mkdir(parents=True, exist_ok=True)
    hook.write_text(HOOK_SCRIPT.replace("{env}", "$" + SESSION_ENV).replace("{python}", python))
    hook.chmod(0o755)
    return hook
