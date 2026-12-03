"""Validator tests for ticket core/11, one or more per acceptance criterion.

ship.yml and the docs are read through the shared helpers in conftest (D15: the /approved
comment). The launcher is also run as a real subprocess. The step-behaviour tests for ship.yml
live in test_ship_workflow_criteria.py and test_ship_attacker_criteria.py.
"""

import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from conftest import load_workflow, markdown_section

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "telemetry" / "run_claude.py"
SHIP = ROOT / ".github" / "workflows" / "ship.yml"
SETTINGS_DOC = ROOT / "docs" / "ops" / "github-settings.md"
TELEMETRY_DOC = ROOT / "docs" / "ops" / "telemetry.md"
STRIPPED = ("OTEL_LOG_USER_PROMPTS", "OTEL_LOG_ASSISTANT_RESPONSES")


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _job() -> dict[str, Any]:
    jobs = load_workflow(SHIP)["jobs"]
    assert len(jobs) == 1
    job: dict[str, Any] = next(iter(jobs.values()))
    return job


def _script() -> str:
    runs = [s["run"] for s in _job()["steps"] if "run" in s]
    assert len(runs) == 1
    script: str = runs[0]
    return script


def _deploy_flow() -> str:
    return markdown_section(SETTINGS_DOC.read_text(), "Deploy flow")


def _step_text(n: int) -> str:
    lines = _deploy_flow().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"{n}. "))
    end = next(
        (
            i
            for i, ln in enumerate(lines)
            if i > start and (re.match(r"\d+\. ", ln) or ln.startswith(("Feature", "- ")))
        ),
        len(lines),
    )
    return _collapse("\n".join(lines[start:end]))


# ---- Criteria 1 to 6: launcher in-process ----


def test_c1_stripped_env_and_telemetry_env(load_launcher: Callable[[], ModuleType]) -> None:
    mod = load_launcher()
    assert mod.STRIPPED_ENV == STRIPPED
    assert dict(mod.TELEMETRY_ENV) == {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_METRICS_EXPORTER": "otlp",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_EXPORTER_OTLP_PROTOCOL": "grpc",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://localhost:4317",
    }


def test_c2_build_env_strips_and_does_not_mutate(load_launcher: Callable[[], ModuleType]) -> None:
    mod = load_launcher()
    base = {
        "PATH": "/usr/bin",
        "OTEL_LOG_USER_PROMPTS": "1",
        "OTEL_LOG_ASSISTANT_RESPONSES": "",
        "OTEL_METRICS_EXPORTER": "none",
    }
    original = dict(base)
    result = mod.build_env(base)
    assert "OTEL_LOG_USER_PROMPTS" not in result
    assert "OTEL_LOG_ASSISTANT_RESPONSES" not in result
    assert result["PATH"] == "/usr/bin"
    assert result["OTEL_METRICS_EXPORTER"] == "otlp"
    assert result == {"PATH": "/usr/bin", **mod.TELEMETRY_ENV}
    assert base == original


