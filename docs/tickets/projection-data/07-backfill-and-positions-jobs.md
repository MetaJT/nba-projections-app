# 07: `run_backfill`, `refresh_positions`, `Deps.position_provider`, and the `backfill` and `positions` commands

**Feature:** projection-data
**Status:** merged

## Goal

One command loads the past seasons' league-wide game logs and every season's positions once,
skipping what is already stored, and another keeps the current season's positions fresh, both
with the per-resource failure rule `run_ingest` already follows.

## Scope

Design references: sections 2.2, 2.3 (backfill run), 3.2 (`fetch_log` resources
`game_logs:{season}` and `positions:{season}`; `player_positions` season rule), 4.6
(`BackfillSummary`, `run_backfill`, `refresh_positions`, "`run_backfill` rules" 1 to 7 (R29),
"Command output",
"`refresh_positions` rules", R23 rule 4 for the failure rule, `DEFAULT_MAX_AGE`), 4.10
(`Deps.position_provider`, `build_deps`, the two commands, exit codes), D26, D27.

Ownership:

- **Builder-owned:** the product files below; new unit tests `tests/unit/test_backfill.py`,
  `tests/unit/test_positions_job.py` and `tests/unit/test_cli_backfill_positions.py`.
- **Validator-owned:** new `tests/integration/test_backfill_integration.py` (design 6.1:
  fixture-backed providers on a temp SQLite file, past-season logs and positions stored,
  skipped on a rerun) and `tests/functional/test_backfill_positions_criteria.py`. No existing
  validator test needs a change (`Deps` gains a field with a default, so existing
  `Deps(...)` calls keep working). (Checked after the pull request #43 gap in ticket 05, on
  the branch at e33cf41: `Deps` is built positionally with exactly five arguments in
  `tests/functional/test_ingest_criteria.py` and `tests/unit/test_cli_ingest.py`, which
  holds only if `position_provider` is appended after `clock` with the default `None`;
  `test_c20_build_deps_types_and_single_clock` and `tests/unit/test_cli_ingest.py`
  `test_build_deps_single_clock` require exactly one `SystemClock` from `build_deps`, which
  holds because `position_provider` reuses the `stats_provider` instance; no test pins the
  set of subcommands or `Deps` fields; no test runs `backfill` or `positions`. The new
  `nba_bot/jobs/` modules fall under the existing module-scan tests: no `sqlite3`,
  `nba_api` or `yaml` import, no `datetime.now(`, `date.today(` or `time.time(`. If any
  existing test still turns red, the validator stops and the ticket comes back to the TPM.)

