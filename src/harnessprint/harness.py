"""Harness fingerprint: Go dirhash Hash1 over the files that shape a Claude Code session."""

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path

from pydantic import BaseModel, ValidationError

INSTRUCTION_FILE_NAMES = ("CLAUDE.md", "AGENTS.md")
PERSONAL_HOME_ENTRIES = ("CLAUDE.md", "rules", "skills", "agents", "commands", "output-styles")


class HarnessError(RuntimeError):
    """The harness could not be fingerprinted."""


# Comparison rows an experiment may name as its primary metric; tests check that the report prints each one.
PRIMARY_METRICS = (
    "Merged",
    "Lines changed",
    "Changes-requested rounds",
    "Review comments /100 lines",
    "Hours to merge",
    "Failing-CI commits",
    "Reverted ≤14d",
    "Cost USD",
    "Active minutes",
    "Edit rejection share",
)


class Experiment(BaseModel):
    name: str
    primary: str
    arms: dict[str, str | None]


class Arm(BaseModel):
    experiment: str
    name: str
    path: str | None


class Plugin(BaseModel):
    id: str
    scope: str
    enabled: bool
    installPath: str
    projectPath: str | None = None


def hash1(files: dict[str, Path]) -> str:
    """Go dirhash.Hash1: sha256 over sorted `<sha256 hex>  <name>` lines."""
    summary = hashlib.sha256()
    # Python orders str by code point, which equals Go's UTF-8 byte order.
    for name in sorted(files):
        if "\n" in name:
            raise HarnessError(f"hash1: file name contains a newline: {name!r}")
        digest = hashlib.sha256(files[name].read_bytes()).hexdigest()
        summary.update(f"{digest}  {name}\n".encode())
    return "h1:" + base64.b64encode(summary.digest()).decode()


def tree_files(root: Path, prefix: str) -> dict[str, Path]:
    """Every regular file under root, named `<prefix>/<relative posix path>`."""
    if root.is_file():
        return {prefix: root}
    return {f"{prefix}/{p.relative_to(root).as_posix()}": p for p in root.rglob("*") if p.is_file()}


def harness_id(components: dict[str, str]) -> str:
    """Hash1 summary over component hashes, shortened to `h_` plus 12 hex chars."""
    lines = "".join(f"{components[name]}  {name}\n" for name in sorted(components))
    return "h_" + hashlib.sha256(lines.encode()).hexdigest()[:12]


