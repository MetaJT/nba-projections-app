# 05: `[backfill] past_seasons` in config, and the probe's two position steps

**Feature:** projection-data
**Status:** merged

> After this ticket merges into `feature/projection-data`, the probe can check the position
> source. **Jordan runs it then** (see the README, "Steps that need Jordan"): it settles
> design 7.3 item 3 and confirms or replaces ticket 04's hand-made fixtures. No worker can
> run it.

## Goal

The config carries how many past seasons to backfill, and `probe` calls the position source
for the current season and for the oldest backfill season, saves both raw responses, and
prints what Jordan needs to judge the source.

## Scope

Design references: sections 3.3 (`[backfill]`, its validation rule), 4.3 "Probe" and
"Probe details" (R25), 4.10
(`probe`), 4.11 (`BotConfig.backfill_past_seasons`, rule 4), 6.2, 7.3 item 3.

This ticket moves the config key from the design's suggested ticket 4 to here, because the
probe is the first code that reads it (`previous_seasons(season,
config.backfill_past_seasons)[-1]`).

Ownership:

- **Builder-owned:** `nba_bot/config.py`, `config/bot.toml`, `nba_bot/cli.py`; tests in
  `tests/unit/test_config.py` (added tests) and `tests/unit/test_cli_probe.py` (its `calls`
  fixture also fakes `fetch_player_positions`; the tests that pin six steps, six lines and
  six saved files are updated to eight).
- **Validator-owned:** a new `tests/functional/test_backfill_config_probe_positions_criteria.py`,
  plus these edits to existing validator tests, which the builder's change turns red:
  - `tests/functional/test_cleanup_config_and_transactions_criteria.py`: `OLD_PARSED` (the
    parsed committed `config/bot.toml`) gains `"backfill": {"past_seasons": 3}`.
  - `tests/functional/test_cli_probe_criteria.py`: the shared `calls` fixture also fakes
    `fetch_player_positions` (criterion 16). With only that fixture change, these tests
    pass with their bodies unchanged: `test_c6_unset_empty_whitespace_use_default_config`
    (3 cases), `test_c6_padded_path_is_stripped_and_copy_loaded`,
    `test_c8_season_season_type_and_players_come_from_clock_and_config`,
    `test_c8_espn_provider_built_with_the_clock`, `test_c9_no_save_dir_writes_no_files`,
    `test_c11_espn_outage_is_reported_not_unknown`, `test_c12_probe_never_opens_store`,
    `test_c13_webhook_and_env_values_never_printed_or_saved`,
    `test_logging_is_configured_at_info_to_stdout`. These four also get new exact
    expectations (criterion 17): `test_c7_probe_prints_one_line_per_step_in_order`,
    `test_c7_each_networked_fetch_called_exactly_once`,
    `test_c9_save_dir_writes_exactly_the_six_raw_files` (renamed to `..._eight_raw_files`),
    `test_c10_game_log_failure_reports_continues_and_exits_1`.
  - `tests/functional/test_cleanup_spacing_probe_errors_criteria.py`: the `probe` fixture
    also fakes `fetch_player_positions`; `test_c7_probe_names_type_of_non_provider_error`,
    `test_c8_probe_provider_error_line_has_no_type_name`,
    `test_c9a_probe_provider_error_newlines_become_single_spaces`,
    `test_c9b_probe_other_error_newlines_become_single_spaces` and
    `test_c9c_probe_lone_carriage_return_becomes_one_space` pass with their bodies unchanged
    (criterion 18).
  - `tests/functional/test_ingest_criteria.py`: `test_probe_unchanged_and_never_opens_store`
    fakes `fetch_player_positions` and is renamed (criterion 19).
  - `tests/e2e/test_data_providers_feature.py`: the `fetches` fixture fakes
    `fetch_player_positions`, and `test_probe_save_dir_writes_six_files_and_never_creates_db`
    becomes `test_probe_save_dir_writes_eight_files_and_never_creates_db` (criterion 20);
    the `RUNNER` script used by `test_ingest_in_a_subprocess_with_env_config_and_db` fakes
    `fetch_player_positions` and blocks sockets (criterion 21).
  - **The same fake everywhere** (criteria 16 to 21): `fetch_player_positions(self,
    season)` returns the parsed JSON of `tests/fixtures/nba_api/player_index_2023-24.json`
    when `season == "2023-24"` and of `tests/fixtures/nba_api/player_index.json` for any
    other season. Every test above that fixes the clock fixes it in November 2026, so the
    probe asks for `"2026-27"` and `"2023-24"`.
  - **Do not loosen.** For every test listed above, the only edits are the fake, the renames
    and the exact new expectations of criteria 17, 19, 20 and 21; no existing assertion is
    removed or weakened (no exact equality turned into a subset or `in` check).
  (Amended after pull request #43: the builder's change turned 24 validator test cases red,
  of which this list first named only six.)
  The builder does not edit these files; `ci` is judged after the validator's push.

