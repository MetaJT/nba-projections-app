# 08: `ship.yml` merges on Jordan's `/approved` comment (D15), deploy doc, ship tests replaced

**Feature:** data-providers
**Status:** merged (PR #27)

> Built last in the feature. It merges into `feature/data-providers` like any ticket, but
> takes effect only when feature 3 reaches `main` (`issue_comment` workflows run from the
> copy on `main`). Feature 3's own merge into `main` still goes through the D14 label path
> or a hand merge by Jordan (README). Also closes these docs/factory/warnings.md rows, which
> are removed now: core/01 shared YAML-load and trigger helpers (seen 3 times), core/01 loose
> key-term doc checks, core/02 checkout v7 under `workflow_run`, core/11 empty head sha,
> core/11 `_run_script` under `bash -c`, and core/11 dead `ci_rule` assignment.

## Goal

Replace the label-and-`workflow_run` `ship.yml` with the D15 workflow, in which a
`/approved` comment from the repository owner merges an open same-repository `feature/*`
pull request into `main` only when `ci` passed on its exact head commit, and replace the
label-based tests with tests of the new guards.

## Scope

Design references: section 2.6 (`ship.yml` under D15, guards 1 to 7, merge, comments,
permissions, concurrency, the owner-login rationale, deploy flow, "github-settings.md text
for D15"), 7.1 (factory identity risk), D15.

**Builder:**

1. **`.github/workflows/ship.yml`**, rewritten to design 2.6:
   - Trigger exactly `issue_comment` with `types: [created]`.
   - Top-level `permissions`: `contents: write`, `pull-requests: write`, `checks: read`,
     nothing else; no job-level `permissions`.
   - `concurrency: {group: ship-${{ github.event.issue.number }}, cancel-in-progress: false}`.
   - One job; its `if:` is guards 1 to 3 (pull request comment, commenter login equals
     `github.repository_owner`, `contains(github.event.comment.body, '/approved')`).
   - One step whose `run:` script holds guards 4 to 7, the merge, and the comments. Every
     event field and secret reaches the script only through `env:` (`COMMENT_BODY`,
     `PR_NUMBER`, `GH_REPO`, `GH_TOKEN`, and so on); the script contains no `${{`.
   - Guards 5 to 7 read raw JSON from `gh` (no `--jq` or `-q`) and parse it with `python3`
     (present on `ubuntu-latest` and on Jordan's Mac, which has no `jq`), so the tests can
     feed raw API JSON to a stub `gh` and the selection logic itself is tested.
   - Comment guards numbered `# Guard 1:` to `# Guard 7:` in order.
   - No `uses:` step at all (no checkout; the step needs only `gh` and `GH_REPO`).
   - Comment texts: success `Merged <sha> into main.`; guard 7 exactly as design 2.6
     (`CI has not run on <sha>`, `CI is still running on <sha>; comment /approved again
     after it passes`, `CI concluded <conclusion> on <sha>; not merging`); guards 5 and 6 and
     a refused merge: one line naming the check that failed; a refused merge includes the
     run URL `$GITHUB_SERVER_URL/$GH_REPO/actions/runs/$GITHUB_RUN_ID`. Comment text is
     built only from fixed words, the sha, the conclusion, and the run URL.
2. **`docs/ops/github-settings.md`**: exactly the three replacements in design 2.6
   "github-settings.md text for D15" (section 1, the section 3 paragraph, the whole
   "Deploy flow" section). Everything else in the file stays as it is.
3. No Python code changes, so no builder unit tests are required.

**Validator** (validator-owned files; in its step on the same branch, before CI is judged):

4. Remove or rewrite every test that asserts the old `ship.yml` (the `workflow_run`
   trigger, the `ship` label, `PR_HEAD_SHA`, the old guard wording) or the old deploy-flow
   text, in `tests/functional/test_ship_workflow_criteria.py`,
   `tests/functional/test_cleanup_launcher_ship_criteria.py` (its launcher tests stay),
   `tests/functional/test_cleanup_ci_and_ops_criteria.py` (line 113), and
   `tests/e2e/test_scaffold_feature.py` (lines 54 and 61); and update
   `tests/functional/test_cleanup_tooling_criteria.py:251`, which names the old test
   `test_c1_on_block_is_only_workflow_run_ci_completed`.
5. Shared helpers in `tests/conftest.py` for loading a workflow file with
   `yaml.safe_load`, reading its trigger block (the YAML 1.1 `on` key that parses as
   `True`), and extracting a `##` section from a Markdown file; every workflow and doc test
   uses them.
6. While in those files: tighten the telemetry doc check in
   `tests/functional/test_cleanup_ci_and_ops_criteria.py` criterion 8 so it checks the
   sentence saying the rotated files land in `telemetry/output/`, and remove the dead
   first `ci_rule` assignment in `test_c12_ruleset_four_rules_and_up_to_date_on`.

## Out of scope

- `ci.yml` and the `main` ruleset (unchanged by D15).
- A separate GitHub identity for the factory (design 7.3 item 1, Jordan's call).
- Deleting the `ship` label (Jordan, after feature 3 merges into `main`).
- Any live run of the new workflow; it cannot run until it is on `main`.
- CLAUDE.md (the orchestrator rule "never post `/approved`" is Jordan's edit to make).

## Acceptance criteria

Workflow structure (`yaml.safe_load` of `.github/workflows/ship.yml`):

1. Given the workflow, when its trigger block is read, then it equals
   `{"issue_comment": {"types": ["created"]}}` exactly.
2. Given the workflow, when `permissions` is read, then it equals `{"contents": "write",
   "pull-requests": "write", "checks": "read"}`, and no job has a `permissions` key.
3. Given the workflow, when `concurrency` is read, then it equals `{"group":
   "ship-${{ github.event.issue.number }}", "cancel-in-progress": False}`.
4. Given the workflow, when its jobs are read, then there is exactly one job; its `if:`,
   split on `&&` and stripped, is exactly the three conditions
   `github.event.issue.pull_request`, `github.event.comment.user.login ==
   github.repository_owner` and `contains(github.event.comment.body, '/approved')`, in that
   order; and the file text contains the comments `# Guard 1:` to `# Guard 7:` exactly once
   each, in increasing order.
5. Given the job's steps, when they are read, then exactly one step has `run:`, no step has
   `uses:`, the `run:` text contains no `${{`, and the step's `env` maps `COMMENT_BODY` to
   `${{ github.event.comment.body }}`, `PR_NUMBER` to `${{ github.event.issue.number }}`,
   `GH_REPO` to `${{ github.repository }}` and `GH_TOKEN` to `${{ secrets.GITHUB_TOKEN }}`.
6. Given the `run:` text, when it is searched, then no `gh` command in it has a `--jq` or
   `-q` option, no line runs a `jq` command, and no line both prints (`echo` or `printf`)
   and references `COMMENT_BODY`.

Step behaviour (the `run:` text executed with `bash -e` and `PATH` starting with a stub `gh`
that logs its arguments and returns canned raw JSON; env set as in criterion 5 plus
`GITHUB_SERVER_URL`, `GITHUB_RUN_ID`; a valid pull request is `OPEN`, base `main`, head
`feature/x`, not cross-repository, head sha 40 hex characters; `ci` check runs from app slug
`github-actions`):

7. Given `COMMENT_BODY` each of `/approved`, ` /Approved \n`, `/APPROVED`,
   `\r\n/approved\r\n` and `\t/approved `, a valid pull request and a newest `ci` check run
   `completed` with `success`, when the step runs, then it exits 0, the stub log contains
   exactly one `pr merge <n> --merge --match-head-commit <sha>` call, and the last call is
   `pr comment <n> --body Merged <sha> into main.`.
8. Given `COMMENT_BODY` each of `/approved please`, `please /approved`, `/ approved`,
   `> /approved` and `/approved SENTINEL-77`, when the step runs, then it exits 0, the stub
   log is empty (no `gh` call at all), and `SENTINEL-77` appears in neither stdout nor
   stderr.
9. Given a pull request whose `state` is `CLOSED`, and separately `MERGED`; whose
   `baseRefName` is `develop`; whose `headRefName` is `ticket/x`; whose
   `isCrossRepository` is `true`, when the step runs with `/approved`, then for each it
   exits 0, makes no `pr merge` call, and makes exactly one `pr comment` call whose body is
   one line containing the failed field's name (`state`, `baseRefName`, `headRefName`,
   `isCrossRepository`).
10. Given the stub's `pr view` exiting 1, when the step runs with `/approved`, then the step
    exits non-zero and makes no `pr merge` call.
11. Given `headRefOid` equal to `""`, and separately to `abc123`, when the step runs with an
    otherwise valid pull request, then it exits 1, makes no `api` call for check runs and no
    `pr merge` call, and makes one `pr comment` call (core/11 empty-sha row).
12. Given check runs where the only `ci` run with app slug `github-actions` is absent (the
    response holds one `ci` run from another app slug with `success`), when the step runs,
    then it exits 0, makes no `pr merge` call, and comments exactly
    `CI has not run on <sha>`; and the `api` call's path is
    `repos/<GH_REPO>/commits/<sha>/check-runs?check_name=ci&filter=latest`.
13. Given two `github-actions` `ci` runs, the older (`id` 10) `completed`/`success` and the
    newer (`id` 11) `in_progress`, listed newer first and then older first, when the step
    runs, then each time it exits 0, makes no `pr merge` call, and comments exactly
    `CI is still running on <sha>; comment /approved again after it passes`.
14. Given two `github-actions` `ci` runs, the older (`id` 10) `completed`/`success` and the
    newer (`id` 11) `completed`/`failure`, when the step runs, then it exits 0, makes no
    `pr merge` call, and comments exactly `CI concluded failure on <sha>; not merging`.
15. Given every check passing and the stub's `pr merge` exiting 1, when the step runs, then
    it exits 1 and its one `pr comment` body contains
    `https://github.com/<GH_REPO>/actions/runs/<GITHUB_RUN_ID>` (with
    `GITHUB_SERVER_URL=https://github.com`).
16. Given `headRefName` `feature/SENTINEL-88`, when the step runs through any refusal of
    criteria 9 to 15 or the success of criterion 7, then no `pr comment` body contains
    `SENTINEL-88`.

Deploy doc (`docs/ops/github-settings.md`):

17. Given the file, when it is read, then section 1 is exactly the "## 1. Delete the `ship`
    label" block of design 2.6; section 3 contains the D15 paragraph exactly and no longer
    contains "The `ship` label is the human gate"; the "## Deploy flow" section is exactly
    the design 2.6 block (steps 1 to 5, the feature 1 and feature 3 paragraph, and the two
    bullets); and sections 2, 4 and 5 and the rest of section 3 are unchanged from the file
    before this ticket. Text is compared as whole blocks after collapsing line breaks
    inside a paragraph, not by key terms.
18. Given the file, when it is searched, then it contains no `gh run rerun`, no
    "remove the `ship` label", and no `workflow_run`.

Tests and helpers:

19. Given `tests/`, when it is searched, then no test asserts a `workflow_run` trigger,
    `PR_HEAD_SHA`, a `--json labels` call, or `gh run rerun` for `ship.yml` or the deploy
    doc (the strings `workflow_run`, `PR_HEAD_SHA` and `gh run rerun` appear in no test
    file except as text a test asserts is absent).
20. Given `tests/`, when it is searched, then `yaml.safe_load` of a workflow file and the
    `True`-key trigger lookup appear only in `tests/conftest.py`, and the Markdown section
    extraction regex appears only there.
21. Given the step-behaviour tests, when their source is read, then each runs the script
    with `bash -e` (not `bash -c` alone), and none is skipped when `jq` is not installed.

Gates:

22. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

07 (order only: last ticket of the feature, so the label path stays in force on `main` until
feature 3 merges). No code dependency on 01 to 07.

## Files likely touched

- `.github/workflows/ship.yml`
- `docs/ops/github-settings.md`
- Validator: `tests/conftest.py`, `tests/functional/test_ship_workflow_criteria.py`,
  `tests/functional/test_cleanup_launcher_ship_criteria.py`,
  `tests/functional/test_cleanup_ci_and_ops_criteria.py`,
  `tests/functional/test_cleanup_tooling_criteria.py`,
  `tests/functional/test_ci_workflow_criteria.py`, `tests/e2e/test_scaffold_feature.py`

## Blast radius

This is the only automatic path into `main`, which is the deploy. A guard that is too loose
merges a commit Jordan did not approve or that CI did not pass (for example a `${{ }}` in
`run:` lets a comment body run shell code; a missing owner check lets anyone merge). One
that is too strict only refuses, and Jordan can merge by hand. Because the file only runs
from `main`, a mistake is not seen until the first feature after feature 3; the stub tests
are the only check before then.

## Effort

Medium (about 110 lines of workflow and 60 lines of doc; tests not counted).
