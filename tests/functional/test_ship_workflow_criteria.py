"""Tests for ship.yml under D15 (the /approved comment) and its docs/ops text.

Structure tests read the workflow with the shared helpers in conftest. Step tests run the
step's run: script under `bash -e` with a stub `gh` first on PATH that logs its arguments
and returns canned raw JSON; the real python3 does the parsing. Nothing here posts a
comment or merges anything.
"""

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import load_workflow, markdown_section, workflow_triggers

ROOT = Path(__file__).resolve().parents[2]
SHIP_PATH = ROOT / ".github" / "workflows" / "ship.yml"
DOC_PATH = ROOT / "docs" / "ops" / "github-settings.md"

SHA = "0123456789abcdef0123456789abcdef01234567"
REPO = "owner/repo"
RUN_ID = "4242"


def _job() -> dict[str, Any]:
    jobs = load_workflow(SHIP_PATH)["jobs"]
    assert len(jobs) == 1
    job: dict[str, Any] = next(iter(jobs.values()))
    return job


def _run_script() -> str:
    runs = [s["run"] for s in _job()["steps"] if "run" in s]
    assert len(runs) == 1
    assert isinstance(runs[0], str)
    return runs[0]


# ---- Criteria 1 to 6: structure ----


def test_c1_trigger_is_only_issue_comment_created() -> None:
    assert workflow_triggers(load_workflow(SHIP_PATH)) == {"issue_comment": {"types": ["created"]}}


def test_c2_permissions_exact_and_no_job_permissions() -> None:
    wf = load_workflow(SHIP_PATH)
    assert wf["permissions"] == {"contents": "write", "pull-requests": "write", "checks": "read"}
    assert all("permissions" not in job for job in wf["jobs"].values())


def test_c3_concurrency() -> None:
    assert load_workflow(SHIP_PATH)["concurrency"] == {
        "group": "ship-${{ github.event.issue.number }}",
        "cancel-in-progress": False,
    }


def test_c4_job_if_and_guard_comments() -> None:
    parts = [p.strip() for p in _job()["if"].split("&&")]
    assert parts == [
        "github.event.issue.pull_request",
        "github.event.comment.user.login == github.repository_owner",
        "contains(github.event.comment.body, '/approved')",
    ]
    text = SHIP_PATH.read_text()
    positions = []
    for n in range(1, 8):
        assert text.count(f"# Guard {n}:") == 1
        positions.append(text.index(f"# Guard {n}:"))
    assert positions == sorted(positions)


def test_c5_single_run_step_no_uses_env_mapping() -> None:
    steps = _job()["steps"]
    assert sum("run" in s for s in steps) == 1
    assert not any("uses" in s for s in steps)
    assert "${{" not in _run_script()
    step = next(s for s in steps if "run" in s)
    assert step["env"] == {
        "GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "GH_REPO": "${{ github.repository }}",
        "PR_NUMBER": "${{ github.event.issue.number }}",
        "COMMENT_BODY": "${{ github.event.comment.body }}",
    }


def test_c6_no_jq_no_q_option_no_body_echo() -> None:
    script = _run_script()
    for line in script.splitlines():
        if re.match(r"\s*(?:\w+=\$\()?\s*gh\b", line) or "gh " in line:
            assert " --jq" not in line and not re.search(r"\s-q\b", line)
        assert not re.match(r"\s*jq\b", line) and "| jq" not in line
        assert not (re.search(r"\b(echo|printf)\b", line) and "COMMENT_BODY" in line)


# ---- Criteria 7 to 16: the step, run under bash -e with a stub gh ----

STUB_GH = """#!/bin/bash
echo "$*" >> "$STUB_LOG"
case "$1" in
  pr)
    case "$2" in
      view) [ "${STUB_VIEW_RC:-0}" = 0 ] || exit 1; cat "$STUB_VIEW_JSON" ;;
      merge) exit "${STUB_MERGE_RC:-0}" ;;
      comment) exit 0 ;;
    esac ;;
  api) cat "$STUB_API_JSON" ;;
esac
"""


