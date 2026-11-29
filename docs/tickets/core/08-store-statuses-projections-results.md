# 08: Store status snapshots, projections, and results

**Feature:** core
**Status:** merged (PR #14)

## Goal

Add the `Projection` domain type and store status snapshots, projections, and their
results, with each projection and each result written once and never replaced.

## Scope

Design references: section 4.1 (`Projection` in `domain.py`, decision R7), section 3.2
(tables `player_status_snapshots`, `projections`, `projection_results`), section 3.1
(timestamp format), section 4.4 (`StoreConflictError`, `StoredProjection`,
`ProjectionResult`, the methods below, and their "Method behaviour" entries), decision R4.

- `nba_bot/domain.py`: add the frozen dataclass `Projection` with exactly the fields,
  order, and types in section 4.1 (`player_id`, `game_id`, `model_name`, `model_version`,
  `stats`, `expected_minutes`, `details`). No other change to `domain.py`.
- `nba_bot/storage/migrations.py`: append migration 4, which creates
  `player_status_snapshots`, `projections` (with the unique constraint on
  `(game_id, player_id, model_name)`), and `projection_results` (primary key
  `projection_id`, a foreign key to `projections.projection_id`) exactly as section 3.2.
  Earlier migrations are not edited.
- `nba_bot/storage/base.py`: add `StoreConflictError`, the frozen dataclasses
  `StoredProjection` and `ProjectionResult` (fields as in section 4.4), and add to `Store`:
  `record_status`, `save_projection`, `get_projection`, `save_result`.
- `nba_bot/storage/sqlite_store.py`: implement them.
  - `record_status(game_id, status)` appends one `player_status_snapshots` row (`level` as
    its text value, `detail` `NULL` when `None`, `fetched_at` as UTC ISO 8601); it never
    conflicts.
  - `save_projection(projection, at)` inserts and returns the new `projection_id`, with
    `pts`, `reb`, `ast` from `projection.stats`, `details_json =
    json.dumps(details, sort_keys=True)`, and `created_at = at`. If a row with the same
    `(game_id, player_id, model_name)` exists, it raises `StoreConflictError` and the
    existing row is unchanged.
  - `get_projection(projection_id)` returns the `StoredProjection` (with `details` equal to
    what was saved and `created_at` timezone-aware UTC) or `None`.
  - `save_result(result)` inserts one `projection_results` row (`did_play` as 0 or 1;
    `actual` to `actual_pts`, `actual_reb`, `actual_ast`; `error` to `err_pts`,
    `err_reb`, `err_ast`; `None` to `NULL`). It raises `StoreConflictError`, writing
    nothing, if a result for that `projection_id` exists or no such projection exists.
  - `sqlite3` exceptions never leave the store: every conflict the design names surfaces
    as `StoreConflictError`.
- Unit tests.

## Out of scope

- `projections_missing_results` and `season_results` (ticket 10; both need the `posts`
  table from ticket 09 to decide what is published).
- The `posts` table, `PostRecord`, and every post method (ticket 09).
- `nba_bot/projection/` (feature 4). No module under `nba_bot/storage/` imports from
  `nba_bot.projection`.
- Consistency checks the design does not list (for example `did_play = False` with
  `actual` set, or `error` not equal to actual minus projected); the evaluator builds the
  result.
- A read method for status snapshots (the design has none).

## Acceptance criteria

1. Given `nba_bot.domain.Projection`, when `dataclasses.fields()` is read, then the field
   names and order are exactly `player_id`, `game_id`, `model_name`, `model_version`,
   `stats`, `expected_minutes`, `details`; and assigning a field of an instance raises
   `dataclasses.FrozenInstanceError`.
2. Given a new `SqliteStore(":memory:")`, when `sqlite_master`, `PRAGMA table_info`,
   `PRAGMA index_list`, and `PRAGMA foreign_key_list` are read, then
   `player_status_snapshots`, `projections`, and `projection_results` exist with exactly
   the columns, types, and `NOT NULL` flags of section 3.2; `player_status_snapshots.id`
   and `projections.projection_id` are `INTEGER PRIMARY KEY AUTOINCREMENT`; `projections`
   has a unique index on exactly `(game_id, player_id, model_name)`;
   `projection_results.projection_id` is the primary key; and `projection_results` has a
   foreign key from `projection_id` to `projections(projection_id)`.
3. Given a temporary database file with migrations 1 to 3 applied (`user_version` 3) and
   holding one team snapshot, when `SqliteStore` opens it, then migration 4 is applied,
   `user_version` becomes `len(MIGRATIONS)`, and `team_stats_as_of` still returns the
   snapshot.
4. Given `record_status("0022600301", PlayerStatus(203999, StatusLevel.QUESTIONABLE, None, "espn", datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York"))))`
   called twice, when `player_status_snapshots` is read, then it holds two rows, each with
   `player_id` 203999, `game_id` `0022600301`, `level` `questionable`, `detail` `NULL`,
   `source` `espn`, and `fetched_at` `2026-11-28T14:00:00+00:00`.
5. Given `p = Projection(203999, "0022600301", "baseline", "1.0.0", StatLine(27.4, 12.1, 9.3), 35.2, {"rate_pts": 0.78, "b2b_factor": 1.0})`
   and `at = datetime(2026, 11, 28, 23, 35, tzinfo=UTC)`, when `save_projection(p, at)`
   returns `pid` and `get_projection(pid)` is called, then it returns
   `StoredProjection(pid, p, at)` (equal), whose `created_at.utcoffset()` is
   `timedelta(0)`; the stored `details_json` text equals
   `json.dumps(p.details, sort_keys=True)`; and the stored `created_at` text is
   `2026-11-28T23:35:00+00:00`.
6. Given `p` saved as in criterion 5, when `save_projection` is called with a projection of
   the same `game_id`, `player_id`, and `model_name` but `model_version "1.0.1"` and other
   stats, then `StoreConflictError` is raised, the exception is not an instance of
   `sqlite3.Error`, `projections` still holds one row for that key, and `get_projection(pid)`
   still returns the original.
7. Given `p` saved as in criterion 5, when `save_projection` is called with the same
   `game_id` and `player_id` and `model_name "ml_v1"`, then it returns a new id different
   from `pid`, and both projections can be read back.
8. Given an empty store, when `get_projection(1)` is called, then it returns `None`.
9. Given a saved projection `pid`, when `save_result(ProjectionResult(pid, True, StatLine(31, 10, 8), 36.5, StatLine(3.6, -2.1, -1.3), datetime(2026, 11, 29, 14, 0, tzinfo=UTC)))`
   is called, then `projection_results` holds one row with `did_play` 1, `actual_minutes`
   36.5, `actual_pts` 31, `actual_reb` 10, `actual_ast` 8, `err_pts` 3.6, `err_reb` -2.1,
   `err_ast` -1.3, and `evaluated_at` `2026-11-29T14:00:00+00:00`.
10. Given a second saved projection `pid2`, when
    `save_result(ProjectionResult(pid2, False, None, None, None, at))` is called, then its
    row has `did_play` 0 and `actual_minutes`, `actual_pts`, `actual_reb`, `actual_ast`,
    `err_pts`, `err_reb`, and `err_ast` all `NULL`.
11. Given a result already saved for `pid`, when `save_result` is called again for `pid`
    with different values, then `StoreConflictError` is raised (not an `sqlite3.Error`),
    and the stored row still has the first values.
12. Given no projection with id 999, when `save_result` is called with `projection_id`
    999, then `StoreConflictError` is raised and `projection_results` has no row for 999.
13. Given `StoreConflictError`, `StoredProjection`, and `ProjectionResult` in
    `nba_bot.storage.base`, when inspected, then `StoreConflictError` subclasses
    `Exception`; the two dataclasses are frozen and their field names and order match
    section 4.4.
14. Given every `.py` file under `nba_bot/storage/`, when searched for `nba_bot.projection`
    and `from ..projection` / `from .projection`, then there are no matches.
15. Given `SqliteStore(":memory:")` assigned to a variable typed `Store`, when the test
    module is checked with `mypy` strict, then mypy reports no errors; and `Store` declares
    the four methods named in Scope with the parameter names and annotations of section 4.4
    (checked with `inspect.signature`), in addition to the sixteen from tickets 05 to 07.
16. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

07 (migration 3; build order of the store tickets).

## Files likely touched

- `nba_bot/domain.py`
- `nba_bot/storage/migrations.py`
- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_domain.py`
- `tests/unit/test_sqlite_store_projections.py`

## Blast radius

A projection that can be replaced would let a posted message's numbers change after users
saw it, and a duplicate result would double-count a game in the season averages. A
`sqlite3.IntegrityError` leaking out instead of `StoreConflictError` would crash
`plan_pregame`, which is designed to handle `StoreConflictError` on a duplicate
projection (decision R4). A wrong
`details_json` encoding breaks comparing models later. Putting `Projection` anywhere but
`domain.py`, or importing `projection/` from `storage/`, creates the import cycle R7
avoids. Ticket 03's domain tests must keep passing.

## Effort

Medium (about 200 to 250 lines of non-test code).
