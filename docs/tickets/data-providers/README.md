# Feature 3: data-providers (provider interfaces, nba_api, status, probe, ingest)

**Branch:** `feature/data-providers` (cut from `main` at 872f34a, after feature 2 merged via
PR #19)
**Design:** docs/design/nba-projection-bot.md, section 8 feature 3 (with sections 2.2, 2.6,
3.2, 3.3, 4.3, 4.4, 4.6, 4.10, 4.11, 6.2, 7.1, D1, D9, D15, and revisions R9, R12, R15 to
R18 in 7.5)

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
| 1 | [01-cleanup-store-and-config-hardening](01-cleanup-store-and-config-hardening.md) | `StoreError` for every non-conflict sqlite3 error, conflicts only on their own key (R15); naive datetimes rejected on every store write and compare (R16); `OSError` from `ZoneInfo` is a `ConfigError` (R17); `ROLLBACK` only if in a transaction (R18); migration and ISO-order comments; old raw-sqlite3 test expectations updated | None | todo |
| 2 | [02-provider-protocols-and-retry](02-provider-protocols-and-retry.md) | `providers/base.py` (`ProviderError`, `StatsProvider`, `StatusProvider`), `providers/retry.py` (`RetryPolicy`, `with_retries`), `packages.find` in pyproject | 01 (order) | todo |
| 3 | [03-nba-api-schedule-teams-players](03-nba-api-schedule-teams-players.md) | `NbaApiStatsProvider` with retry and request spacing; fetch and parse for schedule, teams, players; schedule and players fixtures; config player ids verified | 02 | todo (blocked: Q1, Q3) |
| 4 | [04-nba-api-game-logs-team-stats](04-nba-api-game-logs-team-stats.md) | Fetch and parse for league game logs and advanced + opponent-per-100 team stats; three fixtures; provider satisfies `StatsProvider` (five network calls) | 03 | todo (blocked: Q2, Q3) |
| 5 | [05-espn-status-provider](05-espn-status-provider.md) | `EspnStatusProvider`: one fetch, accent- and case-insensitive name match, status mapping table, missing is `AVAILABLE`, outage is all `UNKNOWN`; two fixtures | 02 (order: after 04) | todo (blocked: Q4) |
| 6 | [06-cli-probe-and-probe-workflow](06-cli-probe-and-probe-workflow.md) | Subcommand CLI with `probe [--save-dir]` (real providers, no store), `main([])` help to stderr and exit 2 (R9), `ConfigError` to exit 2 (R12), `BOT_CONFIG_PATH` (R8), `probe.yml` (`workflow_dispatch` only), README probe section | 01, 03, 04, 05 | todo |
| 7 | [07-ingest-job-and-command](07-ingest-job-and-command.md) | `run_ingest` with the freshness guard and per-resource failure rule; `Deps`, `build_deps`, `main(argv, deps)`; `ingest [--force]`; `StoreError` and `ProviderError` to exit 1 | 01, 04, 05, 06 | todo (blocked: Q5) |
| 8 | [08-approved-comment-ship-workflow](08-approved-comment-ship-workflow.md) | `ship.yml` on `/approved` comments (D15, guards 1 to 7, no checkout); github-settings.md D15 text; label-based ship tests replaced with `bash -e` stub-`gh` tests; shared YAML and Markdown test helpers | 07 (order only) | todo |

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

## Questions for the architect (block tickets 03, 04, 05 and 07)

Tickets 01, 02, 06 (once its dependencies are in) and 08 are fully specified. Each question
below has a TPM proposal so it can be answered quickly; the TPM has not built any proposal
into a criterion.

- **Q1 (ticket 03). Season type of schedule games.** `ScheduleLeagueV2` for a season returns
  preseason, regular-season (including NBA Cup group and knockout games), NBA Cup final,
  play-in and playoff games. D9 projects regular season only, but
  `get_season_schedule(season)` takes no season type and `plan_pregame` filters only on
  status `scheduled`. (a) Does `parse_schedule` return only regular-season games? (b) If so,
  by which rule (for example game id prefix `002`, which also drops the Cup final, whose ids
  start `006`)? (c) If it returns all, where is D9 enforced before a pre-game post?
  Proposal: `parse_schedule` keeps only game ids starting `002`.
- **Q2 (ticket 04). Bad rows.** (a) A `LeagueGameLog` row with a null value in `MIN` or a
  stat column (every `PlayerGameLog` stat is a non-optional `int`); (b) a `MATCHUP`
  abbreviation not in `teams_by_abbr`; (c) a `TEAM_ID` in one team-stats response but not
  the other. For each: skip the row (with a logged warning), store a default, or raise
  `ProviderError` for the whole resource? Proposal: (a) skip with a warning; (b) and (c)
  raise `ProviderError`.
- **Q3 (tickets 03 and 04). Malformed responses.** When a response lacks an expected key,
  result set or header, the parse function raises `KeyError`, `IndexError` or `TypeError`,
  which is not a `ProviderError`, so `run_ingest`'s per-resource rule (4.6) does not apply
  and ingest stops at that resource. Should provider methods wrap parse failures as
  `ProviderError` (chained), and are they retried? Proposal: wrap, do not retry.
- **Q4 (ticket 05). `EspnStatusProvider` details.** (a) Constructor and the source of
  `fetched_at`. Proposal: `EspnStatusProvider(clock: Clock, session: requests.Session |
  None = None, timeout_s: float = 15.0)`, `fetched_at = clock.now()` once per call.
  (b) What `game_date` does, given the ESPN list is current rather than per date. Proposal:
  unused, kept for the protocol. (c) Which raw field is `detail` (design example "Left
  ankle sprain"). (d) What counts as "cannot be reached". Proposal: any `requests`
  exception, a non-2xx status, a body that is not JSON, or JSON without the expected
  top-level structure; all give every player `UNKNOWN`. (e) The `source` value. Proposal:
  `"espn"`. (f) Retries. Proposal: none (one GET per call). (g) Two entries matching one
  player. Proposal: the most severe level (`OUT`, then `DOUBTFUL`, `QUESTIONABLE`,
  `PROBABLE`, `UNKNOWN`). (h) The URL. Proposal:
  `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries`, confirmed by the
  builder when capturing fixtures.
- **Q5 (ticket 07). `run_ingest` details.** (a) When not skipped, refresh all four
  resources or only the stale ones? Proposal: all. (b) What each `IngestSummary` count
  counts: items the provider returned, or rows written (`save_team_stats` drops a same-day
  duplicate)? Proposal: items returned. (c) The season ingested: ticket 07 uses
  `season_for(nba_date(now, league_tz))`; is anything different needed in the off-season
  (July to September) or in October before the regular season? Proposal: no special case.
  (d) `max_age` for `ingest` without `--force`. Proposal: 24 hours, the pregame guard.
  (e) Which `ProviderError` is re-raised when two resources fail. Proposal: the first,
  after logging each. (f) What the CLI prints for a `ProviderError`. Proposal: one stderr
  line `provider error: <message>`, exit 1.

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
| Now | Sign off on tickets 01, 02, 06 and 08, and on the choices below. Send Q1 to Q5 to the architect |
| After the architect answers | Sign off on the TPM's amended 03, 04, 05 and 07 |
| During ticket 06 review (optional) | Run `python -m nba_bot probe --save-dir /tmp/nba-probe` on your machine to see the sources answer from a home connection |
| Before feature 3 merges to `main` | Review the `feature/data-providers` pull request; add the `ship` label (and tell the orchestrator if CI had already finished) or merge it by hand. The branch must be up to date with `main` |
| Right after feature 3 merges to `main` | 1. Delete the `ship` label (github-settings.md section 1). 2. Run `probe.yml` once from the Actions tab on `main` ("Run workflow", or `gh workflow run probe.yml --ref main`). GitHub only dispatches workflows that exist on the default branch, so this cannot happen earlier. A red run with timeouts means stats.nba.com is blocking GitHub runners (design 7.1 risk 1); tell the architect before feature 5, the first feature with scheduled runs |
| First feature pull request after feature 3 (feature 4) | Your `/approved` comment is the first live run of the new `ship.yml`; check that it replies `Merged <sha> into main.` |
| Any time (your call) | Add "the orchestrator never posts `/approved`" to CLAUDE.md "Running the line" (design 7.1 factory-identity risk). Workers cannot edit CLAUDE.md |
