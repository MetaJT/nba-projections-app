"""Validator tests for ticket scaffold/02, one or more per acceptance criterion.

PyYAML is not a project dependency (and pyproject.toml is out of scope for ticket 02), so
this file reads the workflow with a small indentation-based parser. It supports only what
ci.yml uses: nested mappings, lists of mappings, and scalar values. Criterion 6 (the `ci`
check concluding success on the pull request) cannot be asserted from inside pytest; its
evidence is a `gh pr checks` comment on the pull request.
"""

import re
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"

_KEY = re.compile(r"^([^\s:][^:]*?):(?:\s+(.*))?$")


def _scalar(text: str) -> str | None:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if text == "":
        return None
    return text


def _lines(raw: str) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for line in raw.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        out.append((len(line) - len(line.lstrip()), line.strip()))
    return out


def _parse(lines: list[tuple[int, str]], pos: int, indent: int) -> tuple[Any, int]:
    if lines[pos][1].startswith("- "):
        items: list[Any] = []
        while pos < len(lines) and lines[pos][0] == indent and lines[pos][1].startswith("- "):
            # Rewrite "- key: v" as a mapping line indented two columns further.
            lines[pos] = (indent + 2, lines[pos][1][2:])
            item, pos = _parse(lines, pos, indent + 2)
            items.append(item)
        return items, pos
    mapping: dict[str, Any] = {}
    while pos < len(lines) and lines[pos][0] == indent:
        match = _KEY.match(lines[pos][1])
        assert match, f"unparseable line: {lines[pos][1]!r}"
        key, value = match.group(1), match.group(2)
        pos += 1
        if value is None and pos < len(lines) and lines[pos][0] > indent:
            mapping[key], pos = _parse(lines, pos, lines[pos][0])
        elif value is None and pos < len(lines) and lines[pos][1].startswith("- "):
            mapping[key], pos = _parse(lines, pos, lines[pos][0])
        else:
            mapping[key] = _scalar(value or "")
    return mapping, pos


@pytest.fixture(scope="module")
def raw() -> str:
    return WORKFLOW.read_text()


@pytest.fixture(scope="module")
def workflow(raw: str) -> dict[str, Any]:
    parsed, _ = _parse(_lines(raw), 0, 0)
    assert isinstance(parsed, dict)
    return parsed


@pytest.fixture(scope="module")
def steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = workflow["jobs"]["ci"]["steps"]
    return result


def test_parser_reads_steps_as_list_of_mappings(steps: list[dict[str, Any]]) -> None:
    assert len(steps) >= 5
    assert all(isinstance(s, dict) for s in steps)


def test_criterion_1_name_and_triggers(workflow: dict[str, Any]) -> None:
    assert workflow["name"] == "CI"
    # YAML 1.1 loaders read the bare key `on` as True; accept either spelling.
    triggers = workflow.get("on", workflow.get("true"))
    assert isinstance(triggers, dict)
    assert "workflow_dispatch" in triggers
    assert "pull_request" in triggers
    pr = triggers["pull_request"]
    if pr is not None:
        for forbidden in ("branches", "branches-ignore", "paths", "paths-ignore"):
            assert forbidden not in pr


def test_criterion_1_no_filters_anywhere_in_file(raw: str) -> None:
    for forbidden in ("branches", "branches-ignore", "paths", "paths-ignore"):
        assert not re.search(rf"^\s*{forbidden}\s*:", raw, re.MULTILINE), forbidden


def test_criterion_2_exactly_one_job_named_ci_on_ubuntu_latest(
    workflow: dict[str, Any],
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
