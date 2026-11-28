"""Validator tests for ticket scaffold/03, one or more per acceptance criterion.

ship.yml is read with yaml.safe_load and checked on the parsed structure; PyYAML (YAML 1.1)
reads the bare key `on` as the boolean True. The settings doc is read as text. ship.yml only
runs from main, so these static checks are the evidence in this pull request; a live run is
part of the feature-level end-to-end check.
"""

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
SHIP_PATH = ROOT / ".github" / "workflows" / "ship.yml"
DOC_PATH = ROOT / "docs" / "ops" / "github-settings.md"


def _doc() -> str:
    return DOC_PATH.read_text()


def _code(text: str) -> str:
    """Drop comment-only lines so a commented-out guard cannot satisfy a text check."""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def _code_text() -> str:
    return _code(SHIP_PATH.read_text())


def _workflow() -> dict[Any, Any]:
    parsed = yaml.safe_load(SHIP_PATH.read_text())
    assert isinstance(parsed, dict)
    return parsed


def _on() -> dict[str, Any]:
    wf = _workflow()
    on = wf[True] if True in wf else wf["on"]
    assert isinstance(on, dict)
    return on


def _job() -> dict[str, Any]:
    jobs = _workflow()["jobs"]
    assert list(jobs) == ["ship"]
    job: dict[str, Any] = jobs["ship"]
    return job


def _step() -> dict[str, Any]:
    steps = _job()["steps"]
    assert len(steps) == 1
    step: dict[str, Any] = steps[0]
    return step


def _job_if() -> str:
    cond = _job()["if"]
    assert isinstance(cond, str)
    return " ".join(cond.split())


def _run_script() -> str:
    script = _step()["run"]
    assert isinstance(script, str)
    return script


def _env() -> dict[str, str]:
    env: dict[str, str] = _step()["env"]
    return env


# Criterion 1
def test_c1_on_block_is_only_workflow_run_ci_completed() -> None:
    assert _on() == {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}}


# Criterion 2
def test_c2_permissions_exactly_contents_and_pull_requests_write() -> None:
    assert _workflow()["permissions"] == {"contents": "write", "pull-requests": "write"}


def test_c2_no_job_level_permissions_override() -> None:
    assert "permissions" not in _job()
    assert "permissions" not in _step()
    assert len(re.findall(r"^\s*permissions:", _code_text(), re.M)) == 1


# Criterion 3
def test_c3_job_requires_conclusion_success() -> None:
    assert "github.event.workflow_run.conclusion == 'success'" in _job_if()


# Criterion 4
def test_c4_job_requires_event_pull_request() -> None:
    assert "github.event.workflow_run.event == 'pull_request'" in _job_if()


# Criterion 5
def test_c5_job_requires_feature_head_branch_prefix() -> None:
    assert "startsWith(github.event.workflow_run.head_branch, 'feature/')" in _job_if()


def test_c3_to_c5_conditions_are_anded_not_ored() -> None:
    cond = _job_if()
    assert "||" not in cond
    assert cond.count("&&") == 2
    assert not cond.lstrip().startswith("!")
    assert "!=" not in cond and "!startsWith" not in cond


# Criterion 6
def test_c6_script_exits_without_merge_unless_base_is_main() -> None:
    script = _run_script()
    assert "baseRefName" in script
    m = re.search(r'if \[ "\$base" != "main" \]; then\n(.*?)\n\s*fi', script, re.S)
    assert m, "base != main guard not found"
    assert "exit 0" in m.group(1)
    assert "gh pr merge" not in m.group(1)
    assert script.index('"$base" != "main"') < script.index("gh pr merge")


# Criterion 7
def test_c7_script_exits_without_merge_unless_ship_label() -> None:
    script = _run_script()
    m = re.search(
        r"if ! gh pr view \"\$PR_NUMBER\" --json labels --jq '\.labels\[\]\.name' "
        r"\| grep -qx 'ship'; then\n(.*?)\n\s*fi",
        script,
        re.S,
    )
    assert m, "ship label guard not found (exact-match grep -x required)"
    assert "exit 0" in m.group(1)
    assert "gh pr merge" not in m.group(1)
    assert script.index("grep -qx 'ship'") < script.index("gh pr merge")


def test_c3_to_c7_exactly_one_merge_command_after_all_guards() -> None:
    script = _run_script()
    assert script.count("gh pr merge") == 1
    assert "gh pr merge" not in _job_if()
    # the merge is the last statement, so no guard can be skipped past it
    assert script.strip().splitlines()[-1].strip().startswith("gh pr merge")


