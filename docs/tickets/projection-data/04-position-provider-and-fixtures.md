# 04: `PositionProvider`, `PlayerIndex` fetch and parse, and the hand-made position fixtures

**Feature:** projection-data
**Status:** merged

> **Amended after pull request #42 for design revision R32** (4.3 parse rule 4): for a
> `PERSON_ID` listed more than once, the first row with a readable position wins, not simply
> the first row, and the skipped count counts players left with no readable row, not rows.
> Changed: Scope item 2 and criteria 4, 5, 7 and 9 (9 only says "per distinct `PERSON_ID`"
> instead of "per row"). No fixture requirement changed: the design asks for no duplicate-id
> row in the fixtures, so criteria 5 and 7 build their own rows. Pull request #42 was built to the old
> wording ("the first row wins even if unreadable") and goes back to the builder for this.

> **The fixtures in this ticket are hand-made, not captured.** Design 6.2 says the
> `player_index*.json` fixtures and the past-season game log are "captured with the probe".
> No worker in this factory can reach stats.nba.com (builders and validators run where it is
> blocked, and tests never call live sources), and only Jordan can run the probe. So the
> builder writes the three fixtures by hand from the documented nba_api response shape,
> labels every hand-made value in each fixture's `meta.note` (docs/standards/testing.md
> "Saved sample data"), and adds one docs/factory/warnings.md row saying they still need
> confirming with the probe. Jordan confirms them with the probe before this feature merges
> into `main` (design 7.3 item 3; see the README). If the probe shows a different result set
> name, different headers, or position texts the parse rules do not read, this ticket's work
> comes back to the TPM (design 4.3 "Source" and "Parse rules").

## Goal

The bot can ask nba_api's `PlayerIndex` endpoint for every listed player's position in any
season, through a provider protocol of its own, and turn it into `PlayerPosition` records.

## Scope

Design references: sections 2.2, 4.1 additions, 4.3 ("Positions and past seasons": the
protocol, `NbaApiStatsProvider` additions, "Source", "Parse rules", "Two positions"; R21 for
malformed responses), 6.2 (the three feature 4 fixture rows), 7.1 (position source risk),
7.3 item 3.

Ownership:

- **Builder-owned:** the product files below; the three new fixtures; a new
  `tests/unit/test_nba_api_provider_positions.py`; the warnings.md row (item 5).
- **Validator-owned:** a new `tests/functional/test_position_provider_criteria.py`. No
  existing validator test needs a change (`StatsProvider` and its pinned method set are not
  changed).

1. **`nba_bot/providers/base.py`:** add `PositionProvider(Protocol)` with exactly one method,
   `get_player_positions(self, season: str) -> list[PlayerPosition]`, and the design's
   comment (every listed player whose position parses; raises only `ProviderError` under the
   R21 rules). `StatsProvider` and `StatusProvider` are unchanged.
2. **`nba_bot/providers/nba_api_provider.py`:**
   - `fetch_player_positions(season) -> dict[str, Any]`: one
     `PlayerIndex(season=season, league_id="00", timeout=self.timeout_s).get_dict()` call
     through `self._fetch` (spaced and retried like every other fetch).
   - `get_player_positions(season) -> list[PlayerPosition]`: fetch, then parse through
     `self._parse("get_player_positions", ...)` (R21: `KeyError`, `IndexError`, `TypeError`,
     `ValueError` become `ProviderError`, chained, not retried).
   - Pure `parse_position(text: str) -> tuple[PositionGroup, ...]` and
     `parse_player_positions(raw: Mapping[str, Any], season: str) -> list[PlayerPosition]`
     per design 4.3 "Parse rules" 1 to 4: result set `PlayerIndex`, columns `PERSON_ID` and
     `POSITION` by header name; split on `-`, strip and case-fold each part; `g`/`guard`,
     `f`/`forward`, `c`/`center` map to `G`, `F`, `C`; repeats dropped, source order kept;
     empty or null text, or any part that does not map, gives `()`. Rows are read in
     document order, and for each `PERSON_ID` the **first row whose position is readable**
     (does not give `()`) wins (R32); rows for that id before it (unreadable) and after it
     (readable or not) are dropped, and an id whose rows are all unreadable gives no
     `PlayerPosition`. The output holds at most one `PlayerPosition` per id, in the order of
     each id's winning row. One WARNING per call gives the skipped count, which counts
     **player ids left with no readable row, once each**, not rows (a dropped duplicate row
     of an id that has a winner is never counted); it is logged only when that count is
     above 0 (R31). A null or non-int `PERSON_ID` is malformed (`TypeError`).
     `position_raw` is the source text as given; `season` is the argument.
