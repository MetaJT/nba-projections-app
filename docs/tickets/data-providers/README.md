# Feature 3: data-providers (provider interfaces, nba_api, status, probe, ingest)

**Branch:** `feature/data-providers` (cut from `main` at 872f34a, after feature 2 merged via
PR #19)
**Design:** docs/design/nba-projection-bot.md, section 8 feature 3 (with sections 2.2, 2.6,
3.2, 3.3, 4.3, 4.4, 4.6, 4.10, 4.11, 6.2, 7.1, D1, D9, D15, and revisions R9, R12, R15 to
R23 in 7.5)

Tickets are built one at a time in this order. Each ticket is one pull request from its own
branch, cut from `feature/data-providers`, back into `feature/data-providers`.

**CI gates are in force.** Every ticket pull request gets the `ci` check (lint and format,
mypy, pytest, coverage at 80% or higher), and the line waits for it (step 3c) before the
reviewer looks. In tickets 01, 02 and 08 the builder's change breaks validator-owned tests
that pin the old behaviour; the validator updates those in its step on the same branch, so
`ci` is judged after the validator's push, not the builder's (the builder does not edit
validator files; see warnings row core/06 on that).

No test reaches stats.nba.com or ESPN: provider tests use the saved JSON fixtures in
`tests/fixtures/` and fakes, under the conftest socket block.

| Order | Ticket | Summary | Depends on | Status |
| --- | --- | --- | --- | --- |
| 1 | [01-cleanup-store-and-config-hardening](01-cleanup-store-and-config-hardening.md) | `StoreError` for every non-conflict sqlite3 error, conflicts only on their own key (R15); naive datetimes rejected on every store write and compare (R16); `OSError` from `ZoneInfo` is a `ConfigError` (R17); `ROLLBACK` only if in a transaction (R18); migration and ISO-order comments; old raw-sqlite3 test expectations updated | None | merged (PR #20) |
| 2 | [02-provider-protocols-and-retry](02-provider-protocols-and-retry.md) | `providers/base.py` (`ProviderError`, `StatsProvider`, `StatusProvider`), `providers/retry.py` (`RetryPolicy`, `with_retries`), `packages.find` in pyproject | 01 (order) | merged (PR #21) |
| 3 | [03-nba-api-schedule-teams-players](03-nba-api-schedule-teams-players.md) | `NbaApiStatsProvider` with retry and request spacing; fetch and parse for schedule, teams, players; regular-season `002` games only, placeholders dropped (R19); malformed responses to `ProviderError`, not retried (R21); schedule and players fixtures; config player ids verified | 02 | merged (PR #22) |
| 4 | [04-nba-api-game-logs-team-stats](04-nba-api-game-logs-team-stats.md) | Fetch and parse for league game logs and advanced + opponent-per-100 team stats; null-stat rows skipped with a warning, unknown opponent or bad team snapshot raise (R20); malformed responses (R21); three fixtures; provider satisfies `StatsProvider` (five network calls) | 03 | merged (PR #23) |
| 5 | [05-espn-status-provider](05-espn-status-provider.md) | `EspnStatusProvider(clock, session, timeout_s)` (R22): one GET, no retry, accent- and case-insensitive name match, status mapping table, most severe entry wins, `detail` from `details`, `source "espn"`, missing is `AVAILABLE`, outage is all `UNKNOWN`; two fixtures. Goes back to the TPM if the captured ESPN shape differs | 02 (order: after 04) | merged (PR #24) |
| 6 | [06-cli-probe-and-probe-workflow](06-cli-probe-and-probe-workflow.md) | Subcommand CLI with `probe [--save-dir]` (real providers, no store), `main([])` help to stderr and exit 2 (R9), `ConfigError` to exit 2 (R12), `BOT_CONFIG_PATH` (R8), `probe.yml` (`workflow_dispatch` only), README probe section | 01, 03, 04, 05 | merged (PR #25) |
| 7 | [07-ingest-job-and-command](07-ingest-job-and-command.md) | `run_ingest` with the freshness guard, refresh-all in fixed order, per-resource failure rule re-raising the first error, item counts, `DEFAULT_MAX_AGE` 24 h (R23); `Deps`, `build_deps`, `main(argv, deps)`; `ingest [--force]`; `store error:` and `provider error:` lines, exit 1 | 01, 04, 05, 06 | merged (PR #26) |
| 8 | [08-approved-comment-ship-workflow](08-approved-comment-ship-workflow.md) | `ship.yml` on `/approved` comments (D15, guards 1 to 7, no checkout); github-settings.md D15 text; label-based ship tests replaced with `bash -e` stub-`gh` tests; shared YAML and Markdown test helpers | 07 (order only) | merged (PR #27) |

## Differences from the design's suggested split (section 8)

- **Order.** The status provider (05) comes before the probe command (06), and probe before
  ingest (07). The design lists probe fifth and the status provider sixth, but probe "calls
  every provider method", so it needs the status provider first.
- **The first CLI subcommand is `probe` (06), not `ingest`.** So 06 carries R9 (`main([])`)
  and the `ConfigError` to exit 2 mapping; 07 carries `Deps`, `build_deps`, and the
  `StoreError` to exit 1 mapping (R15), because probe opens no store.
- **R9's "`state` with no action"** cannot be tested until `state` exists; it is carried to
  feature 5.
- **`Deps.publisher_factory`** is left out until feature 5, because the `Publisher` protocol
  does not exist yet (same staging as `Projection` in feature 2).
- **Raw fetch methods are public** (`fetch_schedule`, `fetch_teams`, `fetch_players`,
  `fetch_player_game_logs`, `fetch_team_stats`, `fetch_injuries`, plus `parse_injuries`), so
  probe can save raw responses and tests can replace the network layer without changing the
  protocols.

## Architect questions (answered)

The TPM's questions Q1 to Q5 are answered by design revisions R19 to R23 (section 7.5; rules
in 4.3, 4.6 and 4.10; commit 4da732b), signed off by Jordan on 2026-11-29. Each follows the
TPM proposal, with the additions the design marks "added". The amended tickets build them
in exactly:

- **Q1 to R19 (ticket 03).** `parse_schedule` keeps only `gameId`s starting `002`
  (`REGULAR_SEASON_GAME_ID_PREFIX`); added: a `002` entry with a home or away team id `0` or
  missing is dropped. Dropped entries are not logged. Criteria 03/8 to 10.
- **Q2 to R20 (ticket 04).** A null `MIN` or stored stat skips the row with one WARNING; an
  unknown opponent or a `MATCHUP` without a separator raises `ProviderError`; added: a team
  in only one team-stats response, a duplicate `TEAM_ID`, or a null in a read team-stats
  column raises; null identity columns are malformed (R21); empty row lists are valid.
  Criteria 04/12 to 19 (and 03/19, 03/20, 03/22 for players and schedule).
- **Q3 to R21 (tickets 03 and 04).** `KeyError`, `IndexError`, `TypeError`, `ValueError`
  from the parse step become `ProviderError("<method>: malformed response: ...")`, chained,
  not retried; a parse function's own `ProviderError` passes through. Criteria 03/18 to 21,
  04/20 to 22.
- **Q4 to R22 (ticket 05).** Constructor `(clock, session=None, timeout_s=15.0)`;
  `fetched_at = clock.now()` once per call; `game_date` unused; `source "espn"`; no retry;
  request error, non-2xx, non-JSON or wrong top-level shape gives all `UNKNOWN`; most severe
  entry wins; added: `detail` from `details` `side`/`type`/`detail`, and oddities below the
  top level are ignored. **Caveat:** if the captured ESPN fixture's field names, URL or
  status texts differ from the design, ticket 05 comes back to the TPM before building.
- **Q5 to R23 (ticket 07).** Refresh all resources in a fixed order; counts are items
  returned; no off-season special case; `DEFAULT_MAX_AGE` 24 hours without `--force`; the
  first `ProviderError` is re-raised after each failure is logged at ERROR; the CLI prints
  `provider error: <message>` on one stderr line and exits 1; added: a `StoreError` stops
  ingest at once.

Open with Jordan, not blocking: design 7.3 item 2 (confirm the NBA Cup final is not
projected; R19 drops it).

Note for the builder of ticket 06: R22 gives `EspnStatusProvider` a required `clock`
argument, so probe's "built with their defaults" means `EspnStatusProvider(clock)` with the
`SystemClock` probe already uses.

Carried from the core README, still open and not blocking: a config file that is not valid
UTF-8 makes `tomllib.load` raise `UnicodeDecodeError`, which 4.11 rule 1 does not list.

## Warnings rows

Cut into tickets and removed from docs/factory/warnings.md: scaffold/01 `main([])` (06);
core/05 sqlite3 exceptions, core/08 `save_projection` catch-all, core/05 `_to_text`, core/12
`config.py` `OSError`, core/12 `_transaction`, core/05 `MIGRATIONS` comment, core/07
ISO-text comment, core/12 `test_config_errors_do_not_leak_env`, core/03 vacuous asserts
(01); core/05 `pyproject.toml` packages list (02); core/01 shared YAML helpers, core/01
loose doc checks, core/02 checkout under `workflow_run`, core/11 empty sha, core/11
`bash -c`, core/11 dead `ci_rule` (08).

Left open on purpose: core/06 untyped row helpers and core/07 positional `TeamSeasonStats`
(store readability; seen 4 times, a good next cleanup ticket), core/08 `PRAGMA foreign_keys`
(architect), core/06 tie-break order (now written into design 4.4; the row can be closed
when Jordan agrees), and the remaining test-quality rows, which no ticket here touches.

## How feature 3 merges into `main`

The new `ship.yml` (ticket 08) takes effect only once it is on `main`, so **feature 3's own
pull request into `main` uses the D14 path on `main` today**: Jordan reviews it and adds the
`ship` label; if CI had already finished, he tells the orchestrator, who reruns the latest
CI run with `gh run rerun`. Or Jordan merges it by hand from the GitHub page, as he did for
feature 2 (the label path has still never merged anything live). **The orchestrator never
adds the `ship` label and never posts `/approved`.** From feature 4 on, `/approved` is the
only path.

## Manual steps for Jordan

| When | What |
| --- | --- |
| Done 2026-11-29 | Signed off on tickets 01, 02, 06 and 08, and on the TPM's six listed choices |
| Done 2026-11-29 | Signed off on design R19 to R23 (4.3, 4.6, 4.10, 7.5; commit 4da732b), which answer Q1 to Q5 |
| Now | Sign off on the amended tickets 03, 04, 05 and 07 |
| Any time before feature 5 (optional) | Confirm design 7.3 item 2: the NBA Cup final is not projected |
| During ticket 06 review (optional) | Run `python -m nba_bot probe --save-dir /tmp/nba-probe` on your machine to see the sources answer from a home connection |
| Before feature 3 merges to `main` | Review the `feature/data-providers` pull request; add the `ship` label (and tell the orchestrator if CI had already finished) or merge it by hand. The branch must be up to date with `main` |
| Right after feature 3 merges to `main` | 1. Delete the `ship` label (github-settings.md section 1). 2. Run `probe.yml` once from the Actions tab on `main` ("Run workflow", or `gh workflow run probe.yml --ref main`). GitHub only dispatches workflows that exist on the default branch, so this cannot happen earlier. A red run with timeouts means stats.nba.com is blocking GitHub runners (design 7.1 risk 1); tell the architect before feature 5, the first feature with scheduled runs |
| First feature pull request after feature 3 (feature 4) | Your `/approved` comment is the first live run of the new `ship.yml`; check that it replies `Merged <sha> into main.` |
| Any time (your call) | Add "the orchestrator never posts `/approved`" to CLAUDE.md "Running the line" (design 7.1 factory-identity risk). Workers cannot edit CLAUDE.md |
