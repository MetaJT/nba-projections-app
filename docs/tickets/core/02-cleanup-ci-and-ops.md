# 02: Cleanup: CI workflow hardening, collector rotation, deploy-flow doc notes

**Feature:** core
**Status:** merged (PR #8)

> **Cleanup ticket** cut from docs/factory/warnings.md (rows from scaffold/02, scaffold/03,
> scaffold/04). None of these changes the design contract: the gate commands, the
> `ship.yml` guards, the ruleset, and the launcher stay as they are.

## Goal

Make `ci.yml` least-privilege, current, and numbered like the testing standard; keep the
telemetry output file bounded; and document two deploy-flow facts that are true today but
not written down.

## Scope

Design references: section 2.6 (gates numbered 1 lint and format, 2 mypy, 3 pytest,
4 coverage; deploy flow), D11 (collector writes to the gitignored `telemetry/output/`),
docs/standards/testing.md (CI gates).

1. **`.github/workflows/ci.yml`**
   - Rename the gate steps to the standard's numbers: `Gate 1, lint` (`ruff check .`),
     `Gate 1, format` (`ruff format --check .`), `Gate 2, types` (`mypy`),
     `Gates 3 and 4, tests and coverage` (the pytest command). Commands, order, workflow
     name `CI`, and job id `ci` do not change.
   - Add a top-level `permissions:` block with exactly `contents: read`.
   - Bump `actions/checkout` and `actions/setup-python` to their current major versions
     that run on Node.js 24 (no Node.js 20 deprecation annotation). Name the versions and
     the release notes checked in the pull request.
2. **`tests/functional/test_scaffold_criteria.py`**: fix the comment above
   `test_criterion_9_static_gates` to say "CI gates 1-2" instead of "CI gates 1-3".
3. **`telemetry/otel-collector.yaml`**: add a `rotation` block to the `file` exporter with
   `max_megabytes: 10` and `max_backups: 3`. The `path` stays
   `telemetry/output/claude-code.json`.
4. **`docs/ops/telemetry.md`**: say that the collector rotates the output file at about
   10 MB, keeps 3 older files, and that the rotated files land in `telemetry/output/` and
   are gitignored and never committed, like the main file.
5. **`docs/ops/github-settings.md`**, in the "Deploy flow" section, add two statements:
   - `ci.yml` does not run when a label is added, so `ship.yml` only sees the `ship` label
     if it is on the pull request when CI completes. Add the label when the pull request is
     opened; if it was added after CI finished, rerun CI on the pull request.
   - A merge made by `ship.yml` uses `GITHUB_TOKEN`, so it does not trigger other
     workflows: there is no `push` event on `main` after it. Scheduled workflows are
     unaffected because they read `main` when they run, but a future workflow triggered by
     `push` to `main` will not fire after a `ship.yml` merge.

## Out of scope

- `ship.yml` (the same-repository and head-sha guards, decision R11, are ticket 11).
- The `main` ruleset and its section in github-settings.md, including "require branches
  to be up to date" (Jordan turned it on 2026-11-28; ticket 11 records it in the doc).
- `telemetry/run_claude.py` and anything about `OTEL_LOG_USER_PROMPTS` /
  `OTEL_LOG_ASSISTANT_RESPONSES` (decision R10, ticket 11).
- `pyproject.toml` and the test infrastructure (ticket 01).
- Any file under `nba_bot/`.

## Acceptance criteria

1. Given `ci.yml` parsed with `yaml.safe_load`, when the `ci` job's steps are listed, then
   the step whose `run` is `ruff check .` is named `Gate 1, lint`, `ruff format --check .`
   is named `Gate 1, format`, `mypy` is named `Gate 2, types`, and
   `pytest --cov=nba_bot --cov-branch --cov-fail-under=80` is named
   `Gates 3 and 4, tests and coverage`; and the `run` steps are still exactly
   `pip install -e ".[dev]"`, `ruff check .`, `ruff format --check .`, `mypy`, and the
   pytest command, in that order.
2. Given `ci.yml` parsed, when its top level is read, then `permissions` is exactly
   `{"contents": "read"}`; and no job in the file has its own `permissions` key.
3. Given `ci.yml` parsed, when the `uses` values are read, then `actions/checkout` is not
   pinned to `@v4` or lower and `actions/setup-python` is not pinned to `@v5` or lower.
4. Given this ticket's pull request, when the `ci` check run's annotations are listed
   (`gh api repos/{owner}/{repo}/check-runs/{id}/annotations`), then none mentions
   `Node.js 20`, and the `ci` check concludes `success`.
5. Given `ci.yml` parsed, when its top level and jobs are read, then `name` is still `CI`,
   the only job id is still `ci`, and `on` still contains `pull_request` (no filters) and
   `workflow_dispatch`.
6. Given `tests/functional/test_scaffold_criteria.py`, when it is searched, then it contains
   `CI gates 1-2` and does not contain `CI gates 1-3`.
7. Given `telemetry/otel-collector.yaml` parsed, when `exporters.file` is read, then `path`
   is `telemetry/output/claude-code.json`, `rotation.max_megabytes` is `10`, and
   `rotation.max_backups` is `3`; and the receivers and both pipelines are unchanged from
   `main`.
8. Given `docs/ops/telemetry.md`, when it is read, then it states that the output file
   rotates at 10 MB, that 3 older files are kept, and that rotated files are in
   `telemetry/output/` and must never be committed.
9. Given `docs/ops/github-settings.md`, when its "Deploy flow" section is read, then it
   states that CI does not run when a label is added, that the `ship` label must be on the
   pull request when CI completes, and that CI must be rerun if the label was added after
   CI finished.
10. Given `docs/ops/github-settings.md`, when its "Deploy flow" section is read, then it
    states that a `ship.yml` merge (made with `GITHUB_TOKEN`) triggers no `push` workflow
    on `main`.
11. Given `otelcol-contrib` installed on Jordan's machine (manual check, run for Jordan by
    the orchestrator), when `otelcol-contrib validate --config telemetry/otel-collector.yaml`
    runs from the repository root, then it exits 0. The pull request records the result.

## Dependencies

01 (the validator checks criteria 1, 2, 5, and 7 with `yaml.safe_load`).

## Files likely touched

- `.github/workflows/ci.yml`
- `tests/functional/test_scaffold_criteria.py` (one comment)
- `telemetry/otel-collector.yaml`
- `docs/ops/telemetry.md`
- `docs/ops/github-settings.md`

## Blast radius

`ci` is the required status check on `main`. Renaming the job or the workflow, or a step
change that skips a gate, breaks the ruleset and `ship.yml`. A new action major version can
change inputs (for example the pip cache); a broken setup step fails every pull request
until fixed. `permissions: contents: read` is enough for checkout; any write a future step
needs would fail. A wrong collector config stops the collector from starting, so the
factory loses telemetry until fixed (criterion 11 catches this). Existing tests that pin
the old step names or doc sentences will need updating in the same pull request.

## Effort

Small.