3. **`tests/fixtures/nba_api/player_index.json`** (hand-made). The raw response shape of
   nba_api 1.12.0's `PlayerIndex`: top-level `resource` `"playerindex"`, `parameters` with
   `Season` `"2026-27"` and `LeagueID` `"00"`, and `resultSets` holding one result set named
   `PlayerIndex` whose `headers` are exactly
   `nba_api.stats.endpoints.PlayerIndex.expected_data["PlayerIndex"]`, in that order. Rows:
   the 6 tracked players of `config/bot.toml`, every `PLAYER_ID` in
   `tests/fixtures/nba_api/league_game_log_players.json` (names and team ids taken from that
   fixture), at least one two-position row (for example `"F-C"`), one word-form row (for
   example `"Guard-Forward"`), one row with `POSITION` `""` and one with `POSITION` `null`.
   The builder may generate the rows with a script (not committed) and assigns the `POSITION`
   values by hand; they are placeholders, not real positions.
4. **`tests/fixtures/nba_api/player_index_2023-24.json`** (hand-made). The same shape with
   `Season` `"2023-24"`, one row for every player in the past-season log fixture below, and
   no other rows. **`tests/fixtures/nba_api/league_game_log_players_2023-24.json`**
   (hand-made). The raw `LeagueGameLog` shape of the existing
   `league_game_log_players.json` (same top-level keys, same `headers` in the same order,
   `parameters` with `Season` `"2023-24"` and `SeasonType` `"Regular Season"`), holding
   every player row of two or three games in which one tracked player played: game ids
   starting `00223`, `SEASON_ID` `"22023"`, `GAME_DATE` between 2023-10-24 and 2024-04-14,
   and `MATCHUP` texts using abbreviations from nba_api's static team list.
5. **Labels and warnings.** Each of the three fixtures has a top-level `"meta": {"note":
   ...}` that starts with `HAND-MADE`, says the file was written by hand and not captured
   because no worker can reach stats.nba.com, names the source of its shape (nba_api 1.12.0
   `PlayerIndex.expected_data` for the two `player_index` files; the captured
   `league_game_log_players.json` for the past-season log), says which values are invented
   (every `POSITION`; every stat, date and game id in the past-season log), and says it must
   be confirmed with the probe before feature 4 merges into `main` (design 7.3 item 3). The
   builder adds one row to docs/factory/warnings.md, ticket `projection-data/04`, naming the
   three files and saying the shape and values still need confirming with the probe.

## Out of scope

