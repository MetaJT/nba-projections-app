# 05: Make the probe and ingest tests able to fail

**Feature:** test-cleanup
**Status:** merged (PR #34)

> **Cleanup ticket** for docs/standards/testing.md "Every test must be able to fail"
> (approved by Jordan 2026-12-02), cut from these docs/factory/warnings.md rows, which are
> removed from that file now: data-providers/06 `or True` in the probe save-dir test,
> data-providers/07 criterion 18 test that checks team stats only through `last_fetched`,
> data-providers/07 unit tests with a truthiness check and a test of a test helper, and the
> data-providers/06 half of the core/08 unused-import row (`test_copy_helper_unused`; the
> core/08 half is ticket 02).

## Goal

Every test named below checks exactly what its name says, with exact values, and is shown to
fail when the behavior it checks is broken.

## Scope

Test files only. No file under `nba_bot/`, `config/`, `.github/` or `docs/` changes.

Ownership (docs/standards/testing.md "Who writes what"):

- **Builder-owned (tests/unit):** `tests/unit/test_cli_probe.py`, `tests/unit/test_ingest.py`.
  The builder changes these and opens the pull request.
- **Validator-owned (tests/functional):** `tests/functional/test_cli_probe_criteria.py`,
  `tests/functional/test_ingest_criteria.py`. The validator changes these in its step on the
  same branch.

Fail check: for every criterion below that names a temporary break, the owner makes it, runs
the test and sees it fail, restores the code, and reports the failing output (builder in the
pull request, validator in its report). The break is never committed. If a rewritten test
fails against the unchanged product code, the owner stops and reports it; it goes back to
the TPM.

Builder (tests/unit):

1. `tests/unit/test_cli_probe.py`: delete `test_copy_helper_unused` and the `import shutil`
   it exists to keep used.
2. `tests/unit/test_ingest.py` `test_first_ingest_fills_store`: compare each player by
   equality, `store.get_player(x.player_id) == x`, as teams, games and logs already are.
3. `tests/unit/test_ingest.py`: delete `test_fixed_clock_type`, which asserts only that the
   test's own helper returns a `FixedClock` and checks no product code.

Validator (tests/functional):

4. `tests/functional/test_cli_probe_criteria.py`
   `test_c9_save_dir_writes_exactly_the_six_raw_files`: delete the final
   `assert not (tmp_path / "out").glob("teams*") or True`; compare every saved `nba_api/`
   file to its fixture in one loop with no `continue` (team-stats files included), and
   `espn/injuries.json` to `espn/injuries_mixed.json`, with no second, repeated comparison
   of the team-stats files. The `files == SAVED` check stays.
5. `tests/functional/test_ingest_criteria.py` `test_c18_real_wiring_with_patched_fetches`:
   compute `season = season_for(nba_date(SystemClock().now(), cfg.league_tz))` and
   `day = nba_date(SystemClock().now(), cfg.league_tz)` in the test, with `cfg` loaded from
   `config/bot.toml`, and assert `store.team_stats_as_of(season, day)` is not empty and its
   keys equal the team ids in the advanced team-stats fixture, as data-providers/07
   criterion 18 asks ("returns ... team stats"). Drop the `last_fetched(...) or
   last_fetched("team_stats:2027-28")` fallback.

## Out of scope

- warnings row data-providers/07 on the ingest summary reaching stdout only through
  `logging.basicConfig` (product code) and the builder's `caplog` check that goes with it.
- warnings rows data-providers/06 on `probe`'s exception printing and data-providers/07 on
  `Store.close()` (product and design).
- Any product code.

## Acceptance criteria

1. Given `tests/unit/test_cli_probe.py`, when it is searched, then neither
   `test_copy_helper_unused` nor `import shutil` appears, and `ruff check` reports no unused
   import in it.
2. Given `test_first_ingest_fills_store`, when it is read, then every player check is an
   equality with the provider's `PlayerInfo`; and when `SqliteStore.upsert_players` is
   temporarily changed to store `name + "x"`, then the test fails.
3. Given `tests/unit/test_ingest.py`, when it is searched, then `test_fixed_clock_type` does
   not appear.
4. Given `test_c9_save_dir_writes_exactly_the_six_raw_files`, when it is read, then it has no
   `or True` and no `continue`; and when `probe`'s save step is temporarily changed to write
   the advanced team-stats response into `nba_api/league_dash_team_stats_opponent_per100.json`
   as well, then the test fails.
5. Given `test_c18_real_wiring_with_patched_fetches`, when it is read, then it has no `or`
   fallback between two `last_fetched` calls and no hard-coded season string; and when
   `run_ingest` is temporarily changed to skip `save_team_stats`, then the test fails.
6. Given `test_c18_real_wiring_with_patched_fetches`, when it runs with the system date
   moved into the next season (by monkeypatching `SystemClock.now` to return
   `datetime(2027, 11, 1, 17, 0, tzinfo=UTC)` for both the test's computation and `main`),
   then it still passes, showing the test does not depend on the real date.
7. Given the diff of this ticket's pull request, when the changed files are listed, then
   every changed file is one of the four test files named in Scope.
8. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
   `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

04 (order only). Ticket 01 changes the ESPN fixture that criterion 4 compares against;
ticket 01's criterion 5 keeps the comparison valid, since the fake session and the expected
value both load the same file.

## Files likely touched

- Builder: `tests/unit/test_cli_probe.py`, `tests/unit/test_ingest.py`
- Validator: `tests/functional/test_cli_probe_criteria.py`,
  `tests/functional/test_ingest_criteria.py`

## Blast radius

Test-only. Deleting `test_fixed_clock_type` lowers line coverage of the test file only, not
of `nba_bot/`. Criterion 6 patches `SystemClock.now` only inside the test (pytest
`monkeypatch`), never `nba_bot/clock.py`; if `main` turns out not to build its clock from
`SystemClock`, the validator reports it and the ticket comes back to the TPM.

## Effort

Small (test-only; about 50 changed test lines, no product code).