1. **`config/bot.toml`:** add, between `[model]` and `[baseline]`, exactly the design's block:
   `[backfill]` with the comment `# D26` and `past_seasons = 3` with the comment
   `# seasons before the current one (Jordan, 2026-12-02)`.
2. **`nba_bot/config.py`:** append `backfill_past_seasons: int = 3` to `BotConfig` (after
   `discord_webhook_url`; the default only keeps the dataclass additive). `load_config`
   always sets it from `[backfill] past_seasons`: a missing table raises
   `ConfigError("missing config key: backfill")`, a missing key
   `ConfigError("missing config key: backfill.past_seasons")`; a value that is not an `int`,
   is a `bool`, or is outside 0 to 3 raises `ConfigError` whose message names
   `backfill.past_seasons`. No other config key changes (`[model] benchmarks` and `[full]`
   are feature 5).
3. **`nba_bot/cli.py` `_run_probe`:** two new steps, right after `get_team_stats` and before
   `get_statuses`:
   - for `season` (the current season), `fetch_player_positions(season)`, saved as
     `nba_api/player_index.json`;
   - for `oldest = previous_seasons(season, config.backfill_past_seasons)[-1]`,
     `fetch_player_positions(oldest)`, saved as `nba_api/player_index_<oldest>.json` (for
     example `nba_api/player_index_2023-24.json`).
   Each step's label is `get_player_positions(<season>)` (used in its output line and in a
   `probe failed:` line). Each prints exactly one stdout line in this form (design 4.3
   "Probe details"):
   `get_player_positions(<season>): <n> rows; fields: player_id, position_raw, groups, season; positions: <text>=<count>, ...; unparsed: <k>`
   where `<n>` is `len(parse_player_positions(raw, s))`; the `positions` list holds every
   distinct raw `POSITION` value of the `PlayerIndex` result set, each written with
   `json.dumps` (so `"F-C"`, `""` and `null`), ordered by count descending, then by that
   written text ascending; and `<k>` is the number of rows whose `POSITION` parses to `()`
   (null counted as unparsed).
   With `backfill_past_seasons = 0` the oldest-season step does not run (R25): no line, no
   `probe failed:` line, no saved file, and no effect on the exit code; the probe prints the
   other seven lines.
4. **README.md "Probe" section:** one sentence saying probe also lists the position texts it
   sees for the current and the oldest backfill season.

## Out of scope

- `probe.yml` (unchanged: it runs `python -m nba_bot probe` with no `--save-dir`).
- The backfill and positions jobs and commands (ticket 07).
- `BotConfig.benchmark_models` and `full` (feature 5).

## Acceptance criteria

Config (`load_config` on the committed `config/bot.toml` or a temporary copy of its text):

1. Given the committed `config/bot.toml`, when `load_config` runs, then
   `config.backfill_past_seasons == 3` and is an `int`; `tomllib` parses the file's
   `backfill` table as exactly `{"past_seasons": 3}`; and the lines `[backfill]` and
   `past_seasons = 3` carry the comments `# D26` and
   `# seasons before the current one (Jordan, 2026-12-02)`.
2. Given a copy without the `[backfill]` table, when `load_config` runs, then it raises
   `ConfigError` with message exactly `missing config key: backfill`; and given a copy with
   `[backfill]` but no `past_seasons`, the message is exactly
   `missing config key: backfill.past_seasons`.
3. Given copies with `past_seasons` set to `0`, `1`, `2` and `3`, when `load_config` runs,
   then `backfill_past_seasons` equals that value.
4. Given copies with `past_seasons` set to `-1`, `4`, `true`, `2.0` and `"3"`, when
   `load_config` runs, then each raises `ConfigError` whose message contains
   `backfill.past_seasons`, and no message contains an environment variable's value.
5. Given `dataclasses.fields(BotConfig)`, when read, then the existing eleven fields keep
   their names and order, `backfill_past_seasons` follows them with type `int`, and only
   `discord_webhook_url` has `repr=False`.