# Criterion 8
def test_c8_merge_command_uses_number_merge_and_event_head_sha() -> None:
    script = _run_script()
    assert 'gh pr merge "$PR_NUMBER" --merge --match-head-commit "$HEAD_SHA"' in script
    env = _env()
    assert re.fullmatch(r"\$\{\{\s*github\.event\.workflow_run\.head_sha\s*\}\}", env["HEAD_SHA"])
    assert re.fullmatch(
        r"\$\{\{\s*github\.event\.workflow_run\.pull_requests\[0\]\.number\s*\}\}",
        env["PR_NUMBER"],
    )


def test_c8_head_sha_is_not_fetched_from_the_pull_request() -> None:
    code = _code_text()
    assert "headRefOid" not in code
    assert not re.search(r"HEAD_SHA=", code)
    assert "--admin" not in code and "--auto" not in code


# Criterion 9
def test_c9_only_github_token_secret_is_referenced() -> None:
    found = re.findall(r"secrets\.[A-Za-z0-9_]+", SHIP_PATH.read_text())
    assert found, "expected GITHUB_TOKEN to be used"
    assert set(found) == {"secrets.GITHUB_TOKEN"}
    assert re.fullmatch(r"\$\{\{\s*secrets\.GITHUB_TOKEN\s*\}\}", _env()["GH_TOKEN"])


# Criterion 10
SETTINGS = [
    r"`ship` label",
    r"create and approve pull requests",
    r"ruleset on `main`",
    r"`DISCORD_WEBHOOK_URL` secret",
    r"`DISCORD_WEBHOOK_URL_STAGING` secret",
]


def _terms(text: str, *terms: str) -> None:
    flat = " ".join(text.split())
    for term in terms:
        assert term in flat, term


def _section(n: int) -> str:
    m = re.search(rf"^## {n}\. .*?(?=^## |\Z)", _doc(), re.M | re.S)
    assert m, f"section {n} missing"
    return m.group(0)


def test_c10_five_numbered_settings_present() -> None:
    for n, pattern in enumerate(SETTINGS, start=1):
        assert re.search(pattern, _section(n).splitlines()[0]), (n, pattern)
    assert len(re.findall(r"^## \d+\. ", _doc(), re.M)) == 5


def test_c10_label_and_actions_permission_timing() -> None:
    for n in (1, 2):
        _terms(_section(n), "before", "first", "feature-to-`main`", "`ship.yml`")


def test_c10_ruleset_timing() -> None:
    _terms(_section(3), "after feature 1")


def test_c10_webhook_timing() -> None:
    assert re.search(r"before feature 5", " ".join(_section(4).split()))
    assert re.search(r"before feature 7", " ".join(_section(5).split()))


def test_c10_deploy_flow_section() -> None:
    m = re.search(r"^## Deploy flow\n(.*)\Z", _doc(), re.M | re.S)
    assert m
    flow = " ".join(m.group(1).split())
    assert "feature/<name>" in flow and "`ship` label" in flow
    assert "Feature 1" in flow and "exception" in flow and "by hand" in flow


# Criterion 11 (amended: 0 required approvals; ship label is the human gate)
def test_c11_ruleset_lists_exactly_four_rules() -> None:
    sec = _section(3)
    rules = re.findall(r"^- (.*)$", sec, re.M)
    assert len(rules) == 4
    joined = [r.lower() for r in rules]
    assert "require a pull request" in joined[0]
    assert "`ci`" in rules[1] and "status check" in joined[1]
    assert "block force pushes" in joined[2]
    assert "block deletion" in joined[3]


def test_c11_required_approvals_are_zero() -> None:
    sec = " ".join(_section(3).split())
    assert re.search(r"required approvals\b[^.]*\b0\b", sec)
    assert not re.search(r"required approvals to [1-9]", sec)


def test_c11_ship_label_is_human_gate_write_access_only() -> None:
    sec = " ".join(_section(3).split())
    for term in ("`ship` label", "human gate", "approval", "write access", "apply"):
        assert term in sec, term


def test_c11_ruleset_required_not_optional() -> None:
    heading = _section(3).splitlines()[0]
    assert "required, not optional" in heading
    assert "is required" in " ".join(_section(3).split())


def test_c11_bot_data_not_targeted() -> None:
    sec = " ".join(_section(3).split())
    assert "targets `main`" in sec
    assert re.search(r"not target\w*\s+`bot-data`", sec)


# Criterion 12
def test_c12_doc_has_no_discord_webhook_url() -> None:
    assert "https://discord.com/api/webhooks" not in _doc()
    assert "discordapp.com/api/webhooks" not in _doc()
    assert "discord.com/api/webhooks" not in _doc()