def test_c3_main_passes_env_without_prompt_logging(
    load_launcher: Callable[[], ModuleType], monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = load_launcher()
    monkeypatch.setenv("OTEL_LOG_USER_PROMPTS", "1")
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(os, "execvpe", lambda *a: calls.append(a))
    mod.main(["-p", "hi"])
    assert len(calls) == 1
    file, argv, env = calls[0]
    assert (file, argv) == ("claude", ["claude", "-p", "hi"])
    assert "OTEL_LOG_USER_PROMPTS" not in env


def _raising(exc: BaseException) -> Callable[..., None]:
    def _boom(*_: object) -> None:
        raise exc

    return _boom


def test_c4_permission_error_returns_126(
    load_launcher: Callable[[], ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = load_launcher()
    monkeypatch.setattr(os, "execvpe", _raising(PermissionError(13, "Permission denied")))
    assert mod.main([]) == 126
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1
    assert "PermissionError" in err and "Permission denied" in err
    assert "Traceback" not in err


def test_c5_generic_oserror_returns_126(
    load_launcher: Callable[[], ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = load_launcher()
    monkeypatch.setattr(os, "execvpe", _raising(OSError(8, "Exec format error")))
    assert mod.main([]) == 126
    err = capsys.readouterr().err
    assert len(err.splitlines()) == 1
    assert "OSError" in err and "Exec format error" in err


def test_c6_file_not_found_still_127(
    load_launcher: Callable[[], ModuleType],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mod = load_launcher()
    monkeypatch.setattr(os, "execvpe", _raising(FileNotFoundError()))
    assert mod.main([]) == 127
    assert len(capsys.readouterr().err.splitlines()) == 1


# ---- Criterion 7: real subprocess ----


def test_c7_non_executable_claude_exits_126(tmp_path: Path) -> None:
    claude = tmp_path / "claude"
    claude.write_text("#!/bin/sh\necho hi\n")
    claude.chmod(0o644)
    result = subprocess.run(
        [sys.executable, str(LAUNCHER)],
        cwd=ROOT,
        env={"PATH": str(tmp_path), "HOME": os.environ.get("HOME", "/")},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 126, result.stderr
    assert len(result.stderr.splitlines()) == 1
    assert "Traceback" not in result.stderr


def test_c3_subprocess_fake_claude_does_not_see_prompt_logging_vars(tmp_path: Path) -> None:
    fake = tmp_path / "claude"
    fake.write_text(
        "#!/bin/sh\n"
        'echo "USER=${OTEL_LOG_USER_PROMPTS-unset}"\n'
        'echo "RESP=${OTEL_LOG_ASSISTANT_RESPONSES-unset}"\n'
        'echo "ENABLE=$CLAUDE_CODE_ENABLE_TELEMETRY"\n'
    )
    fake.chmod(0o755)
    result = subprocess.run(
        [sys.executable, str(LAUNCHER)],
        cwd=ROOT,
        env={
            "PATH": str(tmp_path),
            "HOME": os.environ.get("HOME", "/"),
            "OTEL_LOG_USER_PROMPTS": "1",
            "OTEL_LOG_ASSISTANT_RESPONSES": "1",
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["USER=unset", "RESP=unset", "ENABLE=1"]


# ---- Criterion 8 ----


def test_c8_telemetry_doc_names_stripped_vars_and_126() -> None:
    text = _collapse(TELEMETRY_DOC.read_text())
    for name in STRIPPED:
        assert name in text
    assert re.search(r"always removes `OTEL_LOG_USER_PROMPTS`", text)
    assert re.search(r"126 means `claude` was found but could not be run", text)


# ---- Criteria 9, 10, 13: ship.yml guard comments (D15 guards 1 to 7) ----


def _guard_lines() -> list[tuple[int, int]]:
    raw = SHIP.read_text().splitlines()
    return [
        (i, int(m.group(1)))
        for i, ln in enumerate(raw)
        if (m := re.match(r"\s*# Guard (\d+):", ln))
    ]


def _nearest_guard_above(needle: str) -> int:
    raw = SHIP.read_text().splitlines()
    idx = next(i for i, ln in enumerate(raw) if needle in ln and not ln.lstrip().startswith("#"))
    return max(n for i, n in _guard_lines() if i < idx)


def test_c9_guards_1_to_3_sit_above_the_job_if() -> None:
    raw = SHIP.read_text().splitlines()
    if_line = next(i for i, ln in enumerate(raw) if ln.strip().startswith("if:"))
    above = [n for i, n in _guard_lines() if i < if_line]
    assert above == [1, 2, 3]
    assert len(_job()["if"].split("&&")) == 3
    assert "||" not in _job()["if"]


def test_c10_guards_4_to_7_in_order_before_the_single_merge() -> None:
    script = _script()
    pos = [script.index(f"# Guard {n}:") for n in (4, 5, 6, 7)]
    assert pos == sorted(pos)
    assert script.count("gh pr merge") == 1
    assert max(pos) < script.index("gh pr merge")
    env = next(s for s in _job()["steps"] if "run" in s)["env"]
    assert "HEAD_SHA" not in env  # the head sha is read from the API, never from the event


def test_c13_guard_comments_numbered_and_adjacent_to_checks() -> None:
    assert [n for _, n in _guard_lines()] == [1, 2, 3, 4, 5, 6, 7]
    assert _nearest_guard_above('os.environ["COMMENT_BODY"]') == 4
    assert _nearest_guard_above('gh pr view "$PR_NUMBER"') == 5
    assert _nearest_guard_above("[0-9a-f]{40}") == 6
    assert _nearest_guard_above('gh api "repos/') == 7
    assert _nearest_guard_above("gh pr merge") == 7


# ---- Criteria 12, 14 to 17: docs ----


def test_c12_ruleset_four_rules_and_up_to_date_on() -> None:
    text = SETTINGS_DOC.read_text()
    section = text[text.index("## 3.") : text.index("## 4.")]
    bullets = [ln for ln in section.splitlines() if ln.startswith("- ")]
    assert len(bullets) == 4
    # include continuation lines of the bullet
    idx = section.index(next(b for b in bullets if "`ci`" in b))
    ci_rule = _collapse(section[idx : section.index("\n- ", idx)])
    assert "Require branches to be up to date before merging" in ci_rule
    assert "turned on" in ci_rule


def test_c14_deploy_flow_five_steps_and_phrases() -> None:
    section = _deploy_flow()
    numbered = [ln for ln in section.splitlines() if re.match(r"\d+\. ", ln)]
    assert [int(ln.split(".")[0]) for ln in numbered] == [1, 2, 3, 4, 5]
    assert "The orchestrator never comments `/approved`" in _step_text(1)
    assert "That comment is his approval" in _step_text(2)
    flat = _collapse(section)
    assert "`ship` label" not in flat.replace("the previous `ship.yml` (the `ship` label)", "")


def test_c15_step2_names_the_checks_and_the_reply() -> None:
    s2 = _step_text(2)
    assert "comments `/approved` in its conversation" in s2
    assert "`feature/*` into `main` from this repository" in s2
    assert "`ci` passed on the pull request's current head commit" in s2
    assert "merges that exact commit" in s2
    assert "`Merged <sha> into main.`" in s2


def test_c16_steps_3_to_5_phrases() -> None:
    assert "An `/approved` that did not merge is not remembered" in _step_text(3)
    assert "Jordan comments `/approved` again" in _step_text(3)
    s4 = _step_text(4)
    assert "the up-to-date rule blocks the merge" in s4
    assert "because the head is a new commit" in s4
    s5 = _step_text(5)
    assert "Editing or deleting a comment does nothing" in s5
    assert "Review comments and review summaries do not count" in s5


def test_c17_deploy_flow_notes_preserved_and_replaced() -> None:
    flat = _collapse(_deploy_flow())
    assert "No CI rerun is ever needed for approval" in flat
    assert "does not trigger other workflows" in flat
    assert "no `push` event on `main`" in flat
    assert "Feature 1 is the exception" in flat
    assert "by hand" in flat
    assert "does not run when a label is added" not in flat
    assert "reruns the latest CI run" not in flat


# ---- Criterion 18: gitignore ----


def _check_ignore(path: str) -> int:
    return subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode


def test_c18_gitignore_worktrees_only() -> None:
    assert _check_ignore(".claude/worktrees/x/pyproject.toml") == 0
    assert _check_ignore(".claude/agents/tpm.md") == 1
    assert ".claude/worktrees/" in (ROOT / ".gitignore").read_text().splitlines()


# ---- Criterion 19: no new secrets ----


def test_c19_no_secret_references() -> None:
    for path in (SHIP, LAUNCHER, SETTINGS_DOC, TELEMETRY_DOC):
        text = path.read_text()
        for m in re.finditer(r"secrets\.(\w+)", text):
            assert m.group(1) in {"GITHUB_TOKEN"}, f"{path.name}: {m.group(0)}"
        assert not re.search(r"https://discord(app)?\.com/api/webhooks/\S+", text)
        assert not re.search(r"\b(ghp_|github_pat_|xox[bp]-)\w+", text)
