# 02: Provider protocols, `ProviderError`, and retry with backoff

**Feature:** data-providers
**Status:** merged (PR #21)

> Also closes the warnings row core/05 `pyproject.toml:28` (hand-kept
> `[tool.setuptools] packages` list), because this ticket adds the first new subpackage
> (`nba_bot.providers`); the row is removed from docs/factory/warnings.md now.

## Goal

Add the `StatsProvider` and `StatusProvider` protocols, `ProviderError`, and the retry
helper that every network provider uses, so jobs can be typed against the protocols and
concrete providers can be built behind them.

## Scope

Design references: sections 2.2 (only `providers/` reaches a data source), 4.3, 5 (tool
configuration).

1. `nba_bot/providers/__init__.py` (empty docstring module).
2. `nba_bot/providers/base.py`: `ProviderError(Exception)`; `StatsProvider(Protocol)` with
   exactly `get_season_schedule`, `get_teams`, `get_players`, `get_player_game_logs`,
   `get_team_stats`, and `StatusProvider(Protocol)` with exactly `get_statuses`, with the
   signatures and the `get_statuses` contract comment of design 4.3. `TrackedPlayer` is
   imported from `nba_bot.config`. The module imports neither `nba_api` nor `requests`.
3. `nba_bot/providers/retry.py`: frozen `RetryPolicy(attempts=4, base_delay_s=2.0,
   max_delay_s=30.0)` and `with_retries(fn, policy, sleep, retry_on)` per design 4.3. Reading
   of the design used here: `attempts` is the total number of calls; the delay before retry
   `n` (`n = 0` for the first retry) is `min(base_delay_s * 2**n, max_delay_s)`; there is no
   sleep before the first call or after the last failed call; after the last failed call
   `ProviderError` is raised chained `from` the last exception. An exception that is not an
   instance of `retry_on` propagates unchanged at once (no retry, no sleep, not wrapped).
4. `pyproject.toml`: replace `[tool.setuptools] packages = [...]` with
   `[tool.setuptools.packages.find] include = ["nba_bot*"]`, so later subpackages
   (`jobs`, `projection`, `discord`, `ops`) need no packaging edit.
5. Unit tests for the retry helper and the protocols.

## Out of scope

- Any concrete provider (tickets 03 to 05) and any network call.
- Request spacing (`min_interval_s`), which belongs to `NbaApiStatsProvider` (ticket 03).
- Jobs and CLI.

## Acceptance criteria

1. Given `nba_bot.providers.base`, when `ProviderError` is inspected, then it is a subclass
   of `Exception`.
2. Given `typing.get_type_hints` on each method of `StatsProvider`, when compared with design
   4.3, then the public method set is exactly the five names and the hints are exactly:
   `get_season_schedule(season: str) -> list[ScheduledGame]`, `get_teams() -> list[Team]`,
   `get_players(season: str) -> list[PlayerInfo]`,
   `get_player_game_logs(season: str, season_type: str) -> list[PlayerGameLog]`,
   `get_team_stats(season: str, season_type: str) -> list[TeamSeasonStats]` (compared with
   `==` on the type objects, not on strings).
3. Given `StatusProvider`, when its hints are compared the same way, then its only public
   method is `get_statuses(players: Sequence[TrackedPlayer], game_date: date) ->
   dict[int, PlayerStatus]`.
4. Given a test module that assigns an instance of a fake class with the five methods to a
   variable annotated `StatsProvider`, and a fake with `get_statuses` to one annotated
   `StatusProvider`, when `mypy` runs in strict mode, then it reports no error.
5. Given `RetryPolicy()`, when its fields are read, then `attempts == 4`,
   `base_delay_s == 2.0`, `max_delay_s == 30.0`; and assigning to a field raises
   `dataclasses.FrozenInstanceError`.
6. Given `fn` that returns `"ok"` on the first call and a recording `sleep`, when
   `with_retries(fn, RetryPolicy(), sleep, (TimeoutError,))` runs, then it returns `"ok"`,
   `fn` was called once, and `sleep` was never called.
7. Given `fn` that raises `TimeoutError` on its first two calls and returns `5` on the third,
   when `with_retries` runs with `RetryPolicy()` and `retry_on=(TimeoutError,)`, then it
   returns `5`, `fn` was called 3 times, and the recorded sleeps are `[2.0, 4.0]`.
8. Given `fn` that always raises `TimeoutError("t<n>")` (where `n` is the call number), when
   `with_retries` runs with `RetryPolicy()`, then `fn` was called exactly 4 times, the
   recorded sleeps are `[2.0, 4.0, 8.0]`, and it raises `ProviderError` whose `__cause__` is
   the `TimeoutError("t4")` from the last call.
9. Given `RetryPolicy(attempts=6, base_delay_s=10.0, max_delay_s=30.0)` and an always-failing
   `fn`, when `with_retries` runs, then the recorded sleeps are `[10.0, 20.0, 30.0, 30.0,
   30.0]`.
10. Given `RetryPolicy(attempts=1)` and an always-failing `fn`, when `with_retries` runs, then
    `fn` was called once, `sleep` was never called, and `ProviderError` is raised.
11. Given `fn` that raises `KeyError("x")` and `retry_on=(TimeoutError,)`, when
    `with_retries` runs, then the same `KeyError` instance propagates (not a
    `ProviderError`), `fn` was called once, and `sleep` was never called.
12. Given every `.py` file under `nba_bot/`, when imports are scanned, then no file outside
    `nba_bot/providers/` imports `nba_api`, and `nba_bot/providers/base.py` and
    `nba_bot/providers/retry.py` import neither `nba_api` nor `requests`.
13. Given `pyproject.toml`, when it is parsed with `tomllib`, then
    `tool.setuptools.packages.find.include == ["nba_bot*"]` and `tool.setuptools` has no
    `packages` key; and `setuptools.find_packages(include=["nba_bot*"])` run from the
    repository root returns a list containing `nba_bot`, `nba_bot.storage` and
    `nba_bot.providers`.
14. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

01 (order only; no code dependency).

## Files likely touched

- `nba_bot/providers/__init__.py`, `nba_bot/providers/base.py`, `nba_bot/providers/retry.py`
- `pyproject.toml`
- `tests/unit/test_retry.py`, `tests/unit/test_provider_protocols.py`
- Validator: `tests/functional/test_store_reference_criteria.py`
  `test_pyproject_packages_list_every_package_dir` reads `tool.setuptools.packages` and
  breaks when the list is removed; the validator rewrites it in its step to check criterion
  13 instead (the builder does not edit it)

## Blast radius

The protocol signatures are what every provider and job is typed against; a wrong hint
here forces edits in tickets 03 to 07. A retry helper that sleeps after the last attempt, or
retries non-network errors, slows every ingest or hides parse bugs. A wrong
`packages.find` pattern drops subpackages from a non-editable install, which is what the
workflows use from feature 5 on.

## Effort

Small (about 70 lines of code).
