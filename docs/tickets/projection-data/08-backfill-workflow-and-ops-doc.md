# 08: `backfill.yml` and docs/ops/backfill.md

**Feature:** projection-data
**Status:** merged

## Goal

Jordan can run the one-time backfill from the Actions tab, and, if stats.nba.com blocks
GitHub's runners, from his own clone with four documented commands.

## Scope

Design references: sections 2.1 (`backfill.yml`, docs/ops/backfill.md), 2.3 "Backfill run"
and "Backfill workflow details" (R30),
2.4 rule 6 and 2.5 (the `bot-state` group, the lease, `contents: write`), 2.6 (the `bot-data`
branch is outside the `main` ruleset), 4.6 `run_backfill` rule 5 (`players_without_position`),
7.1 (backfill blocked risk), 7.3 item 3 (d), D26.

Ownership:

- **Builder-owned:** `.github/workflows/backfill.yml`, `docs/ops/backfill.md`; a new
  `tests/unit/test_backfill_workflow.py` (parsing the workflow with `conftest.load_workflow`).
- **Validator-owned:** a new `tests/functional/test_backfill_workflow_criteria.py`. No
  existing validator test needs a change: docs/ops/github-settings.md is not touched (its six
  `##` sections are pinned by tests/functional/test_ship_workflow_criteria.py), and the one
  test that reads every workflow file (`test_c24_gates_are_run_by_ci`) only looks for the CI
  commands, which `ci.yml` still holds. (Checked again after the pull request #43 gap in
  ticket 05, on the branch at e33cf41: no other test reads every workflow file or pins the
  set of workflow files, and no test reads docs/ops/ other than github-settings.md and
  telemetry.md.)

