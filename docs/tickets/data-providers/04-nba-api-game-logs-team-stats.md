# 04: `NbaApiStatsProvider`: player game logs and team stats

**Feature:** data-providers
**Status:** todo (blocked: architect questions Q2 and Q3 in the README)

> **Blocked.** The builder does not start until the architect answers Q2 (a log row with a
> null stat or an unknown opponent abbreviation, and a team present in only one of the two
> team-stats responses) and Q3 (a response missing an expected field). The TPM then adds the
> criteria marked "after Q2" and "after Q3" and asks Jordan to sign off again.

## Goal

Complete `NbaApiStatsProvider` with league-wide player game logs and team stats, so it
satisfies `StatsProvider` and one full ingest is five network calls.

## Scope

Design references: sections 3.2 (`player_game_logs`, `team_stats`), 4.1, 4.3 (signatures,
recommended sources, "each ingest is five network calls"), 6.2, D9.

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
2. Pure `parse_player_game_logs(raw, season, teams_by_abbr)` (one `PlayerGameLog` per row):
   `game_id`, `player_id`, `team_id`, `season` (argument), `game_date` (`GAME_DATE`),
   `minutes` (`MIN`, as float), the sixteen integer stats from the columns of the same name
   (`PTS`, `REB`, `AST`, `OREB`, `DREB`, `FGM`, `FGA`, `FG3M`, `FG3A`, `FTM`, `FTA`, `STL`,
   `BLK`, `TOV`, `PF`, `PLUS_MINUS`). From `MATCHUP`: `"XXX vs. YYY"` is a home game and
   `"XXX @ YYY"` an away game; `opponent_team_id = teams_by_abbr["YYY"]`.
3. Pure `parse_team_stats(advanced_raw, opponent_raw, season)`: one `TeamSeasonStats` per
   team, joined on `TEAM_ID`: `games_played` (`GP`), `pace` (`PACE`), `def_rating`
   (`DEF_RATING`) from advanced; `opp_pts_per100`, `opp_reb_per100`, `opp_ast_per100`
   (`OPP_PTS`, `OPP_REB`, `OPP_AST`) from opponent; `season` the argument. Ordered by
   `team_id`.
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
- Behaviour for null stats, unknown abbreviations, mismatched team lists and malformed
  responses until Q2 and Q3 are answered.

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
12. (after Q2) Behaviour for a log row with a null stat or an opponent abbreviation not in
    `teams_by_abbr`, and for a `TEAM_ID` present in only one of the two team-stats
    responses.
13. (after Q3) What `get_player_game_logs` and `get_team_stats` raise when a response is
    missing an expected key or result set.
14. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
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
the wrong id give one team another's defense. Extra network calls raise the block risk on
GitHub runners (design 7.1).

## Effort

Medium (about 120 lines of code, plus three fixtures).
