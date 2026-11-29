# 07: `run_ingest`, the `ingest` command, `Deps` and `build_deps`, store and provider errors to exit 1

**Feature:** data-providers
**Status:** merged (PR #26)

> Q5 is answered by design R23 (section 4.6 "`run_ingest` rules" and section 4.10
> "Provider errors"). Criteria 4, 6 to 11, 13 and 15 implement it.

## Goal

Fill the store from the stats provider with a freshness guard that keeps stored data when
a source fails, and run it from `python -m nba_bot ingest [--force]` with the exit codes
of design 4.10.

## Scope

Design references: sections 2.2, 2.3, 3.2 (`fetch_log` resources), 4.4, 4.6
(`IngestSummary`, `run_ingest`, `DEFAULT_MAX_AGE`, "`run_ingest` rules" R23), 4.10 (`Deps`, `build_deps`, `main`, exit codes, store
errors, provider errors R23), R15, R20 rule 5.

1. **`nba_bot/jobs/__init__.py` and `nba_bot/jobs/ingest.py`.** Frozen
   `IngestSummary(skipped, games, players, logs, team_stats)` and
   `run_ingest(store, provider, clock, config, max_age)` per design 4.6 and R23, and the
   constant `DEFAULT_MAX_AGE = timedelta(hours=24)` in `nba_bot/jobs/ingest.py`:
   - `now = clock.now()`, read once per call; `season = season_for(nba_date(now,
     config.league_tz))`. No off-season or early-October special case (R23 rule 1).
   - The four `fetch_log` resources are `schedule:{season}`, `players:{season}`,
     `game_logs:{season}`, `team_stats:{season}` (design 3.2). With `max_age` not `None`,
     the ingest is skipped (provider not called, `IngestSummary(True, 0, 0, 0, 0)`) only if
     all four have a `last_fetched` and `now - last_fetched < max_age` for each. `max_age`
     `None` always refreshes.
   - When not skipped, every resource is refreshed (not only the stale ones), in this
     fixed order, each as one step of provider call, store write, then `mark_fetched`:
     teams (`upsert_teams(provider.get_teams())`, no `fetch_log` entry); schedule
     (`upsert_games(schedule, at=now)`); players (`upsert_players(players, at=now)`); game
     logs (`upsert_player_game_logs(logs)`); team stats (`save_team_stats(stats,
     as_of=nba_date(now, config.league_tz), at=now)`). Game logs and team stats use
     `config.season_type`. Empty lists are valid and are written as nothing (R20 rule 5).
   - On `ProviderError` from a step: that resource's stored data and `fetch_log` entry are
     unchanged, the error is logged at ERROR naming the resource, and the next resource is
     attempted. After the last one, if any step failed, the **first** `ProviderError`
     caught (the same object) is re-raised.
   - `StoreError` is not caught: it stops the ingest at once and reaches the CLI.
   - Summary counts are the number of items the provider returned for each resource (after
     the parse rules), not rows written: `games = len(schedule)`, `players = len(players)`,
     `logs = len(logs)`, `team_stats = len(stats)`. The summary is returned only when no
     step failed.
2. **`nba_bot/cli.py`.** `Deps(config, store, stats_provider, status_provider, clock)` and
   `build_deps(config) -> Deps` building `SqliteStore(config.db_path)`,
   `NbaApiStatsProvider()`, `EspnStatusProvider(clock)` (constructor from ticket 05) and
   `SystemClock()`; the one `SystemClock` is passed to `EspnStatusProvider` and put in
   `Deps.clock` (R22 rule 1). `publisher_factory` is not added here: the `Publisher` protocol does not
   exist until feature 5, which adds the field. `main(argv=None, deps=None)`: when `deps` is
   given, `main` uses it and does not call `load_config` or `build_deps`; otherwise it loads
   the config as in ticket 06 and then calls `build_deps`. `main([])` still builds nothing.
3. **`ingest [--force]` command.** Without `--force` it passes `max_age=DEFAULT_MAX_AGE`;
   `--force` passes `max_age=None`. Logs one INFO line with the five summary values. Exit
   codes: 0 on success (including skipped); 1 if a `StoreError` (including
   `StoreConflictError`) escapes, printed as one stderr line `store error: <message>`; 1 if
   a `ProviderError` escapes, printed as one stderr line `provider error: <message>` with
   any newline in the message replaced by a space; no traceback is printed. `main` catches
   no `sqlite3` exception. The `provider error` rule is for jobs; `probe` (ticket 06) keeps
   its own per-call lines. The store `main` opened is closed before `main` returns.
4. Unit tests with a fixture-backed fake `StatsProvider`, a `FixedClock` and `:memory:` or
   temp-file stores. No network.

## Out of scope

- `pregame`, `eval`, `send`, `state` commands and the publisher (features 5 and 6).
- Calling the status provider during ingest (it is fetched fresh before each post, feature 5).
- Creating the parent directory of `db_path` (on the runner `state pull` creates it,
  feature 5); a missing directory gives `StoreError` and exit 1 here.
- Running ingest on a schedule.
- `plan_pregame`'s use of `DEFAULT_MAX_AGE` (feature 5).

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
   then it raises that same `ProviderError` object; the schedule, players and team-stats
   resources were still fetched and their `last_fetched` equals the new clock time;
   `last_fetched` of `game_logs:2026-27` is unchanged; and the logs stored by criterion 1
   are still readable.
5. Given the clock at `2026-11-29T03:30:00+00:00` (still 28 November in New York), when
   `run_ingest(..., max_age=None)` runs, then the team stats are saved with
   `as_of_date` `2026-11-28` (readable with `team_stats_as_of("2026-27",
   date(2026, 11, 28))`).
6. Given a provider whose `get_players` and `get_team_stats` raise two distinct
   `ProviderError`s, when `run_ingest(..., max_age=None)` runs on an empty store under
   `caplog`, then the raised exception `is` the `get_players` one; the schedule and game
   logs are written and their `last_fetched` equals the clock time; `players:2026-27` and
   `team_stats:2026-27` have no `last_fetched`; and exactly two ERROR records were logged,
   one naming the players resource and one naming the team-stats resource.
7. Given a recording fake provider and a store where only `game_logs:2026-27` is stale (the
   other three marked 1 hour ago), when `run_ingest(..., max_age=timedelta(hours=24))`
   runs, then the provider methods were called in exactly this order: `get_teams`,
   `get_season_schedule`, `get_players`, `get_player_game_logs`, `get_team_stats` (all
   five, not only the stale one), and all four `last_fetched` equal the clock time.
8. Given a successful forced ingest, when a second `run_ingest(..., max_age=None)` runs at a
   later time on the same New York date (so `save_team_stats` drops every row, R3), then
   the second summary has `team_stats == len(stats)` from the fake, and `games`,
   `players` and `logs` equal the lengths of the fake's lists.
9. Given the clock at `2027-08-15T15:00:00+00:00`, when `run_ingest(..., max_age=None)` runs,
   then every season argument passed to the provider is `"2026-27"`; and given the clock at
   `2027-10-05T15:00:00+00:00` and a fake returning empty game logs and team stats, then
   every season argument is `"2027-28"`, nothing is raised, and the summary has
   `skipped` `False`, `logs == 0` and `team_stats == 0`.
10. Given a fake `Store` whose `upsert_games` raises `StoreError`, when `run_ingest(...,
    max_age=None)` runs, then it raises that `StoreError`, `get_players`,
    `get_player_game_logs` and `get_team_stats` were never called, and no `mark_fetched`
    was made for any resource.
11. Given `DEFAULT_MAX_AGE` in `nba_bot.jobs.ingest`, when it is read, then it equals
    `timedelta(hours=24)`.

CLI (`main` with injected `Deps`: fake provider, temp-file `SqliteStore`, `FixedClock`):

12. Given injected `Deps`, when `main(["ingest", "--force"], deps)` runs, then it returns 0,
    `load_config` was not called (monkeypatched to fail), and the store holds the fake's
    games.
13. Given injected `Deps` and a fresh store after a successful ingest, when
    `main(["ingest"], deps)` runs again with the clock advanced 23 hours, then it returns 0
    and no provider method was called on the second run; and with the clock instead
    advanced exactly 24 hours from the first ingest, the provider is called (the command
    uses `DEFAULT_MAX_AGE` without `--force`).
14. Given a fake `Store` whose `upsert_teams` raises `StoreError("upsert_teams: database is
    locked")`, when `main(["ingest", "--force"], deps)` runs, then it returns 1, stderr is
    exactly one line `store error: upsert_teams: database is locked`, and nothing is raised;
    and the same with `StoreConflictError` gives exit 1 and a `store error: ` line.
15. Given a provider whose `get_team_stats` raises `ProviderError("get_team_stats: down\nretry
    later")`, when `main(["ingest", "--force"], deps)` runs, then it returns 1, nothing is
    raised, stderr is exactly `provider error: get_team_stats: down retry later` followed by
    one newline, and stderr contains no `Traceback`.
16. Given injected `Deps`, when `main(["ingest", "--force"], deps)` succeeds, then stdout
    contains the five `IngestSummary` values.
17. Given `BOT_CONFIG_PATH` pointing to a missing file and no `deps`, when
    `main(["ingest"])` runs, then it returns 2 with one `config error: ` stderr line and no
    store file is created at `BOT_DB_PATH`.
18. Given the committed `config/bot.toml`, `BOT_DB_PATH` set to `<tmp>/db.sqlite3`, no
    `deps`, and the fetch methods of `NbaApiStatsProvider` monkeypatched to the saved
    fixtures, when `main(["ingest", "--force"])` runs, then it returns 0 and a new
    `SqliteStore` on `<tmp>/db.sqlite3` returns games, players, logs and team stats.
19. Given `BOT_DB_PATH` set to `<tmp>/missing-dir/db.sqlite3` and no `deps`, when
    `main(["ingest", "--force"])` runs, then it returns 1 and stderr has one line starting
    `store error: ` (from `SqliteStore.__init__`, ticket 01).
20. Given `build_deps(load_config(Path("config/bot.toml"), {"BOT_DB_PATH":
    str(tmp_path / "db.sqlite3")}))`, when its fields are
    inspected, then `store` is a `SqliteStore`, `stats_provider` an `NbaApiStatsProvider`,
    `status_provider` an `EspnStatusProvider`, and `clock` a `SystemClock`, and no socket
    was opened; and with `SystemClock` in `nba_bot.cli` replaced by a subclass that counts
    its instances, `build_deps` creates exactly one instance, and it is `deps.clock` (so the
    status provider gets the same clock, R22 rule 1).
21. Given `nba_bot/jobs/ingest.py`, when its imports are scanned, then it imports no
    concrete provider, no `nba_api`, no `requests` and no `sqlite3` (it uses the
    `StatsProvider` and `Store` protocols).
22. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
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

Medium (about 190 lines of code).