def git(cwd: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise HarnessError(f"git {' '.join(args)} in {cwd} exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout


def instruction_files(project: Path) -> list[str]:
    """Tracked or untracked, not ignored, CLAUDE.md and AGENTS.md files in the repo."""
    listed = git(project, "ls-files", "--cached", "--others", "--exclude-standard", "-z").split("\0")
    return sorted(p for p in listed if p.rsplit("/", 1)[-1] in INSTRUCTION_FILE_NAMES and (project / p).is_file())


def enabled_plugins(project: Path) -> list[Plugin]:
    """Plugins enabled for this project, from `claude plugin list --json`."""
    try:
        result = subprocess.run(["claude", "plugin", "list", "--json"], capture_output=True, text=True, check=False)
    except FileNotFoundError as error:
        raise HarnessError("claude plugin list: `claude` is not on PATH") from error
    if result.returncode != 0:
        raise HarnessError(f"claude plugin list exited {result.returncode}: {result.stderr.strip()}")
    try:
        plugins = [Plugin.model_validate(item) for item in json.loads(result.stdout)]
    except (json.JSONDecodeError, ValidationError) as error:
        raise HarnessError(f"claude plugin list returned unexpected JSON: {error}") from error
    project_str = str(project.resolve())
    return [p for p in plugins if p.enabled and (p.scope == "user" or p.projectPath == project_str)]


def claude_code_version() -> str:
    try:
        result = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=False)
    except FileNotFoundError as error:
        raise HarnessError("claude --version: `claude` is not on PATH") from error
    if result.returncode != 0:
        raise HarnessError(f"claude --version exited {result.returncode}: {result.stderr.strip()}")
    return result.stdout.split()[0]


def personal_files(project: Path, home: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for entry in PERSONAL_HOME_ENTRIES:
        if (home / ".claude" / entry).exists():
            files |= tree_files(home / ".claude" / entry, f"home/{entry}")
    # shortcut: CLAUDE.local.md is found only beside a CLAUDE.md or AGENTS.md or at the root,
    # since it is usually gitignored; walk the tree if teams keep it elsewhere.
    dirs = {""} | {p.rpartition("/")[0] for p in instruction_files(project)}
    for d in sorted(dirs):
        local = project / d / "CLAUDE.local.md"
        if local.is_file():
            files[f"project/{local.relative_to(project).as_posix()}"] = local
    if (project / ".claude/settings.local.json").is_file():
        files["project/.claude/settings.local.json"] = project / ".claude/settings.local.json"
    return files


EXPERIMENT_FILE = ".claude/harnessprint/experiment.json"
SHARED_PREFIXES = ("project:", "experiment:", "plugin:project:")


def load_experiment(project: Path) -> Experiment | None:
    path = project / EXPERIMENT_FILE
    if not path.is_file():
        return None
    try:
        experiment = Experiment.model_validate_json(path.read_text())
    except ValidationError as error:
        raise HarnessError(f"{path} is not a valid experiment: {error}") from error
    if experiment.primary not in PRIMARY_METRICS:
        raise HarnessError(f"{path}: primary {experiment.primary!r} is not one of {', '.join(PRIMARY_METRICS)}")
    if "control" not in experiment.arms:
        raise HarnessError(f"{path}: experiment {experiment.name!r} needs an arm named 'control'")
    for arm, arm_path in experiment.arms.items():
        if arm_path is not None and not (project / arm_path).is_file():
            raise HarnessError(f"{path}: arm {arm!r} points at missing file {arm_path}")
    return experiment


def assign_arm(experiment: Experiment, session_id: str) -> str:
    """Arm name by salted SHA-256 bucketing: same session, same arm; experiments assign independently."""
    arms = sorted(experiment.arms)
    return arms[int(hashlib.sha256(f"{experiment.name}:{session_id}".encode()).hexdigest(), 16) % len(arms)]


def shared_components(components: dict[str, str]) -> dict[str, str]:
    """Components every developer on the project shares; the harness ID covers only these."""
    return {k: v for k, v in components.items() if k.startswith(SHARED_PREFIXES)}


def collect_manifest(project: Path, home: Path, plugins: list[Plugin], arm: Arm | None) -> dict[str, str]:
    """Component name to Hash1, for everything in the project and home that shapes the agent."""
    components: dict[str, str] = {}
    if arm is not None:
        arm_files = {arm.path: project / arm.path} if arm.path else {}
        components[f"experiment:{arm.experiment}:{arm.name}"] = hash1(arm_files)
    for path in instruction_files(project):
        components[f"project:instructions:{path}"] = hash1({path: project / path})

    claude_dir = project / ".claude"
    for name in ("rules", "commands", "output-styles"):
        if (claude_dir / name).is_dir():
            components[f"project:{name}"] = hash1(tree_files(claude_dir / name, name))
    if (claude_dir / "skills").is_dir():
        for skill in sorted(p for p in (claude_dir / "skills").iterdir() if p.is_dir()):
            components[f"project:skill:{skill.name}"] = hash1(tree_files(skill, skill.name))
    if (claude_dir / "agents").is_dir():
        for agent in sorted((claude_dir / "agents").rglob("*.md")):
            name = agent.relative_to(claude_dir / "agents").as_posix()
            components[f"project:agent:{name}"] = hash1({name: agent})

    settings = {n: project / n for n in (".claude/settings.json", ".mcp.json") if (project / n).is_file()}
    if settings:
        components["project:settings"] = hash1(settings)

    for plugin in plugins:
        components[f"plugin:{plugin.scope}:{plugin.id}"] = hash1(tree_files(Path(plugin.installPath), plugin.id))

    personal = personal_files(project, home)
    if personal:
        components["personal"] = hash1(personal)
    return components


def state_dir() -> Path:
    """XDG Base Directory state home: $XDG_STATE_HOME, or ~/.local/state as the spec defines."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "harnessprint"
