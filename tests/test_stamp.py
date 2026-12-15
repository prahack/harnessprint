import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from hindsight.harness import hash1, tree_files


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
    hindsight = [sys.executable, "-m", "hindsight"]
    env_file = repo.parent / "claude-env"
    hook_env = env | {"CLAUDE_PROJECT_DIR": str(repo), "CLAUDE_ENV_FILE": str(env_file)}
    session_input = json.dumps({"session_id": "s1", "source": "startup", "model": "claude-opus-5-5", "cwd": str(repo)})
    run([*hindsight, "stamp", "session"], repo, hook_env, session_input)
    run([*hindsight, "install"], repo, env)
    assert env_file.read_text() == "export HINDSIGHT_SESSION=s1\n"

    (repo / "a.txt").write_text("a\n")
    run(["git", "add", "a.txt"], repo, env)
    run(["git", "commit", "-qm", "human change"], repo, env)
    assert "Harness-Id" not in run(["git", "log", "-1", "--format=%B"], repo, env)

    claude_env = env | {"HINDSIGHT_SESSION": "s1"}
    (repo / "b.txt").write_text("b\n")
    run(["git", "add", "b.txt"], repo, env)
    run(["git", "commit", "-qm", "claude change"], repo, claude_env)
    shown = run([*hindsight, "show", "HEAD"], repo, env)
    assert "Harness-Model: claude-opus-5-5" in shown
    assert "Harness-Claude-Code: 2.1.224" in shown
    assert "project:instructions:CLAUDE.md" in shown and "project:skill:deploy" in shown and "personal" in shown
    first_id = shown.splitlines()[0].split(": ")[1]
    assert first_id.startswith("h_")

    (repo / "CLAUDE.md").write_text("Use uv. Never pip.\n")
    run(["git", "commit", "-qam", "edit harness mid-session"], repo, claude_env)
    message = run(["git", "log", "-1", "--format=%B"], repo, env)
    assert f"Harness-Id: mixed {first_id} h_" in message
