# 01: Cleanup: `StoreError`, aware datetimes everywhere, guarded `ROLLBACK`, `OSError` from `ZoneInfo`

**Feature:** data-providers
**Status:** merged (PR #20)

> **Cleanup ticket** for design decisions R15 to R18 (section 7.5; Jordan signed off
> 2026-11-29), cut with these docs/factory/warnings.md rows, which are removed from that file
> now: core/05 "sqlite3 exceptions never leave the store", core/08 `save_projection`
> catch-all, core/05 `_to_text` naive datetimes, core/12 `config.py` `OSError`, core/12
> `_transaction` `ROLLBACK`, core/05 `MIGRATIONS` comment, core/07 ISO-text ordering
> comment, core/12 `test_config_errors_do_not_leak_env`, and core/03 "`assert store is not
> None` checks nothing". It merges before any ticket that builds a CLI subcommand (06, 07).

## Goal

Make every `Store` method raise only `StoreConflictError`, `StoreError` or a named
`ValueError`, reject naive datetimes on every store write and compare, keep the original
error when a transaction has already ended, and turn an `OSError` from `ZoneInfo` into a
`ConfigError`.

## Scope

Design references: section 4.4 ("Errors, datetimes and transactions", the `StoreError` and
`StoreConflictError` comments, method behaviour list), section 4.11 rule 1, section 7.5
R15 to R18.

1. **`nba_bot/storage/base.py`.** Add `class StoreError(Exception)`. `StoreConflictError`
   becomes a subclass of `StoreError`.
2. **`nba_bot/storage/sqlite_store.py`, errors (R15).** Every `sqlite3.Error` raised inside a
   `Store` method that is not one of the named conflicts leaves the method as
   `StoreError(f"<method name>: <sqlite message>")` chained `from exc`. This covers reads and
   writes, lock timeouts ("database is locked"), and constraint failures from bad input (NOT
   NULL, CHECK, a UNIQUE index that is not a named conflict). The named conflicts keep
   raising `StoreConflictError` and are detected only on their own key (a `SELECT` inside the
   transaction, or a UNIQUE failure on the named key only), never by catching every
   `sqlite3.IntegrityError`: duplicate projection (`save_projection`), duplicate result or
   unknown projection (`save_result`), missing or non-`claimed` post (`mark_sent`,
   `mark_failed`).
3. **`SqliteStore.__init__` (R15).** A failed connect or a failed migration raises
   `StoreError` chained `from` the sqlite3 exception, after rolling back and closing the
   connection as it does today.
4. **Aware datetimes (R16).** `_to_text` takes the argument or field name and calls
   `_require_aware` itself. Every datetime a method writes or compares is checked before any
   SQL runs, so a naive one raises `ValueError` naming the argument or field and nothing is
   written: `at` (`upsert_players`, `upsert_games`, `mark_fetched`, `save_team_stats`,
   `save_projection`, `mark_sent`, `mark_failed`), each game's `tipoff_utc` (`upsert_games`),
   `status.fetched_at` (`record_status`), `result.evaluated_at` (`save_result`),
   `post.claimed_at` (`claim_post`), `start_utc` and `end_utc` (`games_tipping_between`).
   `date` values are not affected.
5. **`_transaction` (R18).** Issue `ROLLBACK` only if `self._conn.in_transaction` is true, so
   the original exception is the one raised.
6. **`nba_bot/config.py` (R17).** `_zone` also catches any `OSError` from `ZoneInfo(...)` and
   raises the same `ConfigError` (`<path>: unknown time zone in <key>: <value>`) chained
   `from exc`.
7. **Comments (warnings rows).** A comment on `MIGRATIONS` in `nba_bot/storage/migrations.py`
   saying a migration must not contain its own `BEGIN` or `COMMIT`, because
   `apply_migrations` wraps each one in a transaction. A one-line comment on
   `games_tipping_between` saying the ISO-text comparison is correct only because every
   write goes through `_to_text` (UTC, `+00:00`).
8. **Existing tests (builder's part).** Update the builder-owned unit tests that expect a raw
   `sqlite3` exception from a `Store` method to expect `StoreError` (today:
   `tests/unit/test_sqlite_store_posts.py`, `test_sqlite_store_reference.py`,
   `test_sqlite_store_games_logs.py`, `test_sqlite_store_transactions.py`,
   `test_sqlite_store_window_team_stats.py`). In the same unit files, remove each
   `assert store is not None` after `store: Store = SqliteStore(...)` and leave a comment
   that mypy is the conformance check; remove `test_clock_protocol_importable`-style asserts
   in `tests/unit/test_clock.py` the same way. In `tests/unit/test_config.py`
   `test_config_errors_do_not_leak_env`, load each failure case from its own file and drop
   the trailing `assert text`.
9. **Existing tests (validator's part).** The validator updates its own functional tests that
   expect raw `sqlite3` exceptions (today: `tests/functional/test_store_reference_criteria.py`,
   `test_store_games_logs_criteria.py`, `test_store_window_team_stats_criteria.py`,
   `test_store_projections_criteria.py` lines 524 to 545, and
   `test_cleanup_config_and_transactions_criteria.py` criteria 16, 17 and 19), and the
   vacuous protocol assert in `tests/functional/test_domain_clock_seasons_criteria.py:260`.
   The builder does not edit validator-owned files; CI on the pull request is judged after
   the validator's step (CLAUDE.md step 3c).

## Out of scope

- Any caller of the store (`plan_pregame`, `send_claimed`, the CLI): the CLI's `StoreError`
  to exit 1 catch is ticket 07.
- `PRAGMA foreign_keys` (warnings row core/08 stays open for the architect).
- Typed row readers (`_game_from_row` and others, warnings row core/06) and keyword
  construction of `TeamSeasonStats` (row core/07); both stay in warnings.md.
- New `Store` methods, new migrations, or schema changes.
- A config file that is not valid UTF-8 (open architect question from core README).

## Acceptance criteria

Store error types (R15):

1. Given `nba_bot.storage.base`, when its classes are inspected, then `StoreError` is a
   subclass of `Exception` and not of `sqlite3.Error`, and `StoreConflictError` is a
   subclass of `StoreError`.
2. Given a `SqliteStore` on a file database with `PRAGMA busy_timeout = 0` on its connection
   and a second `sqlite3` connection to the same file holding a read lock (`BEGIN`, then a
   `SELECT` from `posts`), when `claim_post` is called with a fresh `CLAIMED` record, then it
   raises `StoreError` whose `__cause__` is a `sqlite3.OperationalError` and whose
   `str(err)` starts with `claim_post: `, the store's connection reports `in_transaction`
   `False`, and after the second connection ends its transaction `get_post` for that key
   returns `None`.
3. Given the setup of criterion 2 and, before the lock is taken, one `claimed` post of run
   `r1` and one of run `r0`, when each of `upsert_teams` (one team), `mark_sent`,
   `mark_failed` (on the `r1` post) and `abandon_stale_claims("r1")` is called, then each
   raises `StoreError` whose `__cause__` is a `sqlite3.OperationalError` and whose message
   starts with that method's name and `: `, and after the lock is released both posts are
   still `claimed` and no team was written.
4. Given a `SqliteStore` on a file database with `PRAGMA busy_timeout = 0` and a second
   connection holding an exclusive lock (`BEGIN EXCLUSIVE`), when `get_post` is called, then
   it raises `StoreError` whose `__cause__` is a `sqlite3.OperationalError` and whose message
   starts with `get_post: `.
5. Given a `PlayerStatus` with `source=None` (type-ignored), when `record_status` is called,
   then it raises `StoreError` (not `sqlite3.IntegrityError`) whose `__cause__` is a
   `sqlite3.IntegrityError` and whose message starts with `record_status: `, and no
   `player_status_snapshots` row exists.
6. Given a `Projection` whose `stats` is `StatLine(None, 1.0, 1.0)` (type-ignored), when
   `save_projection` is called, then it raises `StoreError` that is not a
   `StoreConflictError`, with `__cause__` a `sqlite3.IntegrityError`, and no `projections`
   row exists.
7. Given a stored projection, when `save_projection` is called again with the same
   `(game_id, player_id, model_name)`, then it raises `StoreConflictError` and
   `get_projection` returns the first row unchanged (R4 unchanged).
8. Given a stored projection with no result, when `save_result` is called with
   `did_play=None` (type-ignored), then it raises `StoreError` that is not a
   `StoreConflictError`, and no `projection_results` row exists; and given a result already
   saved for a projection, or a result for a `projection_id` that does not exist, when
   `save_result` is called, then it raises `StoreConflictError` and nothing is written
   (unchanged).
9. Given `upsert_teams([Team(1, "AAA", "A"), Team(2, None, "B")])` (second type-ignored), and
   separately `upsert_games` and `upsert_player_game_logs` with one valid row followed by
   one row that breaks a NOT NULL column, when each is called, then each raises `StoreError`
   whose `__cause__` is a `sqlite3.IntegrityError`, `in_transaction` is `False`, and neither
   row of that call is stored.
10. Given a path inside a directory that does not exist, when `SqliteStore(path)` is called,
    then it raises `StoreError` whose `__cause__` is a `sqlite3.Error`.
11. Given a file whose content is 4096 bytes of text that is not an SQLite database, when
    `SqliteStore(path)` is called, then it raises `StoreError` whose `__cause__` is a
    `sqlite3.DatabaseError`.
12. Given every failure case in criteria 2 to 11, when the raised exception is inspected,
    then it is never an instance of `sqlite3.Error`.

Aware datetimes (R16):

13. Given a naive `datetime(2026, 11, 28, 12, 0)`, when it is passed as each of the following
    and the call is made on a store holding one known row in each table, then each call
    raises `ValueError` whose message contains the name shown in brackets after that case,
    and every table's row count (and the post rows' status) is unchanged: `upsert_players(..., at)` [`at`], `upsert_games(..., at)` [`at`],
    `mark_fetched(..., at)` [`at`], `save_team_stats(..., at)` [`at`],
    `save_projection(..., at)` [`at`], `mark_sent(..., at)` [`at`], `mark_failed(..., at)`
    [`at`], `record_status` with naive `fetched_at` [`fetched_at`], `save_result` with naive
    `evaluated_at` [`evaluated_at`], `claim_post` with naive `claimed_at` [`claimed_at`],
    `games_tipping_between` with naive `start_utc` [`start_utc`] and with naive `end_utc`
    [`end_utc`].
14. Given `upsert_games([g1, g2], at)` where `g1` has an aware `tipoff_utc` and `g2` a naive
    one, when it is called, then it raises `ValueError` naming `tipoff_utc`, and neither
    `get_game(g1.game_id)` nor `get_game(g2.game_id)` returns a game.
15. Given an aware non-UTC `tipoff_utc` (`2026-11-28T19:30:00-05:00`), when the game is upserted
    and read back with `get_game`, then its `tipoff_utc` equals `2026-11-29T00:30:00+00:00`
    (unchanged behaviour).

Rollback (R18):

16. Given a `SqliteStore` and a body run inside `store._transaction()` that executes
    `ROLLBACK` on the store's connection and then raises `RuntimeError("original")`, when
    the context exits, then the `RuntimeError("original")` is the exception raised (not a
    `sqlite3.OperationalError`), and `in_transaction` is `False`.
17. Given a successful store write (for example `upsert_teams` with one team), when it
    returns, then a new `sqlite3` connection to the file sees the row (unchanged).

Config (R17):

18. Given a copy of `config/bot.toml` with `league_timezone = "America"`, and separately with
    `display_timezone = "US"`, when `load_config` runs, then each raises `ConfigError` whose
    `str(err)` contains `str(path)`, the key name and the bad value, and whose `__cause__`
    is an `OSError`.
19. Given the cases of ticket core/12 criteria 5 to 7 (`"America/Nowhere"`, `""`,
    `"../etc"`), when `load_config` runs, then each still raises `ConfigError` with the same
    cause type as before.

Comments and tests:

20. Given `nba_bot/storage/migrations.py`, when it is read, then a comment within the five
    lines above `MIGRATIONS` contains `BEGIN` and `COMMIT`, and no string in `MIGRATIONS`
    contains the SQL statement `BEGIN` or `COMMIT` (case-insensitive, as a whole word).
21. Given `tests/unit/`, when it is searched, then no file contains the line
    `assert store is not None`, and no unit test in this suite expects a raw
    `sqlite3.Error` subclass from a `Store` method (`pytest.raises(sqlite3.` appears only
    where a test calls `sqlite3` directly).

Gates:

22. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

None (first ticket of the feature; built on `feature/data-providers` as cut from `main`).

## Files likely touched

- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `nba_bot/storage/migrations.py` (comment only)
- `nba_bot/config.py`
- `tests/unit/test_sqlite_store_*.py`, `tests/unit/test_clock.py`, `tests/unit/test_config.py`
- Validator: the functional files named in scope item 9

## Blast radius

Every `Store` call. A wrapper that also catches `StoreConflictError` or `ValueError` would
turn named conflicts into `StoreError` and break R4 (`plan_pregame` relies on
`StoreConflictError`). A naive-datetime check placed after the first `INSERT` would leave
half-written calls. A `ROLLBACK` skipped while a transaction is still open would leave the
connection inside a transaction, and the next write would fail. A wrong `_zone` catch could
mask other config errors.

## Effort

Medium (about 120 lines of code, plus test updates).
