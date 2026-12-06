"""Attacker-angle tests for ship.yml under D15 (ticket data-providers/08).

The repository is public, so anyone can comment. These tests run the step's `run:` script
under `bash -e` with a stub `gh` on PATH and assert one invariant everywhere: `gh pr merge`
is called only when every guard passes, only with the exact sha read from the pull request,
and the comment body never reaches a command line, a comment, or the output.

The job-level guards (guards 1 to 3) are GitHub expressions and cannot run here; their
structure is checked through the workflow helpers. Nothing here posts, labels, or merges.
"""

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import load_workflow, workflow_triggers

ROOT = Path(__file__).resolve().parents[2]
SHIP_PATH = ROOT / ".github" / "workflows" / "ship.yml"
SHA = "0123456789abcdef0123456789abcdef01234567"
MOVED = "fedcba9876543210fedcba9876543210fedcba98"
SENTINEL = "SENTINEL-4471"
TOKEN = "tok-SENTINEL-9f3c"

# The stub records every call. `pr merge` emulates --match-head-commit: it is refused when the
# sha given differs from STUB_CURRENT_HEAD (the head after the pull request moved).
STUB_GH = """#!/bin/bash
echo "$*" >> "$STUB_LOG"
case "$1 $2" in
  "pr view") [ "${STUB_VIEW_RC:-0}" = 0 ] || exit 1; cat "$STUB_VIEW_JSON" ;;
  "pr merge")
    [ "${STUB_MERGE_RC:-0}" = 0 ] || exit 1
    if [ -n "$STUB_CURRENT_HEAD" ]; then
      prev=""
      for a in "$@"; do
        if [ "$prev" = "--match-head-commit" ] && [ "$a" != "$STUB_CURRENT_HEAD" ]; then exit 1; fi
        prev="$a"
      done
    fi ;;
  "pr comment") ;;
  api\\ *) [ "${STUB_API_RC:-0}" = 0 ] || exit 1; cat "$STUB_API_JSON" ;;
esac
exit 0
"""


def _script() -> str:
    jobs = load_workflow(SHIP_PATH)["jobs"]
    runs = [s["run"] for job in jobs.values() for s in job["steps"] if "run" in s]
    assert len(runs) == 1
    return str(runs[0])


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


def _ci(
    run_id: int = 10,
    status: str = "completed",
    conclusion: object = "success",
    slug: str = "github-actions",
    name: str = "ci",
) -> dict[str, Any]:
    return {
        "id": run_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "app": {"slug": slug},
    }


def _api(*runs: dict[str, Any]) -> dict[str, Any]:
    return {"total_count": len(runs), "check_runs": list(runs)}


class Result:
    def __init__(self, proc: subprocess.CompletedProcess[str], log: list[str], tmp: Path) -> None:
        self.proc = proc
        self.log = log
        self.tmp = tmp

    @property
    def merges(self) -> list[str]:
        return [ln for ln in self.log if ln.startswith("pr merge")]

    @property
    def comments(self) -> list[str]:
        return [ln for ln in self.log if ln.startswith("pr comment")]

    @property
    def api_calls(self) -> list[str]:
        return [ln for ln in self.log if ln.startswith("api ")]


def _run(
    tmp: Path,
    *,
    body: str = "/approved",
    pr: dict[str, Any] | str | None = None,
    api: dict[str, Any] | None = None,
    api_raw: str | None = None,
    pr_number: str = "5",
    env_extra: dict[str, str] | None = None,
) -> Result:
    binp = tmp / "bin"
    binp.mkdir(exist_ok=True)
    gh = binp / "gh"
    gh.write_text(STUB_GH)
    gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
    log = tmp / "log"
    log.write_text("")
    # A str is written exactly as given (raw, possibly not JSON); anything else as JSON.
    view = pr if isinstance(pr, str) else json.dumps(_pr() if pr is None else pr)
    (tmp / "view.json").write_text(view)
    (tmp / "api.json").write_text(
        api_raw if api_raw is not None else json.dumps(_api(_ci()) if api is None else api)
    )
    script = tmp / "step.sh"
    script.write_text(_script())
    work = tmp / "work"
    work.mkdir(exist_ok=True)
    env = {
        "PATH": f"{binp}{os.pathsep}{os.environ['PATH']}",
        "COMMENT_BODY": body,
        "PR_NUMBER": pr_number,
        "GH_REPO": "owner/repo",
        "GH_TOKEN": "x",
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_RUN_ID": "99",
        "STUB_LOG": str(log),
        "STUB_VIEW_JSON": str(tmp / "view.json"),
        "STUB_API_JSON": str(tmp / "api.json"),
        **(env_extra or {}),
    }
    proc = subprocess.run(
        ["bash", "-e", str(script)], env=env, capture_output=True, text=True, cwd=work
    )
    return Result(proc, log.read_text().splitlines(), tmp)


