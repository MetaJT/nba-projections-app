# 07: Move the manual telemetry checks into a checklist and stop the collector-binary skips

**Feature:** test-cleanup
**Status:** merged (PR #36)

> **Cleanup ticket** for docs/standards/testing.md "A test does not skip in CI. If it needs
> something CI does not have, it is rewritten or the need is added to CI." (approved by
> Jordan 2026-12-02). Added to this feature by Jordan on 2026-12-02. Cut from these
> docs/factory/warnings.md rows, which are removed from that file now: test-cleanup/01 "Four
> tests still skip in CI", core/02 "The `otelcol-contrib validate` check now exists twice",
> and the `test_c7` part of test-cleanup/01 "The SHA-256 pins" (the `test_c2`/`test_c5` part
> stays in warnings.md, see Out of scope).

## Goal

No test in the suite skips in CI: the two MANUAL telemetry placeholders become a written
manual checklist in `docs/ops/telemetry.md`, the two `otelcol-contrib validate` tests are
replaced by one exact check of the collector config that runs everywhere, and the
test-cleanup/01 test that fails whenever any fixture is added is removed.

## Scope

**Decision: rewrite the two binary checks; do not install `otelcol-contrib` in CI.** Reasons,
for Jordan:

- The feature README says no file under `.github/` changes. Installing the binary would need
  an exception for `.github/workflows/ci.yml`; this choice needs none.
- The `ci.yml` run steps are pinned exactly by
  `tests/functional/test_ci_workflow_criteria.py::test_criterion_4_run_steps_exact_and_ordered`
  and `tests/functional/test_cleanup_ci_and_ops_criteria.py::test_criterion_1_gate_step_names_and_run_order`,
  so a new install step also forces edits to both.
- A download in CI needs a pinned release version and a hand-maintained SHA-256 checksum of a
  large release archive, adds download time to every pull request run, and makes every
  pull request depend on GitHub release downloads working.
- The collector is local factory tooling on Jordan's machine, not part of the bot. The check
  that matters is that the collector version Jordan actually runs accepts the config, which
  the manual checklist covers.

Trade-off: CI no longer proves that a collector accepts the config. Instead, CI fails on any
change to the config (criterion 3), and the checklist says to run `otelcol-contrib validate`
by hand after any such change.

**Exception to the feature README:** this ticket also changes one doc,
`docs/ops/telemetry.md` (it is not product code, and nothing under `nba_bot/`, `config/`,
`.github/` or `telemetry/` changes). The README records this exception.

Ownership (docs/standards/testing.md "Who writes what"):

- **Builder-owned:** `docs/ops/telemetry.md`. No `tests/unit/` file and no fixture changes.
  The builder changes the doc and opens the pull request.
- **Validator-owned (tests/functional):** `tests/functional/test_telemetry_criteria.py`,
  `tests/functional/test_cleanup_ci_and_ops_criteria.py`,
  `tests/functional/test_label_hand_edited_fixtures_criteria.py`. The validator changes these
  in its step on the same branch.

Fail check: for every criterion below that names a temporary break, the owner makes it, runs
the test or command and sees it fail, restores the file, and reports the failing output
(builder in the pull request, validator in its report). The break is never committed.

Builder (`docs/ops/telemetry.md`):

1. Add a `## Manual checks` section, placed after `## Confirm data is arriving`. It states
   that CI does not run these checks, that Jordan runs them after any change to
   `telemetry/run_claude.py` or `telemetry/otel-collector.yaml` before that pull request
   merges, and that the result goes in that pull request. It has three numbered checks, taken
   from scaffold/04 criteria 8 and 9 and core/02 criterion 11:
   1. Records arrive: start the collector as `## Start` says; in a clean shell in the
      repository root where `env | grep -E '^(OTEL_|CLAUDE_CODE_ENABLE_TELEMETRY)'` prints
      nothing, run `python telemetry/run_claude.py -p "say hi"`; within 60 seconds after it
      exits, the output file has at least one record whose metric or event name starts
      with `claude_code.`. The pull request gets only the count of such records and the
      attribute names seen (names only, no values).
   2. Works with the collector stopped: with nothing listening on `localhost:4317`, the
      same command prints a reply and exits with code 0.
   3. The config validates: `otelcol-contrib validate --config telemetry/otel-collector.yaml`,
      run from the repository root, exits 0.

   Every phrase quoted in criterion 4 must appear in the section word for word. Line breaks
   can fall anywhere. Write the three checks as a top-level numbered list (`1. `, `2. `,
   `3. ` at the start of a line), with no other line in the section starting with a number
   and a period. Leave the rest of the doc as it is.

