"""Validator tests for ticket core/11, one or more per acceptance criterion.

ship.yml is parsed with yaml.safe_load; its merge-step script is executed with bash against a
stub `gh`. The launcher is also run as a real subprocess. Docs are read as text.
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
import yaml

ROOT = Path(__file__).resolve().parents[2]
LAUNCHER = ROOT / "telemetry" / "run_claude.py"
SHIP = ROOT / ".github" / "workflows" / "ship.yml"
SETTINGS_DOC = ROOT / "docs" / "ops" / "github-settings.md"
TELEMETRY_DOC = ROOT / "docs" / "ops" / "telemetry.md"
STRIPPED = ("OTEL_LOG_USER_PROMPTS", "OTEL_LOG_ASSISTANT_RESPONSES")


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _job() -> dict[str, Any]:
    job: dict[str, Any] = yaml.safe_load(SHIP.read_text())["jobs"]["ship"]
    return job


def _step() -> dict[str, Any]:
    steps = _job()["steps"]
    assert len(steps) == 1
    step: dict[str, Any] = steps[0]
    return step


def _script() -> str:
    script: str = _step()["run"]
    return script


def _deploy_flow() -> str:
    text = SETTINGS_DOC.read_text()
    return text[text.index("## Deploy flow") :]


def _step_text(n: int) -> str:
    lines = _deploy_flow().splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(f"{n}. "))
    end = next((i for i, ln in enumerate(lines) if i > start and re.match(r"\d+\. ", ln)), None)
    if end is None:
        end = next(
            (i for i, ln in enumerate(lines) if i > start and ln.startswith(("Feature", "- "))),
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


# ---- Criteria 9, 10, 13: ship.yml structure ----


def test_c9_job_if_is_four_anded_conditions_with_guard_comments() -> None:
    cond = _collapse(str(_job()["if"]))
    parts = [p.strip() for p in cond.split("&&")]
    assert len(parts) == 4
    assert "||" not in cond
    assert parts[0] == "github.event.workflow_run.conclusion == 'success'"
    assert parts[1] == "github.event.workflow_run.event == 'pull_request'"
    assert parts[2] == "startsWith(github.event.workflow_run.head_branch, 'feature/')"
    assert parts[3] == "github.event.workflow_run.head_repository.full_name == github.repository"
    raw = SHIP.read_text().splitlines()
    if_line = next(i for i, ln in enumerate(raw) if ln.strip().startswith("if:"))
    above = [ln for ln in raw[:if_line] if re.match(r"\s*# Guard \d+:", ln)]
    assert [re.match(r"\s*# Guard (\d+):", ln).group(1) for ln in above] == [  # type: ignore[union-attr]
        "1",
        "2",
        "3",
        "4",
    ]


def test_c10_step_env_and_guard_comments_before_single_merge() -> None:
    env = _step()["env"]
    assert env["HEAD_SHA"] == "${{ github.event.workflow_run.head_sha }}"
    pr_vars = [
        k
        for k, v in env.items()
        if v == "${{ github.event.workflow_run.pull_requests[0].head.sha }}"
    ]
    assert len(pr_vars) == 1
    script = _script()
    pos = [script.index(f"# Guard {n}:") for n in (5, 6, 7)]
    assert pos == sorted(pos)
    assert script.count("gh pr merge") == 1
    assert max(pos) < script.index("gh pr merge")


def test_c13_guard_comments_numbered_and_adjacent_to_checks() -> None:
    raw = SHIP.read_text().splitlines()
    guards = [
        (i, int(m.group(1)))
        for i, ln in enumerate(raw)
        if (m := re.match(r"\s*# Guard (\d+):", ln))
    ]
    assert [n for _, n in guards] == [1, 2, 3, 4, 5, 6, 7]

    def nearest_above(needle: str) -> int:
        idx = next(
            i for i, ln in enumerate(raw) if needle in ln and not ln.lstrip().startswith("#")
        )
        return max(n for i, n in guards if i < idx)

    assert nearest_above('if [ "$base" != "main" ]; then') == 6
    assert nearest_above('gh pr view "$PR_NUMBER" --json labels') == 7
    head_cmp = next(ln for ln in raw if "HEAD_SHA" in ln and "if [" in ln and "PR_NUMBER" not in ln)
    assert nearest_above(head_cmp.strip()) == 5
    assert not [ln for ln in raw if "Guard 5" in ln and "label" in ln]


# ---- Criterion 11: execute the step script against a stub gh ----

STUB_GH = """#!/bin/bash
echo "$*" >> "$GH_LOG"
if [[ "$*" == *baseRefName* ]]; then echo "$STUB_BASE"; exit 0; fi
if [[ "$*" == *labels* ]]; then
  if [ -n "$STUB_LABELS" ]; then echo "$STUB_LABELS"; fi
  exit 0