def _assert_no_merge(r: Result) -> None:
    assert r.merges == [], r.log


def _assert_clean(r: Result, *, body_marker: str | None = None) -> None:
    """No file was planted in the working directory and the marker never leaked."""
    assert list((r.tmp / "work").iterdir()) == []
    if body_marker:
        assert body_marker not in "\n".join(r.log)
        assert body_marker not in r.proc.stdout + r.proc.stderr


# ---- Guards 1 to 3 (job level): structure only ----


def test_job_guards_use_owner_login_and_created_only() -> None:
    wf = load_workflow(SHIP_PATH)
    # An edited comment cannot fire it: the only event type is `created`.
    assert workflow_triggers(wf) == {"issue_comment": {"types": ["created"]}}
    job = next(iter(wf["jobs"].values()))
    conds = [c.strip() for c in job["if"].split("&&")]
    # The owner is compared by login against the repository owner, not by a mutable
    # author_association or a hard-coded name, and the conditions are ANDed only.
    assert "github.event.comment.user.login == github.repository_owner" in conds
    assert "||" not in job["if"]
    assert "author_association" not in job["if"]
    assert "github.event.issue.pull_request" in conds


# ---- Guard 4: the exact body; shell metacharacters never run ----


@pytest.mark.parametrize(
    "payload",
    [
        "/approved $(touch PWNED)",
        "/approved `touch PWNED`",
        "/approved; touch PWNED",
        "/approved && touch PWNED",
        "/approved\n$(touch PWNED)",
        "/approved\ntouch PWNED",
        "$(touch PWNED)",
        "`touch PWNED`",
        '"; touch PWNED; echo "',
        "/approved' ; touch PWNED ; '",
        "/approved\\\ntouch PWNED",
        "/approvedd",
        "//approved",
        "/approved/",
        "/approved​",
        "",
        "   ",
    ],
)
def test_nonmatching_or_hostile_body_is_inert(tmp_path: Path, payload: str) -> None:
    r = _run(tmp_path, body=payload + SENTINEL if payload else payload)
    assert r.proc.returncode == 0, r.proc.stderr
    assert r.log == []
    _assert_clean(r, body_marker=SENTINEL)
    assert not (tmp_path / "PWNED").exists()


@pytest.mark.parametrize("body", ["$(touch PWNED)", "`touch PWNED`", "${GH_TOKEN}"])
def test_metacharacter_body_does_not_reach_a_command_line(tmp_path: Path, body: str) -> None:
    r = _run(tmp_path, body=f"{body} {SENTINEL}", env_extra={"GH_TOKEN": TOKEN})
    assert r.log == []
    _assert_clean(r, body_marker=SENTINEL)
    # the token value is not echoed, logged or passed to a command either
    assert TOKEN not in r.proc.stdout
    assert TOKEN not in r.proc.stderr
    assert TOKEN not in "\n".join(r.log)


def test_exact_body_with_valid_everything_merges_and_body_is_not_logged(tmp_path: Path) -> None:
    r = _run(tmp_path, body="  /APPROVED\r\n")
    assert r.proc.returncode == 0, r.proc.stderr
    assert r.merges == [f"pr merge 5 --merge --match-head-commit {SHA}"]
    # the body as sent is never printed or logged when the script accepts it
    assert "/APPROVED" not in r.proc.stdout
    assert "/APPROVED" not in r.proc.stderr
    assert "/APPROVED" not in "\n".join(r.log)


# ---- Guard 5: pull request shape ----


@pytest.mark.parametrize(
    "over",
    [
        {"state": "CLOSED"},
        {"state": "MERGED"},
        {"state": "open"},
        {"state": None},
        {"baseRefName": "develop"},
        {"baseRefName": "main2"},
        {"baseRefName": "Main"},
        {"baseRefName": "feature/data-providers"},
        {"headRefName": "ticket/x"},
        {"headRefName": "feature"},
        {"headRefName": "Feature/x"},
        {"headRefName": "xfeature/x"},
        {"headRefName": "main"},
        {"headRefName": None},
        {"isCrossRepository": True},
        {"isCrossRepository": "false"},
        {"isCrossRepository": None},
    ],
)
def test_guard5_refusals_never_merge(tmp_path: Path, over: dict[str, Any]) -> None:
    r = _run(tmp_path, pr=_pr(**over))
    assert r.proc.returncode == 0, r.proc.stderr
    _assert_no_merge(r)
    assert r.api_calls == []
    assert len(r.comments) == 1


