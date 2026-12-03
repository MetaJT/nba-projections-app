# 05: `EspnStatusProvider`: injury status from the ESPN public injuries JSON

**Feature:** data-providers
**Status:** merged (PR #24, after 2 rounds)

> Q4 is answered by design R22 (section 4.3, "`EspnStatusProvider` details"). **Stop
> condition (R22 rules 3 and 9):** the builder captures the fixture first. If the captured
> ESPN response does not have the shape this ticket reads (top-level `"injuries"` list of
> team objects, each with an `"injuries"` list of entries; `entry["athlete"]["displayName"]`,
> `entry["status"]`, `entry["details"]` with `side`, `type`, `detail`), if the URL differs,
> or if the status texts differ from the mapping table, the builder stops before building
> and the ticket goes back to the TPM.

## Goal

Build the status provider that returns one `PlayerStatus` for every tracked player from
one fetch of ESPN's public NBA injuries JSON, and never raises, so a status outage never
blocks posting (D1, D3).

## Scope

Design references: sections 4.3 (`StatusProvider` contract, `EspnStatusProvider`, R22
rules 1 to 9), 3.3 (`status_names`), 6.2 (`espn/` fixtures), D1, D2, D3, 7.1 (unofficial
source risk).

1. `nba_bot/providers/espn_status_provider.py`, the only module that calls ESPN, with the
   design 4.3 R22 signatures:
   - Module constants `ESPN_INJURIES_URL =
     "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"` and
     `SOURCE = "espn"`.
   - `EspnStatusProvider(clock: Clock, session: requests.Session | None = None,
     timeout_s: float = 15.0)`; `None` makes a new `requests.Session()`. The constructor
     opens no socket.
   - Public `fetch_injuries() -> dict[str, Any]`: one GET of `ESPN_INJURIES_URL` with no
     query parameters and `timeout=timeout_s`, no retries. Raises `ProviderError` (chained)
     for any `requests.exceptions.RequestException`, a non-2xx status, or a body that is
     not JSON.
   - Pure `parse_injuries(raw, players, fetched_at) -> dict[int, PlayerStatus]`. Raises
     `ProviderError` if `raw` is not an object or its `"injuries"` is missing or not a list.
     Below the top level: a team object or entry that is not an object, or an entry without
     a string athlete name, is ignored; a matched entry whose status is missing or not a
     string maps to `UNKNOWN`. It catches its own `KeyError`, `TypeError`, `AttributeError`
     and `ValueError`, so it raises nothing but `ProviderError`.
   - `get_statuses(players, game_date)`: `fetch_injuries`, then `fetched_at = clock.now()`
     (read once, right after `fetch_injuries` returns or raises), then `parse_injuries`. If
     either step raises `ProviderError`, it logs one WARNING and returns every requested
     player as `UNKNOWN` with `detail` `None`; it catches only `ProviderError` and never
     raises. `game_date` is not used; a docstring says it is ignored (ESPN's list is
     current, not per date).
2. Matching: a player matches an injury entry when the entry's athlete name, normalized
   (Unicode NFKD, combining marks removed, casefolded, surrounding whitespace stripped),
   equals any of that player's `status_names` normalized the same way.
3. Mapping table kept in the module: `Out` to `OUT`, `Doubtful` to `DOUBTFUL`,
   `Questionable` and `Day-To-Day` to `QUESTIONABLE`, `Probable` to `PROBABLE`, any other
   text to `UNKNOWN`. A requested player with no matching entry is `AVAILABLE` with `detail`
   `None`.
4. Several entries matching one player: the most severe level wins, in the order `OUT`,
   `DOUBTFUL`, `QUESTIONABLE`, `PROBABLE`, `UNKNOWN`; `detail` comes from the winning entry;
   between entries of the same level the first in document order wins.
5. `detail` (R22 rule 4): from `entry["details"]`, the non-empty string values of `side`,
   `type` and `detail`, in that order, skipping a `side` of `"Not Specified"`, joined with
   single spaces, then lowercased except the first character. If `details` is missing or
   gives no words, `None`. An unmapped status text keeps its `detail`. `AVAILABLE` entries
   and outage `UNKNOWN` entries have `detail` `None`.
6. `source` is `SOURCE` on every entry, including `AVAILABLE` and `UNKNOWN`. Every entry of
   one call carries the same `fetched_at`.
7. Fixtures: `tests/fixtures/espn/injuries_mixed.json` (tracked players listed as `Out`,
   `Questionable`, `Day-To-Day`, `Doubtful`, and at least one tracked player absent; at
   least one listed name with accents removed, for example `Luka Doncic`; at least one
   entry whose `details` has `side`, `type` and `detail`) and
   `tests/fixtures/espn/injuries_empty.json` (no tracked player listed). Captured from a
   local machine and trimmed, or hand-written from the documented shape (said in the pull
   request; a hand-written fixture does not confirm the shape, so the pull request says the
   shape is unconfirmed). No personal data beyond public player names and injury notes.
8. Unit tests with the fixtures and a fake `requests.Session`; no network.

## Out of scope

- Using the status in a post (feature 5), and storing it (`record_status`, feature 5).
- A second status source, or nba_api status data.
- Retrying the ESPN call (R22 rule 7: one GET per call).
- Any use of `game_date`.

## Acceptance criteria

Fake sessions return a `requests.Response` built in the test (status code and body set),
so either a `raise_for_status()` or a status-code check works. The clock is a `FixedClock`
unless a criterion says otherwise.

Parsing (fixtures):

1. Given `injuries_mixed.json`, when its structure is read in the test, then its top-level
   `"injuries"` is a list of objects, each with an `"injuries"` list, and every entry has a
   string `athlete.displayName` and a string `status` (the fixture matches the shape this
   ticket reads).
2. Given `injuries_mixed.json` and the six tracked players from `config/bot.toml`, when
   `parse_injuries(raw, players, fetched_at)` runs, then the result has exactly the six
   player ids as keys, and each value's `player_id` equals its key, `fetched_at` equals the
   argument, and `source == "espn"`.
3. Given `injuries_mixed.json`, when it is parsed, then the player listed `Out` is `OUT`,
   `Doubtful` is `DOUBTFUL`, `Questionable` is `QUESTIONABLE`, `Day-To-Day` is
   `QUESTIONABLE`, and every tracked player not listed is `AVAILABLE` with `detail` `None`.
4. Given a copy of the mixed fixture with one tracked player's status text changed to
   `Probable`, and another copy with it changed to `Suspended`, when each is parsed, then
   that player is `PROBABLE` and `UNKNOWN` respectively, and in the `Suspended` copy the
   player's `detail` equals its `detail` in the original fixture.
5. Given a fixture entry whose athlete name is written without accents (`Luka Doncic`) and
   one written in a different letter case, when parsed against config players whose
   `status_names` hold the accented or differently cased form, then both players are
   matched (not `AVAILABLE`).
6. Given `injuries_empty.json`, when it is parsed with the six tracked players, then all six
   are `AVAILABLE` with `detail` `None` and `source == "espn"`.
7. Given entries whose `details` are `{"side": "Left", "type": "Ankle", "detail":
   "Sprain"}`, `{"side": "Not Specified", "type": "Knee", "detail": "Soreness"}`,
   `{"type": "Illness"}`, `{"side": "", "type": "", "detail": ""}`, and no `details` key,
   when each is parsed for a matched player listed `Out`, then `detail` is
   `"Left ankle sprain"`, `"Knee soreness"`, `"Illness"`, `None` and `None` respectively.
8. Given a copy of the mixed fixture that lists one tracked player as `Questionable` and
   again later as `Out` (with different `details`), when it is parsed, then that player is
   `OUT` with the `Out` entry's `detail`; and given a copy listing a player as `Suspended`
   and then `Probable`, the player is `PROBABLE`.
9. Given a copy of the mixed fixture that lists one tracked player twice as `Out` with
   different `details`, when it is parsed, then `detail` comes from the first of the two in
   document order.
10. Given a copy of the mixed fixture to which the test adds a team object that is a string,
    an entry that is a number, an entry with no `athlete`, and an entry whose
    `athlete.displayName` is `null`, when it is parsed, then nothing is raised and the result
    equals the result for the original fixture.
11. Given a copy of the mixed fixture in which a matched tracked player's entry has its
    `status` removed, and another with `status` set to `5`, when each is parsed, then that
    player is `UNKNOWN` and nothing is raised.
12. Given `raw` equal to `{"foo": []}`, `[]`, `"text"`, `{"injuries": {}}` and
    `{"injuries": None}`, when `parse_injuries` runs on each, then each raises
    `ProviderError`.
13. Given each of the inputs of criteria 10 to 12 and a copy of the mixed fixture with one
    team object's `"injuries"` key removed, when `parse_injuries` runs, then it raises no
    exception other than `ProviderError`.

Fetch and `get_statuses` (fake session, no network):

14. Given a fake session whose `get` returns the mixed fixture with status 200, when
    `EspnStatusProvider(clock, session=fake).get_statuses(players, game_date)` runs, then
    it returns `parse_injuries(fixture, players, clock.now())`, and the fake `get` was called
    exactly once, with `ESPN_INJURIES_URL`, `timeout=15.0`, and no `params`.
15. Given `ESPN_INJURIES_URL` and `SOURCE`, when they are read, then they equal
    `"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"` and `"espn"`.
16. Given a clock fake whose `now()` returns a later time on each call and records its calls,
    when `get_statuses` runs with the fake session of criterion 14, then `now()` was called
    exactly once, after the session's `get`, and every returned entry's `fetched_at` equals
    the value of that one call.
17. Given the fake session of criterion 14, when `get_statuses` runs twice with the same
    players and `game_date`s `date(2026, 11, 28)` and `date(2027, 1, 5)`, then the two
    results are equal (with a `FixedClock`).
18. Given a fake session whose `get` raises `requests.exceptions.ConnectionError`, one that
    raises `requests.exceptions.Timeout`, one that returns status 500, one that returns
    status 200 with the body `not json`, and one that returns status 200 with the JSON body
    `{"foo": []}`, when `get_statuses` runs on each under `caplog`, then it raises nothing,
    returns every requested player with level `UNKNOWN`, `detail` `None`, `source "espn"`
    and `fetched_at` equal to the clock time, exactly one WARNING record was logged, and the
    fake `get` was called exactly once (no retry).
19. Given the first four fake sessions of criterion 18, when `fetch_injuries()` is called
    directly, then it raises `ProviderError`; for the two raising sessions its `__cause__` is
    the `requests` exception, and for the 500 and the non-JSON body its `__cause__` is not
    `None`.
20. Given an empty `players` sequence, when `get_statuses` runs with the fake session of
    criterion 14, then it returns an empty dict.
21. Given `EspnStatusProvider(FixedClock(...))` built with no session under the conftest
    socket block, when it is constructed, then no socket is opened and nothing is raised.
22. Given a test module that assigns an `EspnStatusProvider` to a variable annotated
    `StatusProvider`, when `mypy` strict runs, then it reports no error.
23. Given every `.py` file under `nba_bot/`, when searched, then the ESPN host name appears
    only in `nba_bot/providers/espn_status_provider.py`.

Gates:

24. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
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
wrong mapping can turn `OUT` into a flagged projection instead of an out notice (D2); a
wrong severity order lets a `Questionable` entry hide an `Out` one. A `get_statuses` that
raises would block every pre-game post during an ESPN outage, which D3 forbids. A field
name that differs from the live response makes every player `AVAILABLE` or every call an
outage, which is why the stop condition above sends a shape mismatch back before building.

## Effort

Medium (about 150 lines of code, plus two fixtures).
