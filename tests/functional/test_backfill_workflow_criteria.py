"""Validator tests for ticket projection-data/08: backfill.yml and docs/ops/backfill.md.

Everything here reads and parses files. Nothing runs the workflow, calls git remotes, the
NBA API or Discord. The `if:` conditions are evaluated by a small evaluator that accepts
only `inputs.force`, `!`, and the literals, so an unexpected condition fails the test.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from conftest import load_workflow, workflow_triggers

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "backfill.yml"
DOC_PATH = ROOT / "docs" / "ops" / "backfill.md"

PUSH_CMD = 'python -m nba_bot state push --message "backfill"'
FOUR_COMMANDS = [
    "python -m nba_bot state pull",
    "python -m nba_bot ingest",
    "python -m nba_bot backfill",
    PUSH_CMD,
]
PUSH_IF = "${{ !cancelled() && steps.pull.outcome == 'success' }}"


def _wf() -> dict[Any, Any]:
    return load_workflow(WORKFLOW_PATH)


def _job() -> dict[str, Any]:
    jobs = _wf()["jobs"]
    assert len(jobs) == 1
    job: dict[str, Any] = next(iter(jobs.values()))
    return job


def _steps() -> list[dict[str, Any]]:
    steps = _job()["steps"]
    assert isinstance(steps, list)
    return steps


def _step_running(command: str) -> dict[str, Any]:
    found = [s for s in _steps() if s.get("run") == command]
    assert len(found) == 1, command
    return found[0]


def _condition_holds(step: dict[str, Any], force: bool) -> bool:
    """Evaluate a step's `if:` for inputs.force; no `if:` means the step runs."""
    if "if" not in step:
        return True
    cond = step["if"]
    assert isinstance(cond, str)
    match = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", cond.strip())
    assert match is not None, cond
    expr = match.group(1)
    assert re.fullmatch(r"(!?\s*inputs\.force|true|false)", expr), expr
    value = {"inputs.force": force, "true": True, "false": False}[expr.lstrip("!").strip()]
    return (not value) if expr.startswith("!") else value


def _commands_run(force: bool) -> list[str]:
    cmds = []
    for step in _steps():
        run = step.get("run", "")
        if run.startswith("python -m nba_bot backfill") and _condition_holds(step, force):
            cmds.append(run)
    return cmds


def _doc() -> str:
    return DOC_PATH.read_text()


def _blocks(text: str) -> list[str]:
    """Paragraphs and list items, with fenced code blocks removed."""
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    blocks: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        items = re.split(r"\n(?=\s*(?:[-*]|\d+\.)\s)", para)
        blocks.extend(" ".join(i.split()) for i in items)
    return blocks


# ---- Criterion 1 ----


def test_c1_triggers_exactly_workflow_dispatch_with_boolean_force_default_false() -> None:
    triggers = workflow_triggers(_wf())
    assert set(triggers) == {"workflow_dispatch"}
    inputs = triggers["workflow_dispatch"]["inputs"]
    assert set(inputs) == {"force"}
    assert inputs["force"]["type"] == "boolean"
    assert inputs["force"]["default"] is False
    assert _wf()["name"] == "Backfill"


# ---- Criterion 2 ----


def test_c2_permissions_contents_write_only_and_no_job_override() -> None:
    assert _wf()["permissions"] == {"contents": "write"}
    assert "permissions" not in _job()


def test_c2_concurrency_is_bot_state_without_cancel() -> None:
    assert _wf()["concurrency"] == {"group": "bot-state", "cancel-in-progress": False}


# ---- Criterion 3 ----


def test_c3_steps_in_order_checkout_python_install_then_four_commands() -> None:
    steps = _steps()
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0].get("with", {}).get("persist-credentials") is not False
    assert steps[1]["uses"].startswith("actions/setup-python@")
    assert steps[1]["with"]["python-version"] == "3.12"
    runs = [s["run"] for s in steps if "run" in s]
    assert runs[0] == "pip install -e ."
    bot = [r for r in runs if r.startswith("python -m nba_bot")]
    assert [b for b in bot if not b.startswith("python -m nba_bot backfill")] == [
        "python -m nba_bot state pull",
        "python -m nba_bot ingest",
        PUSH_CMD,
    ]
    assert bot[0] == "python -m nba_bot state pull"
    assert bot[1] == "python -m nba_bot ingest"
    assert bot[-1] == PUSH_CMD
    assert all(b.startswith("python -m nba_bot backfill") for b in bot[2:-1])
    assert len(bot[2:-1]) >= 1


