# Feature 2: core (domain, config, clock, storage)

**Branch:** `feature/core` (cut from `main` at d3f39d4, after feature 1 merged via PR #6)
**Design:** docs/design/nba-projection-bot.md, section 8 feature 2 (with sections 2.2, 3,
4.1, 4.2, 4.4, 4.11)

Tickets are built one at a time in this order. Each ticket is one pull request from its own
branch, cut from `feature/core`, back into `feature/core`.

**CI gates are in force.** `ci.yml` runs on every pull request, so each ticket pull request
into `feature/core` gets the `ci` check (lint and format, mypy, pytest, coverage at 80% or
higher). The `main` ruleset requires `ci` only on `main`; on ticket pull requests the line
waits for `ci` to pass (step 3c) before the reviewer looks. Coverage must stay at or above
80% after every ticket.

Tickets 01 and 02 are cleanup tickets cut from docs/factory/warnings.md and go first.

| Order | Ticket | Summary | Depends on | Status |
| --- | --- | --- | --- | --- |
| 1 | [01-cleanup-test-tooling](01-cleanup-test-tooling.md) | Add pinned `pyyaml` + `types-PyYAML`; rewrite the ci, ship, telemetry, and e2e scaffold tests to `yaml.safe_load`; share the launcher loader; block `connect_ex`/`sendto`/`sendmsg` in tests; exclude only `*.md` from Ruff format | None | todo |
| 2 | [02-cleanup-ci-and-ops](02-cleanup-ci-and-ops.md) | `ci.yml`: gate step names 1 to 4, `permissions: contents: read`, Node 24 action versions; collector file rotation; two deploy-flow notes in github-settings.md | 01 | todo |
| 3 | [03-domain-clock-seasons](03-domain-clock-seasons.md) | `domain.py` enums and frozen dataclasses, `clock.py` (`Clock`, `SystemClock`, `FixedClock`), `seasons.py` (`nba_date`, `season_for`) | 02 (order only) | todo |
| 4 | [04-config-loader](04-config-loader.md) | `config/bot.toml` with the six tracked players and `config.py` `load_config` into `BotConfig`, with `ConfigError` rules and env defaults | 03 (order only) | todo |
| 5 | [05-store-migrations-and-reference-data](05-store-migrations-and-reference-data.md) | Migration runner on `PRAGMA user_version`, `Store` protocol, `SqliteStore` with teams, players, fetch_log | 03 | todo |
| 6 | [06-store-games-and-game-logs](06-store-games-and-game-logs.md) | Migration 2 (`games`, `player_game_logs`); `upsert_games`, `get_game`, `games_on`, `upsert_player_game_logs`, `player_logs_before`, `get_game_log` | 05 | todo |

## Not yet cut: waiting on the architect

The rest of feature 2 cannot be cut into checkable criteria until the architect answers
the questions below. These tickets are planned, not written; they will be added to the
table above (as 07 to 09) once the design answers them. Feature 2 does not merge to `main`
until they are built.

| Planned | Covers | Blocked by |
| --- | --- | --- |
| 07 store-window-b2b-team-stats | `games_tipping_between`, `team_played_on`, migration for `team_stats`, `save_team_stats`, `team_stats_as_of` | Q1, Q2, Q3 |
| 08 store-statuses-projections-results | `Projection` dataclass, migration for `player_status_snapshots`, `projections`, `projection_results`; `StoredProjection`, `ProjectionResult`; `record_status`, `save_projection`, `get_projection`, `projections_missing_results`, `save_result`, `season_results` | Q4, Q5, Q6, Q12 |
| 09 store-posts | Migration for `posts`; `PostRecord`; `get_post`, `claim_post`, `claimed_posts`, `abandon_stale_claims`, `mark_sent`, `mark_failed`, `sent_pregame_posts_on` | Q7, Q8, Q9, Q10 |

Questions for the architect (design section 4.4 unless noted):

1. `games_tipping_between(start_utc, end_utc)`: is each end inclusive or exclusive? Does it
   return games in every status (so `plan_pregame` filters to `scheduled`, section 2.3), or
   only `scheduled` games?
2. `team_played_on(team_id, game_date)`: which game statuses count as "played"? In
   particular, does a `postponed` game on that date make the next game a back-to-back?
3. `save_team_stats(stats, as_of)` when a snapshot for the same `(season, team_id,
   as_of_date)` already exists (the 17:00 UTC `ingest --force` runs on the same Eastern
   date as the 14:00 one): replace it, keep the first, or raise? Replacing means a
   projection made between the two runs can no longer be reproduced from the stored
   snapshot (section 3.2 says snapshots exist so projections can be reproduced).
4. `save_projection(projection, at)` when a row with the same `(game_id, player_id,
   model_name)` exists: raise (which exception), replace, or return the existing id?
5. `projections_missing_results(model_name)`: does it return every projection of that
   model with no `projection_results` row, or only published ones (sent pregame post)
   whose game is final, as section 2.3 describes for `compute_results`? Which layer
   filters?
6. `season_results(season, model_name, player_id, through)`: does it include
   `did_play = 0` results (leaving `ErrorSummary` to skip them)? Is `season` matched on
   `games.season` of the projection's game, and is `through` inclusive of that game's
   `game_date`?
7. `mark_failed(post_key, error, at)`: the `posts` table has `claimed_at` and `sent_at`
   only. Where does `at` go: a new `failed_at` column, `sent_at`, or nowhere?
8. `mark_sent` and `mark_failed` on a post that is not `claimed` (already `sent`, `failed`,
   or `abandoned`) or does not exist: no-op, raise, or overwrite?
9. `sent_pregame_posts_on(game_date)`: kind `pregame` only, or also `out`? Is the date
   matched on the post's game's `games.game_date`?
10. `claim_post(post)`: must `post.status` be `CLAIMED` (raise otherwise), or is the record
    stored with whatever status it carries?
11. Section 3.3 / 4.11: `DISCORD_WEBHOOK_URL` present but empty (GitHub Actions passes `""`
    for an unset secret): is `discord_webhook_url` `None` or `""`? This decides whether
    `send` without `--dry-run` exits 2 (section 4.10) or tries to post. Ticket 04 gets one
    added criterion once this is answered; until then its tests do not assert either way.
12. Confirm where `Projection` lives. Section 4.5 puts it in `projection/base.py`
    (feature 4), but `Store` (feature 2) needs it. The TPM plan is that ticket 08 creates
    `nba_bot/projection/__init__.py` and `projection/base.py` with only the `Projection`
    dataclass, and feature 4 adds the rest of that module. The alternative is moving
    `Projection` to `domain.py`, which changes section 4.5.

Not blocking: section 2.2 says only `storage/sqlite_store.py` contains SQL, while section
3.1 puts the SQL migrations in `storage/migrations.py`. Tickets 05 and 06 treat the
`nba_bot/storage/` package as the SQL boundary (no `sqlite3` import outside it). The
architect may want to align the two sentences.

## Warnings that need the architect (not turned into tickets)

These rows stay open in docs/factory/warnings.md because fixing them changes a design
contract:

- `telemetry/run_claude.py`: whether the launcher drops `OTEL_LOG_USER_PROMPTS` and
  `OTEL_LOG_ASSISTANT_RESPONSES` from the inherited environment, and whether the doc names
  them as must-stay-unset (D11 launcher contract).
- `telemetry/run_claude.py`: handling `PermissionError` and other `OSError` from
  `os.execvpe` (needs an exit code and message in the D11 contract; today only "not on
  PATH" returns 127).
- `.github/workflows/ship.yml`: adding a same-repository guard and a head-sha check (adds
  to the guard list in section 2.6).
- `main` ruleset: whether to turn on "require branches to be up to date" (Jordan's
  decision; changes the ruleset in section 2.6).
- `nba_bot/cli.py`: what `main([])` (no subcommand) does, to be specified when the
  subcommands arrive (section 4.10, feature 3).
- Telemetry by worker (section 7.3): still open; not a warnings row.

## Manual steps for Jordan

| When | What |
| --- | --- |
| Before the builder starts | Sign off on tickets 01 to 06 and on the plan for 07 to 09 |
| During ticket 02 review | Run `otelcol-contrib validate --config telemetry/otel-collector.yaml` from the repository root (criterion 11), or have the orchestrator run it for you |
| After ticket 02 merges | Restart the local collector so file rotation takes effect |
| Any time (not a ticket) | The scaffold/04 PR #5 description still describes round 1; the orchestrator or builder can edit that merged pull request's description so the merge record matches what merged (warnings row kept open until done) |
| Before feature 2 merges to `main` | Nothing new for Jordan; note for the orchestrator: open the `feature/core` pull request with the `ship` label already on it, or rerun CI after labeling (ticket 02's deploy-flow note) |
