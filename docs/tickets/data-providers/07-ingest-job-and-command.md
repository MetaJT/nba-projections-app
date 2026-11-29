# 07: `run_ingest`, the `ingest` command, `Deps` and `build_deps`, store and provider errors to exit 1

**Feature:** data-providers
**Status:** todo (blocked: architect question Q5 in the README)

> **Blocked.** Design 4.6 does not say whether a non-skipped ingest refreshes every resource
> or only the stale ones, what the `IngestSummary` counts count, which season(s) are
> ingested outside the season months, what `max_age` the `ingest` command uses without
> `--force`, which `ProviderError` is re-raised when several resources fail, or what the
> CLI prints for a `ProviderError`. These are Q5 (a) to (f) in the README. The criteria
> marked "after Q5" are added once the architect answers, and Jordan signs off again.

## Goal

Fill the store from the stats provider with a freshness guard that keeps stored data when
a source fails, and run it from `python -m nba_bot ingest [--force]` with the exit codes
of design 4.10.

## Scope

Design references: sections 2.2, 2.3, 3.2 (`fetch_log` resources), 4.4, 4.6
(`IngestSummary`, `run_ingest`), 4.10 (`Deps`, `build_deps`, `main`, exit codes, store
errors), R15.

1. **`nba_bot/jobs/__init__.py` and `nba_bot/jobs/ingest.py`.** Frozen
   `IngestSummary(skipped, games, players, logs, team_stats)` and
   `run_ingest(store, provider, clock, config, max_age)` per design 4.6:
   - `now = clock.now()`; `season = season_for(nba_date(now, config.league_tz))`.
   - The four `fetch_log` resources are `schedule:{season}`, `players:{season}`,
     `game_logs:{season}`, `team_stats:{season}` (design 3.2). With `max_age` not `None`,
     the ingest is skipped (provider not called, `IngestSummary(True, 0, 0, 0, 0)`) only if
     all four have a `last_fetched` and `now - last_fetched < max_age` for each. `max_age`
     `None` always refreshes.
   - Writes: `upsert_teams(provider.get_teams())`; `upsert_games(schedule, at=now)`;
     `upsert_players(players, at=now)`; `upsert_player_game_logs(logs)`;
     `save_team_stats(stats, as_of=nba_date(now, config.league_tz), at=now)`; after each
     resource's write succeeds, `mark_fetched(resource, now)`. Game logs and team stats use
     `config.season_type`.
   - On `ProviderError` for one resource: its stored data and its `fetch_log` entry are
     left unchanged, the other resources are still attempted, and a `ProviderError` is
     re-raised after the last one.
   - Store errors are not caught (they reach the CLI).
2. **`nba_bot/cli.py`.** `Deps(config, store, stats_provider, status_provider, clock)` and
   `build_deps(config) -> Deps` building `SqliteStore(config.db_path)`,
   `NbaApiStatsProvider()`, `EspnStatusProvider(...)` (constructor from ticket 05) and
   `SystemClock()`. `publisher_factory` is not added here: the `Publisher` protocol does not
   exist until feature 5, which adds the field. `main(argv=None, deps=None)`: when `deps` is
   given, `main` uses it and does not call `load_config` or `build_deps`; otherwise it loads
   the config as in ticket 06 and then calls `build_deps`. `main([])` still builds nothing.
3. **`ingest [--force]` command.** `--force` passes `max_age=None`. Logs one INFO line with
   the five summary values. Exit codes: 0 on success (including skipped); 1 if a
   `StoreError` (including `StoreConflictError`) escapes, printed as one stderr line
   `store error: <message>`; 1 if a `ProviderError` escapes. `main` catches no `sqlite3`
   exception. The store `main` opened is closed before `main` returns.
4. Unit tests with a fixture-backed fake `StatsProvider`, a `FixedClock` and `:memory:` or
   temp-file stores. No network.

## Out of scope

- `pregame`, `eval`, `send`, `state` commands and the publisher (features 5 and 6).
- Calling the status provider during ingest (it is fetched fresh before each post, feature 5).
- Creating the parent directory of `db_path` (on the runner `state pull` creates it,
  feature 5); a missing directory gives `StoreError` and exit 1 here.
- Running ingest on a schedule.

## Acceptance criteria

`run_ingest` (fake provider returning parsed fixtures; `FixedClock` at
`2026-11-28T15:00:00+00:00`; `league_tz` `America/New_York`):

1. Given an empty store, when `run_ingest(..., max_age=None)` runs, then the provider was
   asked for season `"2026-27"` and season type `config.season_type`; every team, game,
   player and log from the fake is readable back through `get_team`, `get_game`,
   `get_player` and `get_game_log`; `team_stats_as_of("2026-27", date(2026, 11, 28))` holds
   every team from the fake; `last_fetched` of each of the four resources equals the clock
   time; and the summary has `skipped` `False`.
2. Given the store after criterion 1 and the clock advanced 1 hour, when `run_ingest(...,
   max_age=timedelta(hours=24))` runs, then the summary is `IngestSummary(True, 0, 0, 0, 0)`
   and no provider method was called.