- The probe's position steps and saving these files from the probe (ticket 05).
- Storing positions, the backfill and the `positions` command (tickets 03 and 07).
- `CommonTeamRoster` (the design's fallback; choosing it sends this ticket back to the TPM).
- Any change to `StatsProvider`, `parse_player_game_logs` or the existing fixtures.

## Acceptance criteria

Protocol:

1. Given `nba_bot.providers.base`, when `PositionProvider`'s public members are listed, then
   they are exactly `{"get_player_positions"}`, its signature is `(self, season: str) ->
   list[PlayerPosition]`, and `StatsProvider`'s public members are still exactly the five
   built methods.
2. Given `p: PositionProvider = NbaApiStatsProvider()` and `s: StatsProvider =
   NbaApiStatsProvider()` in a scratch module, when `mypy --strict` checks it, then it passes;
   and constructing `NbaApiStatsProvider()` opens no socket.

`parse_position`:

3. Given `parse_position`, when called on each input below, then it returns exactly the
   tuple shown, each element a `PositionGroup`: `"F-C"` -> `(F, C)`; `"Guard-Forward"` ->
   `(G, F)`; `"C"` -> `(C,)`; `"C-F"` -> `(C, F)`; `" g - F "` -> `(G, F)`; `"CENTER"` ->
   `(C,)`; `"G-G"` -> `(G,)`; `"F-Forward"` -> `(F,)`; `""` -> `()`; `"G-X"` -> `()`;
   `"F-"` -> `()`; `"PG"` -> `()`.

`parse_player_positions` (on the fixture or a copy of it):

4. Given `player_index.json`, when `parse_player_positions(raw, "2026-27")` runs, then it
   returns exactly one `PlayerPosition` for each distinct `PERSON_ID` that has at least one
   row whose `POSITION` parses to a non-empty tuple, in the order of each id's winning row
   (its first readable row), each with `season == "2026-27"`, `position_raw` equal to the
   winning row's `POSITION` text, and `groups == parse_position(position_raw)` computed by
   hand in the test for at least the two-position and the word-form rows; no id whose rows
   are all `""` or `null` appears.
5. Given rows, in this order, `(1, "")`, `(1, null)`, `(2, "C")`, `(3, "X")`,
   `(4, "")`, `(4, "G")` in a copy of `player_index.json`'s shape, when
   `parse_player_positions` runs under `caplog`, then exactly one WARNING record is logged
   and its message contains the count `2` (ids 1 and 3 have no readable row; id 1 counts
   once although it has two unreadable rows, and id 4 is not counted because its second
   row wins), not `3` or `4` (counts of unreadable rows); and given `player_index.json`
   itself, the WARNING's count equals the number of distinct `PERSON_ID`s with no readable
   row, computed in the test from the fixture's rows.
6. Given a copy of `player_index.json` whose `headers` (and every row's values) are put in a
   different column order, when `parse_player_positions` runs, then the result equals the
   result for the original file.
7. Given copies of `player_index.json`'s shape holding only the rows listed, when
   `parse_player_positions(raw, "2026-27")` runs under `caplog`, then:
   (a) rows `(7, "")`, `(7, "F-C")` give exactly
   `[PlayerPosition(7, "F-C", (F, C), "2026-27")]` and no WARNING record (skipped count
   0: an unreadable row before the winner is dropped, not counted);
   (b) rows `(7, "G")`, `(7, "F-C")` give exactly `[PlayerPosition(7, "G", (G,),
   "2026-27")]` (when both are readable, the first still wins) and no WARNING record;
   (c) rows `(7, "G")`, `(7, "")` give exactly `[PlayerPosition(7, "G", (G,), "2026-27")]`
   and no WARNING record (an unreadable row after the winner is dropped, not counted);
   (d) rows `(7, "")`, `(7, null)`, `(7, "X")` give `[]` and one WARNING record whose count
   is `1`;
   (e) rows `(5, "")`, `(6, "C")`, `(5, "F")`, `(8, "G")` give exactly the ids `[6, 5, 8]`
   in that order (output order is each id's winning row: id 5 wins at the third row, after
   id 6), with id 5 at `(F,)`, and no WARNING record.
8. Given a copy with `rowSet` empty, when `parse_player_positions` runs under `caplog`,
   then it returns `[]`, raises nothing, and logs no WARNING record.
9. Given a copy of `player_index.json` without its `""` and `null` rows and without any row
   whose `POSITION` parses to `()` (so nothing is skipped), when `parse_player_positions`
   runs under `caplog`, then it returns one `PlayerPosition` per distinct `PERSON_ID` and
   logs no WARNING record (R31).
10. Given a copy (a) without a result set named `PlayerIndex`, (b) without the `POSITION`
   header, (c) with one `PERSON_ID` `null`, (d) with one `PERSON_ID` the string `"203999"`,
   when `parse_player_positions` runs, then (a) and (b) raise `KeyError` and (c) and (d)
   raise `TypeError`.

`fetch_player_positions` and `get_player_positions` (`PlayerIndex` in the module replaced by a
recording fake; a recording `sleep`):

11. Given a provider with `timeout_s=12.5`, when `fetch_player_positions("2023-24")` runs,
    then the fake was constructed exactly once with `season="2023-24"`, `league_id="00"` and
    `timeout=12.5`, and the method returns the fake's `get_dict()` value unchanged.
12. Given a fake that raises `requests.exceptions.ConnectionError` twice and then returns
    the fixture, when `get_player_positions("2026-27")` runs with the default `RetryPolicy`,
    then the fake was constructed 3 times, the backoff sleeps were `[2.0, 4.0]`, and the
    result equals `parse_player_positions(fixture, "2026-27")`.
13. Given a provider that has just run `get_players` (fake `CommonAllPlayers`), when
    `get_player_positions` runs immediately after, then one spacing sleep greater than 0 and
    at most `min_interval_s` is recorded before the `PlayerIndex` fake is constructed.
14. Given fakes returning each of the four malformed copies of criterion 10, when
    `get_player_positions` runs, then it raises `ProviderError` whose message starts with
    `get_player_positions: malformed response:` and whose `__cause__` is the `KeyError` or
    `TypeError`, the fake was constructed exactly once, and no backoff sleep was recorded.

Fixtures:

15. Given `player_index.json` and `player_index_2023-24.json`, when they are loaded, then each
    has exactly one result set, named `PlayerIndex`, whose `headers` equal
    `PlayerIndex.expected_data["PlayerIndex"]` from the installed nba_api; every row has as
    many values as there are headers; and `parameters["Season"]` is `"2026-27"` and
    `"2023-24"` respectively.
16. Given `player_index.json`, when its `PERSON_ID`s are collected, then they include the six
    tracked player ids of `config/bot.toml` and every `PLAYER_ID` of
    `league_game_log_players.json`; and at least one row's `POSITION` parses to two groups,
    one is a word form (contains `Guard`, `Forward` or `Center`), one is `""` and one is
    `null`.
17. Given `league_game_log_players_2023-24.json`, when it is loaded, then its result set
    `headers` equal those of `league_game_log_players.json` exactly; it holds 2 or 3 distinct
    `GAME_ID`s, each starting `00223`, each with rows for both teams; each game has a row for
    at least one tracked player; and
    `parse_player_game_logs(raw, "2023-24", {t.abbr: t.team_id for t in
    parse_teams(static_teams.get_teams())})` returns one log per row (no row skipped, no
    `ProviderError`), each with `season == "2023-24"` and a `game_date` between 2023-10-24
    and 2024-04-14.
18. Given `player_index_2023-24.json` and `league_game_log_players_2023-24.json`, when their
    player ids are compared, then the set of `PERSON_ID`s equals the set of `PLAYER_ID`s.
19. Given each of the three new fixtures, when its `meta` is read, then `meta` has exactly
    the key `note`, the note starts with `HAND-MADE`, contains `not captured`, contains
    `7.3 item 3`, and names its shape source (`PlayerIndex.expected_data` for the two
    `player_index` files, `league_game_log_players.json` for the past-season log); and
    docs/factory/warnings.md has a row whose ticket column is `projection-data/04` and whose
    file column names all three fixtures.
20. Given `nba_bot/`, when every module is scanned for imports, then only
    `nba_bot/providers/nba_api_provider.py` imports `nba_api` (the existing rule still holds
    with `PlayerIndex` added).
21. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

03 (`PositionGroup`, `PlayerPosition`); 02 (spacing from the end of the last call, which
criterion 13 relies on).

## Files likely touched

- `nba_bot/providers/base.py`, `nba_bot/providers/nba_api_provider.py`
- Builder: `tests/fixtures/nba_api/player_index.json`,
  `tests/fixtures/nba_api/player_index_2023-24.json`,
  `tests/fixtures/nba_api/league_game_log_players_2023-24.json` (all new, hand-made),
  `tests/unit/test_nba_api_provider_positions.py` (new), docs/factory/warnings.md (one row)
- Validator: `tests/functional/test_position_provider_criteria.py` (new)

## Blast radius

The parse rules decide which players count in position defense for the full model
(feature 5); a parse that drops valid texts removes them silently (they count only in team
numbers), one that misreads them biases the position factors. The hand-made fixtures make
every test here pass whether or not the live `PlayerIndex` looks like this, which is why the
probe check before the merge into `main` is required, not optional.

## Effort

Medium (about 110 changed lines of code, plus the three hand-made fixtures).
