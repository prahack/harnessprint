import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harnessprint.harness import hash1, tree_files
from harnessprint.stamp import install_git_hook


def run(args: list[str], cwd: Path, env: dict[str, str], stdin: str = "") -> str:
    result = subprocess.run(args, cwd=cwd, env=env, input=stdin, capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"{args} failed: {result.stderr}"
    return result.stdout


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    # A stand-in `claude` binary: the real one reads the developer's own plugins and may need a login.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "claude"
    fake.write_text('#!/bin/sh\n[ "$1" = "--version" ] && echo "2.1.224 (Claude Code)" || echo "[]"\n')
    fake.chmod(0o755)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / "CLAUDE.md").write_text("personal rules\n")
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(home),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }


@pytest.fixture
def repo(tmp_path: Path, env: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    (repo / ".claude" / "skills" / "deploy").mkdir(parents=True)
    (repo / "CLAUDE.md").write_text("Use uv.\n")
    (repo / ".claude" / "skills" / "deploy" / "SKILL.md").write_text("---\nname: deploy\n---\n")
    run(["git", "init", "-q"], repo, env)
    run(["git", "add", "."], repo, env)
    run(["git", "commit", "-qm", "init"], repo, env)
    return repo


def test_hash1_matches_sha256sum_pipeline(repo: Path) -> None:
    files = "\n".join(
        sorted(p.relative_to(repo).as_posix() for p in repo.rglob("*") if p.is_file() and ".git/" not in p.as_posix())
    )
    expected = subprocess.run(
        f"sha256sum {' '.join(files.split())} | sha256sum",
        shell=True,
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.split()[0]
    tree = {k: v for k, v in tree_files(repo, ".").items() if "/.git/" not in k}
    ours = hash1({k.removeprefix("./"): v for k, v in tree.items()})
    assert base64.b64decode(ours.removeprefix("h1:")).hex() == expected


def test_claude_session_commit_gets_trailers_and_human_commit_does_not(repo: Path, env: dict[str, str]) -> None:
    harnessprint = [sys.executable, "-m", "harnessprint"]
    env_file = repo.parent / "claude-env"
    hook_env = env | {"CLAUDE_PROJECT_DIR": str(repo), "CLAUDE_ENV_FILE": str(env_file)}
    session_input = json.dumps({"session_id": "s1", "source": "startup", "model": "claude-opus-5-5", "cwd": str(repo)})
    run([*harnessprint, "stamp", "session"], repo, hook_env, session_input)
    run([*harnessprint, "install"], repo, env)
    assert env_file.read_text() == "export HARNESSPRINT_SESSION=s1\n"

    (repo / "a.txt").write_text("a\n")
    run(["git", "add", "a.txt"], repo, env)
    run(["git", "commit", "-qm", "human change"], repo, env)
    assert "Harness-Id" not in run(["git", "log", "-1", "--format=%B"], repo, env)

    claude_env = env | {"HARNESSPRINT_SESSION": "s1"}
    (repo / "b.txt").write_text("b\n")
    run(["git", "add", "b.txt"], repo, env)
    run(["git", "commit", "-qm", "claude change"], repo, claude_env)
    shown = run([*harnessprint, "show", "HEAD"], repo, env)
    assert "Harness-Model: claude-opus-5-5" in shown
    assert "Harness-Claude-Code: 2.1.224" in shown
    assert "project:instructions:CLAUDE.md" in shown and "project:skill:deploy" in shown and "personal" in shown
    first_id = shown.splitlines()[0].split(": ")[1]
    assert first_id.startswith("h_")

    (repo / "CLAUDE.md").write_text("Use uv. Never pip.\n")
    run(["git", "commit", "-qam", "edit harness mid-session"], repo, claude_env)
    message = run(["git", "log", "-1", "--format=%B"], repo, env)
    assert f"Harness-Id: mixed {first_id} h_" in message


def test_human_commit_succeeds_after_the_recorded_python_is_gone(repo: Path, env: dict[str, str]) -> None:
    install_git_hook(repo, "/nonexistent/python")
    run(["git", "commit", "-q", "--allow-empty", "-m", "human change"], repo, env)


def start_session(repo: Path, env: dict[str, str], session_id: str) -> str:
    hook_env = env | {"CLAUDE_PROJECT_DIR": str(repo), "CLAUDE_ENV_FILE": str(repo.parent / f"env-{session_id}")}
    payload = json.dumps({"session_id": session_id, "source": "startup", "cwd": str(repo)})
    return run([sys.executable, "-m", "harnessprint", "stamp", "session"], repo, hook_env, payload)


def session_state(env: dict[str, str], session_id: str) -> dict[str, object]:
    path = Path(env["XDG_STATE_HOME"]) / "harnessprint" / "sessions" / f"{session_id}.json"
    loaded: dict[str, object] = json.loads(path.read_text())
    return loaded


def test_personal_edit_keeps_the_shared_harness_id(repo: Path, env: dict[str, str]) -> None:
    start_session(repo, env, "before")
    (Path(env["HOME"]) / ".claude" / "CLAUDE.md").write_text("changed personal rules\n")
    start_session(repo, env, "after")
    assert session_state(env, "before")["harness_id"] == session_state(env, "after")["harness_id"]


def declare_experiment(repo: Path, name: str) -> None:
    arms = repo / ".claude" / "harnessprint"
    arms.mkdir(parents=True, exist_ok=True)
    (arms / "strict.md").write_text("This repository requires a test with every change.\n")
    (arms / "experiment.json").write_text(
        json.dumps(
            {"name": name, "primary": "Merged", "arms": {"control": None, "strict": ".claude/harnessprint/strict.md"}}
        )
    )


def arm_name(env: dict[str, str], session_id: str) -> str:
    arm = session_state(env, session_id)["arm"]
    assert isinstance(arm, dict)
    return str(arm["name"])


def arms_of_new_sessions(repo: Path, env: dict[str, str], prefix: str) -> set[str]:
    sessions = [f"{prefix}{i}" for i in range(12)]
    for sid in sessions:
        start_session(repo, env, sid)
    return {arm_name(env, sid) for sid in sessions}


@pytest.fixture
def cloned(repo: Path, env: dict[str, str]) -> Path:
    """A clone running the experiment, on a feature branch whose only commit carries the control arm."""
    declare_experiment(repo, "tests-rule")
    run(["git", "add", "."], repo, env)
    run(["git", "commit", "-qm", "declare experiment"], repo, env)
    clone = repo.parent / "clone"
    run(["git", "clone", "-q", str(repo), str(clone)], repo.parent, env)
    run(["git", "switch", "-qc", "feature"], clone, env)
    run(["git", "commit", "--allow-empty", "-qm", "work\n\nHarness-Arm: tests-rule/control"], clone, env)
    return clone


def test_new_sessions_inherit_the_arm_already_on_the_branch(cloned: Path, env: dict[str, str]) -> None:
    run(["git", "commit", "--allow-empty", "-qm", "later\n\nHarness-Arm: tests-rule/strict"], cloned, env)
    assert arms_of_new_sessions(cloned, env, "feature") == {"control"}
    run(["git", "switch", "-qc", "other", "origin/HEAD"], cloned, env)
    assert arms_of_new_sessions(cloned, env, "other") == {"control", "strict"}


def test_branch_arm_from_another_experiment_is_not_inherited(cloned: Path, env: dict[str, str]) -> None:
    declare_experiment(cloned, "next-rule")
    assert arms_of_new_sessions(cloned, env, "next") == {"control", "strict"}


def test_resumed_session_keeps_its_arm_on_a_branch_with_another(cloned: Path, env: dict[str, str]) -> None:
    run(["git", "switch", "-qc", "other", "origin/HEAD"], cloned, env)
    arms_of_new_sessions(cloned, env, "s")
    strict = next(f"s{i}" for i in range(12) if arm_name(env, f"s{i}") == "strict")
    run(["git", "switch", "-q", "feature"], cloned, env)
    start_session(cloned, env, strict)
    assert arm_name(env, strict) == "strict"


def test_experiment_without_origin_head_names_the_fix(cloned: Path, env: dict[str, str]) -> None:
    run(["git", "remote", "set-head", "origin", "--delete"], cloned, env)
    with pytest.raises(AssertionError, match="git remote set-head origin --auto"):
        start_session(cloned, env, "s")


def test_experiment_injects_the_treatment_arm_and_stamps_it(repo: Path, env: dict[str, str]) -> None:
    declare_experiment(repo, "tests-rule")
    outputs = {sid: start_session(repo, env, sid) for sid in (f"s{i}" for i in range(12))}
    by_arm: dict[str, list[str]] = {}
    for sid in outputs:
        by_arm.setdefault(arm_name(env, sid), []).append(sid)
    assert set(by_arm) == {"control", "strict"}
    strict, control = by_arm["strict"][0], by_arm["control"][0]
    assert json.loads(outputs[strict])["hookSpecificOutput"]["additionalContext"].startswith("This repository")
    assert outputs[control] == ""
    assert start_session(repo, env, strict) == outputs[strict]
    assert session_state(env, strict)["harness_id"] != session_state(env, control)["harness_id"]

    run([sys.executable, "-m", "harnessprint", "install"], repo, env)
    (repo / "c.txt").write_text("c\n")
    run(["git", "add", "c.txt"], repo, env)
    run(["git", "commit", "-qm", "arm change"], repo, env | {"HARNESSPRINT_SESSION": strict})
    assert "Harness-Arm: tests-rule/strict" in run(["git", "log", "-1", "--format=%B"], repo, env)
