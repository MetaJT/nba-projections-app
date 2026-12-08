# 02: Request spacing from the end of the last call, typed `parse_teams`, readable probe failures

**Feature:** projection-data
**Status:** merged

> **Cleanup ticket**, cut from these docs/factory/warnings.md rows, which are removed from
> that file now: data-providers/03 request spacing measured from the start of the previous
> fetch (seen twice, with its data-providers/04 repeat); data-providers/03 `parse_teams`
> turning a null into the string `"None"`; data-providers/06 probe `step` printing only
> `str(exc)`. It goes before this feature's provider work because the backfill adds seven
> stats.nba.com calls in a row (design 4.6 `run_backfill`, 7.1 risk 1), and because Jordan
> reads the probe's output to settle design 7.3 item 3 (ticket 05).

## Goal

Two stats.nba.com requests are never sent closer together than `min_interval_s`, even after a
call that retried and failed; a null team name or abbreviation is a malformed response; and a
probe step that fails with a programming error prints its exception type on one line.

## Scope

Design references: sections 4.3 (`NbaApiStatsProvider`, R20 rule 4, R21), 4.10 (`probe`),
7.1 risk 1.

Ownership:

- **Builder-owned:** `nba_bot/providers/nba_api_provider.py`, `nba_bot/cli.py`; unit tests in
  `tests/unit/test_nba_api_provider_schedule_players.py` and `tests/unit/test_cli_probe.py`
  (added tests only).
- **Validator-owned:** a new `tests/functional/test_cleanup_spacing_probe_errors_criteria.py`.
  No existing validator test needs a change: the existing spacing tests (fast fakes, real
  `time.monotonic`) and the `probe failed: <method>: <message>` lines for `ProviderError`
  stay valid.

1. **Spacing.** `NbaApiStatsProvider` records the `time.monotonic()` value when each fetch
   call finishes (after its last attempt, whether it returned or raised), and before the next
   fetch call it sleeps `min_interval_s - (now - last_finish)` when that is above 0. The first
   fetch call never sleeps for spacing. `fetch_teams` stays outside spacing (no network).
2. **`parse_teams`.** `abbreviation` and `full_name` must be `str`; any other value (including
   `None`) raises `TypeError` naming the field, as `parse_players` does for
   `DISPLAY_FIRST_LAST`. Through R21, `get_teams` then raises
   `ProviderError("get_teams: malformed response: ...")` chained from that `TypeError`.
3. **Probe failure line.** In `_run_probe`'s `step`, a `ProviderError` still prints
   `probe failed: <method>: <message>`; any other exception prints
   `probe failed: <method>: <ExceptionTypeName>: <message>`. In both, every `\r\n`, `\n` and
   `\r` in the message is replaced by one space, so each failure is exactly one stderr line.

## Out of scope

- `with_retries` and `RetryPolicy` (warnings rows data-providers/02 stay open).
- The probe's position steps (ticket 05) and every other probe behaviour.
- `ProviderError`'s docstring (warnings row data-providers/02, which also needs the
  architect to change the design comment).

## Acceptance criteria

Spacing (`nba_bot.providers.nba_api_provider.time.monotonic` replaced by a fake clock that the
fake `sleep` advances, and fake endpoints that advance it by a set duration per attempt):

1. Given a provider with `min_interval_s=0.7` and a `CommonAllPlayers` fake that raises
   `requests.exceptions.ConnectionError` on every attempt, each attempt taking 1.0 fake
   seconds, when `get_players` raises `ProviderError` and `get_season_schedule` is called
   right after, then a sleep of `0.7` (within 1e-9) is recorded after the last backoff sleep
   and before the `ScheduleLeagueV2` fake is constructed.
2. Given a provider with `min_interval_s=0.7` and endpoints that each take 0.2 fake seconds,
   when `get_season_schedule` and then `get_players` run, then exactly one spacing sleep is
   recorded and it equals `0.7` (within 1e-9), because the gap is measured from the end of
   the schedule call, not its start (measured from the start it would be `0.5`).
3. Given a provider, when the first fetch call of its life runs, then no spacing sleep is
   recorded; and given two fetch calls with 0.9 fake seconds between the end of the first and
   the start of the second, then no spacing sleep is recorded for the second.

`parse_teams`:

4. Given the static team list with one team's `abbreviation` set to `None`, when
   `parse_teams` runs, then it raises `TypeError` whose message names `abbreviation`; and the
   same with `full_name` set to `None` names `full_name`; and the same with `abbreviation`
   set to the int `7` raises `TypeError`.
5. Given `fetch_teams` monkeypatched to return a team list with one `full_name` of `None`,
   when `NbaApiStatsProvider().get_teams()` runs, then it raises `ProviderError` whose message
   starts with `get_teams: malformed response:` and whose `__cause__` is a `TypeError`.
6. Given the unmodified static team list, when `parse_teams` runs, then it returns 30 `Team`
   records equal to those returned before this ticket (same ids, abbreviations and names, in
   the same order).

Probe (`main(["probe"])` with every fetch method faked as in tests/unit/test_cli_probe.py):

7. Given `parse_players` monkeypatched in `nba_bot.cli` to raise `KeyError("TEAM_ID")`, when
   `main(["probe"])` runs, then it returns 1 and stderr is exactly the one line
   `probe failed: get_players: KeyError: 'TEAM_ID'`.
8. Given `fetch_player_game_logs` raising `ProviderError("down")`, when `main(["probe"])`
   runs, then stderr is exactly the one line `probe failed: get_player_game_logs: down` (no
   type name for `ProviderError`, unchanged).
9. Given `fetch_injuries` raising `ProviderError("espn\ndown\r\nagain")`, when
   `main(["probe"])` runs, then stderr is exactly the one line
   `probe failed: get_statuses: espn down again`; and given `parse_schedule` monkeypatched
   in `nba_bot.cli` to raise `ValueError("bad\ndate")`, then stderr is exactly
   `probe failed: get_season_schedule: ValueError: bad date`.
10. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

01 (order only; no shared file).

## Files likely touched

- `nba_bot/providers/nba_api_provider.py`, `nba_bot/cli.py`
- Builder: `tests/unit/test_nba_api_provider_schedule_players.py`,
  `tests/unit/test_cli_probe.py` (new tests only)
- Validator: `tests/functional/test_cleanup_spacing_probe_errors_criteria.py` (new)

## Blast radius

Spacing that never resets would sleep before every call (slow but harmless); spacing that
measures the wrong end lets back-to-back requests reach stats.nba.com, which raises the block
risk for every ingest and backfill (7.1 risk 1). A `parse_teams` that rejects valid teams makes
every ingest fail at its first step. A probe line with a newline breaks Jordan's reading of
probe output in Actions logs.

## Effort

Small (about 35 changed lines of code).
