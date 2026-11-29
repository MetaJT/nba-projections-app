# 12: Cleanup: config failures as `ConfigError`, hidden webhook repr, no-players error, store COMMIT failure

**Feature:** core
**Status:** merged (PR #18)

> **Cleanup ticket** cut from docs/factory/warnings.md: the four core/04 rows on
> `nba_bot/config.py` and `config/bot.toml` (decided by the architect as R12, R13 and R14,
> design sections 4.10, 4.11 and 7.5; Jordan signed off 2026-11-29) and the core/09 row on
> `SqliteStore._transaction` (Jordan signed off on the reviewer's fix 2026-11-29). It must
> merge before the `feature/core` pull request into `main`, and so before feature 3 starts
> (design section 8, feature 2). The builder updates any existing test that pins the old
> behavior in the same pull request; the validator then writes the tests that check the
> criteria.

## Goal

Make `load_config` raise only `ConfigError` for a bad config file, keep the webhook URL
out of every repr and error message, reject a config with no tracked players, and make a
failed `COMMIT` in the store roll back instead of leaving the transaction open.

## Scope

Design references: section 4.11 rules 1 to 3 (decisions R12, R13, R14), section 4.10
(config errors, the webhook URL is never logged), section 3.3 (config file comments),
section 4.4 ("Writes from one call are one transaction").

1. **`nba_bot/config.py`, file and TOML failures (R12).** Any `OSError` raised while
   opening or reading `path` (missing file, a directory, no permission) and any
   `tomllib.TOMLDecodeError` are re-raised as `ConfigError` chained with `from exc`. The
   message starts with the path as given and names the cause, for example
   `config/bot.toml: cannot read file: [Errno 2] No such file or directory: ...` and
   `config/bot.toml: invalid TOML: ...`.
2. **`nba_bot/config.py`, time-zone failures (R12).** `zoneinfo.ZoneInfoNotFoundError` or
   `ValueError` from `ZoneInfo(...)` for `league_timezone` or `display_timezone` is
   re-raised as `ConfigError` chained with `from exc`, with a message that contains the
   path, the key that held the bad zone, and the bad value, for example
   `config/bot.toml: unknown time zone in league_timezone: 'America/Nowhere'`.
3. **`nba_bot/config.py`, webhook URL hidden (R13).** Declare
   `discord_webhook_url: str | None = field(repr=False)` on `BotConfig`. No `ConfigError`
   message includes the value of any environment variable.
4. **`nba_bot/config.py`, at least one player (R14).** A config with no `players` key
   raises `ConfigError("missing config key: players")`; `players = []` raises
   `ConfigError("config has no tracked players")`.
5. **`config/bot.toml` comments.** Restore the design 3.3 references: `(decision D6)` on the
   `display_timezone` comment, `(decision D9)` on the `season_type` comment, and
   `(decision D4)` on the `[posting]` comment. No value changes.
6. **`nba_bot/storage/sqlite_store.py`, `_transaction`.** Run `COMMIT` inside the `try`, so
   that if `COMMIT` raises, the helper issues `ROLLBACK` and re-raises the `COMMIT`
   exception unchanged. Exceptions from the body still roll back and re-raise as today.
7. **`nba_bot/storage/sqlite_store.py`, busy timeout.** Pass `timeout=5.0` explicitly to
   `sqlite3.connect` in `SqliteStore.__init__`, with a one-line comment saying a write
   waits up to 5 seconds for a lock before failing. This is Python's default, so behavior
   does not change; it only makes the wait visible.
8. Unit tests for each change, and updates to any existing test that relied on the old
   behavior (for example a test that expects `FileNotFoundError`, or one that loads a config
   with no players).

## Out of scope

- The CLI catch of `ConfigError` and exit code 2 (design 4.10, R12): built in feature 3
  with the first subcommand.
- Checking value types (design 4.11 rule 1: a wrong-typed value may raise another
  exception).
- A config file that is not valid UTF-8. `tomllib.load` raises `UnicodeDecodeError`, not
  `TOMLDecodeError`, and design 4.11 does not list it; it is left as is and raised to the
  architect in the README.
- Changing which exception type the store raises for a `COMMIT` failure. It stays
  `sqlite3.OperationalError`; whether sqlite3 errors map to another type is the open
  core/05 warnings row for the architect.
- What happens if `ROLLBACK` itself fails after a failed `COMMIT`.
- Rejecting naive datetimes in `_to_text` (warnings row core/05). Design 4.4 requires
  timezone-aware input only for `games_tipping_between`; extending it to every write is a
  design change for the architect.
- Changing the journal mode, adding retries, or any other store method.

## Acceptance criteria

`load_config` file and TOML failures (R12):

1. Given a path to a file that does not exist, when `load_config(path, {})` runs, then it
   raises `ConfigError`, `str(err)` contains `str(path)`, and `err.__cause__` is a
   `FileNotFoundError`.
2. Given a path to an existing directory, when `load_config(path, {})` runs, then it raises
   `ConfigError`, `str(err)` contains `str(path)`, and `err.__cause__` is an `OSError`.
3. Given a copy of `config/bot.toml` with its read permission removed (`chmod 000`; the
   test is skipped when run as root), when `load_config(path, {})` runs, then it raises
   `ConfigError`, `str(err)` contains `str(path)`, and `err.__cause__` is a
   `PermissionError`.
4. Given a file whose content is not valid TOML (for example `league_timezone = `), when
   `load_config(path, {})` runs, then it raises `ConfigError`, `str(err)` contains
   `str(path)`, and `err.__cause__` is a `tomllib.TOMLDecodeError`.

`load_config` time-zone failures (R12):

5. Given a copy of `config/bot.toml` with `league_timezone = "America/Nowhere"`, when
   `load_config` runs, then it raises `ConfigError` whose `str(err)` contains `str(path)`,
   `league_timezone`, and `America/Nowhere`, and `err.__cause__` is a
   `zoneinfo.ZoneInfoNotFoundError`.
6. Given a copy of `config/bot.toml` with `display_timezone = "America/Nowhere"` (and a
   valid `league_timezone`), when `load_config` runs, then it raises `ConfigError` whose
   `str(err)` contains `str(path)` and `display_timezone`, and `err.__cause__` is a
   `zoneinfo.ZoneInfoNotFoundError`.
7. Given a copy of `config/bot.toml` with `league_timezone = ""`, and separately with
   `display_timezone = "../etc"`, when `load_config` runs, then each raises `ConfigError`
   whose `str(err)` contains `str(path)` and the key name, and whose `err.__cause__` is a
   `ValueError`.

Webhook URL hidden (R13):

8. Given `env = {"DISCORD_WEBHOOK_URL": "https://example.invalid/hook/SENTINEL-xyz"}`
   and the committed `config/bot.toml`, when `load_config` returns `config`, then neither
   `repr(config)` nor `str(config)` contains `SENTINEL-xyz` or the text
   `discord_webhook_url`, and `config.discord_webhook_url` equals the sentinel URL. The
   test may use any clearly fake sentinel string, but never one that matches
   `discord(app)?.com/api/webhooks/<id>/<token>`, because the repo-wide scan in
   `tests/functional/test_config_loader_criteria.py` (ticket 04 criterion 14) fails on it.
9. Given `env` with all four variables (`DISCORD_WEBHOOK_URL`, `BOT_DB_PATH`,
   `BOT_CONFIG_PATH`, `BOT_STATE_BRANCH`) set to distinct sentinel strings, when
   `load_config` is called once for each failure case in criteria 1, 4, 5, 13 and 14 and
   for a missing `[model]` table, weights summing to 0.9, and `window_min_minutes = 75`
   with `window_max_minutes = 45`, then each raises `ConfigError` and no `str(err)`
   contains any of the sentinels.
10. Given `BotConfig`, when `dataclasses.fields(BotConfig)` is inspected, then the
    `discord_webhook_url` field has `repr` equal to `False` and every other field has
    `repr` equal to `True`.

Other `ConfigError` rules still hold:

11. Given a missing key (for example no `[model]` table), when `load_config` runs, then it
    raises `ConfigError` with `err.__cause__` equal to `None` and the message
    `missing config key: model` (unchanged from ticket 04).
12. Given the committed `config/bot.toml` and `env = {}`, when `load_config` runs, then it
    returns the same `BotConfig` field values as before this ticket (six players in file
    order, both zones `America/New_York`, window 45 and 75 minutes, `db_path`
    `state/nba_bot.sqlite3`, `state_branch` `bot-data`, `discord_webhook_url` `None`).

No tracked players (R14):

13. Given a copy of `config/bot.toml` with every `[[players]]` table removed, when
    `load_config` runs, then it raises `ConfigError` and `str(err)` equals
    `missing config key: players`.
14. Given a copy of `config/bot.toml` with every `[[players]]` table removed and
    `players = []` added at the top level, when `load_config` runs, then it raises
    `ConfigError` and `str(err)` equals `config has no tracked players`.

`config/bot.toml` comments:

15. Given `config/bot.toml`, when it is read as text, then the `display_timezone` line
    contains `(decision D6)`, the `season_type` line contains `(decision D9)`, and the
    `[posting]` line contains `(decision D4)`; and `tomllib.load` of the file returns the
    same dictionary as the file at the commit before this ticket.

Store transactions:

16. Given a `SqliteStore` on a file database (with its busy timeout lowered, for example
    `PRAGMA busy_timeout = 0` on its connection, so the test is fast) and a second
    `sqlite3` connection to the same file holding a read lock (`BEGIN`, then a `SELECT`
    from `posts`), when `claim_post` is called with a fresh `CLAIMED` record, then it raises
    `sqlite3.OperationalError`, the store's connection reports `in_transaction` `False`,
    and the store's own `get_post` for that key returns `None`.
17. Given the setup of criterion 16, when `upsert_teams` is called with one team, then it
    raises `sqlite3.OperationalError`, the store's connection reports `in_transaction`
    `False`, and the store's own `get_team` for that id returns `None`.
18. Given the failed `claim_post` of criterion 16, when the second connection ends its
    read transaction and the same `claim_post` is called again on the same store, then it
    returns `True`, and a new `sqlite3` connection to the file sees the `posts` row.
19. Given a store method whose body raises inside `_transaction` (for example `upsert_teams`
    with `Team(1, "AAA", "A")` and `Team(2, None, "B")`, where the second breaks the NOT
    NULL `abbr` column), when it is called, then the original `sqlite3.IntegrityError` is
    raised, `in_transaction` is `False`, and `get_team(1)` returns `None` (unchanged
    behavior).
20. Given a new `SqliteStore` on a file database, when `PRAGMA busy_timeout` is read on its
    connection, then it returns `5000`.

Gates:

21. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

04 and 09 (both merged): 04 built `config.py` and `config/bot.toml`; 09 is the last ticket
that changed `_transaction`'s callers. 10 and 11 are merged too, so this ticket goes last
and is built on the current `feature/core`.

## Files likely touched

- `nba_bot/config.py`
- `config/bot.toml`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_config.py`
- a new `tests/unit/test_sqlite_store_transactions.py` (or the existing store unit tests)
- `tests/functional/test_config_loader_criteria.py` only if a test there pins the old
  behavior (the builder says so in the pull request; the validator owns that file)

## Blast radius

`load_config` is the entry point of every job from feature 3 on: a wrap that catches too
much (for example `ValueError` around the whole function, which also catches
`TOMLDecodeError` and type errors) would change messages, and one that catches too little
gives the CLI a traceback and exit 1 instead of exit 2. `field(repr=False)` must keep the
field's position and default-free signature, or every `BotConfig(...)` call breaks. A
wrong `_transaction` change touches every store write: a `ROLLBACK` after a successful
`COMMIT` raises "no transaction is active", and a swallowed exception would report a
claim as written when it is not, which breaks the never-twice rule (design 2.4). A
`timeout` other than 5.0 would change how long the jobs wait on a lock.

## Effort

Small (about 40 lines of code and 3 comment edits, plus tests).