Validator (tests/functional):

2. `tests/functional/test_telemetry_criteria.py`:
   - Delete `test_c8_manual_export_reaches_collector` and
     `test_c9_manual_works_with_collector_stopped` with their `@pytest.mark.skip` markers.
   - Replace `test_c4_c5_collector_validates_config` (the `skipif` on the binary) with a test
     that checks that `yaml.safe_load` of `telemetry/otel-collector.yaml` equals, exactly,
     the dict in criterion 3. Its assertion message tells the reader that a changed config
     must pass manual check 3 in `docs/ops/telemetry.md` before this literal is updated.
   - Add a test for the `## Manual checks` section (criterion 4), using
     `markdown_section` from `tests/conftest.py`.
   - Update the module docstring: criteria 8 and 9 are now the manual checklist in
     `docs/ops/telemetry.md`, not tests. Remove any import that is no longer used, such as
     `shutil`.
3. `tests/functional/test_cleanup_ci_and_ops_criteria.py`: delete
   `test_criterion_11_otelcol_validate_exits_zero` and its `skipif`, and leave a comment saying
   that core/02 criterion 11 is now manual check 3 in `docs/ops/telemetry.md`, with the
   config pinned by the criterion 3 test in `test_telemetry_criteria.py`. Remove imports that
   are no longer used.
4. `tests/functional/test_label_hand_edited_fixtures_criteria.py`: delete
   `test_c7_the_other_fixtures_are_byte_identical_and_no_fixture_was_added` and the
   `UNTOUCHED_SHA256` table that only it uses. Ticket 01's criterion 7 was a check on that
   pull request's diff, and it was verified when PR #30 merged. Kept as a lasting test, it
   fails on any new or recaptured fixture with a hash mismatch that shows no diff. Keep
   `test_c2` and `test_c5`, and add a line to the module docstring saying the pins stand for
   the three labeled fixtures only.

## Out of scope

- Any change to `.github/workflows/ci.yml` or any other file under `.github/`.
- `telemetry/otel-collector.yaml`, `telemetry/run_claude.py` and every file under `nba_bot/`
  and `config/`.
- `test_c2` and `test_c5` in `test_label_hand_edited_fixtures_criteria.py`. They pin the three
  labeled fixtures, so a recapture of those fixtures has to come back to these tests anyway
  (the `test_c1`/`test_c3` note checks change at the same time). That part of the warnings
  row stays open.
- The other skips that never fire in CI: `tests/unit/test_config.py:224` and
  `tests/functional/test_cleanup_config_and_transactions_criteria.py:112` (CI does not run
  as root), and `tests/functional/test_cleanup_tooling_criteria.py:360` (ruff is a dev
  dependency). Tickets 04 and 06 remove the setuptools skip and the NUL skip.
- The duplicated `LAUNCHER_PATH` row (core/01) and the "exactly once" launcher row (core/11).

## Acceptance criteria

1. Given `tests/functional/test_telemetry_criteria.py` and
   `tests/functional/test_cleanup_ci_and_ops_criteria.py`, when each is searched, then
   neither contains `pytest.mark.skip`, `skipif`, `pytest.skip`, `otelcol-contrib validate`
   or `shutil.which`, and none of the names `test_c8_manual_export_reaches_collector`,
   `test_c9_manual_works_with_collector_stopped`, `test_c4_c5_collector_validates_config` or
   `test_criterion_11_otelcol_validate_exits_zero` appears. Fail check: run the same search
   on `feature/test-cleanup` before this ticket and see it find all four tests.
2. Given `tests/functional/test_label_hand_edited_fixtures_criteria.py`, when it is searched,
   then neither `test_c7_the_other_fixtures_are_byte_identical_and_no_fixture_was_added` nor
   `UNTOUCHED_SHA256` appears, and `test_c2_schedule_equals_its_pre_ticket_copy_without_meta`
   and `test_c5_espn_fixture_equals_its_pre_ticket_copy_without_meta` still do. And given a
   file `tests/fixtures/zz_tmp.txt` holding `x`, added for a moment (top level and not
   `.json`, so no test that globs a fixture folder picks it up), when the full suite runs,
   then no test fails; delete the file afterwards. Fail check: add the same file on
   `feature/test-cleanup` before this ticket and see `test_c7` fail.
