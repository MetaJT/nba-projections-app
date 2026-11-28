# Feature 1: scaffold (project scaffold plus CI gates)

**Branch:** `feature/scaffold`
**Design:** docs/design/nba-projection-bot.md, section 8 feature 1 (with sections 2.1, 2.6,
5, 6.1 and decisions D7, D11)

The guardrails exist before any bot code. Tickets are built one at a time in this order.
Each ticket is one pull request into `feature/scaffold`.

**CI gates do not exist until this feature merges.** No ruleset requires the `ci` check
until feature 1 is on `main` and Jordan applies the `main` ruleset. For every ticket in this
feature, the reviewer and Jordan are the only checks (step 3c of the line does not apply).
After ticket 02 merges, the `ci` job will run on later pull requests into this branch, as
information only.

Feature 1 is merged into `main` by hand after Jordan's approval, because `ship.yml` only
runs once it is on `main`.

**Feature status: merged into `main`** via PR #6 on 2026-11-28 (merged by hand, as planned).

**Jordan's manual GitHub settings applied on 2026-11-28** (docs/ops/github-settings.md):

- the `ship` label created;
- Actions workflow permission to create and approve pull requests enabled;
- the `main` ruleset: pull request required with 0 approvals, required `ci` status check,
  force pushes blocked, deletion blocked, empty bypass list, targeting `main` only.

| Order | Ticket | Summary | Depends on | Status |
| --- | --- | --- | --- | --- |
| 1 | [01-package-and-tooling](01-package-and-tooling.md) | `pyproject.toml` with pinned deps and tool config, `nba_bot` package with `--help`/`--version` CLI, socket-blocking `conftest.py`, test folders, `.gitignore`, README commands | None | merged (PR #2) |
| 2 | [02-ci-workflow](02-ci-workflow.md) | `.github/workflows/ci.yml`: the four gates in one `ci` job on every pull request | 01 | merged (PR #3) |
| 3 | [03-ship-workflow-and-github-settings](03-ship-workflow-and-github-settings.md) | `.github/workflows/ship.yml` auto-merge of labeled `feature/*` pull requests into `main`, plus `docs/ops/github-settings.md` | 02 | merged (PR #4) |
| 4 | [04-telemetry-local-collector](04-telemetry-local-collector.md) | `telemetry/run_claude.py` launcher that sets the OpenTelemetry env and execs `claude`, pointing at a local `otelcol-contrib` file collector; its config, `.gitignore` entry, and a start/launch/stop doc (amended for revised D11) | 01 (last per D11) | merged (PR #5) |

No ticket for `docs/standards/python.md`: the approved packages were added at design
sign-off.

## Manual steps for Jordan

| When | What |
| --- | --- |
| During ticket 04 review | Install `otelcol-contrib`, start it per `docs/ops/telemetry.md`, and confirm criteria 8 and 9 by launching `python telemetry/run_claude.py -p "say hi"` from a clean shell |
| From ticket 04 on | Start every factory session with `python telemetry/run_claude.py` (plain `claude` exports no telemetry) |
| Before merging feature 1 to `main` | Merge by hand (ship.yml is not on `main` yet) |
| Right after feature 1 merges | Apply docs/ops/github-settings.md: the `main` ruleset (required, D7), the `ship` label, and the Actions permission to create and approve pull requests. Done 2026-11-28 |
| Before feature 5 merges | Add the `DISCORD_WEBHOOK_URL` Actions secret |
| Before feature 7 starts | Add the `DISCORD_WEBHOOK_URL_STAGING` Actions secret |
