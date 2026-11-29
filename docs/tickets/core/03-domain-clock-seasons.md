# 03: Domain types, clock, and season helpers

**Feature:** core
**Status:** merged (PR #9)

## Goal

Add the shared domain types, the injectable clock, and the NBA date and season helpers
that every later module uses.

## Scope

Design references: section 4.1 (domain types), section 4.2 (clock and seasons), section 2.2
(all "now" comes from a `Clock`; only `SystemClock` calls the system time), section 3.1
(NBA dates are America/New_York calendar dates; seasons look like `"2026-27"`).

- `nba_bot/domain.py`: the enums `GameStatus`, `StatusLevel`, `PostKind`, `PostStatus` as
  `StrEnum`, and the frozen dataclasses `Team`, `PlayerInfo`, `ScheduledGame`,
  `PlayerGameLog`, `TeamSeasonStats`, `PlayerStatus`, `StatLine`, with exactly the fields,
  field order, and types in section 4.1.
- `nba_bot/clock.py`: `Clock` protocol (`now() -> datetime`, timezone-aware UTC),
  `SystemClock`, and `FixedClock(now)` with `advance(delta)`.
- `nba_bot/seasons.py`: `nba_date(moment, league_tz) -> date` and
  `season_for(day) -> str`.
- Unit tests for all three modules.

## Out of scope

- `config.py` (ticket 04), storage (tickets 05 and later), and every other module.
- The `Projection` dataclass. It also lives in `domain.py` (design decision R7), but
  ticket 08 adds it, together with the store that saves it.
- Any change to `cli.py`.
- Validation inside the dataclasses (no `__post_init__` checks); the design defines plain
  frozen records.

## Acceptance criteria

1. Given `nba_bot.domain`, when the enum members are listed, then `GameStatus` values are
   exactly `scheduled`, `in_progress`, `final`, `postponed`; `StatusLevel` exactly
   `available`, `probable`, `questionable`, `doubtful`, `out`, `unknown`; `PostKind`
   exactly `pregame`, `out`, `eval`; `PostStatus` exactly `claimed`, `sent`, `failed`,
   `abandoned`; and each enum is a subclass of `enum.StrEnum`, so
   `GameStatus("final") == "final"`.
2. Given each of `Team`, `PlayerInfo`, `ScheduledGame`, `PlayerGameLog`, `TeamSeasonStats`,
   `PlayerStatus`, `StatLine`, when `dataclasses.fields()` is read, then the field names and
   their order match section 4.1 exactly (for example `PlayerGameLog` has the 24 fields from
   `game_id` to `plus_minus` in the listed order).
3. Given an instance of any dataclass in criterion 2, when a field is assigned, then
   `dataclasses.FrozenInstanceError` is raised; and two instances built from equal values
   compare equal and have equal hashes.
4. Given `SystemClock()`, when `now()` is called, then the result has `tzinfo` set and
   `utcoffset()` equal to `timedelta(0)`.
5. Given `FixedClock(datetime(2026, 11, 28, 23, 35, tzinfo=UTC))`, when `now()` is called,
   then it returns that datetime; and after `advance(timedelta(minutes=30))`, `now()`
   returns `datetime(2026, 11, 29, 0, 5, tzinfo=UTC)`.
6. Given `SystemClock` and `FixedClock`, when a variable typed `Clock` is assigned an
   instance of each and the module is checked with `mypy` strict, then mypy reports no
   errors.
7. Given `league_tz = ZoneInfo("America/New_York")`, when `nba_date` is called with
   `2026-11-28T03:30:00+00:00`, then it returns `date(2026, 11, 27)`; with
   `2026-11-28T05:00:00+00:00`, it returns `date(2026, 11, 28)`; and with
   `2026-07-01T03:30:00+00:00` (daylight time), it returns `date(2026, 6, 30)`.
8. Given `season_for`, when called with `date(2026, 10, 1)`, `date(2026, 12, 31)`,
   `date(2027, 1, 1)`, and `date(2027, 9, 30)`, then each returns `"2026-27"`; with
   `date(2026, 9, 30)`, it returns `"2025-26"`; and with `date(2099, 10, 1)`, it returns
   `"2099-00"`.
9. Given every `.py` file under `nba_bot/`, when searched for `datetime.now(`,
   `datetime.utcnow(`, `date.today(`, and `time.time(`, then the only match is inside
   `SystemClock` in `nba_bot/clock.py`.
10. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

02 (cleanup tickets go first; there is no code dependency).

## Files likely touched

- `nba_bot/domain.py`
- `nba_bot/clock.py`
- `nba_bot/seasons.py`
- `tests/unit/test_domain.py`, `tests/unit/test_clock.py`, `tests/unit/test_seasons.py`

## Blast radius

Every later module imports these types. A wrong field name or order breaks storage
round-trips and the provider parsers in later features. A wrong season boundary or a date
computed in UTC instead of Eastern would put games on the wrong NBA date, which drives the
posting window and the morning eval. A second source of "now" would make the functional
tests that use `FixedClock` unreliable.

## Effort

Small.
