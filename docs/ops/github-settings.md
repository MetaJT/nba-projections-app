# GitHub settings (one-time, applied by hand)

Jordan applies these settings. No worker applies them. This file names secrets only and
never holds a value or URL.

## 1. Create the `ship` label

Create a label named `ship`. Apply it before the first feature-to-`main` merge by
`ship.yml`.

## 2. Allow Actions to create and approve pull requests

Settings, Actions, General, Workflow permissions: allow GitHub Actions to create and
approve pull requests. Apply it before the first feature-to-`main` merge by `ship.yml`.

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

The `ship` label is the human gate in place of an approval. Only users with write access
can apply it.

The ruleset targets `main` only. It does not target `bot-data`, so `GITHUB_TOKEN` can
force-push that branch.

## 4. `DISCORD_WEBHOOK_URL` secret

Add an Actions secret named `DISCORD_WEBHOOK_URL`. Apply it before feature 5
(`pregame-posts`) merges to `main`.

## 5. `DISCORD_WEBHOOK_URL_STAGING` secret

Add an Actions secret named `DISCORD_WEBHOOK_URL_STAGING`. Apply it before feature 7
(`ops-phase-2`) starts.

## Deploy flow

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

   ```
   gh run list --workflow CI --branch feature/<name> --event pull_request --limit 1 --json databaseId,headSha
   gh pr view <number> --json headRefOid    # must equal headSha above
   gh run rerun <databaseId>
   ```

   When the rerun completes, `ship.yml` runs again, reads the label at run time, and merges.
   Do not start CI with "Run workflow" (workflow_dispatch): `ship.yml` ignores runs that did
   not come from a pull request.
5. If `main` has moved since CI passed, the up-to-date rule blocks the merge. The
   orchestrator updates the feature branch from `main` instead of rerunning; the push starts
   a new CI run, and `ship.yml` runs when it completes.
6. To withdraw approval before the merge, remove the `ship` label.

Feature 1 is the exception: it is merged by hand after Jordan's approval.

- `ci.yml` does not run when a label is added, so `ship.yml` only sees the `ship` label if
  it is on the pull request when CI completes. If Jordan adds the label after CI finished,
  the orchestrator reruns the latest CI run as in step 4.
- A merge made by `ship.yml` uses `GITHUB_TOKEN`, so it does not trigger other workflows:
  there is no `push` event on `main` after it. Scheduled workflows are unaffected because
  they read `main` when they run, but a future workflow triggered by `push` to `main` will
  not fire after a `ship.yml` merge.