def test_guard5_missing_keys_never_merge(tmp_path: Path) -> None:
    pr = _pr()
    del pr["isCrossRepository"]
    r = _run(tmp_path, pr=pr)
    _assert_no_merge(r)


def test_pr_view_failure_never_merges(tmp_path: Path) -> None:
    r = _run(tmp_path, env_extra={"STUB_VIEW_RC": "1"})
    assert r.proc.returncode != 0
    _assert_no_merge(r)


@pytest.mark.parametrize("raw", ["", "not json", "[]", "null"])
def test_pr_view_garbage_never_merges(tmp_path: Path, raw: str) -> None:
    r = _run(tmp_path, pr=raw)  # a str is written to view.json raw, not through json.dumps
    assert (tmp_path / "view.json").read_text() == raw
    assert r.proc.returncode != 0 or len(r.comments) == 1
    _assert_no_merge(r)


# ---- Guard 6: the head sha ----


@pytest.mark.parametrize(
    "sha",
    [
        "",
        None,
        "abc123",
        SHA[:39],
        SHA + "0",
        SHA.upper(),
        "g" * 40,
        SHA[:39] + "z",
        SHA[:20] + " " + SHA[21:],
        f"{SHA[:-1]}; touch PWNED",
        "$(touch PWNED)" + "0" * 26,
        "../" * 13 + "a",
        12345,
    ],
)
def test_guard6_bad_sha_fails_closed(tmp_path: Path, sha: object) -> None:
    r = _run(tmp_path, pr=_pr(headRefOid=sha))
    assert r.proc.returncode == 1, (r.proc.stdout, r.proc.stderr)
    _assert_no_merge(r)
    assert r.api_calls == []
    assert len(r.comments) == 1
    _assert_clean(r)


# ---- Guard 7: ci on the exact head sha ----

REFUSED_CI = [
    pytest.param(_api(), id="no-runs"),
    pytest.param(_api(_ci(slug="some-other-app")), id="other-app-success"),
    pytest.param(_api(_ci(slug="")), id="empty-slug"),
    pytest.param(_api(_ci(name="CI")), id="wrong-name-case"),
    pytest.param(_api(_ci(name="lint")), id="other-check-name"),
    pytest.param(_api(_ci(status="in_progress", conclusion=None)), id="running"),
    pytest.param(_api(_ci(status="queued", conclusion=None)), id="queued"),
    pytest.param(_api(_ci(conclusion="failure")), id="failed"),
    pytest.param(_api(_ci(conclusion="cancelled")), id="cancelled"),
    pytest.param(_api(_ci(conclusion="skipped")), id="skipped"),
    pytest.param(_api(_ci(conclusion="neutral")), id="neutral"),
    pytest.param(_api(_ci(conclusion="timed_out")), id="timed-out"),
    pytest.param(_api(_ci(conclusion="action_required")), id="action-required"),
    pytest.param(_api(_ci(conclusion=None)), id="completed-without-conclusion"),
    pytest.param(_api(_ci(conclusion="Success")), id="success-wrong-case"),
    pytest.param(_api(_ci(conclusion="success; touch PWNED")), id="hostile-conclusion"),
    pytest.param(_api(_ci(10), _ci(11, "completed", "failure")), id="older-pass-newer-fail"),
    pytest.param(_api(_ci(11, "completed", "failure"), _ci(10)), id="newer-fail-listed-first"),
    pytest.param(_api(_ci(10), _ci(11, "in_progress", None)), id="older-pass-newer-running"),
    pytest.param(
        _api(_ci(10), _ci(11, "in_progress", None), _ci(12, slug="x")), id="third-party-newest"
    ),
    pytest.param({"check_runs": None}, id="null-check-runs"),
    pytest.param({}, id="empty-object"),
]


@pytest.mark.parametrize("api", REFUSED_CI)
def test_guard7_unsafe_ci_never_merges(tmp_path: Path, api: dict[str, Any]) -> None:
    r = _run(tmp_path, api=api)
    _assert_no_merge(r)
    assert r.proc.returncode in (0, 1)
    assert len(r.comments) <= 1
    assert not any("Merged" in c for c in r.comments)
    _assert_clean(r)


