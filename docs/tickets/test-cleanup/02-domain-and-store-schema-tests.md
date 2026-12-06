# 02: Make the domain and store schema tests able to fail

**Feature:** test-cleanup
**Status:** merged (PR #31)

> **Cleanup ticket** for docs/standards/testing.md "Every test must be able to fail"
> (approved by Jordan 2026-12-02), cut from these docs/factory/warnings.md rows, which are
> removed from that file now: core/03 sample-value helpers with dead type branches;
> core/06 substring annotation checks, index test that checks no index and weak migration-1
> test (with its core/07 repeat); core/08 dead `if False else []` branch and unused-import
> guard test (the data-providers/06 half of that row is ticket 05); core/08 relative-path
> glob and `pytest.raises(Exception)`.

## Goal

Every test named below checks exactly what its name says, with exact values and types, and
is shown to fail when the behavior it checks is broken.

## Scope

Test files only. No file under `nba_bot/`, `config/`, `.github/` or `docs/` changes.

Ownership (docs/standards/testing.md "Who writes what"):

- **Builder-owned (tests/unit):** `tests/unit/test_domain.py`,
  `tests/unit/test_sqlite_store_projections.py`. The builder changes these and opens the
  pull request.
- **Validator-owned (tests/functional):** `tests/functional/test_domain_clock_seasons_criteria.py`,
  `tests/functional/test_store_games_logs_criteria.py`,
  `tests/functional/test_store_window_team_stats_criteria.py`,
  `tests/functional/test_store_projections_criteria.py`. The validator changes these in its
  step on the same branch. The builder does not edit them.

Fail check: for every criterion below that rewrites a test, whoever owns the test makes the
temporary break named in the criterion, runs the test and sees it fail, then restores the
code, and reports the failing output in the pull request (builder) or the validator's report
(validator). The temporary break is never committed.

If a rewritten test fails against the unchanged product code, the owner stops and reports
it: the product fix is not part of this ticket, and it goes back to the TPM.

Builder (tests/unit):

1. `tests/unit/test_domain.py` `_make`: choose each value by the field's type object
   (`f.type is int`, `f.type == int | None`, and so on), not by comparing to strings, so
   that every field gets a value of its annotated type.
2. `tests/unit/test_sqlite_store_projections.py` `test_storage_does_not_import_projection`:
   find `nba_bot/storage` from the test file's location (as the validator's version does),
   not from the working directory, and assert at least one `.py` file was found.
3. Same file, `test_base_types`: `pytest.raises(dataclasses.FrozenInstanceError)` instead of
   `pytest.raises(Exception)`, and drop the `# noqa: B017`.

Validator (tests/functional):

4. `test_domain_clock_seasons_criteria.py` `_sample_value` and `_build`: dispatch on the
   field's type object, as in item 1.
5. `test_store_games_logs_criteria.py`:
   `test_criterion_10_store_protocol_declares_six_new_methods` compares
   `typing.get_type_hints(Store.<method>)` for each of the six methods to an exact dict of
   parameter and return types taken from design section 4.4, instead of substring checks on
   `str(...)`. `test_criterion_1_memory_store_has_tables_and_indexes` reads `sqlite_master`
   on the `:memory:` store and asserts both tables and the three indexes of criterion 1.
   `test_criterion_2_migration_1_text_is_not_edited` compares `MIGRATIONS[0]` to the exact
   migration-1 text as merged in ticket core/05 (a literal copy or its SHA-256, with a
   comment naming the commit it was taken from).
6. `test_store_window_team_stats_criteria.py`
   `test_criterion_17_store_declares_four_methods_with_design_signatures`: the same exact
   `get_type_hints` comparison for `games_tipping_between`, `team_played_on`,
   `save_team_stats` and `team_stats_as_of`, covering every parameter and the return type.
7. `test_store_projections_criteria.py`: in
   `test_criterion_3_migration_4_applies_on_version_3_db`, remove the
   `save_team_stats([...] if False else [], ...)` call (criterion 3's snapshot is covered by
   `test_criterion_3_team_snapshot_survives_migration_4`); delete
   `test_design_4_4_unused_team_import_guard`, and remove `Team` from the imports if nothing
   else uses it.

## Out of scope

- warnings row core/03 "no test checks the field types against design 4.1": it asks for a
  new check, not a fix to a test that cannot fail, and stays in warnings.md.
- warnings row core/07 `assert len(public) == 16` and the `16 + 4` count in
  `test_store_projections_criteria.py` (brittle counts, not tests that cannot fail).
