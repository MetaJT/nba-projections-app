# 03: Make the posts, results and store-error tests able to fail

**Feature:** test-cleanup
**Status:** merged (PR #32)

> **Cleanup ticket** for docs/standards/testing.md "Every test must be able to fail"
> (approved by Jordan 2026-12-02), cut from these docs/factory/warnings.md rows, which are
> removed from that file now: core/09 posts tests (redundant `or`, index check not exact,
> delete-method check), core/10 results tests (non-final game test built with `FINAL`,
> "no new migration" test), data-providers/01 criterion 21 check that cannot fail, and
> data-providers/01 criterion 9, 12 and 13 test leftovers.

## Goal

Every test named below checks exactly what its name says and is shown to fail when the
behavior it checks is broken.

## Scope

Test files only. No file under `nba_bot/`, `config/`, `.github/` or `docs/` changes.

Ownership (docs/standards/testing.md "Who writes what"): **every file in this ticket is
validator-owned** (tests/functional):
`tests/functional/test_store_posts_criteria.py`,
`tests/functional/test_store_results_queries_criteria.py`,
`tests/functional/test_cleanup_store_errors_criteria.py`. **No builder-owned (tests/unit)
file changes.** The builder writes no code for this ticket; see the README note on
validator-only tickets for how the line runs it.

Fail check: for every criterion below that rewrites a test, the validator makes the
temporary break named in the criterion, runs the test and sees it fail, restores the code,
and reports the failing output in its report. The break is never committed. If a rewritten
test fails against the unchanged product code, the validator stops and reports it; the
product fix is not part of this ticket, and it goes back to the TPM.

1. **`test_store_posts_criteria.py`.**
   - `test_criterion_1_posts_table_columns_and_pk`: one exact comparison of
     `(name, type, notnull, pk)` for every column with `POST_COLUMNS`; no `or`.
   - `test_criterion_1_index_on_run_id_status`: assert that the column lists of the
     non-automatic indexes on `posts` (names not starting `sqlite_autoindex_`) are exactly
     `[["run_id", "status"]]`, as core/09 criterion 1 says ("an index exists on exactly
     `(run_id, status)`").
   - `test_post_row_is_never_deleted_no_delete_method`: replace with a test named for what
     it checks, which asserts that (a) no public member of `Store` or `SqliteStore` has a
     name containing `delete`, `remove`, `drop`, `purge` or `clear`, and (b) the source of
     `nba_bot/storage/sqlite_store.py` and `nba_bot/storage/migrations.py` contains no SQL
     matching `DELETE\s+FROM\s+posts\b` or `DROP\s+TABLE\s+(IF\s+EXISTS\s+)?posts\b`
     (case-insensitive).
2. **`test_store_results_queries_criteria.py`.**
   - `test_criterion_8_game_not_final_but_result_present_still_returned`: build the game
     with `status=GameStatus.SCHEDULED`, so the test does what its name and comment say.
   - `test_criterion_13_no_new_migration_for_this_ticket`: delete it. Its table check
     repeats `test_criterion_12_ten_tables_and_user_version`, core/10 criterion 13 is the CI
     gates, and "no new migration in ticket core/10" is a fact about a merged commit that a
     test on later code cannot check.
3. **`test_cleanup_store_errors_criteria.py`.**
   - `test_criterion_21_unit_tests_have_no_vacuous_asserts_or_raw_sqlite_expectations`:
     compare `line.strip()` to `assert store is not None`, so indented lines are found; and
     replace the 400-character guess with an `ast` walk: for each `with` statement in a
     `tests/unit/test_sqlite_store_*.py` file whose context expression is a
     `pytest.raises(sqlite3.<name>)` call, assert that no call in its body is an attribute
     call whose attribute name is a public method of the `Store` protocol.
   - `test_criterion_9_batch_not_null_is_store_error_and_atomic`: remove the unused
     `bad_call` and `key` parameters from the signature and the parametrize table.
   - `test_criterion_12_every_public_method_wraps_sqlite_errors`: fix the `except TypeError` comment
     so it no longer points to a signature check that does not exist.
   - The `seeded` fixture used by criterion 13: also store one `projection_results` row
     (a `save_result` for a stored projection), so the criterion-13 tests start from "one
     known row in each table" as data-providers/01 criterion 13 says, and
     `test_criterion_13_naive_datetime_rejected_nothing_written`'s row-count check covers
     `projection_results`.

## Out of scope

- Any product code, including the `BEGIN IMMEDIATE` and `TypeError`/`AttributeError` rows
  from data-providers/01, which stay in warnings.md.
- warnings row core/10 on criterion 11 `eval`-ing the design's code block (brittleness, not
  a test that cannot fail).
- Builder-owned unit tests.

## Acceptance criteria

1. Given `test_criterion_1_posts_table_columns_and_pk`, when it is read, then its column
   assertion has no `or`; and when the `NOT NULL` flag of one `posts` column in migration 5
   is temporarily removed, then the test fails.
2. Given `test_criterion_1_index_on_run_id_status`, when a second index on
   `posts(claimed_at)` is temporarily added to migration 5, then the test fails; and when
   the `(run_id, status)` index is temporarily changed to `(run_id)`, then the test fails.
3. Given the replacement for `test_post_row_is_never_deleted_no_delete_method`, when a
   method `remove_post(self, post_key: str) -> None` is temporarily added to `SqliteStore`,
   then the test fails; and when a string `"DELETE FROM posts WHERE post_key = ?"` is
   temporarily added to `nba_bot/storage/sqlite_store.py`, then the test fails.
4. Given `test_criterion_8_game_not_final_but_result_present_still_returned`, when it is
   read, then the game it builds has `status=GameStatus.SCHEDULED`; and when
   `season_results` is temporarily changed to return only results of `FINAL` games, then the
   test fails.
5. Given `tests/functional/test_store_results_queries_criteria.py`, when it is searched,
   then `test_criterion_13_no_new_migration_for_this_ticket` does not exist and
   `test_criterion_12_ten_tables_and_user_version` still does.
6. Given `test_criterion_21_unit_tests_have_no_vacuous_asserts_or_raw_sqlite_expectations`,
   when an indented line `    assert store is not None` is temporarily added inside a test
   function in `tests/unit/test_sqlite_store_posts.py`, then the test fails; and when a block
   `with pytest.raises(sqlite3.IntegrityError):` whose body calls `store.upsert_teams([...])`
   is temporarily added to a test in `tests/unit/test_sqlite_store_reference.py`, then the
   test fails; and on the unchanged unit files it passes.
7. Given `test_criterion_9_batch_not_null_is_store_error_and_atomic`, when its signature
   and parametrize ids are read, then neither contains `bad_call` or `key`, and the number
   of parametrized cases is the same as on `main`.
8. Given `tests/functional/test_cleanup_store_errors_criteria.py`, when it is searched, then
   the text `signature check below` does not appear.
9. Given the `seeded` fixture, when `test_criterion_13_naive_datetime_rejected_nothing_written`
   starts, then `projection_results` has exactly one row (the result of the first seeded
   projection, so the naive case for the second projection is not a duplicate); and when
   `SqliteStore.save_result` is temporarily changed so that it inserts and commits a
   `projection_results` row for the given result and only then raises
   `ValueError("evaluated_at ...")`, then the `save_result` case of that test fails.
10. Given the diff of this ticket's pull request, when the changed files are listed, then
    every changed file is one of the three test files named in Scope.
11. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

02 (order only; no file overlap).

## Files likely touched

- Validator: `tests/functional/test_store_posts_criteria.py`,
  `tests/functional/test_store_results_queries_criteria.py`,
  `tests/functional/test_cleanup_store_errors_criteria.py`

## Blast radius

Test-only. The stricter index check fails CI if a later feature adds a second index on
`posts`; that later ticket must then update this test, which is intended (the index set is
part of the design). The `ast` check could flag a legitimate unit test that calls `sqlite3`
directly through a variable that happens to share a `Store` method name; the validator
checks the current unit files pass (criterion 6).

## Effort

Small (test-only; about 100 changed test lines, no product code).