@pytest.mark.parametrize("raw", ["", "not json", "<html>", "[]"])
def test_guard7_unreadable_api_response_never_merges(tmp_path: Path, raw: str) -> None:
    r = _run(tmp_path, api_raw=raw)
    _assert_no_merge(r)
    assert r.proc.returncode != 0 or not any("Merged" in c for c in r.comments)


def test_guard7_api_failure_never_merges(tmp_path: Path) -> None:
    r = _run(tmp_path, env_extra={"STUB_API_RC": "1"})
    assert r.proc.returncode != 0
    _assert_no_merge(r)


def test_guard7_third_party_newer_success_does_not_mask_failure(tmp_path: Path) -> None:
    r = _run(tmp_path, api=_api(_ci(10, "completed", "failure"), _ci(99, slug="evil")))
    _assert_no_merge(r)


def test_guard7_third_party_newer_failure_does_not_block_real_success(tmp_path: Path) -> None:
    r = _run(tmp_path, api=_api(_ci(10), _ci(99, "completed", "failure", slug="evil")))
    assert r.merges == [f"pr merge 5 --merge --match-head-commit {SHA}"]


def test_guard7_queries_the_viewed_sha_only(tmp_path: Path) -> None:
    r = _run(tmp_path)
    assert r.api_calls == [
        f"api repos/owner/repo/commits/{SHA}/check-runs?check_name=ci&filter=latest"
    ]


# ---- A head that moved after ci, and merge refusal ----


def test_head_moved_after_check_merge_is_refused_and_not_reported_merged(tmp_path: Path) -> None:
    r = _run(tmp_path, env_extra={"STUB_CURRENT_HEAD": MOVED})
    # The merge call carries the sha ci was checked on, so GitHub refuses it.
    assert r.merges == [f"pr merge 5 --merge --match-head-commit {SHA}"]
    assert r.proc.returncode == 1
    assert not any("Merged" in c for c in r.comments)
    assert len(r.comments) == 1
    assert "https://github.com/owner/repo/actions/runs/99" in r.comments[0]


def test_merge_always_pins_the_sha_that_was_checked(tmp_path: Path) -> None:
    r = _run(tmp_path, env_extra={"STUB_CURRENT_HEAD": SHA})
    assert r.proc.returncode == 0, r.proc.stderr
    assert r.log[-1] == f"pr comment 5 --body Merged {SHA} into main."


def test_merge_refused_exits_nonzero_with_run_url(tmp_path: Path) -> None:
    r = _run(tmp_path, env_extra={"STUB_MERGE_RC": "1"})
    assert r.proc.returncode == 1
    assert len(r.comments) == 1 and "actions/runs/99" in r.comments[0]


# ---- Attacker-controlled branch name ----


@pytest.mark.parametrize(
    "branch",
    [
        "feature/$(touch PWNED)",
        "feature/`touch PWNED`",
        "feature/x; touch PWNED",
        "feature/" + SENTINEL,
    ],
)
def test_branch_name_never_reaches_a_command_or_comment(tmp_path: Path, branch: str) -> None:
    r = _run(tmp_path, pr=_pr(headRefName=branch))
    assert r.merges == [f"pr merge 5 --merge --match-head-commit {SHA}"]
    joined = "\n".join(r.log)
    assert "touch" not in joined and SENTINEL not in joined
    _assert_clean(r)


# ---- Whole-matrix invariant ----


def test_merge_only_when_every_guard_passes(tmp_path_factory: pytest.TempPathFactory) -> None:
    scenarios: list[tuple[bool, dict[str, Any]]] = [(True, {})]
    scenarios += [(False, {"body": b}) for b in ("/approved x", "x /approved", "approve")]
    scenarios += [(False, {"pr": _pr(state="CLOSED")}), (False, {"pr": _pr(baseRefName="x")})]
    scenarios += [
        (False, {"pr": _pr(headRefName="t/x")}),
        (False, {"pr": _pr(isCrossRepository=True)}),
    ]
    scenarios += [(False, {"pr": _pr(headRefOid="abc")}), (False, {"api": _api()})]
    scenarios += [(False, {"api": _api(_ci(conclusion="failure"))})]
    scenarios += [(False, {"api": _api(_ci(status="queued", conclusion=None))})]
    for should_merge, kwargs in scenarios:
        r = _run(tmp_path_factory.mktemp("m"), **kwargs)
        assert bool(r.merges) is should_merge, (kwargs, r.log)
        assert len(r.merges) <= 1
        for call in r.merges:
            assert re.fullmatch(r"pr merge 5 --merge --match-head-commit [0-9a-f]{40}", call)
