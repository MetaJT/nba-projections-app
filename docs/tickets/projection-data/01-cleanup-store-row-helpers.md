# 01: Typed store row helpers and keyword `TeamSeasonStats`

**Feature:** projection-data
**Status:** merged

> **Cleanup ticket**, cut from these docs/factory/warnings.md rows, which are removed from
> that file now: core/06 `nba_bot/storage/sqlite_store.py:29-46` untyped row helpers (seen 4
> times: `_game_from_row`, `_log_from_row`, `_projection_from_row`, `_post_from_row`,
> `_result_from_row`); core/07 `nba_bot/storage/sqlite_store.py:227` positional
> `TeamSeasonStats(*r)`. It goes first because ticket 03 adds three new readers that return
> `PlayerGameLog` through `_log_from_row`, and they should be built on a typed helper.

## Goal

Every row-to-record helper in `nba_bot/storage/sqlite_store.py` converts each column with a
typed, explicit call that mypy strict checks, and `TeamSeasonStats` is built by keyword, with
no change to what any `Store` method returns.

## Scope

Design references: sections 2.2 (the storage package is the SQL boundary), 3.2 (column
types), 4.4 (the `Store` methods, unchanged).

Ownership (docs/standards/testing.md "Who writes what"):

- **Builder-owned:** `nba_bot/storage/sqlite_store.py`; unit tests in a new
  `tests/unit/test_sqlite_store_row_helpers.py`.
- **Validator-owned:** a new `tests/functional/test_cleanup_store_row_helpers_criteria.py`.
  No existing validator file needs a change; if one fails, the validator reports it and the
  ticket comes back to the TPM.

1. Replace the `int(str(...))`, `float(str(...))` and untyped-dict conversions in
   `_game_from_row`, `_log_from_row`, `_projection_from_row`, `_post_from_row` and
   `_result_from_row` (and the `_opt_int` helper) with typed conversions that mypy strict
   checks per column, for example `sqlite3.Row` or a typed tuple plus one explicit
   conversion per field, or a `typing.cast` per column. The builder's choice, as long as
   criteria 2 to 4 hold.
2. `_log_from_row` builds `PlayerGameLog` with one keyword argument per field, each converted
   explicitly; remove the `# type: ignore[arg-type]`.
3. `team_stats_as_of` builds each `TeamSeasonStats` by keyword (or from a shared column
   tuple, as `_LOG_FIELDS` does), never `TeamSeasonStats(*r)`.
4. No SQL text, no schema, no `Store` signature and no returned value changes.

## Out of scope

- Any new `Store` method or migration (ticket 03).
- What a read raises when a stored column holds a value of the wrong type (only possible
  through raw SQL). Design 4.4 does not say, and wrapping a non-sqlite exception in
  `StoreError` is the architect's open call in warnings row data-providers/01. No criterion
  checks it; the builder adds no new runtime type check that raises.
- `PRAGMA foreign_keys` (warnings row core/08, architect's call), `BEGIN IMMEDIATE`
  (row data-providers/01), non-sqlite input errors (row data-providers/01).
- Any file outside `nba_bot/storage/sqlite_store.py` and the two test files named above.

## Acceptance criteria

1. Given the existing test suite, when `pytest` runs on this branch, then every test that
   passed on `feature/projection-data` before this ticket still passes (the six known
   zoneinfo/tzdata failures under Python 3.13 are judged by `ci` on Python 3.12, where they
   pass).
2. Given `nba_bot/storage/sqlite_store.py`, when its comments are read with `tokenize`,
   then no comment contains `type: ignore`.
3. Given `nba_bot/storage/sqlite_store.py`, when it is parsed with `ast`, then no call to
   `int` or `float` has a call to `str` as its argument.
4. Given `nba_bot/storage/sqlite_store.py`, when it is parsed with `ast`, then every call to
   `TeamSeasonStats` passes only keyword arguments (no positional and no starred argument).
5. Given a store holding two `team_stats` rows for one team whose eight `TeamSeasonStats`
   fields all have distinct values (for example `games_played=11`, `pace=101.5`,
   `def_rating=112.25`, `opp_pts_per100=113.5`, `opp_reb_per100=44.75`,
   `opp_ast_per100=25.5`), when `team_stats_as_of(season, day)` runs, then the returned
   record equals the saved `TeamSeasonStats` exactly, field by field, with `games_played`
   of type `int` and the five rate fields of type `float`.
6. Given a `PlayerGameLog` whose 24 fields all have distinct values (`is_home=True`,
   `minutes=31.0`, `plus_minus=-7`), when it is saved with `upsert_player_game_logs` and read
   back with `get_game_log` and `player_logs_before`, then each returns a record equal to the
   saved one, with `game_date` a `date`, `is_home` a `bool`, `minutes` a `float` and every
   stat field an `int`.
7. Given a saved projection, a saved result with `did_play=True`, a saved result with
   `did_play=False` (all actuals and errors `None`), a claimed post with every optional field
   `None` and a sent post with every optional field set, when each is read back
   (`get_projection`, `season_results` or `projections_missing_results`, `get_post`), then
   each equals what was saved, including `None` where `None` was saved and exact types
   (`int` ids, `float` stats, aware `datetime`s, `date` for `eval_date`).
8. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
   `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

None.

## Files likely touched

- `nba_bot/storage/sqlite_store.py`
- Builder: `tests/unit/test_sqlite_store_row_helpers.py` (new)
- Validator: `tests/functional/test_cleanup_store_row_helpers_criteria.py` (new)

## Blast radius

Every `Store` read goes through these helpers: a wrong conversion silently changes values
that the projection, the eval and the at-most-once post logic read back (for example a
`claimed` post read with the wrong `run_id` would be abandoned or sent by the wrong run).
Criteria 5 to 7 pin exact round trips for every record type.

## Effort

Small (about 60 changed lines of code).