Probe (`main(["probe", ...])` with every fetch faked, a `FixedClock` at
`2026-12-07T15:00:00+00:00` as `SystemClock` in `nba_bot.cli`, and the committed config):

6. Given the fakes, when `main(["probe"])` runs, then it returns 0, stdout has exactly eight
   lines, and they start, in order, with `get_season_schedule:`, `get_teams:`,
   `get_players:`, `get_player_game_logs:`, `get_team_stats:`,
   `get_player_positions(2026-27):`, `get_player_positions(2023-24):`, `get_statuses:`.
7. Given a recording fake `fetch_player_positions`, when `main(["probe"])` runs, then it was
   called exactly twice, with `"2026-27"` and then `"2023-24"`; and with a copy of the
   committed config whose `past_seasons` is 1, the second call is with `"2025-26"`.
8. Given `fetch_player_positions` faked to return `player_index.json` for `"2026-27"`, when
   `main(["probe"])` runs, then the `get_player_positions(2026-27):` line equals, character
   for character, the line built in the test by hand from the fixture's rows using the
   form in Scope item 3 (row count from the parsed list, the distinct texts and counts
   counted in the test, the unparsed count).
9. Given a fixture copy whose `POSITION` values are exactly `"F-C"`, `"F-C"`, `"G"`, `""` and
   `null`, when probe runs, then that step's line ends with
   `positions: "F-C"=2, ""=1, "G"=1, null=1; unparsed: 2` and its row count is 3.
10. Given `--save-dir <tmp>`, when `main(["probe", "--save-dir", tmp])` runs, then exactly
    eight files are written: the six existing ones plus `nba_api/player_index.json` and
    `nba_api/player_index_2023-24.json`, each equal (as JSON) to the raw dict the fake
    returned for that season.
11. Given `fetch_player_positions` raising `ProviderError("blocked")` for `"2023-24"` only,
    when `main(["probe"])` runs, then it returns 1, stderr is exactly the one line
    `probe failed: get_player_positions(2023-24): blocked`, stdout has the other seven
    lines, and `get_statuses` still ran.
12. Given a copy of the committed config with `past_seasons = 0` and every fetch faked, when
    `main(["probe", "--save-dir", tmp])` runs, then it returns 0; stdout has exactly seven
    lines, which are criterion 6's lines in the same order without the
    `get_player_positions(2023-24):` line (the only `get_player_positions(` line is the
    `2026-27` one); `fetch_player_positions` was called exactly once, with `"2026-27"`; stderr
    is empty; and exactly seven files are written, with no
    `nba_api/player_index_<season>.json` among them.
