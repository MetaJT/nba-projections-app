# 10: Store queries for published projections and their results

**Feature:** core
**Status:** merged (PR #16)

## Goal

Complete the `Store`: the two results queries that count only published projections, so
the eval scores exactly what users saw.

## Scope

Design references: section 4.4 ("Method behaviour": the definition of "published",
`projections_missing_results`, `season_results`, and the closing note on published error
averages), section 3.2 (`projections`, `projection_results`, `posts`, `games`), decision R5.

"Published" means a `posts` row exists with `kind = 'pregame'`, `status = 'sent'`, and
`projection_id` equal to the projection's id.

- `nba_bot/storage/base.py`: add `projections_missing_results` and `season_results` to
  `Store`, signatures as in section 4.4.
- `nba_bot/storage/sqlite_store.py`: implement them.
  - `projections_missing_results(model_name)`: `StoredProjection`s of that model that are
    published, whose game has status `final`, and that have no `projection_results` row,
    ordered by the game's `tipoff_utc`, then `projection_id`. The store applies all three
    filters in one query.
  - `season_results(season, model_name, player_id, through)`: `ProjectionResult`s of
    published projections of that model and player whose game has `games.season = season`
    and `games.game_date <= through`, ordered by `game_date`, then `projection_id`. It
    includes `did_play = False` results.
- No new migration (every table exists after ticket 09).
- Unit tests.

## Out of scope

- `compute_results`, `season_error_summary`, and skipping did-not-play results when
  averaging (feature 6).
- Any other `Store` method, any schema change, and any change to earlier migrations.

## Acceptance criteria

In these criteria, "published" is as defined in Scope, and each projection is for a stored
game.

1. Given `baseline` projections on `final` games: A published, B with a `claimed`
   pregame post, C with a `failed` pregame post, D with no post; plus E, published, on a
   `scheduled` game; F, published, on a `postponed` game; G, published, on an
   `in_progress` game; when `projections_missing_results("baseline")` is called, then it
   returns exactly A.
2. Given a published `baseline` projection on a `final` game that already has a saved
   result, when `projections_missing_results("baseline")` is called, then it is not
   returned.
3. Given a published projection on a `final` game whose post has `kind = 'out'` and
   `status = 'sent'` with its `projection_id` set (and no `pregame` post), when
   `projections_missing_results` is called for its model, then it is not returned.
4. Given published projections on `final` games for `baseline` and for `ml_v1`, when
   `projections_missing_results("ml_v1")` is called, then only the `ml_v1` projections are
   returned.
5. Given three published `baseline` projections on `final` games, two on the same game
   (same `tipoff_utc`) and one on a game tipping earlier, when
   `projections_missing_results("baseline")` is called, then the earlier game's projection
   comes first and the other two follow in ascending `projection_id`; each item is a
   `StoredProjection` equal to what `get_projection` returns for its id.
6. Given an empty store, when `projections_missing_results("baseline")` is called, then it
   returns an empty list.
7. Given player 203999 with published `baseline` projections and saved results on games in
   season `"2026-27"` dated `2026-11-20`, `2026-11-25` (a `did_play = False` result), and
   `2026-11-27`, when `season_results("2026-27", "baseline", 203999, date(2026, 11, 25))`
   is called, then it returns exactly the `2026-11-20` and `2026-11-25` results in that
   order (`through` inclusive, did-not-play included), each equal to the saved
   `ProjectionResult`.
8. Given, besides criterion 7's data, results of published projections for player 203999
   on a `"2025-26"` game, for another player, and for an `ml_v1` projection of player
   203999, and a result of a `baseline` projection of player 203999 in `"2026-27"` whose
   pregame post is `failed` (not published), when
   `season_results("2026-27", "baseline", 203999, date(2026, 11, 30))` is called, then it
   returns exactly criterion 7's three results, ordered by `game_date`.
9. Given two published `baseline` projections of the same player on games with the same
   `game_date` (both with results), when `season_results` covers that date, then they are
   ordered by `projection_id`.
10. Given a player with no results, when `season_results` is called, then it returns an
    empty list.
11. Given `SqliteStore(":memory:")` assigned to a variable typed `Store`, when the test
    module is checked with `mypy` strict, then mypy reports no errors; and the set of
    public methods `Store` declares equals exactly the 29 methods listed in section 4.4,
    each with the parameter names and annotations given there (checked with
    `inspect.signature`).
12. Given a new `SqliteStore(":memory:")`, when `sqlite_master` is read, then the user
    tables are exactly the ten tables of section 3.2 (`teams`, `players`, `games`,
    `player_game_logs`, `team_stats`, `player_status_snapshots`, `projections`,
    `projection_results`, `posts`, `fetch_log`, ignoring `sqlite_sequence`), and
    `PRAGMA user_version` equals `len(MIGRATIONS)`.
13. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

09 (`posts` table and post methods, used to set up published projections), 08
(`projections`, `projection_results`, `save_result`).

## Files likely touched

- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_sqlite_store_results_queries.py`

## Blast radius

`projections_missing_results` drives `compute_results`: including unpublished or
non-final projections would score games users never saw or that are not over, and missing
the "no result yet" filter would trip `save_result`'s conflict every morning.
`season_results` produces the season averages in the eval post; a leaked season, model, or
an exclusive `through` changes the published error numbers. Ordering is visible in the
eval message.

## Effort

Small (about 80 to 120 lines of non-test code).
