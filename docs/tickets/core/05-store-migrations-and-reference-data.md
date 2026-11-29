# 05: Store migrations, SqliteStore, and reference data (teams, players, fetch_log)

**Feature:** core
**Status:** merged (PR #10, after 2 rounds)

## Goal

Stand up the SQLite store: ordered migrations tracked with `PRAGMA user_version`, the
`Store` protocol, and `SqliteStore` with the teams, players, and fetch-log methods.

## Scope

Design references: section 3.1 (timestamps as UTC ISO 8601 strings, NBA dates as
`YYYY-MM-DD`, `PRAGMA user_version`, ordered migrations applied on open), section 3.2
(tables `teams`, `players`, `fetch_log`), section 4.4 (`Store`, `SqliteStore`), section 2.2
(only the storage package contains SQL; everything else uses the `Store` protocol).

- `nba_bot/storage/__init__.py`.
- `nba_bot/storage/migrations.py`: an ordered list of migrations and a function that
  applies, in order, every migration whose index is above the database's
  `PRAGMA user_version`, then sets `user_version` to the number of migrations. Migration 1
  creates `teams`, `players`, and `fetch_log` exactly as section 3.2 (columns, types,
  `NOT NULL`, primary keys). Later store tickets append their own migrations; existing
  migrations are never edited.
- `nba_bot/storage/base.py`: the `Store` protocol with these methods only, signatures as
  in section 4.4: `upsert_teams`, `get_team`, `upsert_players`, `get_player`,
  `last_fetched`, `mark_fetched`. Later tickets add the remaining methods.
- `nba_bot/storage/sqlite_store.py`: `SqliteStore(path)` (a file path or `":memory:"`;
  runs migrations on open), `close()`, and the six methods above.
  - `upsert_*` insert new rows and update existing rows by primary key.
  - `upsert_players` writes `at` to `updated_at`.
  - Datetimes are written as `at.astimezone(UTC).isoformat()` (for example
    `2026-11-28T00:30:00+00:00`) and read back as timezone-aware UTC datetimes.
- Unit tests on `":memory:"` and on a temporary file.

## Out of scope

- The other tables in section 3.2 and the other `Store` methods (tickets 06 and later).
- Creating the parent directory of `db_path`, `state/` handling, and the `bot-data`
  branch (feature 5).
- Any SQL or `sqlite3` import outside `nba_bot/storage/`.
- Connection pooling, threading, or `PRAGMA` settings the design does not name.

## Acceptance criteria

1. Given `SqliteStore(":memory:")`, when `sqlite_master` is read, then tables `teams`,
   `players`, and `fetch_log` exist, and `PRAGMA table_info` for each lists exactly the
   columns of section 3.2 with the listed types, `NOT NULL` flags, and primary keys
   (`teams.team_id`, `players.player_id`, `fetch_log.resource`).
2. Given `SqliteStore(":memory:")`, when `PRAGMA user_version` is read, then it equals
   `len(MIGRATIONS)` (the migration list in `migrations.py`), which is 1 after this ticket.
   The test compares against `len(MIGRATIONS)`, not a literal, so it keeps passing when
   later tickets append migrations.
3. Given a temporary database file that `SqliteStore` created, closed, and that holds one
   team, when a new `SqliteStore` opens the same file, then `user_version` is unchanged, no
   migration runs again (no error from re-creating a table), and `get_team` returns the
   stored team.
4. Given a temporary database file with `user_version` 0 and no tables, when `SqliteStore`
   opens it, then every migration is applied in order, the three tables of criterion 1
   exist, and `user_version` becomes `len(MIGRATIONS)`.
5. Given `upsert_teams([Team(1610612743, "DEN", "Denver Nuggets")])`, when
   `get_team(1610612743)` is called, then it returns an equal `Team`; and `get_team(1)`
   returns `None`.
6. Given a stored team, when `upsert_teams` is called with the same `team_id` and a new
   `name`, then `get_team` returns the new name and `teams` still holds one row for that id.
7. Given `upsert_players([PlayerInfo(203999, "Nikola Jokić", 1610612743), PlayerInfo(1, "Free Agent", None)], at)`
   with `at = datetime(2026, 11, 28, 0, 30, tzinfo=UTC)`, when `get_player` is called for
   each id, then it returns an equal `PlayerInfo` (diacritics intact, `team_id` `None` for
   the second); `get_player(2)` returns `None`; and the stored `updated_at` text is
   `2026-11-28T00:30:00+00:00`.
8. Given a stored player, when `upsert_players` is called with the same `player_id`, a new
   `team_id`, and a later `at`, then `get_player` returns the new `team_id`, the stored
   `updated_at` is the later time, and `players` still holds one row for that id.
9. Given an empty store, when `last_fetched("schedule:2026-27")` is called, then it returns
   `None`.
10. Given `mark_fetched("schedule:2026-27", datetime(2026, 11, 28, 14, 0, tzinfo=UTC))`, when
    `last_fetched("schedule:2026-27")` is called, then it returns that datetime with
    `utcoffset() == timedelta(0)`; and after a second `mark_fetched` with a later time,
    `last_fetched` returns the later time.
11. Given `mark_fetched` called with `datetime(2026, 11, 28, 9, 0, tzinfo=ZoneInfo("America/New_York"))`,
    when the stored `fetch_log.fetched_at` text is read, then it is
    `2026-11-28T14:00:00+00:00`.
12. Given `SqliteStore(":memory:")`, when it is assigned to a variable typed `Store` and the
    test module is checked with `mypy` strict, then mypy reports no errors; and `Store`
    declares the six methods named in Scope with the parameter names and annotations of
    section 4.4 (checked with `inspect.signature`).
13. Given every `.py` file under `nba_bot/` outside `nba_bot/storage/`, when searched for
    `import sqlite3` and `from sqlite3`, then there are no matches.
14. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

03 (domain types `Team`, `PlayerInfo`).

## Files likely touched

- `nba_bot/storage/__init__.py`
- `nba_bot/storage/migrations.py`
- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_sqlite_store_reference.py`, `tests/unit/test_migrations.py`

## Blast radius

Every job reads and writes through this store, and the database file persists between
runs on `bot-data` from feature 5 on. A migration runner that reapplies or skips migrations
would corrupt or fail on the persisted file. A timestamp written in local time or without
an offset breaks freshness checks (`last_fetched` drives the 24-hour ingest guard) and every
time comparison in later tickets. A non-upsert insert would fail the daily refresh.

## Effort

Small to medium (about 200 lines of non-test code).