3. Given `telemetry/otel-collector.yaml`, when the new test in
   `tests/functional/test_telemetry_criteria.py` parses it with `yaml.safe_load`, then the
   result must equal exactly:
   `{"receivers": {"otlp": {"protocols": {"grpc": {"endpoint": "localhost:4317"}}}},
   "exporters": {"file": {"path": "telemetry/output/claude-code.json",
   "create_directory": True, "rotation": {"max_megabytes": 10, "max_backups": 3}}},
   "service": {"pipelines": {"metrics": {"receivers": ["otlp"], "exporters": ["file"]},
   "logs": {"receivers": ["otlp"], "exporters": ["file"]}}}}`, and the test passes on the
   unchanged file. Fail check, each made separately: add `unknown_key: 1` under
   `exporters.file`, then change `max_backups: 3` to `max_backups: 4`, and see the test fail
   both times.
4. Given `docs/ops/telemetry.md`, when its `## Manual checks` section is read with whitespace
   collapsed, then it contains each of these exactly: `CI does not run these checks`;
   ``after any change to `telemetry/run_claude.py` or `telemetry/otel-collector.yaml` ``;
   `` env | grep -E '^(OTEL_|CLAUDE_CODE_ENABLE_TELEMETRY)' ``;
   `python telemetry/run_claude.py -p "say hi"`; `60 seconds`; `claude_code.`;
   `names only`; ``nothing listening on `localhost:4317` ``; `exits with code 0`; and
   `otelcol-contrib validate --config telemetry/otel-collector.yaml`; and, read line by
   line, exactly three of its lines match `^\d+\. `, and they start with `1. `, `2. ` and
   `3. ` in that order. Fail check, each made separately: delete the
   `otelcol-contrib validate` line from the section, then rename the heading to
   `## Manual check`, and see the test fail both times.
5. Given `docs/ops/telemetry.md` after the change, when the existing doc tests in
   `tests/functional/test_telemetry_criteria.py` (criterion 7),
   `tests/functional/test_cleanup_ci_and_ops_criteria.py` (criterion 8) and
   `tests/functional/test_cleanup_launcher_ship_criteria.py` (criteria 8 and 19) run, then
   they pass with no edit to those tests, and `.claude/settings.json` does not appear in the
   doc.
6. Given the diff of this ticket's pull request, when the changed files are listed, then the
   builder's only changed file is `docs/ops/telemetry.md`, the validator's changed files are
   among the three test files named in Scope, and no other file changes.
7. Given the full test suite on the pull request's head commit, with tickets 04 and 06
   already merged, when CI's `pytest` step runs, then its summary line reports no skipped
   tests, and `ruff check .`, `ruff format --check .`, `mypy` and `pytest` all pass with
   coverage at or above 80%. Fail check: the `ci` run on `feature/test-cleanup` before this
   ticket reports skipped tests (4 once 04 and 06 are merged).

## Dependencies

06 (order). Criterion 7 needs 04 (setuptools skip) and 06 (NUL skip) merged first. There is
no file overlap with 01 to 06. This ticket removes a test that 01 added, and 01 is merged.

## Files likely touched

- Builder: `docs/ops/telemetry.md`
- Validator: `tests/functional/test_telemetry_criteria.py`,
  `tests/functional/test_cleanup_ci_and_ops_criteria.py`,
  `tests/functional/test_label_hand_edited_fixtures_criteria.py`

## Blast radius

There is no change to product code or CI. The risks:

- The checklist wording could make the existing telemetry doc tests fail (criterion 5). Keep
  the existing sections as they are.
- The exact-config test fails on any later edit to `telemetry/otel-collector.yaml`. This is
  on purpose: it is the signal to run manual check 3.
- After this ticket, CI no longer proves that a real collector accepts the config. Jordan's
  manual check 3 is the only proof.

## Effort

Small. About 30 doc lines from the builder, and about 60 changed test lines from the
validator. No product code.