fi
exit 0
"""


def _run_script(
    tmp_path: Path,
    *,
    pr_number: str = "7",
    head: str = "abc",
    pr_head: str = "abc",
    base: str = "main",
    labels: str = "ship",
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    stubdir = tmp_path / "bin"
    stubdir.mkdir()
    gh = stubdir / "gh"
    gh.write_text(STUB_GH)
    gh.chmod(0o755)
    log = tmp_path / "gh.log"
    log.write_text("")
    env_map = _step()["env"]
    pr_var = next(
        k
        for k, v in env_map.items()
        if v == "${{ github.event.workflow_run.pull_requests[0].head.sha }}"
    )
    env = {
        "PATH": f"{stubdir}:/usr/bin:/bin",
        "GH_LOG": str(log),
        "STUB_BASE": base,
        "STUB_LABELS": labels,
        "PR_NUMBER": pr_number,
        "HEAD_SHA": head,
        pr_var: pr_head,
    }
    result = subprocess.run(
        ["bash", "-c", _script()], env=env, capture_output=True, text=True, timeout=30
    )
    return result, log.read_text().splitlines()


def test_c11_head_sha_differs_no_merge(tmp_path: Path) -> None:
    result, calls = _run_script(tmp_path, pr_head="def")
    assert result.returncode == 0
    assert len(result.stdout.splitlines()) == 1
    assert not [c for c in calls if c.startswith("pr merge")]


def test_c11_all_guards_pass_merges_once(tmp_path: Path) -> None:
    result, calls = _run_script(tmp_path)
    assert result.returncode == 0, result.stderr
    assert [c for c in calls if c.startswith("pr merge")] == [
        "pr merge 7 --merge --match-head-commit abc"
    ]


def test_c11_base_not_main_no_merge(tmp_path: Path) -> None:
    result, calls = _run_script(tmp_path, base="feature/x")
    assert result.returncode == 0
    assert not [c for c in calls if c.startswith("pr merge")]


def test_c11_no_ship_label_no_merge(tmp_path: Path) -> None:
    result, calls = _run_script(tmp_path, labels="")
    assert result.returncode == 0
    assert not [c for c in calls if c.startswith("pr merge")]


def test_c11_other_label_only_no_merge(tmp_path: Path) -> None:
    result, calls = _run_script(tmp_path, labels="shipped\nbug")
    assert result.returncode == 0
    assert not [c for c in calls if c.startswith("pr merge")]


def test_c11_empty_pr_number_no_gh_call(tmp_path: Path) -> None:
    result, calls = _run_script(tmp_path, pr_number="")
    assert result.returncode == 0
    assert calls == []


# ---- Criteria 12, 14 to 17: docs ----


def test_c12_ruleset_four_rules_and_up_to_date_on() -> None:
    text = SETTINGS_DOC.read_text()
    section = text[text.index("## 3.") : text.index("## 4.")]
    bullets = [ln for ln in section.splitlines() if ln.startswith("- ")]
    assert len(bullets) == 4
    ci_rule = _collapse(next(b for b in bullets if "`ci`" in b))
    # include continuation lines of the bullet
    idx = section.index(next(b for b in bullets if "`ci`" in b))
    ci_rule = _collapse(section[idx : section.index("\n- ", idx)])
    assert "Require branches to be up to date before merging" in ci_rule
    assert "turned on" in ci_rule


def test_c14_deploy_flow_six_steps_and_phrases() -> None:
    section = _deploy_flow()
    numbered = [ln for ln in section.splitlines() if re.match(r"\d+\. ", ln)]
    assert [int(ln.split(".")[0]) for ln in numbered] == [1, 2, 3, 4, 5, 6]
    assert "never adds the `ship` label" in _step_text(1)
    assert "Adding the `ship` label is his approval" in _step_text(2)
    assert "Only Jordan adds it" in _step_text(2)
    flat = _collapse(section)
    assert "and adds the `ship` label" not in flat
    assert "Add the label when the pull request is opened" not in flat


def test_c15_step4_commands_in_order_and_phrases() -> None:
    s4 = _step_text(4)
    cmds = [
        "gh run list --workflow CI --branch feature/<name> --event pull_request "
        "--limit 1 --json databaseId,headSha",
        "gh pr view <number> --json headRefOid",
        "gh run rerun <databaseId>",
    ]
    positions = [s4.index(c) for c in cmds]
    assert positions == sorted(positions)
    assert "workflow_dispatch" in s4
    assert "reads the label at run time" in s4


def test_c16_steps_3_5_6_phrases() -> None:
    assert "If CI is still running when the label is added, nothing else is needed" in _step_text(3)
    s5 = _step_text(5)
    assert "the up-to-date rule blocks the merge" in s5
    assert "updates the feature branch from `main` instead of rerunning" in s5
    assert "remove the `ship` label" in _step_text(6)


def test_c17_deploy_flow_notes_preserved_and_replaced() -> None:
    flat = _collapse(_deploy_flow())
    assert "does not run when a label is added" in flat
    assert "only sees the `ship` label if it is on the pull request when CI completes" in flat
    assert "the orchestrator reruns the latest CI run as in step 4" in flat
    assert "rerun CI on the pull request" not in flat
    assert "does not trigger other workflows" in flat
    assert "no `push` event on `main`" in flat
    assert "Feature 1 is the exception" in flat
    assert "by hand" in flat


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