- warnings row data-providers/01 on `test_design_4_4_failed_*` accepting `TypeError` and
  `AttributeError` (waits on the architect).
- Any product code.

## Acceptance criteria

1. Given `tests/unit/test_domain.py` `_make` and `tests/functional/test_domain_clock_seasons_criteria.py`
   `_build`, when each builds one instance of every class in its `EXPECTED_FIELDS`, then for
   every field the value's exact type matches the annotation (`type(v) is int` for `int`,
   `float` for `float`, `bool` for `bool`, `str` for `str`, `date` (not `datetime`) for
   `date`, `datetime` for `datetime`, the enum for an enum field, and the non-`None` member
   for `X | None`), and a test in each file asserts this.
2. Given the type-match tests of criterion 1, when the `int` branch of `_make` (builder) and
   of `_sample_value` (validator) is temporarily changed to return `"x"`, then that file's
   test fails.
3. Given `test_storage_does_not_import_projection`, when pytest is run with the working
   directory set to a temporary directory outside the repository (passing the test file by
   absolute path), then the test scans the files of `nba_bot/storage` and passes; and when,
   with that same working directory, the comment line `# nba_bot.projection` is temporarily
   added to `nba_bot/storage/base.py`, then the test fails (a comment, so the module still
   imports).
4. Given `tests/unit/test_sqlite_store_projections.py` `test_base_types`, when it is read,
   then it uses `pytest.raises(dataclasses.FrozenInstanceError)` (or
   `pytest.raises(FrozenInstanceError)`), and `pytest.raises(Exception)` and `noqa: B017`
   no longer appear in the file; and when `frozen=True` is temporarily removed from
   `StoredProjection`, then the test fails.
5. Given `test_criterion_10_store_protocol_declares_six_new_methods`, when it is read, then
   it has no `in str(` check and compares `get_type_hints` of each of `upsert_games`,
   `get_game`, `games_on`, `upsert_player_game_logs`, `player_logs_before` and
   `get_game_log` to an exact dict that includes `"return"`; and when the annotation of
   `player_logs_before`'s `before` in `nba_bot/storage/base.py` is temporarily changed from
   `date` to `datetime`, then the test fails.
6. Given `test_criterion_17_store_declares_four_methods_with_design_signatures`, when it is
   read, then it has no `in str(` check and compares `get_type_hints` of each of
   `games_tipping_between`, `team_played_on`, `save_team_stats` and `team_stats_as_of` to an
   exact dict that includes every parameter and `"return"`; and when the annotation of
   `save_team_stats`'s `as_of` is temporarily changed from `date` to `datetime`, then the
   test fails.
7. Given `test_criterion_1_memory_store_has_tables_and_indexes`, when it runs on a new
   `SqliteStore(":memory:")`, then it asserts that `games` and `player_game_logs` exist and
   that indexes exist on exactly `games(tipoff_utc)`, `games(game_date)` and
   `player_game_logs(player_id, game_date)`; and when the `games(game_date)` index is
   temporarily removed from migration 2, then the test fails.
8. Given `test_criterion_2_migration_1_text_is_not_edited`, when one character of
   `MIGRATIONS[0]` (for example inside a comment or a column type) is temporarily changed,
   then the test fails.
9. Given `tests/functional/test_store_projections_criteria.py`, when it is read, then it
   contains no `if False` and no `test_design_4_4_unused_team_import_guard`, and
   `test_criterion_3_migration_4_applies_on_version_3_db` still asserts `user_version`
   equals `len(MIGRATIONS)` and the migration-4 tables exist.
10. Given the diff of this ticket's pull request, when the changed files are listed, then
    every changed file is one of the six test files named in Scope.
11. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

01 (order only; no file overlap).

## Files likely touched

- Builder: `tests/unit/test_domain.py`, `tests/unit/test_sqlite_store_projections.py`
- Validator: `tests/functional/test_domain_clock_seasons_criteria.py`,
  `tests/functional/test_store_games_logs_criteria.py`,
  `tests/functional/test_store_window_team_stats_criteria.py`,
  `tests/functional/test_store_projections_criteria.py`

## Blast radius

Test-only. A wrong expected type dict would fail CI on a correct `Store`, so the dicts must
be copied from design 4.4 and checked against `nba_bot/storage/base.py` as it is today. The
migration-1 literal fails CI if anyone ever edits migration 1, which is the point (migrations
are append-only). Helper changes in item 1 and 4 change the values every domain test builds,
so a test that relied on all fields being `"x"` could now fail; the owner reports that rather
than weakening the helper.

## Effort

Small (test-only; about 120 changed test lines, no product code).
