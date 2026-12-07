# GitHub settings (one-time, applied by hand)

Jordan applies these settings. No worker applies them. This file names secrets only and
never holds a value or URL.

## 1. Delete the `ship` label

The `ship` label is no longer used (decision D15). Delete it after feature 3
(`data-providers`) has merged into `main`; feature 3's own merge is the last one that uses
it. Nothing else replaces it in the settings: `/approved` needs no setup.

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

Jordan's `/approved` comment is the human gate in place of an approval. `ship.yml` accepts
it only from the repository owner's account, so a comment from anyone else does nothing.
The ruleset is unchanged by this: 0 approvals, `ci` required, branches up to date.

The ruleset targets `main` only. It does not target `bot-data`, so `GITHUB_TOKEN` can
force-push that branch.

## 4. `DISCORD_WEBHOOK_URL` secret

Add an Actions secret named `DISCORD_WEBHOOK_URL`. Apply it before feature 5
(`pregame-posts`) merges to `main`.

## 5. `DISCORD_WEBHOOK_URL_STAGING` secret

Add an Actions secret named `DISCORD_WEBHOOK_URL_STAGING`. Apply it before feature 7
(`ops-phase-2`) starts.

## Deploy flow

**While Jordan's standing approval is in force** (see `CLAUDE.md`, "Standing approvals",
since 2026-12-07), the orchestrator merges a finished feature pull request itself once `ci`
has passed on its head commit, and steps 2 to 5 below do not apply. `ship.yml` is unchanged
and still merges on Jordan's `/approved` comment. The owner check in `ship.yml` must stay:
this repository is public, so without it anyone on GitHub could start a merge.

1. After the last ticket merges and the validator's end-to-end run passes on the feature
   branch, the orchestrator opens a pull request `feature/<name>` into `main`, waits for
   the `ci` check to finish (`gh pr checks <number> --watch`), and tells Jordan the pull
   request is ready, with the CI result. The orchestrator never comments `/approved`.
2. Jordan reviews the pull request and comments `/approved` in its conversation. That
   comment is his approval and starts the merge. `ship.yml` checks that the comment is his,
   that the pull request is `feature/*` into `main` from this repository, and that `ci`
   passed on the pull request's current head commit, then merges that exact commit and
   replies `Merged <sha> into main.`
3. If CI is still running or failed, or GitHub refuses the merge, `ship.yml` replies with
   the reason and does nothing else. An `/approved` that did not merge is not remembered.
   Once `ci` has passed on the current head, Jordan comments `/approved` again.
4. If `main` has moved since CI passed, the up-to-date rule blocks the merge. The
   orchestrator updates the feature branch from `main`; the push starts a new CI run, and
   the orchestrator tells Jordan when it has passed. Jordan comments `/approved` again,
   because the head is a new commit.
5. To withhold approval, do not comment. Editing or deleting a comment does nothing, and
   only a new comment whose whole text is `/approved` (any letter case, surrounding spaces
   ignored) counts. Review comments and review summaries do not count.

Feature 1 is the exception: it was merged by hand after Jordan's approval. Feature 3
(`data-providers`) is merged by the previous `ship.yml` (the `ship` label), because the
`/approved` workflow only takes effect once it is on `main`.

- No CI rerun is ever needed for approval. Do not use "Run workflow" on CI for this;
  `ship.yml` reads the `ci` check on the pull request's head commit and nothing else.
- A merge made by `ship.yml` uses `GITHUB_TOKEN`, so it does not trigger other workflows:
  there is no `push` event on `main` after it. Scheduled workflows are unaffected because
  they read `main` when they run, but a future workflow triggered by `push` to `main` will
  not fire after a `ship.yml` merge.
