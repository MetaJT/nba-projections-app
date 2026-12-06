"""Validator tests for ticket core/02 (cleanup: CI hardening, collector rotation, ops notes).

PyYAML reads the bare key `on` as True. Criterion 4 (no Node.js 20 annotation on the `ci`
check run) cannot run inside pytest; its evidence is a `gh api` comment on the pull request.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from conftest import load_workflow, markdown_section, workflow_triggers

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
COLLECTOR = ROOT / "telemetry" / "otel-collector.yaml"
TELEMETRY_DOC = ROOT / "docs" / "ops" / "telemetry.md"
SETTINGS_DOC = ROOT / "docs" / "ops" / "github-settings.md"
SCAFFOLD_TESTS = ROOT / "tests" / "functional" / "test_scaffold_criteria.py"
PYTEST_CMD = "pytest --cov=nba_bot --cov-branch --cov-fail-under=80"


@pytest.fixture
def workflow() -> dict[Any, Any]:
    return load_workflow(WORKFLOW)


@pytest.fixture
def steps(workflow: dict[Any, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = workflow["jobs"]["ci"]["steps"]
    return result


def _deploy_flow(text: str) -> str:
    return " ".join(markdown_section(text, "Deploy flow").split())


def test_criterion_1_gate_step_names_and_run_order(steps: list[dict[str, Any]]) -> None:
    run_steps = [s for s in steps if "run" in s]
    assert [s["run"] for s in run_steps] == [
        'pip install -e ".[dev]"',
        "ruff check .",
        "ruff format --check .",
        "mypy",
        PYTEST_CMD,
    ]
    names = {s["run"]: s["name"] for s in run_steps}
    assert names["ruff check ."] == "Gate 1, lint"
    assert names["ruff format --check ."] == "Gate 1, format"
    assert names["mypy"] == "Gate 2, types"
    assert names[PYTEST_CMD] == "Gates 3 and 4, tests and coverage"


def test_criterion_2_permissions_contents_read_only(workflow: dict[Any, Any]) -> None:
    assert workflow["permissions"] == {"contents": "read"}
    assert all("permissions" not in job for job in workflow["jobs"].values())


def test_criterion_3_action_versions_current(steps: list[dict[str, Any]]) -> None:
    uses = {s["uses"].split("@")[0]: s["uses"].split("@")[1] for s in steps if "uses" in s}
    assert int(uses["actions/checkout"].lstrip("v").split(".")[0]) >= 5
    assert int(uses["actions/setup-python"].lstrip("v").split(".")[0]) >= 6


def test_criterion_5_name_job_and_triggers_unchanged(workflow: dict[Any, Any]) -> None:
    assert workflow["name"] == "CI"
    assert list(workflow["jobs"]) == ["ci"]
    triggers = workflow_triggers(workflow)
    assert "workflow_dispatch" in triggers
    assert "pull_request" in triggers
    assert not triggers["pull_request"]  # None or {}: no branch/path filters


def test_criterion_6_scaffold_comment_fixed() -> None:
    text = SCAFFOLD_TESTS.read_text()
    assert "CI gates 1-2" in text
    assert "CI gates 1-3" not in text


def test_criterion_7_collector_rotation_and_rest_unchanged() -> None:
    cfg = yaml.safe_load(COLLECTOR.read_text())
    file_exp = cfg["exporters"]["file"]
    assert file_exp["path"] == "telemetry/output/claude-code.json"
    assert file_exp["rotation"]["max_megabytes"] == 10
    assert file_exp["rotation"]["max_backups"] == 3
    # Unchanged parts, pinned to the values on main before this ticket.
    assert cfg["receivers"] == {"otlp": {"protocols": {"grpc": {"endpoint": "localhost:4317"}}}}
    assert cfg["service"] == {
        "pipelines": {
            "metrics": {"receivers": ["otlp"], "exporters": ["file"]},
            "logs": {"receivers": ["otlp"], "exporters": ["file"]},
        }
    }


def test_criterion_8_telemetry_doc_states_rotation() -> None:
    text = " ".join(TELEMETRY_DOC.read_text().split())
    assert "10 MB" in text
    assert re.search(r"keeps 3 older files", text)
    assert re.search(r"The rotated files land in `telemetry/output/` next to the main file", text)
    assert re.search(r"rotated files.*never be committed", text)


def test_criterion_9_deploy_flow_comment_approval_no_rerun() -> None:
    section = _deploy_flow(SETTINGS_DOC.read_text())
    assert "comments `/approved` in its conversation" in section
    assert "No CI rerun is ever needed for approval" in section
    assert "reads the `ci` check on the pull request's head commit and nothing else" in section
    assert "gh run rerun" not in section
    assert "label" not in section.replace("the previous `ship.yml` (the `ship` label)", "")


def test_criterion_10_deploy_flow_github_token_no_push() -> None:
    section = _deploy_flow(SETTINGS_DOC.read_text())
    assert "GITHUB_TOKEN" in section
    assert "does not trigger other workflows" in section
    assert "no `push` event on `main`" in section


# core/02 criterion 11 (the collector validate command) is now manual check 3 in
# docs/ops/telemetry.md. The config itself is pinned by
# test_cleanup07_c3_collector_config_equals_exact_literal in test_telemetry_criteria.py.


# test-cleanup/07 criterion 1: no skips and no collector-binary check in the two telemetry
# test files. The search strings are built from parts so this test does not match itself.
_FORBIDDEN = [
    "pytest.mark." + "skip",
    "skip" + "if",
    "pytest." + "skip",
    "otelcol-contrib " + "validate",
    "shutil." + "which",
    "test_c8_manual_export_" + "reaches_collector",
    "test_c9_manual_works_with_" + "collector_stopped",
    "test_c4_c5_collector_" + "validates_config",
    "test_criterion_11_otelcol_" + "validate_exits_zero",
]


@pytest.mark.parametrize(
    "name", ["test_telemetry_criteria.py", "test_cleanup_ci_and_ops_criteria.py"]
)
def test_cleanup07_c1_no_skips_or_collector_binary_checks(name: str) -> None:
    text = (Path(__file__).parent / name).read_text()
    found = [needle for needle in _FORBIDDEN if needle in text]
    assert found == [], found