1. **`nba_bot/jobs/backfill.py`:** frozen `BackfillSummary(seasons: tuple[str, ...],
   skipped: tuple[str, ...], logs: int, positions: int, players_without_position: int)` and
   `run_backfill(store, stats_provider, position_provider, clock, config, force)` per the
   design's six rules: `now = clock.now()` once; `season = season_for(nba_date(now,
   config.league_tz))`; past seasons `previous_seasons(season,
   config.backfill_past_seasons)`, oldest first. First the game logs of each past season
   (resource `game_logs:{s}`; skipped when `force` is false and `store.last_fetched` has it;
   otherwise `get_player_game_logs(s, config.season_type)`, `upsert_player_game_logs`,
   `mark_fetched(resource, now)`). Then positions for every past season oldest first and
   then the current season (resource `positions:{s}`, the same skip rule,
   `get_player_positions(s)`, `upsert_player_positions(items, at=now)`, `mark_fetched`).
   A `ProviderError` is logged at ERROR naming the resource, that resource is not marked,
   the next is attempted, and the first error caught (the same object) is re-raised at the
   end; a `StoreError` stops at once. `seasons` is every past season the run covered,
   oldest first, whether fetched or skipped: always
   `tuple(reversed(previous_seasons(season, config.backfill_past_seasons)))` (R29).
   `logs` and `positions` count the items the providers returned; `skipped` names the
   skipped resources in the order they were met;
   `players_without_position` is the number of distinct `player_id`s with `minutes > 0` in
   `store.league_logs_before(s, date.max)` over the past seasons that have no row in
   `store.player_positions()`, logged at WARNING when above 0. It never touches the current
   season's game logs.
2. **`nba_bot/jobs/positions.py`:** `refresh_positions(store, provider, clock, config,
   max_age) -> int`: current season only, resource `positions:{season}`; with `max_age` not
   `None`, returns 0 with no provider call when the resource was fetched less than `max_age`
   ago; otherwise fetch, `upsert_player_positions(items, at=now)`, `mark_fetched`, and return
   the number of items. A `ProviderError` propagates with nothing marked.
3. **`nba_bot/cli.py`:** append `position_provider: PositionProvider | None = None` to
   `Deps` (after `clock`); `build_deps` sets it to the same `NbaApiStatsProvider` instance as
   `stats_provider`. Commands `backfill [--force]` and `positions [--force]`
   (`positions` passes `DEFAULT_MAX_AGE` from `nba_bot.jobs.ingest` without `--force` and
   `None` with it). If `deps.position_provider` is `None`, the command prints exactly one
   stderr line `config error: no position provider` and returns 2 without calling a job.
   `StoreError` and `ProviderError` follow the existing job rules (one `store error: ...` or
   `provider error: ...` stderr line, newlines replaced, exit 1, no traceback). On success
   each logs exactly one INFO record with its result (design 4.6 "Command output":
   `backfill` the summary's `seasons`, `skipped`, `logs`, `positions` and
   `players_without_position`; `positions` the season and the item count, 0 when skipped)
   and returns 0. The store `main` opened is closed before it returns.
   `publisher_factory` is not added (feature 6).

## Out of scope

- `backfill.yml` and docs/ops/backfill.md (ticket 08); the morning workflow's `positions`
  step (feature 7).
- Running `ingest` inside `run_backfill` or the `backfill` command (design rule 6: only the
  workflow runs `ingest` first).
- Any change to `run_ingest` (R23 stays as built, D27).

## Acceptance criteria

`run_backfill` (validator integration and functional; `FixedClock` at
`2026-12-07T15:00:00+00:00`, `league_tz` `America/New_York`, `backfill_past_seasons` 3,
recording fake providers backed by the fixtures: `league_game_log_players_2023-24.json` for
`"2023-24"`, small hand-built log lists for the other two past seasons, `player_index_2023-24.json`
for `"2023-24"` positions and `player_index.json` for the others):

1. Given an empty store, when `run_backfill(..., force=False)` runs, then
   `get_player_game_logs` was called with `("2023-24", "Regular Season")`,
   `("2024-25", "Regular Season")`, `("2025-26", "Regular Season")` in that order and never
   with `"2026-27"`; `get_player_positions` was called with `"2023-24"`, `"2024-25"`,
   `"2025-26"`, `"2026-27"` in that order, after the last log call; the summary has
   `seasons == ("2023-24", "2024-25", "2025-26")`, `skipped == ()`, `logs` equal to the total
   number of logs the fakes returned and `positions` equal to the total number of positions
   they returned; every log reads back through `game_logs(game_id)`; and `last_fetched` of
   each of the three `game_logs:` and four `positions:` resources equals the clock time.
2. Given the store after criterion 1, when `run_backfill(..., force=False)` runs again, then
   no provider method was called, and the summary has `seasons` exactly
   `("2023-24", "2024-25", "2025-26")` (every covered season is listed even though all were
   skipped, R29), `skipped` exactly the seven resource names in order
   (`game_logs:2023-24`, `game_logs:2024-25`, `game_logs:2025-26`, `positions:2023-24`,
   `positions:2024-25`, `positions:2025-26`, `positions:2026-27`), `logs == 0` and
   `positions == 0`.
3. Given the store after criterion 1 and the clock advanced one day, when
   `run_backfill(..., force=True)` runs, then all three log calls and all four position
   calls are made again and every `last_fetched` equals the new clock time.
4. Given a store where only `game_logs:2024-25` is marked, when `run_backfill(...,
   force=False)` runs, then logs are requested for `"2023-24"` and `"2025-26"` only,
   `skipped == ("game_logs:2024-25",)`, and `seasons` is still exactly
   `("2023-24", "2024-25", "2025-26")`.
5. Given `get_player_game_logs("2024-25", ...)` raising a `ProviderError` and
   `get_player_positions("2025-26")` raising a second, distinct `ProviderError`, when
   `run_backfill` runs on an empty store under `caplog`, then it raises the first one (`is`
   the same object); the `"2023-24"` and `"2025-26"` logs are stored and marked;
   `game_logs:2024-25` and `positions:2025-26` have no `last_fetched`; the other three
   positions resources are marked; and exactly two ERROR records were logged, one naming
   `game_logs:2024-25` and one naming `positions:2025-26`.
6. Given a fake `Store` whose `upsert_player_game_logs` raises `StoreError`, when
   `run_backfill` runs, then it raises that `StoreError`, no further provider call was made
   after it, and nothing was marked.
7. Given a player listed as `"2023-24"` `(F,)` by the `"2023-24"` positions fake and as
   `"2026-27"` `(C,)` by the `"2026-27"` fake, when `run_backfill` runs, then
   `player_positions()` holds his `"2026-27"` `(C,)` row (oldest first plus the store's
   season rule).
8. Given past-season logs for players 1, 2 and 3 with `minutes > 0`, player 4 only with
   `minutes == 0`, and positions returned for player 1 only, when `run_backfill` runs under
   `caplog`, then `players_without_position == 2` and exactly one WARNING record is logged,
   containing `2`; and when every such player has a position,
   `players_without_position == 0` and `run_backfill` logs no WARNING record.
9. Given `backfill_past_seasons` 0, when `run_backfill` runs, then no log call is made,
   positions are requested for `"2026-27"` only, and `seasons == ()`.
10. Given the clock at `2027-08-15T15:00:00+00:00` (still season `"2026-27"`), when
    `run_backfill` runs with `backfill_past_seasons` 3, then logs are requested for
    `"2023-24"`, `"2024-25"`, `"2025-26"`.

`refresh_positions`:

11. Given an empty store, when `refresh_positions(..., max_age=DEFAULT_MAX_AGE)` runs at
    `2026-12-07T15:00:00+00:00`, then the provider was called once with `"2026-27"`, the
    result equals the number of positions it returned, the positions read back through
    `player_positions()`, and `last_fetched("positions:2026-27")` equals the clock time.
12. Given the store after criterion 11 and the clock advanced 23 hours, when it runs with
    `max_age=DEFAULT_MAX_AGE`, then it returns 0 and the provider was not called; and with
    the clock advanced exactly 24 hours instead, the provider is called; and with
    `max_age=None`, the provider is called even 1 minute later.
13. Given a provider raising `ProviderError`, when `refresh_positions` runs, then that error
    propagates and `positions:2026-27` has no `last_fetched`.

CLI (`main` with injected `Deps`: fakes, a temp-file `SqliteStore`, a `FixedClock`):

14. Given injected `Deps` with a position provider, when `main(["backfill"], deps)` runs,
    then it returns 0, `run_backfill` ran with `force=False`, `load_config` was not called,
    and exactly one INFO record from the command holds the summary's `seasons`, `skipped`,
    `logs`, `positions` and `players_without_position` values (a rerun's record names the
    skipped resources, for example `game_logs:2023-24`); and `main(["backfill", "--force"], deps)` runs it with
    `force=True`.
15. Given injected `Deps`, when `main(["positions"], deps)` runs twice 1 hour apart, then
    both return 0, the provider was called once, and each run logs exactly one INFO record
    from the command holding the season `2026-27` and the item count (0 on the second run); and `main(["positions", "--force"],
    deps)` 1 hour later calls it again.
16. Given injected `Deps` with `position_provider=None`, when `main(["backfill"], deps)` or
    `main(["positions"], deps)` runs, then it returns 2, stderr is exactly
    `config error: no position provider` plus one newline, and no provider or store method
    was called.
17. Given a position provider raising `ProviderError("get_player_positions: down\nagain")`,
    when `main(["positions", "--force"], deps)` runs, then it returns 1 and stderr is exactly
    `provider error: get_player_positions: down again` plus one newline, with no
    `Traceback`; and given a store whose `mark_fetched` raises
    `StoreError("mark_fetched: database is locked")`, when `main(["backfill"], deps)` runs,
    then it returns 1 and stderr is exactly `store error: mark_fetched: database is locked`
    plus one newline.
18. Given `build_deps(load_config(Path("config/bot.toml"), {"BOT_DB_PATH": str(tmp_path /
    "db.sqlite3")}))`, when its fields are read, then `deps.position_provider is
    deps.stats_provider` and it is an `NbaApiStatsProvider`, and no socket was opened.
19. Given the committed config, `BOT_DB_PATH` under `tmp_path`, no `deps`, and the
    `fetch_player_game_logs` and `fetch_player_positions` methods of `NbaApiStatsProvider`
    monkeypatched to the fixtures, when `main(["backfill"])` runs, then it returns 0, a new
    `SqliteStore` on that path returns the stored past-season logs and positions, and the
    store `main` opened was closed.
20. Given `nba_bot/jobs/backfill.py` and `nba_bot/jobs/positions.py`, when their imports are
    scanned, then neither imports a concrete provider, `nba_api`, `requests` or `sqlite3`
    (they use the `StatsProvider`, `PositionProvider` and `Store` protocols).
21. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

03 (store additions, `previous_seasons`), 04 (`PositionProvider`, `get_player_positions`, the
fixtures), 05 (`BotConfig.backfill_past_seasons`), 06 (order only: both change
`nba_bot/cli.py`).

## Files likely touched

- `nba_bot/jobs/backfill.py`, `nba_bot/jobs/positions.py` (new), `nba_bot/cli.py`
- Builder: `tests/unit/test_backfill.py`, `tests/unit/test_positions_job.py`,
  `tests/unit/test_cli_backfill_positions.py` (new)
- Validator: `tests/integration/test_backfill_integration.py`,
  `tests/functional/test_backfill_positions_criteria.py` (new)

## Blast radius

The backfill runs once against the live source with seven large calls (7.1 risk 1): a skip
rule that never skips repeats them on every run; one that marks a failed resource hides a
missing season for good (the backfill never refetches a marked season). Positions written in
the wrong order leave players with a past listing. A `Deps` change that is not additive breaks
every existing end-to-end test that builds `Deps(...)`.

## Effort

Medium (about 180 changed lines of code).