13. Given `parse_player_positions` monkeypatched in `nba_bot.cli` to raise
    `KeyError("PlayerIndex")`, when `main(["probe"])` runs, then stderr has two lines,
    `probe failed: get_player_positions(2026-27): KeyError: 'PlayerIndex'` and the same for
    `2023-24` (ticket 02's line form), and the exit code is 1.
14. Given `BOT_DB_PATH` pointing into a missing directory, when `main(["probe"])` runs with
    the fakes, then it returns 0 and the directory is still missing (probe still opens no
    store).
15. Given `README.md`, when its `## Probe` section is read, then it mentions
    `position` texts and the oldest backfill season.
Existing validator tests that run the probe (added after pull request #43):

16. Given `tests/functional/test_cli_probe_criteria.py`, when its `calls` fixture is read,
    then it also sets `NbaApiStatsProvider.fetch_player_positions` to a fake that records
    `("fetch_player_positions", (season,))` in the same `seen` list and returns the fixture
    named in the ownership note above; and when the nine test functions (eleven cases) named
    there as "bodies unchanged" run, then each passes and `git diff` of the ticket's pull request shows no
    change inside those test functions.
17. Given `tests/functional/test_cli_probe_criteria.py`, when the four probe tests with new
    expectations run, then:
    `METHODS` lists `get_player_positions(2026-27)` and `get_player_positions(2023-24)`
    between `get_team_stats` and `get_statuses`, and
    `test_c7_probe_prints_one_line_per_step_in_order` asserts the eight stdout step lines
    equal, in order, the six existing expected lines with the two position lines inserted
    there, each built in `_expected_lines` from the fixtures in the form of Scope item 3;
    `test_c7_each_networked_fetch_called_exactly_once` still asserts each of the five
    existing fetches exactly once and `1 <= fetch_teams <= 2`, and also asserts the
    `fetch_player_positions` calls are exactly `[("2026-27",), ("2023-24",)]`;
    `test_c9_save_dir_writes_exactly_the_eight_raw_files` asserts the saved set equals the
    six existing files plus `nba_api/player_index.json` and
    `nba_api/player_index_2023-24.json`, each equal to its fixture;
    `test_c10_game_log_failure_reports_continues_and_exits_1` still asserts exit 1 and
    stderr exactly `["probe failed: get_player_game_logs: down"]`, asserts the stdout step
    labels are the eight labels without `get_player_game_logs` (seven, in order), and the
    saved files are the eight minus `nba_api/league_game_log_players.json` (seven).
18. Given `tests/functional/test_cleanup_spacing_probe_errors_criteria.py`, when its `probe`
    fixture is read, then it also fakes `fetch_player_positions` as above; and when its five
    probe tests run, then each passes with its body unchanged, so stderr is still exactly
    the one expected line (the two position steps add no `probe failed:` line) and the exit
    code is still 1.
19. Given `tests/functional/test_ingest_criteria.py`, when the probe test is read, then it is
    named `test_probe_never_opens_store_or_builds_deps` (the old name said "unchanged", and
    the probe has changed: a test's name must say what it checks); it fakes
    `fetch_player_positions` as above (it runs on the real clock, so the fake answers any
    season); and it still asserts, unchanged, that `main(["probe"])` returns 0, that
    `build_deps` and `SqliteStore` are never called, that no database file exists, and that
    stderr contains no `probe failed: `.
20. Given `tests/e2e/test_data_providers_feature.py`, when the `fetches` fixture is read, then
    it also fakes `fetch_player_positions` (recorded as `"positions"`); and when
    `test_probe_save_dir_writes_eight_files_and_never_creates_db` runs, then it asserts the
    sorted written files equal exactly the six existing ones plus
    `nba_api/player_index.json` and `nba_api/player_index_2023-24.json`, that stdout has
    exactly 8 lines, and, unchanged, the two existing content checks and that no database
    file was created.
21. Given the `RUNNER` script in `tests/e2e/test_data_providers_feature.py`, when it is read,
    then it sets `NbaApiStatsProvider.fetch_player_positions` to the fake above (its
    `FixedClock` is 2026-11-28, so the seasons are `"2026-27"` and `"2023-24"`), and it
    replaces `socket.socket.connect` with a function that raises before `cli.main` runs,
    as `tests/conftest.py` does in-process (the subprocess does not load conftest, so
    without this a missing fake would reach the real stats.nba.com from CI); and when
    `test_ingest_in_a_subprocess_with_env_config_and_db` runs, then the probe subprocess
    returns 0, writes exactly 8 `*.json` files (was 6), and creates no database file, and
    the two ingest runs' assertions are unchanged. Fail check the validator reports: with
    the `fetch_player_positions` line removed from `RUNNER`, the probe subprocess exits 1
    with `probe failed: get_player_positions(2026-27):` on stderr (blocked by the socket
    guard, not by the network).
22. Given the validator's push on this ticket's branch, when every test under `tests/` that
    runs the probe (calls `main` or `cli.main` with `"probe"`, or runs it in a subprocess)
    is listed, then each one fakes `fetch_player_positions`; the validator lists them in
    its report (on the branch at e33cf41 they are the tests named in the ownership note,
    plus the builder's `tests/unit/test_cli_probe.py`, which already does).
23. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

02 (probe failure lines), 03 (`previous_seasons`), 04 (`fetch_player_positions`,
`parse_player_positions`, `parse_position`, the fixtures).

## Files likely touched

- `config/bot.toml`, `nba_bot/config.py`, `nba_bot/cli.py`, `README.md`
- Builder: `tests/unit/test_config.py`, `tests/unit/test_cli_probe.py`
- Validator: `tests/functional/test_backfill_config_probe_positions_criteria.py` (new),
  `tests/functional/test_cleanup_config_and_transactions_criteria.py`,
  `tests/functional/test_cli_probe_criteria.py`,
  `tests/functional/test_cleanup_spacing_probe_errors_criteria.py`,
  `tests/functional/test_ingest_criteria.py`, `tests/e2e/test_data_providers_feature.py`

## Blast radius

A config key that is required but missing from the committed file makes every command exit 2
(`config error`), including the scheduled runs once this reaches `main`. A probe step that
raises outside `step` stops the probe before `get_statuses`. The probe output is what Jordan
reads to approve the position source; a wrong count there could approve a source that does
not work.

## Effort

Medium (about 90 changed lines of code; unchanged by the pull request #43 amendment, which adds
validator test edits only).
