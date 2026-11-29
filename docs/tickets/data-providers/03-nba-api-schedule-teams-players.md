# 03: `NbaApiStatsProvider`: schedule, teams, players (fetch, parse, retry, spacing)

**Feature:** data-providers
**Status:** todo (blocked: architect questions Q1 and Q3 in the README)

> **Blocked.** The builder does not start until the architect answers Q1 (which schedule
> games `parse_schedule` returns, given D9 regular season only) and Q3 (what a provider
> raises when a response is missing an expected field). The TPM then adds the criteria
> marked "after Q1" and "after Q3" below and asks Jordan to sign off again.

## Goal

Build the nba_api stats provider's first three methods, each split into a raw fetch and a
pure parse function tested against saved JSON fixtures, with retries and request spacing
on every network call.

## Scope

Design references: sections 2.2, 4.1, 4.3 (`NbaApiStatsProvider`, recommended sources,
retry), 3.3 (player ids are verified against the saved `commonallplayers` fixture), 6.2.

1. `nba_bot/providers/nba_api_provider.py`, the only module that imports `nba_api`:
   - `NbaApiStatsProvider(timeout_s=30.0, min_interval_s=0.7, retry=RetryPolicy(),
     sleep=time.sleep)` (design 4.3 signature).
   - Public raw fetch methods (named here so the probe command, ticket 06, and tests can
     use them): `fetch_schedule(season) -> dict[str, Any]` (`ScheduleLeagueV2`),
     `fetch_teams() -> list[dict[str, Any]]` (`nba_api.stats.static.teams.get_teams()`, no
     network), `fetch_players(season) -> dict[str, Any]`
     (`CommonAllPlayers(is_only_current_season=1, season=season)`). Network fetches pass
     `timeout=timeout_s`, return `get_dict()`, and never touch pandas data frames.
   - Protocol methods `get_season_schedule(season)`, `get_teams()`, `get_players(season)`
     = fetch then parse.
   - Every network fetch runs through `with_retries(..., self.retry, self.sleep,
     retry_on=...)`, where `retry_on` includes `requests.exceptions.RequestException` and
     `json.JSONDecodeError`.
   - Request spacing: two network fetch calls made by the same provider start at least
     `min_interval_s` apart, waiting through the injected `sleep` (measured with
     `time.monotonic`). The wait is taken once per fetch call, before its retry loop; retry
     attempts inside one call wait only the backoff delay (which is already longer). No
     wait before the first network fetch; `fetch_teams` neither waits nor counts as a
     network fetch.