# ---- Criterion 4 ----


def test_c4_force_false_runs_exactly_plain_backfill() -> None:
    assert _commands_run(force=False) == ["python -m nba_bot backfill"]


def test_c4_force_true_runs_exactly_backfill_with_force() -> None:
    assert _commands_run(force=True) == ["python -m nba_bot backfill --force"]


# ---- Criterion 5 ----


def test_c5_pull_step_has_id_pull_and_no_if() -> None:
    pull = _step_running("python -m nba_bot state pull")
    assert pull["id"] == "pull"
    assert "if" not in pull


def test_c5_ingest_step_has_no_if() -> None:
    assert "if" not in _step_running("python -m nba_bot ingest")


def test_c5_push_step_if_is_exact() -> None:
    assert _step_running(PUSH_CMD)["if"] == PUSH_IF


def test_c5_no_other_step_after_pull_has_status_function_in_if() -> None:
    steps = _steps()
    pull_index = next(i for i, s in enumerate(steps) if s.get("id") == "pull")
    for step in steps[pull_index + 1 :]:
        if step.get("run") == PUSH_CMD:
            continue
        cond = str(step.get("if", ""))
        for word in ("always()", "failure()", "cancelled()"):
            assert word not in cond, (step.get("name"), cond)


# ---- Criterion 6 ----


def test_c6_no_run_value_contains_expression_syntax() -> None:
    runs = [s["run"] for s in _steps() if "run" in s]
    assert len(runs) == 6
    for run in runs:
        assert "${{" not in run, run


def test_c6_workflow_file_references_no_secrets() -> None:
    assert "secrets." not in WORKFLOW_PATH.read_text()


# ---- Criterion 7 ----


def test_c7_runs_on_ubuntu_latest_with_positive_integer_timeout() -> None:
    job = _job()
    assert job["runs-on"] == "ubuntu-latest"
    timeout = job["timeout-minutes"]
    assert type(timeout) is int
    assert timeout > 0


# ---- Criterion 8 ----


def test_c8_doc_has_one_code_block_with_the_four_commands_in_order() -> None:
    blocks = re.findall(r"^```[^\n]*\n(.*?)^```", _doc(), flags=re.S | re.M)
    assert len(blocks) == 1
    assert [ln for ln in blocks[0].splitlines() if ln.strip()] == FOUR_COMMANDS


# ---- Criterion 9 ----


@pytest.mark.parametrize(
    "needle",
    [
        "gh workflow run backfill.yml --ref main",
        "Run workflow",
        "bot-data",
        "players_without_position",
        "Python 3.12",
    ],
)
def test_c9_doc_contains_required_text(needle: str) -> None:
    assert needle in _doc()


def test_c9_doc_mentions_force_with_lease_or_lease() -> None:
    assert "force-with-lease" in _doc() or "lease" in _doc()


# ---- Criterion 10 ----


def test_c10_after_failed_ingest_or_backfill_state_push_is_still_run() -> None:
    hits = [
        b
        for b in _blocks(_doc())
        if "failed" in b and "`ingest`" in b and "`backfill`" in b and PUSH_CMD in b
    ]
    assert len(hits) == 1
    assert "still run" in hits[0]


def test_c10_after_failed_state_pull_nothing_else_is_run() -> None:
    hits = [b for b in _blocks(_doc()) if "failed `state pull`" in b]
    assert len(hits) == 1
    assert "nothing" in hits[0]
    assert "state push" not in hits[0]


# ---- Criterion 11 (unchanged settings doc) ----


def test_c11_github_settings_doc_still_has_its_six_sections() -> None:
    text = (ROOT / "docs" / "ops" / "github-settings.md").read_text()
    assert len(re.findall(r"^## ", text, flags=re.M)) == 6
