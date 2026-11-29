"""Validator tests for ticket scaffold/02, one or more per acceptance criterion.

The workflow is read with yaml.safe_load. PyYAML (YAML 1.1) reads the bare key `on` as the
boolean True, so the triggers are looked up under that key. Criterion 6 (the `ci` check
concluding success on the pull request) cannot be asserted from inside pytest; its evidence
is a `gh pr checks` comment on the pull request.
"""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
FILTERS = ("branches", "branches-ignore", "paths", "paths-ignore")


@pytest.fixture
def raw() -> str:
    return WORKFLOW.read_text()


@pytest.fixture
def workflow(raw: str) -> dict[Any, Any]:
    parsed = yaml.safe_load(raw)
    assert isinstance(parsed, dict)
    return parsed


@pytest.fixture
def steps(workflow: dict[Any, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = workflow["jobs"]["ci"]["steps"]
    assert isinstance(result, list)
    assert all(isinstance(s, dict) for s in result)
    return result


def _triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    # YAML 1.1: the bare key `on` parses as True.
    triggers = workflow[True] if True in workflow else workflow["on"]
    assert isinstance(triggers, dict)
    return triggers


def test_criterion_1_name_and_triggers(workflow: dict[Any, Any]) -> None:
    assert workflow["name"] == "CI"
    triggers = _triggers(workflow)
    assert "workflow_dispatch" in triggers
    assert "pull_request" in triggers
    pr = triggers["pull_request"]
    if pr is not None:
        for forbidden in FILTERS:
            assert forbidden not in pr


def test_criterion_1_triggers_are_exactly_pull_request_and_dispatch(
    workflow: dict[Any, Any],
) -> None:
    assert set(_triggers(workflow)) == {"pull_request", "workflow_dispatch"}


def test_criterion_1_no_filters_anywhere_in_file(raw: str) -> None:
    for forbidden in FILTERS:
        assert not re.search(rf"^\s*{forbidden}\s*:", raw, re.MULTILINE), forbidden


def test_criterion_2_exactly_one_job_named_ci_on_ubuntu_latest(
    workflow: dict[Any, Any],
) -> None:
    jobs = workflow["jobs"]
    assert list(jobs) == ["ci"]
    assert jobs["ci"]["runs-on"] == "ubuntu-latest"


def test_criterion_3_setup_python(steps: list[dict[str, Any]]) -> None:
    setups = [s for s in steps if str(s.get("uses", "")).startswith("actions/setup-python")]
    assert len(setups) == 1
    with_ = setups[0]["with"]
    assert with_["python-version"] == "3.12"
    assert with_["cache"] == "pip"


def test_criterion_4_run_steps_exact_and_ordered(steps: list[dict[str, Any]]) -> None:
    runs = [s["run"] for s in steps if "run" in s]
    assert runs == [
        'pip install -e ".[dev]"',
        "ruff check .",
        "ruff format --check .",
        "mypy",
        "pytest --cov=nba_bot --cov-branch --cov-fail-under=80",
    ]


def test_criterion_4_checkout_then_setup_python_precede_runs(
    steps: list[dict[str, Any]],
) -> None:
    uses = [i for i, s in enumerate(steps) if "uses" in s]
    first_run = next(i for i, s in enumerate(steps) if "run" in s)
    assert str(steps[uses[0]]["uses"]).startswith("actions/checkout")
    assert str(steps[uses[1]]["uses"]).startswith("actions/setup-python")
    assert uses[1] < first_run


def test_criterion_5_no_continue_on_error(raw: str, steps: list[dict[str, Any]]) -> None:
    assert "continue-on-error" not in raw
    assert all("continue-on-error" not in s for s in steps)


def test_criterion_5_no_masking_of_exit_codes(raw: str) -> None:
    assert "|| true" not in raw
    assert "set +e" not in raw
    assert not re.search(r"^\s*if:\s*(always|failure)\(\)", raw, re.MULTILINE)


def test_criterion_7_no_secrets_references(raw: str) -> None:
    assert "secrets." not in raw
