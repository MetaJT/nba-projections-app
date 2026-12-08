"""Unit tests for .github/workflows/backfill.yml (parsed file, no network)."""

from pathlib import Path
from typing import Any

from conftest import load_workflow, workflow_triggers

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "backfill.yml"
DOC_PATH = ROOT / "docs" / "ops" / "backfill.md"


def _steps() -> list[dict[str, Any]]:
    jobs = load_workflow(WORKFLOW_PATH)["jobs"]
    assert len(jobs) == 1
    steps = next(iter(jobs.values()))["steps"]
    assert isinstance(steps, list)
    return steps


def _runs() -> list[str]:
    return [s["run"] for s in _steps() if "run" in s]


def test_triggers_are_workflow_dispatch_with_force_input() -> None:
    triggers = workflow_triggers(load_workflow(WORKFLOW_PATH))
    assert set(triggers) == {"workflow_dispatch"}
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"force"}
    assert inputs["force"]["type"] == "boolean"
    assert inputs["force"]["default"] is False


def test_permissions_and_concurrency() -> None:
    wf = load_workflow(WORKFLOW_PATH)
    assert wf["permissions"] == {"contents": "write"}
    assert "permissions" not in next(iter(wf["jobs"].values()))
    assert wf["concurrency"] == {"group": "bot-state", "cancel-in-progress": False}


def test_commands_in_order() -> None:
    runs = _runs()
    assert runs[0] == "pip install -e ."
    bot = [r for r in runs if r.startswith("python -m nba_bot")]
    assert bot == [
        "python -m nba_bot state pull",
        "python -m nba_bot ingest",
        "python -m nba_bot backfill",
        "python -m nba_bot backfill --force",
        'python -m nba_bot state push --message "backfill"',
    ]
    steps = _steps()
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0].get("with", {}).get("persist-credentials") is not False
    assert steps[1]["uses"].startswith("actions/setup-python@")
    assert steps[1]["with"]["python-version"] == "3.12"


def test_force_selects_the_command() -> None:
    plain = next(s for s in _steps() if s.get("run") == "python -m nba_bot backfill")
    forced = next(s for s in _steps() if s.get("run") == "python -m nba_bot backfill --force")
    assert plain["if"] == "${{ !inputs.force }}"
    assert forced["if"] == "${{ inputs.force }}"


def test_pull_and_push_conditions() -> None:
    steps = _steps()
    pull = next(s for s in steps if s.get("run") == "python -m nba_bot state pull")
    ingest = next(s for s in steps if s.get("run") == "python -m nba_bot ingest")
    push = steps[-1]
    assert pull["id"] == "pull"
    assert "if" not in pull
    assert "if" not in ingest
    assert push["run"] == 'python -m nba_bot state push --message "backfill"'
    assert push["if"] == "${{ !cancelled() && steps.pull.outcome == 'success' }}"
    after_pull = steps[steps.index(pull) + 1 : -1]
    for step in after_pull:
        condition = str(step.get("if", ""))
        for word in ("always()", "failure()", "!cancelled()"):
            assert word not in condition


def test_no_expression_in_run_and_no_secrets() -> None:
    assert all("${{" not in r for r in _runs())
    assert "secrets." not in WORKFLOW_PATH.read_text()


def test_runner_and_timeout() -> None:
    job = next(iter(load_workflow(WORKFLOW_PATH)["jobs"].values()))
    assert job["runs-on"] == "ubuntu-latest"
    assert isinstance(job["timeout-minutes"], int) and job["timeout-minutes"] > 0


def test_doc_has_the_four_commands_in_one_code_block() -> None:
    text = DOC_PATH.read_text()
    blocks = text.split("```")[1::2]
    assert len(blocks) == 1
    assert blocks[0].strip().splitlines() == [
        "python -m nba_bot state pull",
        "python -m nba_bot ingest",
        "python -m nba_bot backfill",
        'python -m nba_bot state push --message "backfill"',
    ]


def test_doc_mentions_required_terms() -> None:
    text = DOC_PATH.read_text()
    for term in (
        "gh workflow run backfill.yml --ref main",
        "Run workflow",
        "bot-data",
        "players_without_position",
        "Python 3.12",
    ):
        assert term in text
    assert "force-with-lease" in text or "lease" in text
