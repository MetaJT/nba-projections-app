# Software Factory Design (v1)

## Purpose

This doc describes the AI software factory that builds the NBA Projection Bot. The bot is the product. The factory is the pipeline of AI workers, handoffs, and gates that builds it, and it is the thing being tested. It should be reusable for other projects later.

Planning happens in the Claude desktop app. Implementation happens in Claude Code in the terminal. The repo is the handoff point between the two.

## The Line at a Glance

| Worker | Receives | Produces | Sends work back when |
| --- | --- | --- | --- |
| Architect | PRD | Technical design | n/a |
| TPM | Technical design | Ordered tickets with acceptance criteria | The design is too vague to cut clean tickets |
| Builder | One ticket | One branch and one pull request, with unit tests | n/a |
| Validator | Ticket acceptance criteria, plus the pull request | Integration, functional, and end-to-end tests | A criterion can't be turned into a test, or the work fails the criteria |
| Reviewer | Pull request (code and tests), plus the standards | Blocking findings or logged warnings | A standard is actually broken |

## Workers

### Architect

Turns the PRD into the technical design: architecture, module layout, data model, and how the pieces talk to each other. The PRD says what the product does. The architect decides how.

### TPM

Turns the technical design into ordered tickets, each with acceptance criteria and dependencies, and tracks what is done. One ticket maps to one pull request.

Acceptance criteria are the contract for the rest of the line: the builder builds to them and the validator tests against them. Each one must be specific and checkable. For example: "Given a player listed as out, the bot posts the status instead of a projection," not "handles injuries well."

The TPM also works the warnings doc down by cutting cleanup tickets from it.

### Builder

Takes one ticket at a time and implements it on its own branch, cut from the feature branch, ending in one pull request back into it. The builder writes unit tests as it goes, to check the functions it creates.

### Validator

Validates the builder's work against the ticket. It writes the integration, functional, and end-to-end tests. It writes them from the ticket's acceptance criteria, not from reading the builder's code, so a misunderstanding by the builder doesn't slip through.

### Reviewer

Checks the builder's code and the validator's tests against the standards. The validator judges whether the ticket's requirements were met. The reviewer judges quality and consistency.

## Built-in Checks Between Workers

- If the TPM can't cut clean tickets from the design, the design goes back to the architect.
- If the validator can't turn an acceptance criterion into a test, the ticket goes back to the TPM.

## Review Severity

- **Blocking:** the work actually breaks a standard. The pull request goes back to the worker that owns the problem (builder or validator) to fix.
- **Warning:** worth mentioning, but not a violation. It is recorded in a warnings doc and does not hold up the pull request.

The TPM turns warnings into cleanup tickets. A warning that keeps coming back is a sign that a standard is missing or unclear.

## Escalation

A pull request gets 3 rounds of going back and forth between workers. After the third, it stops and comes to Jordan.

## Branching and Merging

Each feature is built on its own feature branch, so a half-built feature never reaches `main`. Merging to `main` is the deploy, because the scheduled jobs run from there.

1. The TPM opens a feature branch and cuts the feature into tickets.
2. Tickets are built one at a time. Each ticket gets its own branch, cut from the feature branch, and one pull request back into it.
3. A ticket's pull request merges into the feature branch once it passes CI, the validator, and the reviewer. Jordan does not approve each ticket.
4. When every ticket has merged and the validator's end-to-end tests pass on the whole feature, the orchestrator opens a pull request from the feature branch into `main` and tells Jordan it is ready.
5. Jordan approves that pull request, and `ship.yml` merges it. The steps are in the deploy flow in `docs/ops/github-settings.md`.

No worker and not the orchestrator ever gives Jordan's approval for him.

Features stay small enough to finish in a handful of tickets, so feature branches don't drift far from `main`. Parallel builders come later, once the line is proven.

## How the Line Runs

Each worker is a Claude Code subagent with its own instructions file in `.claude/agents/`: architect, TPM, builder, validator, and reviewer.

When a worker finishes, the next one starts automatically with the handoff. The main Claude Code session acts as the line orchestrator and does the handing off. Workers can't simply call each other in a chain, because Claude Code limits nested subagents to three layers and the line has five workers. The orchestrator's rules are in `CLAUDE.md`.

