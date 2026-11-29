# 11: Cleanup: launcher hardening, ship.yml guards, deploy-flow and ruleset doc, gitignore

**Feature:** core
**Status:** merged (PR #17)

> **Cleanup ticket** cut from docs/factory/warnings.md (rows from scaffold/03 and
> scaffold/04, and the core/01 `.gitignore` and core/02 ship-label rows), now that the
> architect has decided them (decisions R10 and R11, section 7.5; D14, section 7.2) and
> Jordan has turned on "require branches to be up to date" on the `main` ruleset
> (2026-11-28) and asked for `.claude/worktrees/` to be ignored. It changes factory and
> deploy files only, no product code. The builder
> updates the existing scaffold tests that pin the old behavior (named below) in the same
> pull request; the validator then writes the tests that check the criteria.

## Goal

Keep prompt and response text out of the telemetry output, make the launcher fail cleanly
on any exec error, add the two missing `ship.yml` guards and renumber the guard comments,
rewrite the deploy flow so that only Jordan adds the `ship` label (D14), record the ruleset
setting Jordan turned on, and keep worker worktrees out of git and Ruff.

## Scope

Design references: D11 launcher contract in section 7.2 (`STRIPPED_ENV`, `build_env`,
`main` exit codes 127 and 126, decision R10), section 2.6 (the seven numbered `ship.yml`
guards, decision R11; the deploy flow, decision D14), sections 1 and 7.2 (D14),
docs/ops/github-settings.md section 3 (ruleset).

1. **`telemetry/run_claude.py`**
   - Add `STRIPPED_ENV: Final[tuple[str, ...]] = ("OTEL_LOG_USER_PROMPTS",
     "OTEL_LOG_ASSISTANT_RESPONSES")`.
   - `build_env(base)` returns a copy of `base` without any `STRIPPED_ENV` key (whatever
     its value), with `TELEMETRY_ENV` applied on top; `base` is not modified.
   - `main()`: `FileNotFoundError` from `os.execvpe` still prints one stderr line and returns
     127. Any other `OSError` prints one stderr line naming the exception class and its
     message, with no traceback, and returns 126.
   - `TELEMETRY_ENV` is unchanged.
2. **`docs/ops/telemetry.md`**: name `OTEL_LOG_USER_PROMPTS` and
   `OTEL_LOG_ASSISTANT_RESPONSES` as variables the launcher always removes, so prompt and
   response text never reaches the collector output even if Jordan's shell sets them; and
   state the 126 exit code for a `claude` that is found but cannot be run.
3. **`.github/workflows/ship.yml`**, numbered as section 2.6:
   - Job `if:` (guards 1 to 4): add guard 4,
     `github.event.workflow_run.head_repository.full_name == github.repository`, joined with
     `&&` to guards 1 to 3, with a `# Guard 4:` comment like the others.
   - Step (guards 5 to 7, before the merge command): add guard 5, which compares
     `github.event.workflow_run.pull_requests[0].head.sha` (passed in through the step `env`)
     with `HEAD_SHA`; if they differ, it prints one line and exits 0 without merging.
     Renumber the existing comments: `# Guard 4: the pull request targets main.` becomes
     `# Guard 6:` and `# Guard 5: the pull request carries the ship label.` becomes
     `# Guard 7:`, so the file has `# Guard 1:` to `# Guard 7:`, each once, in file order,
     each directly above the check it names. The empty-`PR_NUMBER` check, the two `gh pr view` calls, and the
     `gh pr merge "$PR_NUMBER" --merge --match-head-commit "$HEAD_SHA"` command are
     otherwise unchanged.
4. **`docs/ops/github-settings.md`**
   - Section 3: the `ci` status-check rule has "Require branches to be up to date before
     merging" turned on (Jordan's decision, 2026-11-28). The rule count stays four.
   - "Deploy flow" (D14): replace the opening paragraph (which says the orchestrator adds
     the `ship` label) with the architect's six numbered steps below, verbatim. Keep the
     sentence "Feature 1 is the exception: it is merged by hand after Jordan's approval."
     after the steps.

     ```
     1. After the last ticket merges and the validator's end-to-end run passes on the feature
        branch, the orchestrator opens a pull request `feature/<name>` into `main`. The
        orchestrator never adds the `ship` label.
     2. Jordan reviews the pull request. Adding the `ship` label is his approval. Only Jordan
        adds it.
     3. If CI is still running when the label is added, nothing else is needed: `ship.yml` runs
        when CI completes and merges the pull request if CI passed.
     4. If CI had already finished when the label was added, `ship.yml` has already run and
        skipped the merge, and CI does not rerun on label changes. Jordan tells the
        orchestrator he has labeled the pull request, and the orchestrator reruns the latest CI
        run for the pull request's head commit:
            gh run list --workflow CI --branch feature/<name> --event pull_request --limit 1 --json databaseId,headSha
            gh pr view <number> --json headRefOid    # must equal headSha above
            gh run rerun <databaseId>
        When the rerun completes, `ship.yml` runs again, reads the label at run time, and merges.
        Do not start CI with "Run workflow" (workflow_dispatch): `ship.yml` ignores runs that did
        not come from a pull request.
     5. If `main` has moved since CI passed, the up-to-date rule blocks the merge. The
        orchestrator updates the feature branch from `main` instead of rerunning; the push starts
        a new CI run, and `ship.yml` runs when it completes.
     6. To withdraw approval before the merge, remove the `ship` label.
     ```

     The three `gh` commands may be set as an indented or fenced code block inside step 4;
     the words are as above.
   - "Deploy flow" notes, kept consistent with the steps: the label-timing note still says
     `ci.yml` does not run when a label is added, so `ship.yml` only sees the `ship` label if
     it is on the pull request when CI completes; its old advice "Add the label when the pull
     request is opened. If it was added after CI finished, rerun CI on the pull request." is
     replaced by: if Jordan adds the label after CI finished, the orchestrator reruns the
     latest CI run as in step 4. The `GITHUB_TOKEN` note (no `push` event on `main` after a
     `ship.yml` merge) is unchanged.
5. **Existing tests** that pin the old behavior, updated in the same pull request:
   `tests/unit/test_run_claude.py`, `tests/functional/test_telemetry_criteria.py`,
   `tests/functional/test_ship_workflow_criteria.py`, `tests/e2e/test_scaffold_feature.py`
   (where they assert the old guard numbers or that `build_env` passes every inherited
   variable through), and `tests/functional/test_cleanup_ci_and_ops_criteria.py` (its
   criterion 9 test pins the old "added after CI finished, rerun CI" wording).
6. **`.gitignore`**: add the line `.claude/worktrees/` (Jordan's request; local `ruff check .`
   and `ruff format --check .` pick up worker worktrees, and Ruff respects `.gitignore`).
   Nothing else under `.claude/` is ignored.

## Out of scope

- `main([])` behavior in `nba_bot/cli.py` (decision R9; built in feature 3 with the first
  subcommand).
- Applying any GitHub setting (Jordan already turned on "require branches to be up to
  date"; no worker changes repository settings).
- `ci.yml`, `telemetry/otel-collector.yaml`, and the ticket 02 doc notes (ticket 02).
- Any other telemetry variable, header, or token; any file under `nba_bot/`.
- CLAUDE.md and `.claude/agents/` (the orchestrator's D14 duty to rerun CI is recorded in
  the design and the ops doc; changing CLAUDE.md is Jordan's call).
- Adding a `checkout` step or any new trigger to `ship.yml`.
- Telemetry attribution by worker (decided by adding `started_at` and `ended_at` to
  `docs/factory/runs.jsonl` lines in CLAUDE.md; that is the orchestrator's record, not
  code).

## Acceptance criteria

1. Given `telemetry/run_claude.py` loaded, when `STRIPPED_ENV` is read, then it equals
   `("OTEL_LOG_USER_PROMPTS", "OTEL_LOG_ASSISTANT_RESPONSES")`; and `TELEMETRY_ENV` still
   equals exactly the five keys and values of the D11 contract.
2. Given `base = {"PATH": "/usr/bin", "OTEL_LOG_USER_PROMPTS": "1",
   "OTEL_LOG_ASSISTANT_RESPONSES": "", "OTEL_METRICS_EXPORTER": "none"}`, when
   `build_env(base)` is called, then the result has no `OTEL_LOG_USER_PROMPTS` or
   `OTEL_LOG_ASSISTANT_RESPONSES` key, `PATH` is `"/usr/bin"`, every `TELEMETRY_ENV` key has
   the launcher's value (so `OTEL_METRICS_EXPORTER` is `"otlp"`), the result has no other
   keys, and `base` still equals its original value.
3. Given `os.environ` containing `OTEL_LOG_USER_PROMPTS=1` (via `monkeypatch`) and
   `os.execvpe` replaced by a recorder, when `main(["-p", "hi"])` runs, then the recorded
   call is `("claude", ["claude", "-p", "hi"], env)` and `env` has no
   `OTEL_LOG_USER_PROMPTS` key.
4. Given `os.execvpe` replaced by a function that raises
   `PermissionError(13, "Permission denied")`, when `main([])` runs, then it returns 126,
   stderr is exactly one line, that line contains `PermissionError` and
   `Permission denied`, and stderr does not contain `Traceback`.
5. Given `os.execvpe` replaced by a function that raises `OSError(8, "Exec format error")`,
   when `main([])` runs, then it returns 126 and stderr is one line containing `OSError` and
   `Exec format error`.
6. Given `os.execvpe` replaced by a function that raises `FileNotFoundError`, when
   `main([])` runs, then it still returns 127 with one stderr line.
7. Given a temporary directory on `PATH` holding a file named `claude` that is not
   executable, and no other `claude` on `PATH`, when `python telemetry/run_claude.py` runs
   as a subprocess, then it exits 126 and prints exactly one stderr line with no
   `Traceback`.
8. Given `docs/ops/telemetry.md`, when it is read, then it names both
   `OTEL_LOG_USER_PROMPTS` and `OTEL_LOG_ASSISTANT_RESPONSES` and states the launcher always
   removes them; and it states that exit code 126 means `claude` was found but could not be
   run.
9. Given `ship.yml` parsed with `yaml.safe_load`, when the `ship` job's `if` is read, then
   it is one `&&` conjunction of exactly four conditions: conclusion `success`, event
   `pull_request`, head branch starting with `feature/`, and
   `github.event.workflow_run.head_repository.full_name == github.repository`; and the raw
   file has comments `# Guard 1:` to `# Guard 4:` above the `if`.
10. Given `ship.yml` parsed, when the merge step is read, then its `env` maps one variable
    to `${{ github.event.workflow_run.pull_requests[0].head.sha }}` and still maps
    `HEAD_SHA` to `${{ github.event.workflow_run.head_sha }}`; and its `run` script has
    comments `# Guard 5:`, `# Guard 6:`, `# Guard 7:` in that order, all before the single
    `gh pr merge` line.
11. Given the merge step's `run` script executed with `bash` and a stub `gh` first on `PATH`
    (the stub records its arguments, answers `pr view ... --json baseRefName` with `main`
    and `pr view ... --json labels` with `ship`, unless a case says otherwise), when it runs
    with `PR_NUMBER=7`, `HEAD_SHA=abc`, and the step's pull-request head sha variable set
    per case, then:
    - head sha `def` (differs): exit 0, exactly one line on stdout, and no `pr merge` call;
    - head sha `abc`: exit 0 and exactly one `pr merge 7 --merge --match-head-commit abc`
      call;
    - head sha `abc` and base answered as `feature/x`: exit 0 and no `pr merge` call;
    - head sha `abc` and no `ship` label: exit 0 and no `pr merge` call;
    - `PR_NUMBER` empty: exit 0, no `gh` call at all.
12. Given `docs/ops/github-settings.md` section 3, when its rules are listed, then there
    are still exactly four bullet rules, and the `ci` status-check rule states that
    "Require branches to be up to date before merging" is on.
13. Given ship.yml read as raw text, when every line matching `^\s*# Guard (\d+):` is
    listed in file order, then there are exactly seven and their numbers are 1, 2, 3, 4, 5,
    6, 7; the nearest `# Guard` comment above the line `if [ "$base" != "main" ]; then` is
    `# Guard 6:`, the nearest above the `gh pr view "$PR_NUMBER" --json labels` check is
    `# Guard 7:`, and the nearest above the head-sha comparison is `# Guard 5:`; and no
    line contains both `Guard 5` and `label`.
14. Given `docs/ops/github-settings.md`, when the "Deploy flow" section (from
    `## Deploy flow` to the end of the file) is read, with whitespace inside each step
    collapsed to single spaces for the phrase checks here and in 15 and 16, then it has exactly six lines
    matching `^\d+\. `, numbered 1 to 6 in order; step 1 contains "never adds the `ship`
    label"; step 2 contains "Adding the `ship` label is his approval" and "Only Jordan adds
    it"; and the section does not contain "and adds the `ship` label" or "Add the label when
    the pull request is opened".
15. Given the "Deploy flow" step 4 (the text from the line starting `4. ` to the line
    starting `5. `), when it is read, then it contains, each verbatim,
    `gh run list --workflow CI --branch feature/<name> --event pull_request --limit 1 --json databaseId,headSha`,
    `gh pr view <number> --json headRefOid`, and `gh run rerun <databaseId>`, in that order;
    and it contains `workflow_dispatch` and "reads the label at run time".
16. Given the "Deploy flow" steps 3, 5 and 6, when they are read, then step 3 contains
    "If CI is still running when the label is added, nothing else is needed"; step 5
    contains "the up-to-date rule blocks the merge" and "updates the feature branch from
    `main` instead of rerunning"; and step 6 contains "remove the `ship` label".
17. Given the "Deploy flow" section with whitespace collapsed to single spaces, when it is
    read, then it still contains "does not run when a label is added" and "only sees the
    `ship` label if it is on the pull request when CI completes"; it contains "the
    orchestrator reruns the latest CI run as in step 4"; it does not contain "rerun CI on
    the pull request"; it still contains "does not trigger other workflows" and "no `push`
    event on `main`"; and it still contains "Feature 1 is the exception" and "by hand".
18. Given the repository root, when `git check-ignore -q .claude/worktrees/x/pyproject.toml`
    runs, then it exits 0; when `git check-ignore -q .claude/agents/tpm.md` runs, then it
    exits 1; and `.gitignore` has a line exactly `.claude/worktrees/`.
19. Given `ship.yml`, `telemetry/run_claude.py`, and the two docs, when searched for
    `secrets.` references other than `secrets.GITHUB_TOKEN`, a webhook URL, or a token
    value, then there are none.
20. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

02 (ticket 02 also edits `docs/ops/telemetry.md` and the "Deploy flow" section of
`docs/ops/github-settings.md`; ticket 01 gives the shared launcher loader and the
`yaml.safe_load` ship tests this ticket's tests build on).

## Files likely touched

- `telemetry/run_claude.py`
- `docs/ops/telemetry.md`
- `.github/workflows/ship.yml`
- `docs/ops/github-settings.md`
- `.gitignore`
- `tests/unit/test_run_claude.py`, `tests/functional/test_telemetry_criteria.py`,
  `tests/functional/test_ship_workflow_criteria.py`, `tests/e2e/test_scaffold_feature.py`,
  `tests/functional/test_cleanup_ci_and_ops_criteria.py`

## Blast radius

`ship.yml` is the deploy: a guard that is always false stops every feature from reaching
`main`; a guard that is always true, or a merge before the guards, merges the wrong commit.
The new `ship.yml` takes effect only once it is on `main` (`workflow_run` runs from the
default branch), so the `feature/core` merge itself still runs under the old guards. A
`build_env` that strips the wrong keys could turn telemetry off for the whole line. Catching
`OSError` before `FileNotFoundError` would turn the 127 case into 126. A deploy flow that
still tells the orchestrator to add the label would merge to `main` without Jordan's
review; wrong rerun steps (for example `workflow_dispatch`) would leave a labeled pull
request unmerged. A `.gitignore` pattern broader than `.claude/worktrees/` would hide the
worker definitions in `.claude/agents/` from git.

## Effort

Small (about 45 lines of code and workflow changes plus about 40 lines of doc edits).
