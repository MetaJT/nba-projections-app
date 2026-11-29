# 09: Store posts (claims, sent and failed marks, stale claims)

**Feature:** core
**Status:** merged (PR #15)

## Goal

Store every Discord message as a post row whose key can be claimed only once and whose
status only ever moves out of `claimed`, so a post can never be sent twice.

## Scope

Design references: section 2.4 (never sending a post twice), section 3.2 (table `posts`,
its index, the status rule, `failed_at`), section 3.1 (date and timestamp formats),
section 4.4 (`PostRecord`, the post methods, and their "Method behaviour" entries),
decision R6.

- `nba_bot/storage/migrations.py`: append migration 5, which creates `posts` exactly as
  section 3.2 (columns including `failed_at`, `post_key` primary key) with an index on
  `(run_id, status)`. Earlier migrations are not edited.
- `nba_bot/storage/base.py`: add the frozen dataclass `PostRecord` (fields, order, and
  defaults as in section 4.4), and add to `Store`: `get_post`, `claim_post`,
  `claimed_posts`, `abandon_stale_claims`, `mark_sent`, `mark_failed`,
  `sent_pregame_posts_on`.
- `nba_bot/storage/sqlite_store.py`: implement them.
  - `claim_post(post)`: raises `ValueError`, writing nothing, unless `post.status` is
    `CLAIMED` and `sent_at`, `failed_at`, `discord_message_id`, and `error` are all `None`.
    Otherwise inserts with `INSERT ... ON CONFLICT DO NOTHING` and returns `True` if
    inserted, `False` if the key exists in any status (the existing row is unchanged). It
    does not check kind-specific fields.
  - `get_post(post_key)`: the `PostRecord` or `None`; `kind` and `status` read back as
    `PostKind` and `PostStatus`, `eval_date` as `date`, datetimes timezone-aware UTC.
  - `claimed_posts(run_id)`: posts with status `claimed` and that `run_id`, ordered by
    `claimed_at`, then `post_key`.
  - `abandon_stale_claims(current_run_id)`: sets status `abandoned` on every `claimed`
    post whose `run_id` differs and returns how many; other columns are unchanged.
  - `mark_sent(post_key, message_id, at)`: on a `claimed` post sets status `sent`,
    `discord_message_id`, and `sent_at = at`.
  - `mark_failed(post_key, error, at)`: on a `claimed` post sets status `failed`, `error`,
    and `failed_at = at`.
  - `mark_sent` and `mark_failed` raise `StoreConflictError` (from ticket 08), changing
    nothing, if the post does not exist or its status is not `claimed`.
  - `sent_pregame_posts_on(game_date)`: posts with kind `pregame` (not `out`) and status
    `sent` whose `game_id` is a game with that `game_date`, ordered by the game's
    `tipoff_utc`, then `post_key`.
- Unit tests.

## Out of scope

- Building post keys and message content (the planners, features 5 and 6).
- Checking that kind-specific fields are set (for example `projection_id` on a `pregame`
  post); the store accepts the record as built (decision R6).
- Deleting posts (a post row is never deleted; there is no delete method).
- `projections_missing_results` and `season_results` (ticket 10).
- Any change to earlier migrations or to methods from tickets 05 to 08.

## Acceptance criteria

In these criteria, `pre(key, run, at)` means
`PostRecord(post_key=key, kind=PostKind.PREGAME, content="text", status=PostStatus.CLAIMED, run_id=run, claimed_at=at, game_id=..., player_id=..., projection_id=...)`.

1. Given a new `SqliteStore(":memory:")`, when `sqlite_master`, `PRAGMA table_info`, and
   `PRAGMA index_list` are read, then `posts` exists with exactly the 14 columns of section
   3.2 (from `post_key` to `error`, including `failed_at`) with the listed types and
   `NOT NULL` flags, `post_key` is the primary key, and an index exists on exactly
   `(run_id, status)`.
2. Given a temporary database file with migrations 1 to 4 applied (`user_version` 4) and
   holding one projection, when `SqliteStore` opens it, then migration 5 is applied,
   `user_version` becomes `len(MIGRATIONS)`, and `get_projection` still returns the
   projection.
3. Given `PostRecord`, when `dataclasses.fields()` is read, then the names and order match
   section 4.4 (`post_key`, `kind`, `content`, `status`, `run_id`, `claimed_at`, then
   `game_id`, `player_id`, `eval_date`, `projection_id`, `sent_at`, `failed_at`,
   `discord_message_id`, `error`, each of the last eight defaulting to `None`); and the
   class is frozen.
4. Given an empty store and a pregame record `r = pre("pregame:0022600301:203999", "100-1", datetime(2026, 11, 27, 23, 35, tzinfo=UTC))`
   with `game_id "0022600301"`, `player_id 203999`, and `projection_id 1`, when
   `claim_post(r)` is called, then it returns `True` and `get_post(r.post_key)` returns a
   record equal to `r` whose `kind` is a `PostKind`, `status` a `PostStatus`, and
   `claimed_at.utcoffset()` `timedelta(0)`; and the stored `claimed_at` text is
   `2026-11-27T23:35:00+00:00`.
5. Given an eval record with `post_key "eval:2026-11-27"`, kind `EVAL`, and
   `eval_date date(2026, 11, 27)` (no game, player, or projection), when it is claimed and
   read back, then `get_post` returns an equal record and the stored `eval_date` text is
   `2026-11-27`.
6. Given `r` claimed as in criterion 4, when `claim_post` is called with a record of the same
   `post_key` but different `content` and `run_id`, then it returns `False` and `get_post`
   still returns `r`.
7. Given a post with key `K` that has been marked `sent`, and separately posts marked
   `failed` and `abandoned`, when `claim_post` is called with a fresh `CLAIMED` record for
   each of those keys, then it returns `False` each time and each stored row is unchanged.
8. Given a record that is otherwise valid, when `claim_post` is called with `status` set in
   turn to `SENT`, `FAILED`, and `ABANDONED`, and separately with `CLAIMED` but one of
   `sent_at`, `failed_at`, `discord_message_id`, or `error` set, then `ValueError` is raised
   in each case and `posts` stays empty.
9. Given a `pregame` record with `projection_id None` and an `out` record with no
   `projection_id`, when each is claimed, then `claim_post` returns `True` (the store does
   not check kind-specific fields).
10. Given an empty store, when `get_post("missing")` is called, then it returns `None`.
11. Given claimed posts for run `"100-1"` with `claimed_at` 23:35, 23:30, and 23:35 (keys
    `"pregame:b"`, `"pregame:c"`, `"pregame:a"`), a claimed post for run `"99-1"`, and a
    `sent` post for run `"100-1"`, when `claimed_posts("100-1")` is called, then it returns
    exactly `"pregame:c"`, `"pregame:a"`, `"pregame:b"` in that order.
12. Given two `claimed` posts for run `"99-1"`, one `claimed` post for run `"100-1"`, and a
    `sent` and a `failed` post for run `"99-1"`, when `abandon_stale_claims("100-1")` is
    called, then it returns `2`; the two `"99-1"` claims have status `abandoned` and every
    other field unchanged (`sent_at`, `failed_at`, `discord_message_id`, `error` still
    `None`); the `"100-1"` claim is still `claimed`; the `sent` and `failed` posts are
    unchanged; and a second call returns `0`.
13. Given a `claimed` post, when
    `mark_sent(key, "1310000000000000001", datetime(2026, 11, 27, 23, 36, tzinfo=UTC))` is
    called, then `get_post` returns status `SENT`, `discord_message_id`
    `"1310000000000000001"`, `sent_at` equal to that datetime, and `failed_at` and `error`
    `None`.
14. Given a `claimed` post, when `mark_failed(key, "HTTP 500", datetime(2026, 11, 27, 23, 36, tzinfo=UTC))`
    is called, then `get_post` returns status `FAILED`, `error` `"HTTP 500"`, `failed_at`
    equal to that datetime, and `sent_at` and `discord_message_id` `None`.
15. Given posts with status `sent`, `failed`, and `abandoned`, and a key that does not
    exist, when `mark_sent` and `mark_failed` are each called on each of them, then
    `StoreConflictError` is raised every time (not an `sqlite3.Error`) and each existing row
    is unchanged (a `sent` post keeps its first `discord_message_id` and `sent_at`).
16. Given two games with `game_date` `2026-11-27`, tipping at `2026-11-28T00:00:00+00:00`
    (the "00:00 game") and `2026-11-28T01:00:00+00:00` (the "01:00 game"), and a game with
    `game_date` `2026-11-28`, and posts: `sent` `pregame` posts for both 11-27 games (the 01:00 game's
    post key sorting first), a `sent` `out` post and a `claimed` and a `failed` `pregame`
    post for the 00:00 game, a `sent` `pregame` post for the 11-28 game, and a `sent`
    `eval` post, when `sent_pregame_posts_on(date(2026, 11, 27))` is called, then it
    returns exactly the two `sent` `pregame` posts for the 11-27 games, the 00:00 game's
    first.
17. Given two `sent` `pregame` posts for the same game, when `sent_pregame_posts_on` is
    called for that game's date, then they are ordered by `post_key`.
18. Given `SqliteStore(":memory:")` assigned to a variable typed `Store`, when the test
    module is checked with `mypy` strict, then mypy reports no errors; and `Store` declares
    the seven methods named in Scope with the parameter names and annotations of section
    4.4 (checked with `inspect.signature`), in addition to the twenty from tickets 05 to 08.
19. Given the repository root, when the four CI gates run, then all pass and coverage stays
    at or above 80%.

## Dependencies

08 (`StoreConflictError`, migration 4).

## Files likely touched

- `nba_bot/storage/migrations.py`
- `nba_bot/storage/base.py`
- `nba_bot/storage/sqlite_store.py`
- `tests/unit/test_sqlite_store_posts.py`

## Blast radius

This is the store half of "a post must never be sent twice". A `claim_post` that replaces
an existing row, or a `mark_*` that moves a `sent` post back, would let a later run send
the same message again. An `abandon_stale_claims` that touches the current run's claims
would drop every post of that run; one that skips other runs' claims would let a stale
claim be sent. `claimed_posts` order sets the order messages appear in Discord.
`sent_pregame_posts_on` decides which players the morning eval lists; including `out`
posts would put out players in the eval (design 7.4 item 7).

## Effort

Medium (about 200 to 250 lines of non-test code).
