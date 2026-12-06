# 06: Make the ship.yml attacker tests able to fail and stop the permanent skip

**Feature:** test-cleanup
**Status:** merged (PR #35)

> **Cleanup ticket** for docs/standards/testing.md "Every test must be able to fail"
> (approved by Jordan 2026-12-02), cut from the docs/factory/warnings.md row
> data-providers/08 `tests/functional/test_ship_attacker_criteria.py` "Several attacker
> tests check little", which is removed from that file now.

## Goal

No attacker test skips, each of the four kept tests named in that warning checks exactly
what its name says and is shown to fail when the guard it checks is broken, and the fifth,
which cannot fail, is removed.

## Scope

Test file only: `tests/functional/test_ship_attacker_criteria.py`. No change to
`.github/workflows/ship.yml` or any other file.

Ownership (docs/standards/testing.md "Who writes what"): **this file is validator-owned**
(tests/functional). **No builder-owned (tests/unit) file changes.** The builder writes no
code for this ticket; see the README note on validator-only tickets for how the line runs
it.

Fail check: for every criterion below that names a temporary break, the validator makes it
in `.github/workflows/ship.yml` (the tests extract the step script from it), runs the test
and sees it fail, restores the file, and reports the failing output in its report. The
break is never committed. If a rewritten test fails against the unchanged `ship.yml`, the
validator stops and reports it: that is a product defect, the fix is not part of this
ticket, and it goes back to the TPM.

1. `test_nonmatching_or_hostile_body_is_inert`: remove the `"/approved\x00"` case from the
   parametrize list and the `try`/`except ValueError`/`pytest.skip` around `_run`. A NUL
   byte cannot be put in an environment variable, so neither the test nor GitHub can
   deliver it to the step.
2. `test_pr_view_garbage_never_merges`: write each `raw` value to `view.json` exactly as
   given (not through `json.dumps`), for example by letting `_run` accept a raw string for
   the `pr view` output the way it already does for the API (`api_raw`), and assert that
   the script exits non-zero or posts a refusal, and makes no `pr merge` call, for each of
   `""`, `"not json"`, `"[]"` and `"null"`. Drop the `(tmp_path / "bin").mkdir()` line if
   it is no longer needed.
3. `test_metacharacter_body_does_not_reach_a_command_line`: run with `GH_TOKEN` set (through
   `env_extra`) to a distinctive value such as `"tok-SENTINEL-9f3c"`, and replace
   `assert "x" != r.proc.stdout.strip()` with an assertion that this value does not appear
   in `r.proc.stdout`, `r.proc.stderr` or the stub `gh` log.
4. `test_exact_body_with_valid_everything_merges_and_body_is_not_logged`: keep the merge
   assertion and add that the body as sent (`/APPROVED`, which the script never prints in
   that case) appears in none of `r.proc.stdout`, `r.proc.stderr` and the stub `gh` log.
5. `test_empty_pr_number_never_merges`: delete it. It forces `pr view` to fail with
   `STUB_VIEW_RC=1`, so it is the same run as `test_pr_view_failure_never_merges` with a
   different `PR_NUMBER` and cannot fail on anything the script does with the number. No
   criterion of data-providers/08 or design 2.6 asks for an empty-number guard (GitHub
   always sets `github.event.issue.number` on `issue_comment`), and `ship.yml` has none, so
   a version without `STUB_VIEW_RC` would only show the stub `gh` accepting an empty number.
   Adding such a guard is a product change and out of scope.

## Out of scope

- Any change to `.github/workflows/ship.yml` (the ship.yml rows from data-providers/08 on
  `concurrency`, guard 7, the success comment and the `*)` branches stay in warnings.md).
- The shared stub-runner helper and test run time (warnings row data-providers/08,
  duplication).
- `tests/functional/test_ship_workflow_criteria.py`.

## Acceptance criteria

1. Given `tests/functional/test_ship_attacker_criteria.py`, when it is searched, then
   `pytest.skip`, `skipif` and `\x00` do not appear; and given a run with `pytest -rs`, when
   the skip summary is read, then no test from this file is skipped.
2. Given `test_pr_view_garbage_never_merges`, when the `view.json` it writes for the
   `"not json"` case is read back, then its content is exactly `not json` (not `"not json"`);
   and when, in `ship.yml`, the guard 5 parser is temporarily changed to print `ok` if
   `json.load` raises or returns a non-object, and the guard 6 sha read is temporarily
   changed to print a fixed 40-hex sha in the same cases, then at least the `"not json"` and
   `"[]"` cases of the test fail (the script reaches `pr merge`).
3. Given `test_metacharacter_body_does_not_reach_a_command_line`, when it is read, then it
   has no `"x" !=` comparison; and when an `echo "$GH_TOKEN"` line is temporarily added at
   the top of the step script in `ship.yml`, then every case of the test fails.
4. Given `test_exact_body_with_valid_everything_merges_and_body_is_not_logged`, when an
   `echo "$COMMENT_BODY"` line is temporarily added at the top of the step script in
   `ship.yml`, then the test fails, and on the unchanged `ship.yml` it passes.
5. Given `tests/functional/test_ship_attacker_criteria.py`, when it is searched, then
   `test_empty_pr_number_never_merges` does not appear and `test_pr_view_failure_never_merges`
   still does.
6. Given the diff of this ticket's pull request, when the changed files are listed, then the
   only changed file is `tests/functional/test_ship_attacker_criteria.py`.
7. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
   `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

05 (order only; no file overlap).

## Files likely touched

- Validator: `tests/functional/test_ship_attacker_criteria.py`

## Blast radius

Test-only, but it exercises the deploy path's guards. A rewritten test that exposes a real
gap in `ship.yml` (most likely criterion 2) blocks this ticket until the TPM cuts a
product ticket; it must not be "fixed" by loosening the test.

## Effort

Small (test-only; about 60 changed test lines, no product code).