3. Given the store after criterion 1 with `fetch_log` for `game_logs:2026-27` missing (a
   fresh store where the other three were marked by hand) or 25 hours old, when
   `run_ingest(..., max_age=timedelta(hours=24))` runs, then it is not skipped.
4. Given a provider whose `get_player_game_logs` raises `ProviderError` and a store after
   criterion 1 with the clock advanced 2 days, when `run_ingest(..., max_age=None)` runs,
   then it raises `ProviderError`; the schedule, players and team-stats resources were
   still fetched and their `last_fetched` equals the new clock time; `last_fetched` of
   `game_logs:2026-27` is unchanged; and the logs stored by criterion 1 are still readable.
5. Given the clock at `2026-11-29T03:30:00+00:00` (still 28 November in New York), when
   `run_ingest(..., max_age=None)` runs, then the team stats are saved with
   `as_of_date` `2026-11-28` (readable with `team_stats_as_of("2026-27",
   date(2026, 11, 28))`).
6. (after Q5) Refresh all or only stale resources (a), the meaning of each summary count
   (b), the season(s) ingested in July to September and early October (c), and which error
   is re-raised when two resources fail (e).

CLI (`main` with injected `Deps`: fake provider, temp-file `SqliteStore`, `FixedClock`):

7. Given injected `Deps`, when `main(["ingest", "--force"], deps)` runs, then it returns 0,
   `load_config` was not called (monkeypatched to fail), and the store holds the fake's
   games.
8. Given injected `Deps` and a fresh store after a successful ingest, when
   `main(["ingest"], deps)` runs again at the same clock time, then it returns 0 and no
   provider method was called on the second run.
9. Given a fake `Store` whose `upsert_teams` raises `StoreError("upsert_teams: database is
   locked")`, when `main(["ingest", "--force"], deps)` runs, then it returns 1, stderr is
   exactly one line `store error: upsert_teams: database is locked`, and nothing is raised;
   and the same with `StoreConflictError` gives exit 1 and a `store error: ` line.
10. Given a provider whose `get_team_stats` raises `ProviderError`, when
    `main(["ingest", "--force"], deps)` runs, then it returns 1 and nothing is raised.
11. Given injected `Deps`, when `main(["ingest", "--force"], deps)` succeeds, then stdout
    contains the five `IngestSummary` values.
12. Given `BOT_CONFIG_PATH` pointing to a missing file and no `deps`, when
    `main(["ingest"])` runs, then it returns 2 with one `config error: ` stderr line and no
    store file is created at `BOT_DB_PATH`.
13. Given the committed `config/bot.toml`, `BOT_DB_PATH` set to `<tmp>/db.sqlite3`, no
    `deps`, and the fetch methods of `NbaApiStatsProvider` monkeypatched to the saved
    fixtures, when `main(["ingest", "--force"])` runs, then it returns 0 and a new
    `SqliteStore` on `<tmp>/db.sqlite3` returns games, players, logs and team stats.
14. Given `BOT_DB_PATH` set to `<tmp>/missing-dir/db.sqlite3` and no `deps`, when
    `main(["ingest", "--force"])` runs, then it returns 1 and stderr has one line starting
    `store error: ` (from `SqliteStore.__init__`, ticket 01).
15. Given `build_deps(load_config(Path("config/bot.toml"), {"BOT_DB_PATH":
    str(tmp_path / "db.sqlite3")}))`, when its fields are
    inspected, then `store` is a `SqliteStore`, `stats_provider` an `NbaApiStatsProvider`,
    `status_provider` an `EspnStatusProvider`, and `clock` a `SystemClock`, and no socket
    was opened.
16. (after Q5) `max_age` used by `ingest` without `--force` (d), and the stderr text for a
    `ProviderError` (f).
17. Given `nba_bot/jobs/ingest.py`, when its imports are scanned, then it imports no
    concrete provider, no `nba_api`, no `requests` and no `sqlite3` (it uses the
    `StatsProvider` and `Store` protocols).
18. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

01 (`StoreError`, store exceptions), 04 (full `StatsProvider`), 05 (`EspnStatusProvider`
for `build_deps`), 06 (subcommand parser and config loading in `main`).

## Files likely touched

- `nba_bot/jobs/__init__.py`, `nba_bot/jobs/ingest.py`
- `nba_bot/cli.py`
- `tests/unit/test_ingest.py`, `tests/unit/test_cli_ingest.py`
- Validator: an integration test of `run_ingest` with a fixture-backed provider on a temp
  SQLite file (design 6.1)

## Blast radius

`run_ingest` is the only writer of stats data and runs before every pre-game plan
(feature 5, 24-hour guard): a freshness check that never skips calls stats.nba.com on every
30-minute run; one that skips wrongly leaves stale logs; a failed resource that updates
`fetch_log` hides the failure for 24 hours. A `main` that loads the config when `deps` is
injected breaks every end-to-end test from here on. A wrong `as_of` date splits one day's
snapshot across two dates (R3).

## Effort

Medium (about 160 lines of code).