2. Pure functions `parse_schedule(raw, season)`, `parse_teams(raw)`, `parse_players(raw)`
   with the design 4.3 signatures. Columns of `resultSets` responses are found by header
   name, never by position.
   - `parse_teams`: `Team(team_id=id, abbr=abbreviation, name=full_name)`.
   - `parse_players` (`CommonAllPlayers` result set): `PlayerInfo(player_id=PERSON_ID,
     full_name=DISPLAY_FIRST_LAST, team_id=TEAM_ID)`, with `TEAM_ID` `0` read as `None`
     (free agent, design 3.2 `players.team_id` NULL).
   - `parse_schedule` (`ScheduleLeagueV2`): `game_id`, `tipoff_utc` (timezone-aware UTC,
     from the game's UTC tip time), `game_date` (the Eastern calendar date of the tip-off),
     `season` (the argument), `home_team_id`, `away_team_id`, `status`. Status mapping, to be
     confirmed against the fixture (design 4.3 "confirmed when fixtures are captured"):
     `gameStatus` 1 is `SCHEDULED`, 2 is `IN_PROGRESS`, 3 is `FINAL`, and a game the source
     marks postponed is `POSTPONED`; the builder names the raw field and value that marks a
     postponed game in a module comment and in the pull request. If the fixture contradicts
     this mapping, the ticket goes back to the TPM.
3. Fixtures (design 6.2), captured from a local machine with the fetch methods above (a
   one-off, uncommitted script) and trimmed by hand; if stats.nba.com cannot be reached,
   written by hand from the documented shape, and the pull request says which:
   - `tests/fixtures/nba_api/schedule_league_v2.json`: about two weeks, including at least
     one postponed game and a back-to-back (games on consecutive dates) for the team of a
     tracked player.
   - `tests/fixtures/nba_api/common_all_players.json`: the six tracked players of
     `config/bot.toml` plus about 20 others, including at least one free agent
     (`TEAM_ID` 0).
   Fixtures hold no webhook URL, token, or personal data beyond public player names.
4. Verify the six player ids in `config/bot.toml` against the players fixture (design 3.3).
   If an id is wrong, fix it in `config/bot.toml` and say so in the pull request.
5. Unit tests with the fixtures and fakes. No test reaches stats.nba.com; the conftest
   socket block stays on.

## Out of scope

- `get_player_game_logs`, `get_team_stats` and their fixtures (ticket 04);
  `NbaApiStatsProvider` fully satisfies `StatsProvider` only after ticket 04.
- The status provider, the probe command, ingest, and any store write.
- Choosing which games to keep by season type until Q1 is answered.

## Acceptance criteria

Parsing (fixtures):

1. Given `fetch_teams()`, when `parse_teams` is applied to it, then it returns 30 `Team`s
   with distinct ids and abbreviations, including `Team(1610612743, "DEN", "Denver Nuggets")`,
   and `fetch_teams()` opened no socket (it runs under the socket block).
2. Given `tests/fixtures/nba_api/common_all_players.json`, when `parse_players` runs, then it
   returns one `PlayerInfo` per row of the result set, each `player_id` and non-`None`
   `team_id` is an `int`, and every row whose `TEAM_ID` is `0` has `team_id` `None`
   (the fixture has at least one such row).
3. Given the players fixture and `config/bot.toml`, when the tracked players are looked up in
   `parse_players(fixture)`, then each of the six config ids is present, and its
   `full_name`, with accents removed (NFKD, combining marks dropped) and casefolded, equals
   the config `name` treated the same way.
4. Given a copy of the players fixture whose result-set `headers` and every row are permuted
   the same way, when `parse_players` runs, then it returns the same list as for the
   original fixture.
5. Given `tests/fixtures/nba_api/schedule_league_v2.json`, when `parse_schedule(raw,
   "2026-27")` (or the fixture's season) runs, then every game has `season` equal to the
   argument, `tipoff_utc.utcoffset() == timedelta(0)`, and `game_date ==
   tipoff_utc.astimezone(ZoneInfo("America/New_York")).date()`.
6. Given the schedule fixture, when it is parsed, then the game the pull request names as
   postponed has status `POSTPONED`, every game with raw `gameStatus` 3 that is not
   postponed has status `FINAL`, every game with raw `gameStatus` 1 that is not postponed
   has status `SCHEDULED`, and every game id is distinct.
7. Given the schedule fixture, when it is parsed, then for the game the pull request names,
   `game_id`, `home_team_id`, `away_team_id` and `tipoff_utc` equal the values in that game's
   raw entry, and the fixture contains two games on consecutive `game_date`s for one tracked
   player's team (the back-to-back named in the pull request).
8. (after Q1) Which schedule entries `parse_schedule` returns or drops by season type.

Fetch, retry, spacing (endpoint classes monkeypatched in
`nba_bot.providers.nba_api_provider`; no network):

9. Given `ScheduleLeagueV2` replaced by a fake whose `get_dict()` returns the schedule
   fixture and which records its constructor keyword arguments, when
   `NbaApiStatsProvider().get_season_schedule("2026-27")` runs, then it returns
   `parse_schedule(fixture, "2026-27")`, and the fake was constructed once with
   `season="2026-27"` and `timeout=30.0`.
10. Given `CommonAllPlayers` replaced the same way, when `get_players("2026-27")` runs, then it
    returns `parse_players(fixture)` and the fake was constructed with
    `is_only_current_season=1`, `season="2026-27"` and `timeout=30.0`.
11. Given a fake endpoint whose construction raises `requests.exceptions.Timeout` every time
    and a recording `sleep`, when `get_season_schedule` runs on
    `NbaApiStatsProvider(sleep=recorder)` as its first fetch, then the fake was constructed
    4 times, the recorded sleeps are exactly `[2.0, 4.0, 8.0]`, and `ProviderError` is raised whose
    `__cause__` is a `requests.exceptions.Timeout`.
12. Given a fake endpoint that raises `requests.exceptions.ConnectionError` once and then
    returns the fixture, when `get_players` runs as the provider's first fetch, then it
    returns the parsed fixture and the recorded sleeps are exactly `[2.0]`.
13. Given fakes that return instantly and a recording `sleep`, when `get_season_schedule` and
    then `get_players` are called on one provider, then no sleep was recorded before the
    first fetch, and the sleeps recorded between the two fetches sum to more than `0.6` and
    at most `0.7`.
14. Given a provider, when `get_teams()` is called twice and then `get_players` once, then no
    sleep is recorded at all (static teams are not a network fetch).
15. Given `nba_bot/providers/nba_api_provider.py`, when its source is searched, then it
    contains no `get_data_frames`, `get_data_frame` or `pandas`.
16. (after Q3) What `get_season_schedule` and `get_players` raise when a response is missing
    an expected key or result set.

Gates:

17. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

02 (`ProviderError`, `RetryPolicy`, `with_retries`).

## Files likely touched

- `nba_bot/providers/nba_api_provider.py`
- `tests/fixtures/nba_api/schedule_league_v2.json`, `tests/fixtures/nba_api/common_all_players.json`
- `tests/unit/test_nba_api_provider_schedule_players.py`
- `config/bot.toml` only if a player id is wrong

## Blast radius

A wrong `tipoff_utc` or `game_date` moves every posting window and back-to-back check
(features 4 and 5). A wrong status mapping can post for a postponed game or skip a
scheduled one. A wrong `team_id` puts a tracked player in the wrong game. Missing spacing
or retries makes stats.nba.com more likely to block the runner (design 7.1 risk 1).

## Effort

Medium (about 150 lines of code, plus two fixtures).