def _pr(**over: object) -> dict[str, Any]:
    pr: dict[str, Any] = {
        "state": "OPEN",
        "baseRefName": "main",
        "headRefName": "feature/x",
        "headRefOid": SHA,
        "isCrossRepository": False,
    }
    pr.update(over)
    return pr


def _run(
    result: dict[str, Any], body: str = "/approved"
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the script; result is a dict of tmp_path, pr, api, view_rc, merge_rc."""
    tmp: Path = result["tmp"]
    binp = tmp / "bin"
    binp.mkdir(exist_ok=True)
    gh = binp / "gh"
    gh.write_text(STUB_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    log = tmp / "log"
    log.write_text("")
    (tmp / "view.json").write_text(json.dumps(result.get("pr", _pr())))
    (tmp / "api.json").write_text(json.dumps(result.get("api", _api(_run_ci(10)))))
    script = tmp / "step.sh"
    script.write_text(_run_script())
    env = {
        "PATH": f"{binp}{os.pathsep}{os.environ['PATH']}",
        "COMMENT_BODY": body,
        "PR_NUMBER": "5",
        "GH_REPO": REPO,
        "GH_TOKEN": "x",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_RUN_ID": RUN_ID,
        "STUB_LOG": str(log),
        "STUB_VIEW_JSON": str(tmp / "view.json"),
        "STUB_API_JSON": str(tmp / "api.json"),
        "STUB_VIEW_RC": str(result.get("view_rc", 0)),
        "STUB_MERGE_RC": str(result.get("merge_rc", 0)),
    }
    proc = subprocess.run(["bash", "-e", str(script)], env=env, capture_output=True, text=True)
    return proc, log.read_text().splitlines()


def _run_ci(
    run_id: int,
    status: str = "completed",
    conclusion: str | None = "success",
    slug: str = "github-actions",
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": "ci",
        "status": status,
        "conclusion": conclusion,
        "app": {"slug": slug},
    }


def _api(*runs: dict[str, Any]) -> dict[str, Any]:
    return {"total_count": len(runs), "check_runs": list(runs)}


def _go(
    tmp_path: Path, body: str = "/approved", **kw: object
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    return _run({"tmp": tmp_path, **kw}, body)


def _comments(log: list[str]) -> list[str]:
    return [ln for ln in log if ln.startswith("pr comment")]


def _merges(log: list[str]) -> list[str]:
    return [ln for ln in log if ln.startswith("pr merge")]


@pytest.mark.parametrize(
    "body", ["/approved", " /Approved \n", "/APPROVED", "\r\n/approved\r\n", "\t/approved "]
)
def test_c7_exact_body_variants_merge(tmp_path: Path, body: str) -> None:
    proc, log = _go(tmp_path, body)
    assert proc.returncode == 0
    assert _merges(log) == [f"pr merge 5 --merge --match-head-commit {SHA}"]
    assert log[-1] == f"pr comment 5 --body Merged {SHA} into main."


@pytest.mark.parametrize(
    "body",
    ["/approved please", "please /approved", "/ approved", "> /approved", "/approved SENTINEL-77"],
)
def test_c8_non_exact_body_is_silent(tmp_path: Path, body: str) -> None:
    proc, log = _go(tmp_path, body)
    assert proc.returncode == 0
    assert log == []
    assert "SENTINEL-77" not in proc.stdout + proc.stderr


@pytest.mark.parametrize(
    ("over", "field"),
    [
        ({"state": "CLOSED"}, "state"),
        ({"state": "MERGED"}, "state"),
        ({"baseRefName": "develop"}, "baseRefName"),
        ({"headRefName": "ticket/x"}, "headRefName"),
        ({"isCrossRepository": True}, "isCrossRepository"),
    ],
)
def test_c9_pr_shape_refusals(tmp_path: Path, over: dict[str, Any], field: str) -> None:
    proc, log = _go(tmp_path, pr=_pr(**over))
    assert proc.returncode == 0
    assert _merges(log) == []
    comments = _comments(log)
    assert len(comments) == 1 and field in comments[0]


def test_c10_pr_view_failure_fails_without_merge(tmp_path: Path) -> None:
    proc, log = _go(tmp_path, view_rc=1)
    assert proc.returncode != 0
    assert _merges(log) == []


@pytest.mark.parametrize("sha", ["", "abc123"])
def test_c11_bad_head_sha_fails_closed(tmp_path: Path, sha: str) -> None:
    proc, log = _go(tmp_path, pr=_pr(headRefOid=sha))
    assert proc.returncode == 1
    assert not any(ln.startswith("api") for ln in log)
    assert _merges(log) == []
    assert len(_comments(log)) == 1


def test_c12_no_github_actions_ci_run(tmp_path: Path) -> None:
    proc, log = _go(tmp_path, api=_api(_run_ci(10, slug="other-app")))
    assert proc.returncode == 0
    assert _merges(log) == []
    assert _comments(log) == [f"pr comment 5 --body CI has not run on {SHA}"]
    assert f"api repos/{REPO}/commits/{SHA}/check-runs?check_name=ci&filter=latest" in log


@pytest.mark.parametrize("newer_first", [True, False])
def test_c13_newest_run_still_running(tmp_path: Path, newer_first: bool) -> None:
    runs = [_run_ci(11, "in_progress", None), _run_ci(10)]
    if not newer_first:
        runs.reverse()
    proc, log = _go(tmp_path, api=_api(*runs))
    assert proc.returncode == 0
    assert _merges(log) == []
    assert _comments(log) == [
        f"pr comment 5 --body CI is still running on {SHA}; comment /approved again after it passes"
    ]


def test_c14_newest_run_failed(tmp_path: Path) -> None:
    proc, log = _go(tmp_path, api=_api(_run_ci(10), _run_ci(11, conclusion="failure")))
    assert proc.returncode == 0
    assert _merges(log) == []
    assert _comments(log) == [f"pr comment 5 --body CI concluded failure on {SHA}; not merging"]


def test_c15_refused_merge_comments_run_url(tmp_path: Path) -> None:
    proc, log = _go(tmp_path, merge_rc=1)
    assert proc.returncode == 1
    comments = _comments(log)
    assert len(comments) == 1
    assert f"https://github.com/{REPO}/actions/runs/{RUN_ID}" in comments[0]


def test_c16_branch_name_never_in_comments(tmp_path: Path) -> None:
    sentinel = _pr(headRefName="feature/SENTINEL-88")
    scenarios: list[dict[str, Any]] = [
        {"pr": _pr(headRefName="feature/SENTINEL-88", state="CLOSED")},
        {"pr": _pr(headRefName="feature/SENTINEL-88", headRefOid="")},
        {"pr": sentinel, "api": _api()},
        {"pr": sentinel, "api": _api(_run_ci(11, "in_progress", None))},
        {"pr": sentinel, "api": _api(_run_ci(11, conclusion="failure"))},
        {"pr": sentinel, "merge_rc": 1},
        {"pr": sentinel},
    ]
    for i, sc in enumerate(scenarios):
        sub = tmp_path / str(i)
        sub.mkdir()
        _, log = _go(sub, **sc)
        assert all("SENTINEL-88" not in c for c in _comments(log))


# ---- Criteria 17 and 18: docs/ops/github-settings.md ----


def _flat(text: str) -> str:
    """Collapse line breaks inside each paragraph so whole blocks compare by words."""
    paras = [" ".join(p.split()) for p in re.split(r"\n\s*\n", text.strip())]
    return "\n\n".join(paras)


def test_c17_sections_match_expected_blocks() -> None:
    doc = DOC_PATH.read_text()
    expected = {
        "1. Delete the `ship` label": SECTION_1,
        "2. Allow Actions to create and approve pull requests": SECTION_2,
        "3. Branch ruleset on `main` (required, not optional)": SECTION_3,
        "4. `DISCORD_WEBHOOK_URL` secret": SECTION_4,
        "5. `DISCORD_WEBHOOK_URL_STAGING` secret": SECTION_5,
        "Deploy flow": DEPLOY_FLOW,
    }
    for heading, want in expected.items():
        assert _flat(markdown_section(doc, heading)) == _flat(want), heading
    assert len(re.findall(r"^## ", doc, re.M)) == len(expected)
    assert "The `ship` label is the human gate" not in doc


def test_c18_doc_has_no_old_flow_text() -> None:
    doc = DOC_PATH.read_text()
    for banned in ("gh run rerun", "remove the `ship` label", "workflow_run"):
        assert banned not in doc


# ---- Expected doc blocks ----

SECTION_1 = """\
## 1. Delete the `ship` label

The `ship` label is no longer used (decision D15). Delete it after feature 3
(`data-providers`) has merged into `main`; feature 3's own merge is the last one that uses
it. Nothing else replaces it in the settings: `/approved` needs no setup.

"""

SECTION_2 = """\
## 2. Allow Actions to create and approve pull requests

Settings, Actions, General, Workflow permissions: allow GitHub Actions to create and
approve pull requests. Apply it before the first feature-to-`main` merge by `ship.yml`.

"""

SECTION_3 = """\
## 3. Branch ruleset on `main` (required, not optional)

Apply it right after feature 1 (`scaffold`) merges. The `ci` check must have run once
before it can be required. This ruleset is required (decision D7), not optional.

Rules for `main`, exactly these four:

- Require a pull request before merging. Set required approvals to 0. Any higher number
  would stop `ship.yml` from merging.
- Require the status check named `ci` to pass, with "Require branches to be up to date
  before merging" turned on (Jordan, 2026-11-28).
- Block force pushes.
- Block deletion.

Jordan's `/approved` comment is the human gate in place of an approval. `ship.yml` accepts
it only from the repository owner's account, so a comment from anyone else does nothing.
The ruleset is unchanged by this: 0 approvals, `ci` required, branches up to date.

The ruleset targets `main` only. It does not target `bot-data`, so `GITHUB_TOKEN` can
force-push that branch.

"""

SECTION_4 = """\
## 4. `DISCORD_WEBHOOK_URL` secret

Add an Actions secret named `DISCORD_WEBHOOK_URL`. Apply it before feature 5
(`pregame-posts`) merges to `main`.

"""

SECTION_5 = """\
## 5. `DISCORD_WEBHOOK_URL_STAGING` secret

Add an Actions secret named `DISCORD_WEBHOOK_URL_STAGING`. Apply it before feature 7
(`ops-phase-2`) starts.

"""

DEPLOY_FLOW = """\
## Deploy flow

1. After the last ticket merges and the validator's end-to-end run passes on the feature
   branch, the orchestrator opens a pull request `feature/<name>` into `main`, waits for
   the `ci` check to finish (`gh pr checks <number> --watch`), and tells Jordan the pull
   request is ready, with the CI result. The orchestrator never comments `/approved`.
2. Jordan reviews the pull request and comments `/approved` in its conversation. That
   comment is his approval and starts the merge. `ship.yml` checks that the comment is his,
   that the pull request is `feature/*` into `main` from this repository, and that `ci`
   passed on the pull request's current head commit, then merges that exact commit and
   replies `Merged <sha> into main.`
3. If CI is still running or failed, or GitHub refuses the merge, `ship.yml` replies with
   the reason and does nothing else. An `/approved` that did not merge is not remembered.
   Once `ci` has passed on the current head, Jordan comments `/approved` again.
4. If `main` has moved since CI passed, the up-to-date rule blocks the merge. The
   orchestrator updates the feature branch from `main`; the push starts a new CI run, and
   the orchestrator tells Jordan when it has passed. Jordan comments `/approved` again,
   because the head is a new commit.
5. To withhold approval, do not comment. Editing or deleting a comment does nothing, and
   only a new comment whose whole text is `/approved` (any letter case, surrounding spaces
   ignored) counts. Review comments and review summaries do not count.

Feature 1 is the exception: it was merged by hand after Jordan's approval. Feature 3
(`data-providers`) is merged by the previous `ship.yml` (the `ship` label), because the
`/approved` workflow only takes effect once it is on `main`.

- No CI rerun is ever needed for approval. Do not use "Run workflow" on CI for this;
  `ship.yml` reads the `ci` check on the pull request's head commit and nothing else.
- A merge made by `ship.yml` uses `GITHUB_TOKEN`, so it does not trigger other workflows:
  there is no `push` event on `main` after it. Scheduled workflows are unaffected because
  they read `main` when they run, but a future workflow triggered by `push` to `main` will
  not fire after a `ship.yml` merge.
"""
