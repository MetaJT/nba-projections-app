# 03: Ship workflow and GitHub settings doc

**Feature:** scaffold
**Status:** merged (PR #4)

> **Checks for this ticket:** the CI gates are not in force yet. No ruleset requires the
> `ci` check until feature 1 merges to `main` and Jordan applies the ruleset described in
> this ticket's doc. The reviewer and Jordan are the only checks on this pull request
> (the `ci` job from ticket 02 will run on it, as information only).
>
> `ship.yml` cannot run until it is on `main`, because `workflow_run` workflows only run
> from the default branch. Feature 1 itself is merged into `main` by hand after Jordan's
> approval (section 2.6). The first live run of `ship.yml` is the merge of feature 2.

## Goal

Add `.github/workflows/ship.yml`, which merges a labeled feature pull request into `main`
after CI passes on the exact tested commit, and document the one-time repository settings
Jordan applies by hand.

## Scope

Design references: section 2.6 (`ship.yml`, deploy flow, settings), decision D7.

- `.github/workflows/ship.yml`:
  - Trigger: `workflow_run` on workflow `CI`, type `completed`.
  - Proceeds only when all hold: the run's conclusion is `success`; its event is
    `pull_request`; its head branch matches `feature/*`; the pull request's base branch is
    `main`; the pull request has the label `ship`. Otherwise the job is skipped or exits 0
    without merging.
  - Merges with `gh pr merge <number> --merge --match-head-commit <head sha of the tested run>`.
  - `permissions: contents: write, pull-requests: write` and nothing more.
  - Authenticates `gh` with `GITHUB_TOKEN` only.
- `docs/ops/github-settings.md`, the one-time settings, each with when to apply it:
  1. Create the `ship` label.
  2. Settings, Actions, General, Workflow permissions: allow GitHub Actions to create and
     approve pull requests.
  3. A branch ruleset on `main`: require a pull request before merging (with required
     approvals set to 0), require the `ci` status check to pass, block force pushes, block
     deletion. Required approvals are 0 because any higher number would stop `ship.yml`
     from merging; the human gate is the `ship` label, which only users with write access
     can apply. Marked as required (D7), to
     be applied right after feature 1 merges (the `ci` check must have run once before it
     can be required). The ruleset targets `main` only, so `bot-data` is not covered and
     `GITHUB_TOKEN` can force-push it.
  4. Add the `DISCORD_WEBHOOK_URL` Actions secret, before feature 5 (`pregame-posts`)
     merges to `main` (section 8).
  5. Add the `DISCORD_WEBHOOK_URL_STAGING` Actions secret, before feature 7
     (`ops-phase-2`) starts (D12).
  - A short "Deploy flow" section: after the last ticket of a feature merges and the
    end-to-end run passes, the orchestrator opens `feature/<name>` into `main` and adds the
    `ship` label; CI runs; `ship.yml` merges on success. Feature 1 is the exception and is
    merged by hand.

## Out of scope

- Changing `ci.yml` (ticket 02). The `ci` job and `CI` workflow names are fixed inputs here.
- Applying any setting on GitHub. This ticket only writes the doc; Jordan applies it.
- Scheduled workflows (`pregame.yml`, `morning.yml`, `probe.yml`).
- Any secret value in the doc. The doc names secrets; it never contains a value or URL.

## Acceptance criteria

1. Given `.github/workflows/ship.yml`, when its `on` block is read, then it contains only
   `workflow_run` with `workflows: [CI]` and `types: [completed]`.
2. Given `ship.yml`, when its `permissions` are read, then they are exactly
   `contents: write` and `pull-requests: write`.
3. Given a `workflow_run` payload whose conclusion is anything other than `success`, when
   the workflow's conditions are evaluated, then no `gh pr merge` command runs. (Checked by
   reading the `if:` conditions or guard script; each of criteria 3 to 7 must map to a
   distinct condition in the file.)
4. Given a `workflow_run` payload whose event is not `pull_request` (for example
   `workflow_dispatch`), when the conditions are evaluated, then no merge runs.
5. Given a `workflow_run` payload whose head branch does not start with `feature/` (for
   example `ticket/foo` or `main`), when the conditions are evaluated, then no merge runs.
6. Given a pull request whose base branch is not `main` (for example a ticket pull request
   into `feature/scaffold`), when the conditions are evaluated, then no merge runs.
7. Given a pull request that does not have the `ship` label, when the conditions are
   evaluated, then no merge runs.
8. Given all five conditions hold, when the merge step runs, then the command is
   `gh pr merge` with the pull request number, `--merge`, and
   `--match-head-commit` set to the head sha from the `workflow_run` event (not a value
   fetched later from the pull request).
9. Given `ship.yml`, when searched for `secrets.`, then the only match is
   `secrets.GITHUB_TOKEN` (or the file uses `github.token`), and no personal access token
   is referenced.
10. Given `docs/ops/github-settings.md`, when read, then it contains each of the five
    numbered settings in Scope, and for each one states when Jordan applies it: label and
    Actions permission before the first feature-to-`main` merge by `ship.yml`; ruleset
    right after feature 1 merges; `DISCORD_WEBHOOK_URL` before feature 5 merges;
    `DISCORD_WEBHOOK_URL_STAGING` before feature 7 starts.
11. Given the ruleset section of the doc, when read, then it lists exactly these rules for
    `main`: require a pull request, require the status check named `ci`, block force
    pushes, block deletion; it says the "require a pull request" rule sets required
    approvals to 0; it says the `ship` label, which only users with write access can apply,
    is the human gate in place of an approval; it says the ruleset is required, not
    optional; and it says `bot-data` is not targeted by the ruleset.
12. Given the doc, when searched for `https://discord.com/api/webhooks` or
    `discordapp.com/api/webhooks`, then there are no matches.

## Dependencies

02 (`ship.yml` triggers on the `CI` workflow, and the ruleset requires the `ci` check).

## Files likely touched

- `.github/workflows/ship.yml`
- `docs/ops/github-settings.md`

## Blast radius

`ship.yml` is the only automated path to `main`, and merging to `main` is the deploy. A
missing condition could merge an untested commit, a ticket branch, or an unlabeled pull
request straight into production. Over-broad permissions would give every CI run on a
public repository write access it does not need. A wrong or missing step in the settings
doc leaves `main` unprotected, which breaks the "never push to main directly" rule.

## Effort

Small.
