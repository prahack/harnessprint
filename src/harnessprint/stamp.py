"""Stamp Claude Code sessions with their harness ID and carry it onto commits as trailers."""

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from harnessprint.harness import (
    Arm,
    Experiment,
    HarnessError,
    assign_arm,
    claude_code_version,
    collect_manifest,
    enabled_plugins,
    git,
    harness_id,
    load_experiment,
    shared_components,
)

SESSION_ENV = "HARNESSPRINT_SESSION"
TRAILER_ID = "Harness-Id"
TRAILER_MODEL = "Harness-Model"
TRAILER_CLIENT = "Harness-Claude-Code"
TRAILER_ARM = "Harness-Arm"


class SessionStartInput(BaseModel):
    session_id: str
    source: str
    model: str | None = None


class Session(BaseModel):
    harness_id: str
    project: str
    arm: Arm | None
    model: str | None
    claude_code_version: str
    started_at: str


def save_manifest(state: Path, components: dict[str, str]) -> str:
    """Store every component under the ID of the shared ones; returns that ID."""
    hid = harness_id(shared_components(components))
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


def current_harness(state: Path, project: Path, home: Path, arm: Arm | None) -> str:
    return save_manifest(state, collect_manifest(project, home, enabled_plugins(project), arm))


def repo_root(path: Path) -> Path | None:
    """The enclosing git work tree, or None when path is outside any repository."""
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=path, capture_output=True, text=True, check=False
    )
    if result.returncode == 0:
        return Path(result.stdout.strip())
    if "not a git repository" in result.stderr:
        return None
    raise HarnessError(f"git rev-parse --show-toplevel in {path} exited {result.returncode}: {result.stderr.strip()}")


def branch_arm(project: Path, experiment: Experiment) -> str | None:
    """The arm on the oldest stamped commit that origin's default branch lacks; None without one or without origin."""
    if "origin" not in git(project, "remote").split():
        return None
    if not git(project, "for-each-ref", "refs/remotes/origin/HEAD"):
        raise HarnessError(
            f"experiment {experiment.name!r} in {project}: origin/HEAD is not set, so the branch's commits are "
            "unknown; run `git remote set-head origin --auto`"
        )
    log = git(project, "log", "--reverse", f"--format=%(trailers:key={TRAILER_ARM},valueonly)", "origin/HEAD..HEAD")
    names = {f"{experiment.name}/{name}": name for name in experiment.arms}
    return next((names[line] for line in log.splitlines() if line in names), None)


def choose_arm(state: Path, project: Path, experiment: Experiment, session_id: str) -> Arm:
    """This session's earlier arm, else its branch's arm, else a hash of the session ID."""
    name: str | None = None
    # SessionStart reruns on resume and compaction, when the first arm's text is already in context.
    if session_path(state, session_id).is_file():
        earlier = load_session(state, session_id).arm
        if earlier and earlier.experiment == experiment.name and earlier.name in experiment.arms:
            name = earlier.name
    name = name or branch_arm(project, experiment) or assign_arm(experiment, session_id)
    return Arm(experiment=experiment.name, name=name, path=experiment.arms[name])


def stamp_session(
    state: Path, hook_input: SessionStartInput, project_dir: Path, home: Path, env_file: Path
) -> Session | None:
    """SessionStart: fingerprint the harness, record the session, export its ID to Claude's Bash commands.

    Returns None outside a git repository, which Harnessprint does not measure.
    """
    project = repo_root(project_dir)
    if project is None:
        return None
    experiment = load_experiment(project)
    arm = choose_arm(state, project, experiment, hook_input.session_id) if experiment else None
    session = Session(
        harness_id=current_harness(state, project, home, arm),
        project=str(project),
        arm=arm,
        model=hook_input.model,
        claude_code_version=claude_code_version(),
        started_at=datetime.now(UTC).isoformat(),
    )
    save_session(state, hook_input.session_id, session)
    with env_file.open("a") as f:
        f.write(f"export {SESSION_ENV}={hook_input.session_id}\n")
    return session


def arm_context(session: Session) -> str | None:
    """The assigned arm's text, for SessionStart `additionalContext`; None for a control or no experiment."""
    if session.arm is None or session.arm.path is None:
        return None
    return (Path(session.project) / session.arm.path).read_text()


def commit_trailers(state: Path, session_id: str, home: Path) -> list[str]:
    """Trailers for a commit made in this session; mixed if the harness changed since it started."""
    session = load_session(state, session_id)
    now = current_harness(state, Path(session.project), home, session.arm)
    hid = session.harness_id if now == session.harness_id else f"mixed {session.harness_id} {now}"
    trailers = [f"{TRAILER_ID}: {hid}", f"{TRAILER_CLIENT}: {session.claude_code_version}"]
    if session.model:
        trailers.append(f"{TRAILER_MODEL}: {session.model}")
    if session.arm:
        trailers.append(f"{TRAILER_ARM}: {session.arm.experiment}/{session.arm.name}")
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
# Installed by harnessprint: adds Harness-* trailers to commits made inside a Claude Code session.
[ -n "${env}" ] || exit 0
exec "{python}" -m harnessprint stamp commit "$1"
"""


def install_git_hook(repo: Path, python: str) -> Path:
    """Write prepare-commit-msg into the repo's hooks dir; refuse to overwrite an existing hook."""
    hooks = Path(git(repo, "rev-parse", "--path-format=absolute", "--git-path", "hooks").strip())
    hook = hooks / "prepare-commit-msg"
    if hook.exists():
        raise HarnessError(f'{hook} already exists; add `harnessprint stamp commit "$1"` to it by hand')
    hooks.mkdir(parents=True, exist_ok=True)
    hook.write_text(HOOK_SCRIPT.replace("{env}", "$" + SESSION_ENV).replace("{python}", python))
    hook.chmod(0o755)
    return hook