1. **`.github/workflows/backfill.yml`:** name `Backfill`; trigger `workflow_dispatch` only,
   with one input `force` of type `boolean`, `default: false`; top-level `permissions` exactly
   `contents: write`; `concurrency` `group: bot-state`, `cancel-in-progress: false`; one job
   on `ubuntu-latest` with a `timeout-minutes` value, whose steps are, in order: check out the
   repository (`actions/checkout`, without `persist-credentials: false`, so `state push` can
   push with `GITHUB_TOKEN`); set up Python `"3.12"`; `pip install -e .`;
   `python -m nba_bot state pull` in a step with `id: pull`; `python -m nba_bot ingest`;
   `python -m nba_bot backfill`, with `--force` added only when `inputs.force` is true; and
   `python -m nba_bot state push --message "backfill"` in a step with exactly
   `if: ${{ !cancelled() && steps.pull.outcome == 'success' }}` (R30), so the push runs
   after a failed `ingest` or `backfill` (keeping the seasons that succeeded; the job still
   ends red) but never after a failed `state pull`. The `ingest` and `backfill` steps have
   no `if:` other than the one that adds `--force`, so they do not run after a failed
   pull (GitHub's default). The input reaches the shell only
   through `env:` or an `if:`, never through `${{ }}` inside a `run:` (the same rule as
   `ship.yml`). No secret is referenced.
2. **`docs/ops/backfill.md`:** for Jordan, in this order:
   - what the backfill does (three past seasons of league-wide game logs plus positions, once;
     reruns skip seasons already stored; the first run also creates the `bot-data` branch);
   - how to run it from Actions: the Actions tab, "Backfill", "Run workflow" on `main`, or
     `gh workflow run backfill.yml --ref main`; that `workflow_dispatch` only works once the
     file is on `main`; and that `force` refetches every season;
   - how to read the result: the `players_without_position` count in the backfill step's log
     (near 0 means the position source covers past seasons, design 7.3 item 3 (d));
   - if the run fails with timeouts or connection errors (stats.nba.com blocking GitHub's
     runners), the four commands to run from his own clone of `main`, in order, as one code
     block:
     ```
     python -m nba_bot state pull
     python -m nba_bot ingest
     python -m nba_bot backfill
     python -m nba_bot state push --message "backfill"
     ```
     (after `pip install -e .` in a Python 3.12 environment, from the repository root);
   - after a failed `ingest` or `backfill`, still run
     `python -m nba_bot state push --message "backfill"` (it keeps the seasons that
     succeeded, and a rerun fetches only what failed); after a failed `state pull`, stop and
     run nothing else (R27, R30);
   - that a local run can collide with a scheduled run: `state push` then fails its lease,
     nothing is lost, and he runs the four commands again;
   - that the `main` ruleset must not cover `bot-data` (it targets `main` only), or `state
     push` cannot force-push it.

## Out of scope

- docs/ops/github-settings.md and tests/functional/test_ship_workflow_criteria.py.
- `pregame.yml` and `morning.yml` (features 6 and 7).
- Running the workflow (Jordan does that once after the feature merges into `main`).

## Acceptance criteria

`backfill.yml` (parsed with `conftest.load_workflow` and `workflow_triggers`):

1. Given `.github/workflows/backfill.yml`, when its triggers are read, then they are exactly
   `{"workflow_dispatch"}`, with exactly one input, `force`, of type `boolean` and default
   `false`.
2. Given the workflow, when `permissions` and `concurrency` are read, then `permissions` is
   exactly `{"contents": "write"}` at the top level (no job-level override), and
   `concurrency` is exactly `{"group": "bot-state", "cancel-in-progress": false}`.
3. Given the workflow's single job, when its steps' `run` values are read in order, then the
   `python -m nba_bot` commands are exactly: `state pull`, `ingest`, a `backfill` command,
   and `state push --message "backfill"`, in that order, after a `pip install -e .` step, a
   setup-python step with `python-version` `"3.12"`, and an `actions/checkout` step that does
   not set `persist-credentials` to `false`.
4. Given the workflow, when the backfill step (or steps) are evaluated for `inputs.force`
   true and false (by reading the `if:` conditions and the `env:` values the `run:` uses),
   then with `false` the command run is exactly `python -m nba_bot backfill` and with `true`
   it is exactly `python -m nba_bot backfill --force`.
5. Given the workflow's steps, when the `state pull` step and the `state push` step are
   read, then the pull step's `id` is `pull`; the push step's `if` is exactly
   `${{ !cancelled() && steps.pull.outcome == 'success' }}`; neither the pull step nor the
   `ingest` step has an `if`; and no step after the pull, other than the push step, has an
   `if` containing `always()`, `failure()` or `!cancelled()`.
6. Given the workflow's text, when every `run:` value is read, then none contains `${{`; and
   when the whole file is read, it references no `secrets.` value.
7. Given the job, when read, then `runs-on` is `ubuntu-latest` and `timeout-minutes` is a
   positive integer.

docs/ops/backfill.md:

8. Given docs/ops/backfill.md, when read, then it holds one fenced code block whose lines are
   exactly the four commands of Scope item 2, in that order.
9. Given docs/ops/backfill.md, when read, then it contains `gh workflow run backfill.yml
   --ref main`, the words `Run workflow`, `bot-data`, `players_without_position`,
   `force-with-lease` or `lease`, and `Python 3.12`.
10. Given docs/ops/backfill.md, when read, then one paragraph or list item says that after a
   failed `ingest` or `backfill` the `state push --message "backfill"` command is still run,
   and one says that after a failed `state pull` nothing else is run (each names the failed
   command and the action).
11. Given docs/ops/github-settings.md, when compared with `feature/projection-data` before this
   ticket, then it is unchanged (and tests/functional/test_ship_workflow_criteria.py passes
   unchanged).
12. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

06 (`state pull`, `state push`), 07 (`backfill` command).

## Files likely touched

- `.github/workflows/backfill.yml`, `docs/ops/backfill.md` (new)
- Builder: `tests/unit/test_backfill_workflow.py` (new)
- Validator: `tests/functional/test_backfill_workflow_criteria.py` (new)

## Blast radius

The workflow writes the live `bot-data` branch with `contents: write`. Outside the `bot-state`
group it could race a scheduled run (the lease then refuses the push, so nothing is lost but
the backfill is wasted). A push condition that ignores the pull's outcome would publish
a database that was never pulled. A `${{ }}` inside `run:` would let input text reach the shell. A wrong
command list in the doc would have Jordan push an empty database (for example `state push`
without `state pull` first).

## Effort

Small (about 100 changed lines: workflow and doc).
