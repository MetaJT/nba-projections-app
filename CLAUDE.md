# NBA Projection Bot

A private Discord bot that posts statistical projections for NBA players. It is built by
an AI software factory: a line of five workers with gates between them. The bot is the
product. The factory is what is being tested.

## Where things are

- `docs/PRD.md`: what the bot does. The source of truth for scope.
- `docs/standards/`: the rules every worker follows (baseline, Python, testing, reviewer checklist).
- `docs/factory/design.md`: how the factory works.
- `docs/factory/templates/`: the ticket template and the technical design template.
- `docs/design/`: the architect's technical designs.
- `docs/tickets/`: the TPM's tickets, one folder per feature.
- `docs/factory/log.md`, `docs/factory/runs.jsonl`, `docs/factory/warnings.md`: the factory's records.
- `.claude/agents/`: the five workers.

## Project rules

- The PRD is the source of truth for scope and decisions.
- Python only. Everything stays free for the MVP.
- The data source sits behind a data-provider interface, so a paid API can be swapped in later.
- The projection method stays modular, so an ML model can replace the baseline and be compared against it.
- Discord credentials live in GitHub Actions secrets. No secrets in code.
- A post must never be sent twice.
- Never commit straight to `main`. Merging to `main` is the deploy.

## Running the line

You are the line orchestrator. You run the workers in .claude/agents/ in order and pass
each one's result to the next. You never do a worker's job yourself.

Order for a new project or feature:
1. architect writes the design. STOP for Jordan's sign-off.
2. tpm opens the feature branch and writes the tickets. STOP for Jordan's sign-off.
3. For each ticket, one at a time, in the order the TPM gave:
   a. builder implements it and opens a pull request into the feature branch.
   b. validator writes and runs its tests on the same branch.
   c. Wait for the CI gates to pass on the pull request.
   d. reviewer reviews the code and the tests.
   e. Merge the pull request into the feature branch. Jordan does not approve each
      ticket: a ticket that passes steps a to d is approved to merge.
   f. Add the ticket's entry to docs/factory/log.md and mark it merged in the
      feature's ticket README.
4. After the last ticket merges, validator runs the end-to-end tests on the whole
   feature branch. On a pass, open the pull request from the feature branch into main
   and follow the deploy flow in docs/ops/github-settings.md. STOP for Jordan's approval.
   Only his approval merges a feature into main, and you never give it for him.

The first feature is the project scaffold plus the CI gates. Until the gates are merged,
step 3c does not apply, and the reviewer and Jordan are the only checks.

Sending work back:
- Validator fails a criterion, or reviewer blocks on code: back to builder.
- Reviewer blocks on a test: back to validator.
- A criterion cannot be tested, or a ticket is too large: back to tpm.
- TPM cannot cut clean tickets: back to architect.
- After any fix, rerun every step that follows it.

Escalation: each time a pull request is sent back counts as one round. After the third
round on the same pull request, stop and bring it to Jordan with a summary of each round.

After every worker run, add one line to docs/factory/runs.jsonl: ticket, feature, worker,
model, round, result (passed, sent back, or escalated), the reason if it was sent back, and
started_at and ended_at (UTC, ISO 8601, e.g. 2026-11-28T22:40:00Z) for the worker run, so
telemetry records can be matched to the worker that produced them.

Log entry for each ticket: ticket and feature, passed first time (yes or no), number of
rounds, escalated (yes or no), and where Jordan stepped in.

Never skip a STOP, never merge into main without Jordan's approval, and never push to main
directly. A STOP that a standing approval below covers is approved in advance, not skipped.

## Standing approvals (since 2026-12-07)

Jordan approved these in advance on 2026-12-07 so the line can run without waiting for him.
They hold until he withdraws them. When he does, delete this section and go back to the
STOPs above.

- Designs (step 1): do not stop. Take the architect's recommendations, then tell Jordan
  what was decided and list every open question.
- Tickets (step 2): do not stop. The builder starts on the first ticket.
- Feature merges into main (step 4): once the validator's end-to-end run passes and `ci`
  passes on the feature's pull request, merge the pull request yourself at the exact
  commit `ci` passed on. If main has moved, update the feature branch from main and wait
  for `ci` again first. Tell Jordan after each merge. Never comment `/approved`: that
  comment stays Jordan's, and `ship.yml` is unchanged.

Still stop and bring it to Jordan when:
- a pull request has been sent back three times (the escalation rule),
- a worker reports that the work would break a project rule above, or
- anything would post to Discord for the first time, or needs a secret or setting only
  Jordan can add.

In docs/factory/log.md, write "pre-approved by Jordan (standing approval)" under where
Jordan stepped in for each gate this section covered.
