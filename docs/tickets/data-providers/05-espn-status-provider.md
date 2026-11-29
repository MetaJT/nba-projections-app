# 05: `EspnStatusProvider`: injury status from the ESPN public injuries JSON

**Feature:** data-providers
**Status:** todo (blocked: architect question Q4 in the README)

> **Blocked.** Design 4.3 does not give the constructor (where `fetched_at` comes from, the
> session and timeout), what `game_date` does, which raw field is `detail`, what counts as
> "cannot be reached", whether the call is retried, the `source` value, or what happens when
> two injury entries match one player. These are Q4 (a) to (h) in the README. The criteria
> below cover only what the design defines; the TPM adds the ones marked "after Q4" once the
> architect answers, and Jordan signs off again.

## Goal

Build the status provider that returns one `PlayerStatus` for every tracked player from
one fetch of ESPN's public NBA injuries JSON, and never raises, so a status outage never
blocks posting (D1, D3).

## Scope

Design references: sections 4.3 (`StatusProvider` contract, `EspnStatusProvider`), 3.3
(`status_names`), 6.2 (`espn/` fixtures), D1, D2, D3, 7.1 (unofficial source risk).

1. `nba_bot/providers/espn_status_provider.py`, the only module that calls ESPN:
   - `EspnStatusProvider` with `get_statuses(players, game_date) -> dict[int, PlayerStatus]`
     (constructor after Q4 (a)).
   - Public `fetch_injuries() -> dict[str, Any]`: one HTTP GET of the injuries JSON through
     `requests` with a timeout; raises `ProviderError` (chained) on failure, so the probe
     command (ticket 06) can report an outage. The URL is a module constant.
   - Pure `parse_injuries(raw, players, fetched_at) -> dict[int, PlayerStatus]` that does
     the matching and mapping, tested against fixtures.
   - `get_statuses` = `fetch_injuries` then `parse_injuries`; if `fetch_injuries` raises
     `ProviderError`, every requested player gets level `UNKNOWN` and nothing is raised.
2. Matching: a player matches an injury entry when the entry's athlete name, normalized
   (Unicode NFKD, combining marks removed, casefolded, surrounding whitespace stripped),
   equals any of that player's `status_names` normalized the same way.
3. Mapping table kept in the module: `Out` to `OUT`, `Doubtful` to `DOUBTFUL`,
   `Questionable` and `Day-To-Day` to `QUESTIONABLE`, `Probable` to `PROBABLE`, any other
   text to `UNKNOWN`. A requested player with no matching entry is `AVAILABLE` with `detail`
   `None`. The mapping is confirmed against the saved fixture; if ESPN's status texts differ
   from this table, the ticket goes back to the TPM.
4. Fixtures: `tests/fixtures/espn/injuries_mixed.json` (tracked players listed as `Out`,
   `Questionable`, `Day-To-Day`, `Doubtful`, and at least one tracked player absent; at
   least one listed name with accents removed, for example `Luka Doncic`) and
   `tests/fixtures/espn/injuries_empty.json` (no tracked player listed). Captured from a
   local machine and trimmed, or hand-written from the documented shape (said in the pull
   request). No personal data beyond public player names and injury notes.
5. Unit tests with the fixtures and a fake `requests.Session`; no network.

## Out of scope

- Using the status in a post (feature 5), and storing it (`record_status`, feature 5).
- A second status source, or nba_api status data.
- Retrying the ESPN call, until Q4 (f) is answered.

## Acceptance criteria

1. Given `injuries_mixed.json` and the six tracked players from `config/bot.toml`, when
   `parse_injuries(raw, players, fetched_at)` runs, then the result has exactly the six
   player ids as keys, and each value's `player_id` equals its key and `fetched_at` equals
   the argument.
2. Given `injuries_mixed.json`, when it is parsed, then the player listed `Out` is `OUT`,
   `Doubtful` is `DOUBTFUL`, `Questionable` is `QUESTIONABLE`, `Day-To-Day` is
   `QUESTIONABLE`, and every tracked player not listed is `AVAILABLE` with `detail` `None`.
3. Given a copy of the mixed fixture with one tracked player's status text changed to
   `Probable`, and another copy with it changed to `Suspended`, when each is parsed, then
   that player is `PROBABLE` and `UNKNOWN` respectively.
4. Given a fixture entry whose athlete name is written without accents (`Luka Doncic`) and
   one written in a different letter case, when parsed against config players whose
   `status_names` hold the accented or differently cased form, then both players are
   matched (not `AVAILABLE`).
5. Given `injuries_empty.json`, when it is parsed with the six tracked players, then all six
   are `AVAILABLE`.
6. Given a fake session whose `get` returns the mixed fixture with status 200, when
   `get_statuses(players, game_date)` runs, then it returns `parse_injuries` of the fixture
   for those players, the fake `get` was called exactly once with the module's URL constant,
   and a `timeout` keyword was passed.
7. Given a fake session whose `get` raises `requests.exceptions.ConnectionError`, and
   separately one that raises `requests.exceptions.Timeout`, when `get_statuses` runs, then
   it raises nothing and returns every requested player with level `UNKNOWN`.
8. Given the cases of criterion 7, when `fetch_injuries()` is called directly, then it raises
   `ProviderError` whose `__cause__` is the `requests` exception.
9. Given an empty `players` sequence, when `get_statuses` runs with the fake session of
   criterion 6, then it returns an empty dict.
10. Given a test module that assigns an `EspnStatusProvider` to a variable annotated
    `StatusProvider`, when `mypy` strict runs, then it reports no error.
11. Given every `.py` file under `nba_bot/`, when searched, then the ESPN host name appears
    only in `nba_bot/providers/espn_status_provider.py`.
12. (after Q4) Constructor and the source of `fetched_at` (a), use of `game_date` (b), the
    raw field read as `detail` (c), which responses count as "cannot be reached": non-2xx,
    a body that is not JSON, JSON without the expected structure (d), the `source` value
    (e), retries (f), two entries matching one player (g), and the URL (h).
13. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
    `pytest` run, then all pass and coverage stays at or above 80%.

## Dependencies

02 (`StatusProvider`, `ProviderError`). Order: after 04, so the provider tickets land
together before the probe command.

## Files likely touched

- `nba_bot/providers/espn_status_provider.py`
- `tests/fixtures/espn/injuries_mixed.json`, `tests/fixtures/espn/injuries_empty.json`
- `tests/unit/test_espn_status_provider.py`

## Blast radius

A wrong match leaves an injured player `AVAILABLE`, so a projection posts with no flag; a
wrong mapping can turn `OUT` into a flagged projection instead of an out notice (D2). A
`get_statuses` that raises would block every pre-game post during an ESPN outage, which D3
forbids.

## Effort

Small (about 100 lines of code, plus two fixtures).
