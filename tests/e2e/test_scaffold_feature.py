"""End-to-end checks that the scaffold feature's pieces fit together."""

import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

from conftest import load_workflow, workflow_triggers

ROOT = Path(__file__).resolve().parents[2]
CI_PATH = ROOT / ".github/workflows/ci.yml"
SHIP_PATH = ROOT / ".github/workflows/ship.yml"
README = (ROOT / "README.md").read_text()
COLLECTOR_PATH = ROOT / "telemetry/otel-collector.yaml"


_load = load_workflow
_triggers = workflow_triggers


def _readme_commands() -> list[str]:
    block = re.search(r"```\n(.*?)```", README, re.S)
    assert block is not None
    return [line.strip() for line in block.group(1).splitlines() if line.strip()]


def test_ci_runs_the_commands_the_readme_documents() -> None:
    steps = _load(CI_PATH)["jobs"]["ci"]["steps"]
    run_lines = [str(step["run"]).strip() for step in steps if "run" in step]
    for command in _readme_commands():
        assert any(line.startswith(command) for line in run_lines), command


def test_ci_job_is_named_ci_and_runs_on_pull_requests() -> None:
    ci = _load(CI_PATH)
    assert "ci" in ci["jobs"]
    assert "pull_request" in _triggers(ci)


def test_ship_trigger_is_the_owner_comment_and_checks_the_ci_job() -> None:
    ship = _load(SHIP_PATH)
    assert _triggers(ship) == {"issue_comment": {"types": ["created"]}}
    ci_jobs = _load(CI_PATH)["jobs"]
    assert "ci" in ci_jobs  # guard 7 reads the check run named after this job
    script = next(s["run"] for s in next(iter(ship["jobs"].values()))["steps"] if "run" in s)
    assert "check_name=ci&filter=latest" in script


def test_ship_guards_and_exact_commit_merge_present() -> None:
    job = next(iter(_load(SHIP_PATH)["jobs"].values()))
    parts = [p.strip() for p in job["if"].split("&&")]
    assert parts[1] == "github.event.comment.user.login == github.repository_owner"
    scripts = [s["run"] for s in job["steps"] if "run" in s]
    assert len(scripts) == 1
    assert scripts[0].count("gh pr merge") == 1
    assert "--match-head-commit" in scripts[0]


def test_launcher_endpoint_matches_collector_listener(
    load_launcher: Callable[[], ModuleType],
) -> None:
    env = load_launcher().TELEMETRY_ENV
    grpc = _load(COLLECTOR_PATH)["receivers"]["otlp"]["protocols"]["grpc"]
    assert env["OTEL_EXPORTER_OTLP_PROTOCOL"] == "grpc"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://localhost:4317"
    assert grpc["endpoint"] == "localhost:4317"


def test_gitignore_covers_state_and_collector_output() -> None:
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert "state/" in lines
    assert "telemetry/output/" in lines
    path = _load(COLLECTOR_PATH)["exporters"]["file"]["path"]
    assert path.startswith("telemetry/output/")


def test_no_claude_settings_json() -> None:
    assert not (ROOT / ".claude/settings.json").exists()


def test_cli_end_to_end() -> None:
    help_out = subprocess.run(
        [sys.executable, "-m", "nba_bot", "--help"], capture_output=True, text=True, check=False
    )
    assert help_out.returncode == 0 and help_out.stdout.strip()
    version = subprocess.run(
        [sys.executable, "-m", "nba_bot", "--version"], capture_output=True, text=True, check=False
    )
    assert version.returncode == 0 and re.search(r"\d+\.\d+", version.stdout)
