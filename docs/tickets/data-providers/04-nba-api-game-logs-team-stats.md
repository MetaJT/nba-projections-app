# 04: `NbaApiStatsProvider`: player game logs and team stats

**Feature:** data-providers
**Status:** merged (PR #23)

> Q2 and Q3 are answered by design R20 (bad rows) and R21 (malformed responses), section
> 4.3. Criteria 12 to 22 implement them.

## Goal

Complete `NbaApiStatsProvider` with league-wide player game logs and team stats, so it
satisfies `StatsProvider` and one full ingest is five network calls.

## Scope

Design references: sections 3.2 (`player_game_logs`, `team_stats`), 4.1, 4.3 (signatures,
recommended sources, "each ingest is five network calls", "Bad rows" R20, "Malformed
responses" R21), 6.2, D9.

1. In `nba_bot/providers/nba_api_provider.py`:
   - `fetch_player_game_logs(season, season_type) -> dict[str, Any]`:
     `LeagueGameLog(player_or_team_abbreviation="P", season=season,
     season_type_all_star=season_type, timeout=timeout_s)`.
   - `fetch_team_stats(season, season_type) -> tuple[dict[str, Any], dict[str, Any]]`
     (advanced, opponent): two `LeagueDashTeamStats` calls, one with
     `measure_type_detailed_defense="Advanced"` and one with
     `measure_type_detailed_defense="Opponent"` and `per_mode_detailed="Per100Possessions"`,
     both with `season`, `season_type_all_star=season_type` and `timeout`.
   - `get_player_game_logs(season, season_type)`: builds `teams_by_abbr` from
     `parse_teams(fetch_teams())` (no network), then `parse_player_game_logs`.
   - `get_team_stats(season, season_type)`: `parse_team_stats(advanced, opponent, season)`.
   - Each of the three network calls goes through the same retry and spacing as ticket 03.
   - Both methods follow R21 exactly as ticket 03 does: fetch inside `with_retries`, parse
     after it; `KeyError`, `IndexError`, `TypeError` or `ValueError` from the parse step
     becomes `ProviderError("<method>: malformed response: <exc>")` chained `from` it, not
     retried; a `ProviderError` from the parse function passes through unchanged.
2. Pure `parse_player_game_logs(raw, season, teams_by_abbr)` (one `PlayerGameLog` per row):
   `game_id`, `player_id`, `team_id`, `season` (argument), `game_date` (`GAME_DATE`),
   `minutes` (`MIN`, as float), the sixteen integer stats from the columns of the same name
   (`PTS`, `REB`, `AST`, `OREB`, `DREB`, `FGM`, `FGA`, `FG3M`, `FG3A`, `FTM`, `FTA`, `STL`,
   `BLK`, `TOV`, `PF`, `PLUS_MINUS`). From `MATCHUP`: `"XXX vs. YYY"` is a home game and
   `"XXX @ YYY"` an away game; `opponent_team_id = teams_by_abbr["YYY"]`. Bad rows (R20):
   - A null in `MIN` or any of the sixteen stat columns: the row is skipped and one WARNING
     is logged for it naming its `GAME_ID`, `PLAYER_ID` and the first null column; the
     other rows are returned. Nulls in columns not stored (for example `FG_PCT`) are
     ignored.
   - An opponent abbreviation not in `teams_by_abbr`, or a `MATCHUP` with neither
     `" vs. "` nor `" @ "`: raises `ProviderError` naming the abbreviation (or the
     `MATCHUP` text) and the `GAME_ID`.
   - A null or missing `GAME_ID`, `PLAYER_ID`, `TEAM_ID`, `GAME_DATE` or `MATCHUP` is a
     malformed response (R21), not a skipped row: the parse raises one of the four R21
     types.
   - An empty row list parses to `[]`.
3. Pure `parse_team_stats(advanced_raw, opponent_raw, season)`: one `TeamSeasonStats` per
   team, joined on `TEAM_ID`: `games_played` (`GP`), `pace` (`PACE`), `def_rating`
   (`DEF_RATING`) from advanced; `opp_pts_per100`, `opp_reb_per100`, `opp_ast_per100`
   (`OPP_PTS`, `OPP_REB`, `OPP_AST`) from opponent; `season` the argument. Ordered by
   `team_id`. Bad rows (R20 rule 3): a `TEAM_ID` in one response and not the other, a
   `TEAM_ID` twice in one response, or a null in `GP`, `PACE`, `DEF_RATING`, `OPP_PTS`,
   `OPP_REB` or `OPP_AST` raises `ProviderError` naming the team id(s). Both row lists
   empty parses to `[]` (R20 rule 5).
4. Columns are found by header name, never by position.
5. Fixtures (design 6.2), captured and trimmed as in ticket 03 (or hand-written, said in the
   pull request): `tests/fixtures/nba_api/league_game_log_players.json` (about two weeks,
   all six tracked players and their opponents' players, at least one tracked player with
   fewer than 5 games, at least one home and one away row);
   `league_dash_team_stats_advanced.json` and
   `league_dash_team_stats_opponent_per100.json` (all 30 teams each).
6. Unit tests with the fixtures and fakes; no network.

## Out of scope

- Ingest and store writes (ticket 07). League averages (feature 4).
- Any other nba_api endpoint, or a fallback source.
- Storing a default for a bad row, or skipping a bad team-stats row (R20 rules 2 and 3
  make those failures of the whole resource).

## Acceptance criteria

1. Given `tests/fixtures/nba_api/league_game_log_players.json` and the 30 teams from
   `parse_teams(fetch_teams())` as `teams_by_abbr`, when `parse_player_game_logs(raw,
   season, teams_by_abbr)` runs, then it returns one `PlayerGameLog` per row, every
   `season` equals the argument, every `(game_id, player_id)` is distinct, and every
   `minutes` is a `float`.
2. Given the game-log fixture, when it is parsed, then for every row whose `MATCHUP`
   contains ` vs. ` the log has `is_home` `True`, for every row whose `MATCHUP` contains
   ` @ ` it has `is_home` `False`, and `opponent_team_id` is the id of the abbreviation after
   the separator; the fixture has at least one of each.
3. Given one row named in the pull request, when it is parsed, then every one of the
   twenty-four `PlayerGameLog` fields equals the raw row's value (with `game_date` as a
   `date`, `is_home` and `opponent_team_id` from `MATCHUP`).
4. Given the game-log fixture and `config/bot.toml`, when the logs are grouped by
   `player_id`, then all six tracked players have at least one log, and at least one tracked
   player has between 1 and 4 logs.
5. Given the two team-stats fixtures, when `parse_team_stats(advanced, opponent, season)`
   runs, then it returns 30 `TeamSeasonStats` ordered by `team_id`, with distinct ids, and
   for the team named in the pull request every field equals the matching raw value
   (`GP`, `PACE`, `DEF_RATING` from advanced; `OPP_PTS`, `OPP_REB`, `OPP_AST` from opponent).
6. Given copies of the game-log and both team-stats fixtures with headers and row values
   permuted the same way, when they are parsed, then the results equal those for the
   originals.
7. Given `LeagueGameLog` replaced in `nba_bot.providers.nba_api_provider` by a fake that
   returns the fixture and records its keyword arguments, when
   `get_player_game_logs("2026-27", "Regular Season")` runs, then it returns the parsed
   fixture, and the fake was constructed once with `player_or_team_abbreviation="P"`,
   `season="2026-27"`, `season_type_all_star="Regular Season"` and `timeout=30.0`.
8. Given `LeagueDashTeamStats` replaced by a fake that returns the advanced fixture when
   constructed with `measure_type_detailed_defense="Advanced"` and the opponent fixture when
   constructed with `"Opponent"`, when `get_team_stats("2026-27", "Regular Season")` runs,
   then it returns the parsed pair, the fake was constructed exactly twice, and the
   `"Opponent"` call had `per_mode_detailed="Per100Possessions"`; both calls had
   `season_type_all_star="Regular Season"` and `timeout=30.0`.
9. Given all five endpoint classes replaced by counting fakes, when `get_season_schedule`,
   `get_teams`, `get_players`, `get_player_game_logs` and `get_team_stats` are each called
   once on one provider, then exactly five endpoint constructions happened in total, and a
   recording `sleep` shows a spacing wait before each of the last four network fetches and
   none before the first.
10. Given a fake `LeagueGameLog` that always raises `requests.exceptions.Timeout`, when
    `get_player_game_logs` runs, then it raises `ProviderError` after 4 constructions.
11. Given a test module that assigns `NbaApiStatsProvider()` to a variable annotated
    `StatsProvider`, when `mypy` strict runs, then it reports no error.

Bad rows (R20; pure parse functions, fixture copies made in the test):

12. Given a copy of the game-log fixture with `PTS` set to `null` in one row, when
    `parse_player_game_logs` runs under `caplog`, then it returns the parse of every other
    row (equal to the original result minus that row's log), and exactly one WARNING record
    was logged whose message contains that row's `GAME_ID`, its `PLAYER_ID` and `PTS`.
13. Given a copy of the game-log fixture with `MIN` set to `null` in one row, and a separate
    copy with both `MIN` and `REB` set to `null` in one row, when each is parsed, then that
    row is missing from the result and exactly one WARNING record was logged for it.
14. Given a copy of the game-log fixture with `FG_PCT` set to `null` in one row, when it is
    parsed, then the result equals the result for the original fixture and no WARNING was
    logged.
15. Given a copy of the game-log fixture with one `MATCHUP` changed to `"DEN vs. XYZ"`, when
    `parse_player_game_logs` runs, then it raises `ProviderError` whose message contains
    `XYZ` and that row's `GAME_ID`.
16. Given a copy of the game-log fixture with one `MATCHUP` changed to `"DEN - LAL"`, when it
    is parsed, then it raises `ProviderError` whose message contains `DEN - LAL` and that
    row's `GAME_ID`.
17. Given copies of the two team-stats fixtures where (a) one team's row is removed from the
    opponent response, (b) one team's row is removed from the advanced response, (c) one
    row of the advanced response is duplicated, and (d) `PACE` is `null` for one team (and,
    separately, `OPP_AST` is `null` for one team), when `parse_team_stats` runs on each,
    then each raises `ProviderError` whose message contains the affected `TEAM_ID`.
18. Given a copy of the advanced team-stats fixture with a column it does not read (for
    example `W`) set to `null` for one team, when `parse_team_stats` runs, then it returns
    the same 30 records as for the original.
19. Given copies of the game-log fixture and both team-stats fixtures whose row lists are
    empty (headers kept), when they are parsed, then `parse_player_game_logs` returns `[]`
    and `parse_team_stats` returns `[]`, and nothing is raised or logged at WARNING.

Through the provider (fresh `NbaApiStatsProvider(sleep=recorder)`, endpoint fakes as in
criteria 7 and 8, the call is the provider's first fetch):

20. Given `LeagueGameLog` faked to return the criterion 15 copy, when
    `get_player_game_logs("2026-27", "Regular Season")` runs, then it raises the parse
    function's `ProviderError` unchanged (its message contains `XYZ` and does not contain
    `malformed response`), the fake was constructed exactly once, and no sleep was
    recorded. The same holds for `get_team_stats` with the advanced fixture and the criterion
    17 (a) opponent copy, except that the fake was constructed exactly twice (one per
    measure type) and the only sleep recorded is the one spacing wait before the second
    fetch (at most `0.7`; no backoff).
21. Given `LeagueGameLog` faked to return `{"resultSets": []}`, and separately a copy of the
    game-log fixture with `PLAYER_ID` set to `null` in one row, when `get_player_game_logs`
    runs, then each raises `ProviderError` whose message starts with
    `"get_player_game_logs: malformed response: "` and whose `__cause__` is a `KeyError`,
    `IndexError`, `TypeError` or `ValueError`, the fake was constructed exactly once, and no
    sleep was recorded.
22. Given `LeagueDashTeamStats` faked to return `{}` (a body without `resultSets`) for both
    measure types, and separately the advanced fixture for `"Advanced"` and `{}` for
    `"Opponent"`, when `get_team_stats` runs, then each raises `ProviderError` whose message
    starts with `"get_team_stats: malformed response: "` and whose `__cause__` is a
    `KeyError`, `IndexError`, `TypeError` or `ValueError`, the fake was constructed exactly
    twice, and no backoff sleep was recorded (only the one spacing wait before the second
    fetch, at most `0.7`).

Gates:

23. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

03 (provider class, retry and spacing, `parse_teams`).

## Files likely touched

- `nba_bot/providers/nba_api_provider.py`
- `tests/fixtures/nba_api/league_game_log_players.json`,
  `league_dash_team_stats_advanced.json`, `league_dash_team_stats_opponent_per100.json`
- `tests/unit/test_nba_api_provider_logs_team_stats.py`

## Blast radius

These are the only inputs of the baseline model (feature 4): a swapped column, a wrong
home/away reading, or minutes read as an int changes every projection. Team stats joined on
the wrong id give one team another's defense. A null row that is stored as zeros instead of
skipped drags a player's averages down; a partial team-stats snapshot skews the league
averages (4.5). A parse error that escapes as `KeyError` stops ingest at that resource. Extra network calls raise the block risk on
GitHub runners (design 7.1).

## Effort

Medium (about 180 lines of code, plus three fixtures).
