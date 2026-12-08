# 03: Migration 6, position types, `previous_seasons`, store additions, and the `Store` test rewrite

**Feature:** projection-data
**Status:** merged

> Also closes these docs/factory/warnings.md rows, removed from that file now, because the
> design assigns their fix to this ticket (4.4 "Store additions", 7.1 last row): core/10
> criterion 11 `eval`s the design's `Store` block; core/07 exact counts of the public `Store`
> members.

## Goal

The store can hold one position per player and read game logs league-wide, by team and by
game, and no test reads the design document to check the `Store` protocol.

## Scope

Design references: sections 3.1, 3.2 (`player_game_logs` index, `player_positions`,
`fetch_log` resource names), 4.1 "Additions" (`PositionGroup`, `PlayerPosition` only;
`KeyTeammate` is feature 7), 4.2 (`previous_seasons`), 4.4 ("Errors, datetimes and
transactions", "Store additions": the feature 4 block only, and its behaviour list), 6.1, 7.1
(the last risk row).

Ownership:

- **Builder-owned:** the product files below; new unit tests
  `tests/unit/test_sqlite_store_positions.py`; additions to `tests/unit/test_seasons.py` and
  `tests/unit/test_domain.py`; and these edits to existing builder tests:
  `tests/unit/test_sqlite_store_results_queries.py` (the literal 29-method table gains the
  five new methods, `len(expected) == 29` and `set(declared) == set(expected)` become a
  subset check of the table against the declared methods, and the exact ten-table set
  becomes "the ten tables plus `player_positions` are present").
- **Validator-owned:** a new `tests/functional/test_store_positions_criteria.py`, plus these
  edits to existing validator tests, which the builder's change turns red:
  - `tests/functional/test_store_results_queries_criteria.py`: criterion 11 no longer reads
    docs/design/nba-projection-bot.md. `_design_store_methods` and its regex, comment
    stripping and `eval` are removed and replaced by a literal name-to-signature table in the
    test (a comment cites design 4.4 and its "Store additions" block) with all 34 methods:
    the 29 built ones and the five below. The check becomes: every name in the table is a
    public method of `Store`, and each one's parameter names and annotations equal the
    table's. No exact count of `Store` members remains. Criterion 12's exact `TEN_TABLES`
    set becomes a subset check, plus `player_positions` present.
  - `tests/functional/test_store_games_logs_criteria.py`
    `test_criterion_1_memory_store_has_tables_and_indexes`: the exact index set becomes a
    subset check (the three indexes it names must be present).
  - `tests/e2e/test_core_feature.py` `test_migrations_run_from_empty_and_reopen_is_idempotent`:
    the literal `5` becomes `len(MIGRATIONS)`.
  - `tests/functional/test_cleanup_store_errors_criteria.py`
    `test_criterion_12_every_public_method_wraps_sqlite_errors`: its `calls` table (one
    call per method on a store whose connection was closed) gains one entry for each of the
    five new methods. Its check that every public `Store` method has an entry
    (`protocol <= set(calls) | {"close"}`) stays as it is: that test is meant to fail when
    a method is left out, so it is not turned into a subset check of a fixed list. (Added
    after the builder's pull request #41 found it red; the ticket first missed it.)
  The builder does not edit these files; `ci` on the pull request is judged after the
  validator's push.

Product changes (all additive; migrations 1 to 5 are not edited):

1. **`nba_bot/storage/migrations.py`:** append migration 6: table `player_positions`
   (`player_id INTEGER PRIMARY KEY`, `position_raw TEXT NOT NULL`, `groups TEXT NOT NULL`,
   `season TEXT NOT NULL`, `updated_at TEXT NOT NULL`) and index
   `idx_player_game_logs_season_date ON player_game_logs (season, game_date)`.
2. **`nba_bot/domain.py`:** append `PositionGroup(StrEnum)` (`GUARD = "G"`, `FORWARD = "F"`,
   `CENTER = "C"`) and frozen `PlayerPosition(player_id: int, position_raw: str,
   groups: tuple[PositionGroup, ...], season: str)`. No existing type changes.
3. **`nba_bot/seasons.py`:** `previous_seasons(season: str, count: int) -> list[str]`, newest
   first, per design 4.2 and R24: a season string is well formed only if it matches
   `^\d{4}-\d{2}$` and its second part equals `(first + 1) % 100` written with two digits;
   any other string raises `ValueError` naming the string. A negative `count` raises
   `ValueError`; `0` returns `[]`. Both checks run before anything is computed.
4. **`nba_bot/storage/base.py`:** add the five feature 4 methods of design 4.4 "Store
   additions" to `Store`, with the exact signatures shown there:
   `upsert_player_positions(positions, at) -> None`,
   `player_positions() -> dict[int, PlayerPosition]`,
   `league_logs_before(season, before) -> list[PlayerGameLog]`,
   `team_logs_before(team_id, season, before) -> list[PlayerGameLog]`,
   `game_logs(game_id) -> list[PlayerGameLog]`.
5. **`nba_bot/storage/sqlite_store.py`:** implement them on `SqliteStore` per the behaviour
   list in 4.4, under `_store_errors` like every other method, with `at` going through
   `_to_text`. `upsert_player_positions` writes `groups` as the group values joined with
   `,`, inserts a new player, replaces a stored row only when the new `season` is the same as
   or newer than the stored one (text comparison), and does all rows of one call in one
   transaction.

## Out of scope

- Feature 7's `Store` additions (`save_key_teammates` and the rest) and `KeyTeammate`.
- Any provider, job or CLI change (tickets 04 to 07).
- A `close()` method on `Store` (warnings row data-providers/07; architect's call).
- Editing docs/design/nba-projection-bot.md.

## Acceptance criteria

Schema:

1. Given a new `SqliteStore(":memory:")`, when `sqlite_master` and `PRAGMA table_info` are
   read, then a `player_positions` table exists whose columns, in order, are exactly
   `player_id INTEGER` (primary key), `position_raw TEXT NOT NULL`, `groups TEXT NOT NULL`,
   `season TEXT NOT NULL`, `updated_at TEXT NOT NULL`; an index named
   `idx_player_game_logs_season_date` exists on `player_game_logs` with columns exactly
   `(season, game_date)`; `PRAGMA user_version` equals `len(MIGRATIONS)`; both objects are
   created by `MIGRATIONS[5]` (applying `MIGRATIONS[0:5]` alone creates neither); and
   `MIGRATIONS[0:5]` equal the five migration texts on `feature/projection-data` before this
   ticket.
2. Given a database file created by applying only `MIGRATIONS[0:5]` (with `user_version`
   5) and holding one team, one game and one game log, when `SqliteStore` opens it, then
   `user_version` becomes `len(MIGRATIONS)`, `player_positions` exists, and the team, game
   and log read back unchanged.

Domain and seasons:

3. Given `nba_bot.domain`, when `PositionGroup` and `PlayerPosition` are inspected, then
   `[g.value for g in PositionGroup] == ["G", "F", "C"]` with names `GUARD`, `FORWARD`,
   `CENTER`; `dataclasses.fields(PlayerPosition)` names are exactly `player_id`,
   `position_raw`, `groups`, `season` in that order, with `typing.get_type_hints` types
   `int`, `str`, `tuple[PositionGroup, ...]`, `str`; and assigning a field of an instance
   raises `dataclasses.FrozenInstanceError`.
4. Given `previous_seasons`, when called, then `("2026-27", 3)` returns exactly
   `["2025-26", "2024-25", "2023-24"]`; `("2026-27", 1)` returns `["2025-26"]`;
   `("2026-27", 0)` returns `[]`; and `("2000-01", 2)` returns `["1999-00", "1998-99"]`.
5. Given `previous_seasons`, when called with count 1 and each of `""`, `"2026"`,
   `"2026-2027"`, `"26-27"`, `"2026_27"`, `" 2026-27"`, `"abcd-ef"` and `"2026/27"`, then each
   raises `ValueError` whose message contains the string as passed (its `repr` or the text
   itself).
6. Given `previous_seasons`, when called with the well-shaped but invalid seasons
   `"2026-28"`, `"2026-26"` and `"1999-01"` and count 1, then each raises `ValueError`
   naming the string; and `("1999-00", 1)` returns `["1998-99"]` (the `% 100` rule accepts
   the century wrap).
7. Given `previous_seasons`, when called with `("2026-27", -1)`, then it raises
   `ValueError`; and when called with `("2026-28", 0)`, it raises `ValueError` (the season
   is checked even when the count is 0).

`upsert_player_positions` and `player_positions` (FixedClock-style aware `at` values):

8. Given an empty store, when `upsert_player_positions([PlayerPosition(203999, "C", (C,),
   "2026-27"), PlayerPosition(1628369, "F-G", (F, G), "2026-27")], at)` runs, then the raw
   `player_positions` rows hold `groups` `"C"` and `"F,G"`, `position_raw` `"C"` and
   `"F-G"`, `season` `"2026-27"`, and `updated_at` equal to `at` as UTC ISO text (for
   example `2026-12-07T15:00:00+00:00`); and `player_positions()` returns exactly
   `{203999: PlayerPosition(203999, "C", (PositionGroup.CENTER,), "2026-27"),
   1628369: PlayerPosition(1628369, "F-G", (PositionGroup.FORWARD, PositionGroup.GUARD),
   "2026-27")}`, with `groups` in stored order and each element a `PositionGroup`.
9. Given a stored row for player 1 with season `"2025-26"` and groups `(G,)`, when
   `upsert_player_positions` runs with player 1 at season `"2023-24"` and groups `(F,)`,
   then `player_positions()[1]` is still the `"2025-26"` `(G,)` row and its `updated_at` is
   unchanged; and when it runs with season `"2025-26"` and groups `(F,)`, then the row is
   replaced (`(F,)`, the new `updated_at`); and when it runs with season `"2026-27"` and
   groups `(C,)`, the row is replaced again.
10. Given one call whose positions are oldest first for the same player (`"2023-24"` then
   `"2026-27"`) and a second call in the opposite order on a fresh store, when each runs,
   then both stores end with the `"2026-27"` row for that player.
11. Given a call whose second position has `groups == ()`, when `upsert_player_positions`
   runs, then it raises `ValueError` and no row is written (the first position is not stored
   either); and given a naive `at`, then it raises `ValueError` naming `at` and no row is
   written.
12. Given a call with three positions where the third has `position_raw=None` (a NOT NULL
    failure), when `upsert_player_positions` runs, then it raises `StoreError` (not
    `sqlite3.IntegrityError`) whose `__cause__` is a `sqlite3.Error`, and
    `player_positions()` returns `{}` (one transaction per call).
13. Given an empty store, when `player_positions()` runs, then it returns `{}`.

League-wide reads (logs saved with `upsert_player_game_logs`, spanning two seasons, three
dates, two games on one date, two teams per game, and one log with `minutes == 0.0`):

14. Given those logs, when `league_logs_before("2026-27", date(2026, 11, 20))` runs, then it
    returns exactly the `"2026-27"` logs with `game_date < 2026-11-20` (none from
    `"2025-26"`, none dated 2026-11-20), ordered by `game_date`, then `game_id`, then
    `player_id`, ascending, including the `minutes == 0.0` log; and
    `league_logs_before("2026-27", date.max)` returns every `"2026-27"` log.
15. Given those logs, when `team_logs_before(team_id, "2026-27", date(2026, 11, 20))` runs,
    then it returns exactly that team's `"2026-27"` logs dated before 2026-11-20 (no
    opponent's logs), ordered by `game_date` descending, then `game_id` descending, then
    `player_id` ascending.
16. Given those logs, when `game_logs(game_id)` runs, then it returns exactly that game's
    logs, both teams, ordered by `team_id`, then `player_id`, ascending; and
    `game_logs("0029999999")` returns `[]`.
17. Given a closed `SqliteStore`, when any of the five new methods is called, then it raises
    `StoreError` whose `__cause__` is a `sqlite3.Error` (the `_store_errors` rule), not a raw
    `sqlite3` exception.
18. Given `tests/functional/test_cleanup_store_errors_criteria.py`
    `test_criterion_12_every_public_method_wraps_sqlite_errors`, when it runs on this branch,
    then its `calls` table has an entry for each of `upsert_player_positions`,
    `player_positions`, `league_logs_before`, `team_logs_before` and `game_logs`, each
    calling the method with arguments of the design 4.4 types (for example
    `upsert_player_positions([PlayerPosition(1, "C", (PositionGroup.CENTER,), "2026-27")],
    AT)`); each of the five raises `StoreError` whose `__cause__` is a `sqlite3.Error` and
    whose message starts with `<method name>: `; the test still asserts that every public
    method of `Store` except `close` is a key of `calls`; and the test passes. Fail checks
    the validator reports: with one of the five entries removed from `calls`, the test
    fails naming that method; and with `_store_errors` removed from one of the five methods
    in `sqlite_store.py`, the test fails for that method.

Protocol and tests:

19. Given `nba_bot.storage.base.Store`, when `inspect.signature` and `typing.get_type_hints`
    are read for the five new methods, then each parameter list and annotation equals design
    4.4 "Store additions" exactly (for example `league_logs_before(self, season: str,
    before: date) -> list[PlayerGameLog]`); `SqliteStore`'s signatures are the same; and
    `s: Store = SqliteStore(":memory:")` passes `mypy --strict`.
20. Given `tests/functional/test_store_results_queries_criteria.py` and
    `tests/unit/test_sqlite_store_results_queries.py`, when their source is read, then
    neither opens `docs/design/` nor calls `eval`, and each holds a literal table of all 34
    `Store` methods with their signatures; and given a temporary copy of `Store` with one
    parameter annotation changed (for example `before: str` in `league_logs_before`), the
    criterion 11 check fails (the validator shows this fail check in its report).
21. Given a scratch copy of the branch (never committed) in which `Store` and `SqliteStore`
    gain one more dummy method and `MIGRATIONS` gains a migration 7 that creates one dummy
    table with exactly two columns (for example `CREATE TABLE dummy_t (a INTEGER PRIMARY
    KEY, b TEXT)`; two, because the `_counts` helper in
    `tests/functional/test_cleanup_store_errors_criteria.py` sorts every table with
    `ORDER BY 1, 2` and fails on a one-column table, a known gap logged in
    docs/factory/warnings.md and not fixed by this ticket), when the full suite runs on
    that copy, then every test passes except
    `test_criterion_12_every_public_method_wraps_sqlite_errors`, which fails naming the
    dummy method (it is meant to: criterion 18 keeps it exact, so a new method must get an
    entry there); so no other test pins an exact count or set of `Store` members or
    tables, or a literal latest `user_version`. The validator reports this run. A test that
    checks an old version inside a migration-upgrade test (for example `[(4,)]` after
    applying four migrations) is unaffected and allowed.
22. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

01 (`sqlite_store.py` row helpers, which the three new log readers use).

## Files likely touched

- `nba_bot/storage/migrations.py`, `nba_bot/storage/base.py`, `nba_bot/storage/sqlite_store.py`
- `nba_bot/domain.py`, `nba_bot/seasons.py`
- Builder: `tests/unit/test_sqlite_store_positions.py` (new), `tests/unit/test_seasons.py`,
  `tests/unit/test_domain.py`, `tests/unit/test_sqlite_store_results_queries.py`
- Validator: `tests/functional/test_store_positions_criteria.py` (new),
  `tests/functional/test_store_results_queries_criteria.py`,
  `tests/functional/test_store_games_logs_criteria.py`, `tests/e2e/test_core_feature.py`,
  `tests/functional/test_cleanup_store_errors_criteria.py`

## Blast radius

Migration 6 runs on the live `bot-data` database the first time any command opens it after
this feature reaches `main`; a migration that fails leaves every scheduled run unable to open
the store (R15: `StoreError`, exit 1). A wrong season rule on `upsert_player_positions` lets a
past-season backfill overwrite current positions. A wrong sort order in the three readers
silently changes the full model's inputs in feature 5. The test rewrite touches five existing
test files across both owners.

## Effort

Medium (about 190 changed lines of code).
