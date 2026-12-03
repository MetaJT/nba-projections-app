# 01: Label the hand-edited values in the saved sample data

**Feature:** test-cleanup
**Status:** merged (PR #30)

> **Cleanup ticket** for docs/standards/testing.md "Saved sample data" (approved by Jordan
> 2026-12-02), cut from these docs/factory/warnings.md rows: data-providers/03 hand-edited
> postponed game in `schedule_league_v2.json`, data-providers/05 hand-written
> `Questionable`/`Doubtful` entries in `injuries_mixed.json`, and data-providers/05 team
> labels in the ESPN fixtures (resolved in round 2; this ticket writes the resolution into
> the fixture notes). The first two rows stay in warnings.md in shortened form, because
> confirming the values against the live source is not part of this ticket (see Out of
> scope).

## Goal

Every hand-edited or hand-written value in `tests/fixtures/` is labeled in that fixture's
notes with what was changed and why, so the reviewer's "hand-edited value not labeled"
check passes on every later ticket.

## Scope

Owner: **builder.** The fixtures in `tests/fixtures/` were captured and trimmed by the
builder, so the builder edits their notes. No validator-owned file changes in this ticket.

Source of truth for what was edited: the "Fixture capture" and "Hand-edited, not captured"
sections of the pull request descriptions of PR #22 (schedule) and PR #24 (ESPN). The
builder reads them with `gh api repos/MetaJT/nba-projections-app/pulls/<n> -q .body`.

1. **`tests/fixtures/nba_api/schedule_league_v2.json`.** Rewrite `meta.note` so it states,
   for game `0022600327`, each hand-edited field by name with its value in the fixture and
   its captured value: `postponedStatus` set to `"P"` (captured `"N"`) and `gameStatusText`
   set to `"PPD"` (the captured text was not recorded; the note says so), and why: the live
   schedule on 2026-11-29 had no postponed game. The note also says the values are
   unconfirmed against the live source. The rest of the note (source call, capture date,
   trim range, the two Cup placeholders) stays.
2. **`tests/fixtures/espn/injuries_mixed.json`.** Add a top-level `"meta": {"note": ...}`
   object, the same shape the `nba_api` fixtures use. The note states the source URL and
   capture date (2026-11-28), how it was trimmed (7 teams in ESPN's order, the fields kept),
   that every captured entry sits under the team ESPN listed it under (Mitchell Robinson
   under Boston Celtics and Tyler Herro, Jaime Jaquez Jr. and Kasparas Jakucionis under
   Milwaukee Bucks are ESPN's own placements, not edits), and names the four hand-written
   entries with their team and status: Luka Doncic `Out` (Dallas Mavericks), Giannis
   Antetokounmpo `Questionable` (Milwaukee Bucks), Jayson Tatum `Day-To-Day` (Boston
   Celtics), Shai Gilgeous-Alexander `Doubtful` (Oklahoma City Thunder, `side`
   `"Not Specified"`), and why: none of the six tracked players was on ESPN's list at
   capture time. It says the `Questionable` and `Doubtful` texts were never seen live and
   are unconfirmed.
3. **`tests/fixtures/espn/injuries_empty.json`.** Add the same `meta.note`, saying it is the
   same capture as `injuries_mixed.json` without the four hand-written entries and that no
   value in it was edited by hand.
4. No other value in any fixture changes. If a test fails only because a fixture gained a
   `meta` key (for example a test that compares a whole fixture's top-level keys), the
   builder stops and reports it; it does not edit a validator-owned test to make room.

## Out of scope

- Confirming any hand-edited value against the live source. Tests never call the real NBA
  API or ESPN (testing.md), so the builder cannot do it. The confirmation stays an open
  warning in docs/factory/warnings.md until Jordan runs the probe command
  (`python -m nba_bot probe --save-dir <dir>`, or `probe.yml` on `main`) and a real
  postponement and real `Questionable`/`Doubtful` entries are seen.
- Any change to `nba_bot/` (for example reading `gameStatusText` as a second postponed
  signal, or making probe print the distinct ESPN status texts); those stay in
  warnings.md for the architect and a later ticket.
- `tests/fixtures/nba_api/common_all_players.json` and the three other `nba_api` fixtures,
  whose notes already say "No values hand-edited" or which no warning names.
- Any test file.

## Acceptance criteria

1. Given `tests/fixtures/nba_api/schedule_league_v2.json`, when `meta.note` is read, then it
   contains `0022600327`, `postponedStatus`, `"P"`, `"N"`, `gameStatusText` and `"PPD"`,
   states that the captured `gameStatusText` was not recorded, states that no game in the
   live capture was postponed, and states that the values are unconfirmed against the live
   source.
2. Given `tests/fixtures/nba_api/schedule_league_v2.json` on this branch and on `main`, when
   both are parsed and `meta` is removed from each, then the two objects are equal.
3. Given `tests/fixtures/espn/injuries_mixed.json`, when it is parsed, then it has a
   top-level `meta` object whose only key is `note`, and the note contains each of `Luka
   Doncic`, `Giannis Antetokounmpo`, `Jayson Tatum`, `Shai Gilgeous-Alexander`,
   `Questionable`, `Doubtful`, `Not Specified`, `Mitchell Robinson` and `2026-11-28`, and
   states that the `Questionable` and `Doubtful` texts are unconfirmed against ESPN.
4. Given `tests/fixtures/espn/injuries_empty.json`, when it is parsed, then it has a
   top-level `meta` object whose only key is `note`, and the note states that no value was
   edited by hand.
5. Given each of the two ESPN fixtures on this branch and on `main`, when both are parsed and
   the top-level `meta` key is removed from the branch copy, then it equals the `main` copy.
6. Given the six tracked players from `config/bot.toml` and a fixed `fetched_at`, when
   `parse_injuries` runs on `injuries_mixed.json` and on `injuries_empty.json` from this
   branch and from `main`, then the results for the branch copy equal the results for the
   `main` copy, for each fixture.
7. Given the diff of this ticket's pull request, when the changed files are listed, then the
   only changed files are the three fixtures named above.
8. Given the full test suite, when `ruff check .`, `ruff format --check .`, `mypy` and
   `pytest` run, then all pass with no skipped test that was not skipped on `main`, and
   coverage stays at or above 80%.

## Dependencies

None.

## Files likely touched

- `tests/fixtures/nba_api/schedule_league_v2.json` (`meta.note` only)
- `tests/fixtures/espn/injuries_mixed.json` (new `meta` key)
- `tests/fixtures/espn/injuries_empty.json` (new `meta` key)

## Blast radius

Every test that loads these fixtures: the ESPN parser and provider tests, the probe tests
(the fake session returns the fixture and the saved file is compared to it), and the
data-providers end-to-end test. A changed value instead of a note would change parse results
silently; criteria 2, 5 and 6 guard that. A top-level key that the parser does not ignore
would turn the ESPN fixtures into malformed responses; criterion 6 guards that.

## Effort

Small (three JSON note edits, no code).