The line pauses only at the human gates: after the design, after the tickets, and at the feature's pull request into `main`. Jordan starts each run by hand for now.

## Models

The stronger model goes where one mistake spreads furthest, and the faster one where most of the volume is. These are starting points to adjust once the run data comes in.

| Worker | Model | Why |
| --- | --- | --- |
| Architect | `opus` | Runs rarely, and every later stage builds on its decisions |
| TPM | `opus` | Acceptance criteria are the contract for the whole line |
| Builder | `sonnet` | Does most of the volume, on small and tightly scoped tickets |
| Validator | `sonnet` | Works from clear criteria, and runs on every ticket |
| Reviewer | `opus` | Judgment work, and a different model from the builder gives a more independent check |
| Orchestrator | The session's model | Only routes work, so `sonnet` is enough |

## Human Gates

Jordan signs off at three points to start:

1. The architect's technical design.
2. The TPM's tickets.
3. Each feature's pull request into `main`. His approval there is the deploy.

The first version of this design had Jordan approve every ticket's pull request. In practice he pre-approved ticket merges from the first feature on, because CI, the validator, and the reviewer already gate each ticket. The gate now sits at the feature, where the code ships. A pull request that is sent back three times still stops and comes to him.

**Standing approvals.** On 2026-12-07 Jordan approved all three gates in advance, to keep the line moving without waiting for him: designs, tickets, and feature merges into `main`. The orchestrator merges a feature once the end-to-end run and `ci` pass, and tells him afterward. Escalations after three rounds still come to him. The approval holds until he withdraws it, and the exact rules are in `CLAUDE.md` under "Standing approvals".

**Step-back rule:** once 3 features in a row go through with no changes from Jordan and no escalations, the design and ticket sign-offs are dropped. The approval of each feature into `main` stays the longest, since it is the step that ships code.

The end goal is guardrails solid enough that Jordan isn't needed in the loop, and the factory can generate its own follow-up items when a new feature is called for.

## Factory Log and Warnings Doc

Both live in the repo under `docs/factory/`.

- **`docs/factory/log.md`:** one entry per ticket, added when the ticket closes. It records the ticket and feature, whether it passed the gates first time, how many rounds it took, whether it escalated, and where Jordan stepped in.
- **`docs/factory/warnings.md`:** the reviewer's non-blocking findings. The TPM cuts cleanup tickets from it.

The log is the eval for the factory. It drives the step-back rule and shows which standards or templates to tighten.

## Analytics

Every stage is measured in two ways, so each worker can be evaluated on its own.

**Outcomes, from the first run.** After every worker run, the orchestrator adds one line to `docs/factory/runs.jsonl`: ticket, feature, worker, model, round, result, and the reason if the work was sent back. That file gives these measures for each stage.

| Stage | Measured on |
| --- | --- |
| Architect | Designs sent back by the TPM, and changes Jordan asks for at sign-off |
| TPM | Tickets sent back as untestable or too large, and changes Jordan asks for at sign-off |
| Builder | Share of tickets that pass the validator and reviewer first time, and rounds per ticket |
| Validator | Failures it catches, and problems that get past it and are found later |
| Reviewer | Blocking findings and warnings per pull request, and problems Jordan catches that it missed |

**Tokens, cost, and time, added during the first feature.** Claude Code can export usage data through OpenTelemetry, tagged with the worker that used it. The data needs somewhere to go, so setting that up is a ticket in the first feature.

Because each run records its model, changing a worker's model shows up directly in its numbers.

## First Feature

The first feature the factory builds is the project scaffold plus the CI gates, so the guardrails exist before any bot code. Until the gates are merged, the first feature's own pull requests are checked by the reviewer and Jordan only.

## Tickets

Every ticket follows `docs/factory/templates/ticket.md`. The TPM splits any ticket sized large, and a pull request stays under about 400 changed lines, not counting tests. Every ticket must merge on its own and leave the feature branch working.

Tickets are files in `docs/tickets/` for now. The plan is to move them to GitHub issues later.

## Open Items

- Choose how the automatic merge of a feature branch into `main` is done. The architect decides this in the first feature.
