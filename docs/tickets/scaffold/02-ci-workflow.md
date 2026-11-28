# 02: CI workflow with the four gates

**Feature:** scaffold
**Status:** merged (PR #3)

> **Checks for this ticket:** the CI gates are not in force yet. No ruleset requires the
> `ci` check until feature 1 merges to `main` and Jordan applies the ruleset
> (docs/ops/github-settings.md, ticket 03). The reviewer and Jordan are the only checks on
> this pull request. Because a `pull_request` workflow runs from the pull request's merge
> commit, this ticket's own pull request will run the new `ci` job; that run is evidence
> for criterion 6, not a required gate.

## Goal

Add `.github/workflows/ci.yml`, which runs the four CI gates from docs/standards/testing.md
on every pull request.

## Scope

Design reference: section 2.6 (`ci.yml`).

- Workflow `name: CI` (ticket 03's `ship.yml` triggers on the workflow named `CI`).
- Triggers: `pull_request` with no branch filter (any base branch) and `workflow_dispatch`.
- One job with id `ci` on `ubuntu-latest`, Python 3.12 via `actions/setup-python` with pip
  caching enabled.
- Steps in this order: checkout; set up Python; `pip install -e ".[dev]"`; `ruff check .`;
  `ruff format --check .`; `mypy`; `pytest --cov=nba_bot --cov-branch --cov-fail-under=80`
  (gates 3 and 4 are one command).

## Out of scope

- `ship.yml`, `pregame.yml`, `morning.yml`, `probe.yml`.
- Any change to `pyproject.toml` or tool settings (ticket 01). If a gate fails because of
  ticket 01's config, report it; do not change the config here.
- Repository settings and rulesets (documented in ticket 03, applied by Jordan by hand).
- Secrets: this workflow uses none.

## Acceptance criteria

1. Given `.github/workflows/ci.yml`, when its top level is read, then `name` is `CI` and
   `on` contains `pull_request` with no `branches`, `branches-ignore`, `paths`, or
   `paths-ignore` filter, and contains `workflow_dispatch`.
2. Given `ci.yml`, when its jobs are read, then there is exactly one job, its id is `ci`,
   and it runs on `ubuntu-latest`.
3. Given the `ci` job, when its Python setup step is read, then it uses
   `actions/setup-python` with `python-version` `3.12` and `cache: pip`.
4. Given the `ci` job, when its `run` steps are listed in order, then they are exactly
   `pip install -e ".[dev]"`, `ruff check .`, `ruff format --check .`, `mypy`, and
   `pytest --cov=nba_bot --cov-branch --cov-fail-under=80`, in that order, each as its own
   step.
5. Given the `ci` job, when every step is read, then no step sets `continue-on-error`, so a
   non-zero exit from any gate fails the job.
6. Given this ticket's pull request into `feature/scaffold`, when GitHub runs the checks,
   then a check named `ci` appears on the pull request and concludes `success`.
7. Given `ci.yml`, when it is searched for `secrets.`, then there are no matches.

## Dependencies

01 (the gate commands need `pyproject.toml`, the package, and tests to exist).

## Files likely touched

- `.github/workflows/ci.yml`

## Blast radius

This becomes the required `ci` status check for every later pull request. A step that
silently passes (wrong command, missing step, `continue-on-error`) would let broken code
through every gate. A branch filter would skip CI on ticket pull requests into feature
branches. Renaming the job or workflow breaks the `ci` required check in the ruleset and
the `ship.yml` trigger.

## Effort

Small.
