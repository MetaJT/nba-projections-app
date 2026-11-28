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
- Require the status check named `ci` to pass.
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

After the last ticket of a feature merges and the end-to-end run passes, the orchestrator
opens `feature/<name>` into `main` and adds the `ship` label. CI runs. `ship.yml` merges
the pull request on success, using the exact commit CI tested. Feature 1 is the
exception: it is merged by hand after Jordan's approval.

- `ci.yml` does not run when a label is added, so `ship.yml` only sees the `ship` label if
  it is on the pull request when CI completes. Add the label when the pull request is
  opened. If it was added after CI finished, rerun CI on the pull request.
- A merge made by `ship.yml` uses `GITHUB_TOKEN`, so it does not trigger other workflows:
  there is no `push` event on `main` after it. Scheduled workflows are unaffected because
  they read `main` when they run, but a future workflow triggered by `push` to `main` will
  not fire after a `ship.yml` merge.
