# 06: Store games and player game logs

**Feature:** core
**Status:** todo

## Goal

Store the season schedule and league-wide player game logs, with the lookups the
projection inputs and the eval need.

## Scope

Design references: section 3.2 (tables `games` and `player_game_logs`, their indexes and
primary keys), section 3.1 (date and timestamp formats), section 4.4 (the `Store` methods
below).

- `nba_bot/storage/migrations.py`: append migration 2, which creates `games` (with indexes
  on `(tipoff_utc)` and `(game_date)`) and `player_game_logs` (primary key
  `(game_id, player_id)`, index on `(player_id, game_date)`) exactly as section 3.2.
  Migration 1 is not edited.
- `nba_bot/storage/base.py`: add to `Store`, signatures as in section 4.4:
  `upsert_games`, `get_game`, `games_on`, `upsert_player_game_logs`, `player_logs_before`,
  `get_game_log`.
- `nba_bot/storage/sqlite_store.py`: implement them.
  - `upsert_games(games, at)` inserts or updates by `game_id` and writes `at` to
    `updated_at`.
  - `games_on(game_date)` returns every game whose `game_date` equals the given date, in
    any status.
  - `upsert_player_game_logs(logs)` inserts or updates by `(game_id, player_id)`.
  - `player_logs_before(player_id, season, before)` returns that player's logs in that
    season with `game_date` strictly earlier than `before`, newest first. It does not
    filter on minutes.
  - `is_home` is stored as 0 or 1 and read back as `bool`; `game_date` as `YYYY-MM-DD`;
    `tipoff_utc` as a UTC ISO 8601 string, read back timezone-aware UTC; `status` read
    back as `GameStatus`.
- Unit tests.

## Out of scope

- `games_tipping_between`, `team_played_on`, `save_team_stats`, and `team_stats_as_of`
  (held for answers from the architect; see the README).
- The `team_stats` table and every table after it in section 3.2.
- Filtering logs by minutes played (that is `build_inputs`, feature 4).
- Any change to migration 1 or to the methods from ticket 05.

## Acceptance criteria

1. Given a new `SqliteStore(":memory:")`, when `sqlite_master` and `PRAGMA table_info` are
   read, then `games` and `player_game_logs` exist with exactly the columns, types, and
   `NOT NULL` flags of section 3.2; `games.game_id` is the primary key; the primary key of
   `player_game_logs` is `(game_id, player_id)`; and indexes exist on `games(tipoff_utc)`,
   `games(game_date)`, and `player_game_logs(player_id, game_date)`.
2. Given a temporary database file created with only migration 1 applied
   (`user_version` 1) and holding one team, when `SqliteStore` opens it, then migration 2
   is applied, `user_version` becomes `len(MIGRATIONS)` (2 after this ticket), and
   `get_team` still returns the team.
3. Given `upsert_games([g], at)` where `g` is a `ScheduledGame` with `game_id "0022600301"`,
   `game_date date(2026, 11, 27)`, `tipoff_utc datetime(2026, 11, 28, 0, 30, tzinfo=UTC)`,
   and status `SCHEDULED`, when `get_game("0022600301")` is called, then it returns a
   `ScheduledGame` equal to `g`, whose `tipoff_utc.utcoffset()` is `timedelta(0)` and whose
   `status` is a `GameStatus`; the stored `tipoff_utc` text is `2026-11-28T00:30:00+00:00`
   and `game_date` text is `2026-11-27`; and `get_game("missing")` returns `None`.
4. Given a stored game, when `upsert_games` is called with the same `game_id`, status
   `FINAL`, and a later `at`, then `get_game` returns status `FINAL`, the stored
   `updated_at` is the later time, and `games` holds one row for that id.
5. Given three stored games, two on `2026-11-27` (one `SCHEDULED`, one `POSTPONED`) and one
   on `2026-11-28`, when `games_on(date(2026, 11, 27))` is called, then it returns exactly
   the two games on that date (compared as a set); and `games_on(date(2026, 11, 26))`
   returns an empty list.
6. Given `upsert_player_game_logs([log])` for a `PlayerGameLog` with `is_home=True` and
   `minutes=34.5`, when `get_game_log(log.game_id, log.player_id)` is called, then it
   returns a `PlayerGameLog` equal to `log` with `is_home` of type `bool`, and the stored
   `is_home` value is `1`; and `get_game_log` for an unknown pair returns `None`.
7. Given a stored log, when `upsert_player_game_logs` is called with the same
   `(game_id, player_id)` and a different `pts`, then `get_game_log` returns the new `pts`
   and `player_game_logs` holds one row for that pair.
8. Given player 203999 with stored logs in season `2026-27` on `2026-11-20`, `2026-11-22`,
   `2026-11-25`, and `2026-11-27`, one log in season `2025-26`, one log with `minutes=0.0`
   on `2026-11-24`, and logs for another player, when
   `player_logs_before(203999, "2026-27", date(2026, 11, 25))` is called, then it returns
   exactly the 2026-27 logs of player 203999 dated `2026-11-24`, `2026-11-22`, and
   `2026-11-20`, in that order (the `2026-11-25` log is excluded, and the zero-minute log is
   included).
9. Given a player with no stored logs, when `player_logs_before` is called, then it returns
   an empty list.
10. Given `SqliteStore(":memory:")` assigned to a variable typed `Store`, when the test
    module is checked with `mypy` strict, then mypy reports no errors; and `Store` declares
    the six methods named in Scope with the parameter names and annotations of section 4.4
    (checked with `inspect.signature`), in addition to the six from ticket 05.
11. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

05 (migration runner, `SqliteStore`, `Store`).

## Files likely touched

- `nba_bot/storage/migrations.py`
- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_sqlite_store_games_logs.py`

## Blast radius

`player_logs_before` feeds every projection: a wrong order, an inclusive `before`, or a
leaked season changes the last-5 and last-15 windows silently. A `tipoff_utc` stored in
local time would shift the posting window. `games_on` drives which games the morning eval
waits for. Editing migration 1 instead of appending would break any database created after
ticket 05.

## Effort

Small to medium (about 200 lines of non-test code).
