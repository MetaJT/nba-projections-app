"""End-to-end checks that the scaffold feature's pieces fit together."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github/workflows/ci.yml").read_text()
SHIP = (ROOT / ".github/workflows/ship.yml").read_text()
README = (ROOT / "README.md").read_text()
COLLECTOR = (ROOT / "telemetry/otel-collector.yaml").read_text()
LAUNCHER = ROOT / "telemetry/run_claude.py"


def _readme_commands() -> list[str]:
    block = re.search(r"```\n(.*?)```", README, re.S)
    assert block is not None
    return [line.strip() for line in block.group(1).splitlines() if line.strip()]


def test_ci_runs_the_commands_the_readme_documents() -> None:
    run_lines = [m.strip().strip('"') for m in re.findall(r"^\s+run: (.+)$", CI, re.M)]
    for command in _readme_commands():
        assert any(line.startswith(command) for line in run_lines), command


def test_ci_job_is_named_ci_and_runs_on_pull_requests() -> None:
    assert re.search(r"^  ci:$", CI, re.M)
    assert re.search(r"^  pull_request:", CI, re.M)


def test_ship_listens_to_the_workflow_named_in_ci() -> None:
    ci_name = re.search(r"^name: (.+)$", CI, re.M)
    ship_listens = re.search(r"workflows: \[(.+?)\]", SHIP)
    assert ci_name is not None and ship_listens is not None
    assert ci_name.group(1).strip() == ship_listens.group(1).strip()


def test_ship_guards_and_exact_commit_merge_present() -> None:
    assert "conclusion == 'success'" in SHIP
    assert "event == 'pull_request'" in SHIP
    assert "startsWith(github.event.workflow_run.head_branch, 'feature/')" in SHIP
    assert "--match-head-commit" in SHIP
    assert "ship" in SHIP


def test_launcher_endpoint_matches_collector_listener() -> None:
    spec = importlib.util.spec_from_file_location("run_claude_e2e", LAUNCHER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    env = module.TELEMETRY_ENV
    assert env["OTEL_EXPORTER_OTLP_PROTOCOL"] == "grpc"
    assert "grpc:" in COLLECTOR
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://localhost:4317"
    assert "endpoint: localhost:4317" in COLLECTOR


def test_gitignore_covers_state_and_collector_output() -> None:
    lines = (ROOT / ".gitignore").read_text().splitlines()
    assert "state/" in lines
    assert "telemetry/output/" in lines
    assert "telemetry/output/" in COLLECTOR.replace("claude-code.json", "")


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
