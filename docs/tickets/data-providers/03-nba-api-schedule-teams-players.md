# 03: `NbaApiStatsProvider`: schedule, teams, players (fetch, parse, retry, spacing)

**Feature:** data-providers
**Status:** merged (PR #22)

> Q1 and Q3 are answered by design R19 (which schedule games are returned) and R21
> (malformed responses), section 4.3. Criteria 8 to 10 and 18 to 22 implement them.

## Goal

Build the nba_api stats provider's first three methods, each split into a raw fetch and a
pure parse function tested against saved JSON fixtures, with retries and request spacing
on every network call.

## Scope

Design references: sections 2.2, 4.1, 4.3 (`NbaApiStatsProvider`, recommended sources,
"Which schedule games are returned" R19, "Bad rows" R20 rules 4 and 5, "Malformed
responses" R21, retry), 3.3 (player ids are verified against the saved `commonallplayers` fixture), 6.2.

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
     = fetch then parse. The fetch step runs inside `with_retries`; the parse step runs
     after it, outside the retry loop (R21).
   - Every network fetch runs through `with_retries(..., self.retry, self.sleep,
     retry_on=(requests.exceptions.RequestException, json.JSONDecodeError))` (R21 rule 1).
   - Malformed responses (R21 rules 2 to 4): if the parse step raises `KeyError`,
     `IndexError`, `TypeError` or `ValueError`, the method raises
     `ProviderError("<method>: malformed response: <exc>")` chained `from` that exception,
     with no retry (`<method>` is the protocol method name, for example
     `get_season_schedule`). A `ProviderError` raised by a parse function passes through
     unchanged and is not retried. So the three methods raise only `ProviderError` for bad
     or missing data. This applies to `get_teams` too. A parse function must surface a bad
     value as one of those four types: for example `None.startswith(...)` raises
     `AttributeError`, which is not wrapped, so a null `gameId` needs a type check.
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
     (free agent, design 3.2 `players.team_id` NULL). A null `PERSON_ID` is a malformed
     response (R20 rule 4). An empty row list parses to `[]` (R20 rule 5).
   - `parse_schedule` (`ScheduleLeagueV2`): `game_id`, `tipoff_utc` (timezone-aware UTC,
     from the game's UTC tip time), `game_date` (the Eastern calendar date of the tip-off),
     `season` (the argument), `home_team_id`, `away_team_id`, `status`.
     Which games are returned (R19): only entries whose `gameId` starts with the module
     constant `REGULAR_SEASON_GAME_ID_PREFIX = "002"`, and of those only entries whose home
     and away team ids are both present and not `0` (a knockout placeholder is dropped
     until its teams are set). Dropped entries are not logged, and `parse_schedule` never
     raises because of a season type or reads `config.season_type`. A null or missing
     `gameId`, tip time or (outside the placeholder rule) other identity value is a
     malformed response (R20 rule 4, R21), not a dropped entry. Status mapping, to be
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
- Logging dropped schedule entries (R19 rule 3 says they are not logged).
- Any season type other than regular season (D9; the NBA Cup final is confirmed with
  Jordan in design 7.3 item 2 and does not block this ticket).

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
8. Given a copy of the schedule fixture to which the test adds copies of one raw game entry
   with `gameId`s starting `001`, `004`, `005` and `006`, plus one copy with a `002` id and
   away team id `0`, and one copy with a `002` id and the home team id key removed, when
   `parse_schedule` runs, then it returns exactly the games it returns for the original
   fixture (none of the added entries), and `REGULAR_SEASON_GAME_ID_PREFIX == "002"`.
9. Given the copy of criterion 8, when `parse_schedule` runs under `caplog` at DEBUG, then no
   log record is emitted and nothing is raised.
10. Given the schedule fixture, when it is parsed, then every returned `game_id` starts with
    `"002"` and every `home_team_id` and `away_team_id` is a non-zero `int`.

Fetch, retry, spacing (endpoint classes monkeypatched in
`nba_bot.providers.nba_api_provider`; no network):

11. Given `ScheduleLeagueV2` replaced by a fake whose `get_dict()` returns the schedule
    fixture and which records its constructor keyword arguments, when
    `NbaApiStatsProvider().get_season_schedule("2026-27")` runs, then it returns
    `parse_schedule(fixture, "2026-27")`, and the fake was constructed once with
    `season="2026-27"` and `timeout=30.0`.
12. Given `CommonAllPlayers` replaced the same way, when `get_players("2026-27")` runs, then it
    returns `parse_players(fixture)` and the fake was constructed with
    `is_only_current_season=1`, `season="2026-27"` and `timeout=30.0`.
13. Given a fake endpoint whose construction raises `requests.exceptions.Timeout` every time
    and a recording `sleep`, when `get_season_schedule` runs on
    `NbaApiStatsProvider(sleep=recorder)` as its first fetch, then the fake was constructed
    4 times, the recorded sleeps are exactly `[2.0, 4.0, 8.0]`, and `ProviderError` is raised
    whose `__cause__` is a `requests.exceptions.Timeout`.
14. Given a fake endpoint that raises `requests.exceptions.ConnectionError` once and then
    returns the fixture, when `get_players` runs as the provider's first fetch, then it
    returns the parsed fixture and the recorded sleeps are exactly `[2.0]`.
15. Given fakes that return instantly and a recording `sleep`, when `get_season_schedule` and
    then `get_players` are called on one provider, then no sleep was recorded before the
    first fetch, and the sleeps recorded between the two fetches sum to more than `0.6` and
    at most `0.7`.
16. Given a provider, when `get_teams()` is called twice and then `get_players` once, then no
    sleep is recorded at all (static teams are not a network fetch).
17. Given `nba_bot/providers/nba_api_provider.py`, when its source is searched, then it
    contains no `get_data_frames`, `get_data_frame` or `pandas`.

Malformed responses (R21; fresh provider with a recording `sleep`, so the call is its first
fetch):

18. Given `ScheduleLeagueV2` faked to return `{}`, when `get_season_schedule("2026-27")` runs,
    then it raises `ProviderError` whose message starts with
    `"get_season_schedule: malformed response: "` and whose `__cause__` is a `KeyError`, the
    fake was constructed exactly once, and no sleep was recorded.
19. Given `CommonAllPlayers` faked to return a copy of the players fixture whose result set
    has no `TEAM_ID` header (the header and that column removed from every row), and
    separately a copy with `PERSON_ID` set to `null` in one row, when `get_players("2026-27")`
    runs, then each raises `ProviderError` whose message starts with
    `"get_players: malformed response: "` and whose `__cause__` is a `KeyError`,
    `IndexError`, `TypeError` or `ValueError`, the fake was constructed exactly once, and no
    sleep was recorded.
20. Given `ScheduleLeagueV2` faked to return a copy of the schedule fixture with one `002`
    entry's `gameId` set to `null`, when `get_season_schedule` runs, then it raises
    `ProviderError` with a `"malformed response"` message and a `__cause__` that is a
    `KeyError`, `IndexError`, `TypeError` or `ValueError`, after exactly one construction.
21. Given `fetch_teams` monkeypatched on the provider to return `[{}]`, when `get_teams()`
    runs, then it raises `ProviderError` whose message starts with
    `"get_teams: malformed response: "` and whose `__cause__` is a `KeyError`.
22. Given `CommonAllPlayers` faked to return a copy of the players fixture with an empty row
    list, when `get_players` runs, then it returns `[]` and raises nothing.

Gates:

23. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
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
scheduled one. A season-type filter that keeps a playoff, play-in or Cup final game puts a
game the bot must not project (D9) into the store, where `plan_pregame` does not filter it
again. A parse error that escapes as `KeyError` instead of `ProviderError` stops ingest at
that resource (4.6). A wrong `team_id` puts a tracked player in the wrong game. Missing spacing
or retries makes stats.nba.com more likely to block the runner (design 7.1 risk 1).

## Effort

Medium (about 190 lines of code, plus two fixtures).
