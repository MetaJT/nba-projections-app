# 07: Store posting-window query, back-to-back check, and team stats snapshots

**Feature:** core
**Status:** merged (PR #13)

## Goal

Add the schedule queries the pre-game planner and the baseline need (games tipping inside
a window, whether a team played on a date) and the daily team-stats snapshots.

## Scope

Design references: section 3.2 (table `team_stats`, including `saved_at`, and the rule that
a snapshot row is never replaced), section 3.1 (date and timestamp formats), section 4.4
(signatures and the "Method behaviour" list for Schedule and Team stats), decisions R1, R2,
R3 (section 7.5).

- `nba_bot/storage/migrations.py`: append migration 3, which creates `team_stats` exactly
  as section 3.2 (columns, types, `NOT NULL`, primary key `(season, team_id, as_of_date)`).
  Migrations 1 and 2 are not edited.
- `nba_bot/storage/base.py`: add to `Store`, signatures as in section 4.4:
  `games_tipping_between`, `team_played_on`, `save_team_stats`, `team_stats_as_of`.
- `nba_bot/storage/sqlite_store.py`: implement them.
  - `games_tipping_between(start_utc, end_utc)`: games with
    `start_utc <= tipoff_utc < end_utc`, in every status, ordered by `tipoff_utc`, then
    `game_id`. A naive `start_utc` or `end_utc` raises `ValueError`. Aware datetimes in any
    time zone are compared as instants.
  - `team_played_on(team_id, game_date)`: `True` if a game on that `game_date` has the team
    as home or away and a status other than `postponed`.
  - `save_team_stats(stats, as_of, at)`: one row per team with `as_of_date = as_of` and
    `saved_at = at` (UTC ISO 8601). A row that already exists for
    `(season, team_id, as_of_date)` is left unchanged and the new one for that team is
    dropped, with no error; the other teams in the call are still inserted. One call is
    one transaction.
  - `team_stats_as_of(season, on_or_before)`: for each team, the row of that season with the
    greatest `as_of_date <= on_or_before`, as a `TeamSeasonStats`, keyed by `team_id`; an
    empty dict if there is none.
- Unit tests.

## Out of scope

- Filtering to `scheduled` games (that is `plan_pregame`, feature 5, decision R1).
- Reproducing a projection from `saved_at` (no `Store` method takes a `saved_at` bound;
  section 3.2 describes it for later analysis only).
- Every table after `team_stats` in section 3.2 and every other `Store` method
  (tickets 08 to 10).
- Any change to migrations 1 and 2 or to the methods from tickets 05 and 06.
- Validation the design does not list (for example negative stats or `at` being naive).

## Acceptance criteria

1. Given a new `SqliteStore(":memory:")`, when `sqlite_master` and `PRAGMA table_info` are
   read, then `team_stats` exists with exactly the columns of section 3.2 (`season`,
   `team_id`, `as_of_date`, `games_played`, `pace`, `def_rating`, `opp_pts_per100`,
   `opp_reb_per100`, `opp_ast_per100`, `saved_at`) with the listed types and `NOT NULL`
   flags, and its primary key is `(season, team_id, as_of_date)`.
2. Given a temporary database file with only migrations 1 and 2 applied (`user_version` 2)
   and holding one game, when `SqliteStore` opens it, then migration 3 is applied,
   `user_version` becomes `len(MIGRATIONS)`, and `get_game` still returns the game.
3. Given stored games with `tipoff_utc` at `2026-11-28T00:00:00+00:00`,
   `2026-11-28T00:30:00+00:00`, and `2026-11-28T01:00:00+00:00`, when
   `games_tipping_between(datetime(2026, 11, 28, 0, 0, tzinfo=UTC), datetime(2026, 11, 28, 1, 0, tzinfo=UTC))`
   is called, then it returns the games at 00:00 and 00:30 and not the one at 01:00 (start
   inclusive, end exclusive).
4. Given two adjacent windows `[T, T+30min)` and `[T+30min, T+60min)` and a game tipping at
   exactly `T+30min`, when `games_tipping_between` is called for each window, then the game
   is returned by the second window only.
5. Given stored games inside the window with statuses `scheduled`, `in_progress`, `final`,
   and `postponed`, when `games_tipping_between` is called for that window, then all four
   are returned.
6. Given two games with the same `tipoff_utc` and `game_id`s `"0022600302"` and
   `"0022600301"`, and a third game tipping earlier, when `games_tipping_between` covers all
   three, then the order is the earlier game, then `"0022600301"`, then `"0022600302"`.
7. Given a stored game tipping at `2026-11-28T00:30:00+00:00`, when `games_tipping_between`
   is called with `datetime(2026, 11, 27, 19, 0, tzinfo=ZoneInfo("America/New_York"))` and
   `datetime(2026, 11, 27, 20, 0, tzinfo=ZoneInfo("America/New_York"))` (00:00 to 01:00 UTC),
   then that game is returned.
8. Given `games_tipping_between` called with a naive `start_utc`, and separately with a
   naive `end_utc` (the other argument aware), when it runs, then `ValueError` is raised in
   both cases.
9. Given an empty store, when `games_tipping_between` is called for any window, then it
   returns an empty list.
10. Given team 1610612743 as the home team of a game on `2026-11-27`, when
    `team_played_on` is called for that team and date with the game's status set in turn to
    `scheduled`, `in_progress`, and `final`, then it returns `True` each time; and with the
    status `postponed`, it returns `False`.
11. Given team 1610612743 as the away team of a `final` game on `2026-11-27`, when
    `team_played_on(1610612743, date(2026, 11, 27))` is called, then it returns `True`; and
    `team_played_on(1610612743, date(2026, 11, 26))` and
    `team_played_on(1610612744, date(2026, 11, 27))` (a team not in the game) return
    `False`.
12. Given a team with a `postponed` game and a `final` game on the same `game_date`, when
    `team_played_on` is called for that team and date, then it returns `True`.
13. Given `save_team_stats([s1, s2], as_of=date(2026, 11, 28), at=datetime(2026, 11, 28, 14, 0, tzinfo=UTC))`
    for two teams in season `"2026-27"`, when the `team_stats` rows are read, then there are
    two rows with `as_of_date` text `2026-11-28` and `saved_at` text
    `2026-11-28T14:00:00+00:00`; and `team_stats_as_of("2026-27", date(2026, 11, 28))`
    returns `{s1.team_id: s1, s2.team_id: s2}` with values equal to the saved ones.
14. Given the snapshot from criterion 13, when `save_team_stats` is called again with
    `as_of=date(2026, 11, 28)`, `at=datetime(2026, 11, 28, 17, 0, tzinfo=UTC)`, a changed
    `pace` for `s1`'s team, and a third team `s3`, then no exception is raised; `s1`'s team
    still has one row for that date with the original `pace` and `saved_at`
    `2026-11-28T14:00:00+00:00`; and `s3`'s row is inserted with `saved_at`
    `2026-11-28T17:00:00+00:00`.
15. Given snapshots for one team in season `"2026-27"` with `as_of_date` `2026-11-20`,
    `2026-11-25`, and `2026-11-28`, when `team_stats_as_of("2026-27", date(2026, 11, 26))`
    is called, then that team maps to the `2026-11-25` snapshot; with
    `date(2026, 11, 28)` it maps to the `2026-11-28` snapshot; and with
    `date(2026, 11, 19)` the team is absent from the result.
16. Given snapshots in season `"2025-26"` only, when
    `team_stats_as_of("2026-27", date(2026, 11, 28))` is called, then it returns `{}`; and
    given one team whose only snapshot is in `"2025-26"` and another with a `"2026-27"`
    snapshot, only the second team is in the result for `"2026-27"`.
17. Given `SqliteStore(":memory:")` assigned to a variable typed `Store`, when the test
    module is checked with `mypy` strict, then mypy reports no errors; and `Store` declares
    the four methods named in Scope with the parameter names and annotations of section 4.4
    (checked with `inspect.signature`), in addition to the twelve from tickets 05 and 06.
18. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

06 (`games` table, `upsert_games`, migration 2).

## Files likely touched

- `nba_bot/storage/migrations.py`
- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_sqlite_store_window_team_stats.py`

## Blast radius

`games_tipping_between` decides which games get a pre-game post: an inclusive end would let
two runs 30 minutes apart both see a game (the claim still blocks a duplicate, but the
second run would do needless work), and an exclusive start or a comparison on local-time
text would skip games entirely. `team_played_on` drives the back-to-back minutes factor, so
counting a postponed game changes projections. A `save_team_stats` that replaces rows
breaks reproducing projections; one that raises on a same-day rerun fails the 17:00 UTC
`ingest --force`. `team_stats_as_of` feeds opponent defense and pace into every projection.

## Effort

Small to medium (about 150 lines of non-test code).
