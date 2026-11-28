# Feature 2: core (domain, config, clock, storage)

**Branch:** `feature/core` (cut from `main` at d3f39d4, after feature 1 merged via PR #6)
**Design:** docs/design/nba-projection-bot.md, section 8 feature 2 (with sections 2.2, 2.4,
2.6, 3, 4.1, 4.2, 4.4, 4.11, D11 in 7.2, and revisions R1 to R11 in 7.5)

Tickets are built one at a time in this order. Each ticket is one pull request from its own
branch, cut from `feature/core`, back into `feature/core`.

**CI gates are in force.** `ci.yml` runs on every pull request, so each ticket pull request
into `feature/core` gets the `ci` check (lint and format, mypy, pytest, coverage at 80% or
higher). The `main` ruleset requires `ci` only on `main`; on ticket pull requests the line
waits for `ci` to pass (step 3c) before the reviewer looks. Coverage must stay at or above
80% after every ticket.

Tickets 01, 02, and 11 are cleanup tickets cut from docs/factory/warnings.md. 01 and 02 go
first; 11 was cut after the architect's decisions R10 and R11 and goes last (it only
needs 02).
Tickets 03 to 10 build the product code. The store tickets 05 to 10 each append one
migration (10 adds none) and add `Store` methods in the order below, so the `Store`
protocol holds all 29 methods of design section 4.4 after ticket 10.

| Order | Ticket | Summary | Depends on | Status |
| --- | --- | --- | --- | --- |
| 1 | [01-cleanup-test-tooling](01-cleanup-test-tooling.md) | Add pinned `pyyaml` + `types-PyYAML`; rewrite the ci, ship, telemetry, and e2e scaffold tests to `yaml.safe_load`; share the launcher loader; block `connect_ex`/`sendto`/`sendmsg` in tests; exclude only `*.md` from Ruff format | None | merged (PR #7) |
| 2 | [02-cleanup-ci-and-ops](02-cleanup-ci-and-ops.md) | `ci.yml`: gate step names 1 to 4, `permissions: contents: read`, Node 24 action versions; collector file rotation; two deploy-flow notes in github-settings.md | 01 | merged (PR #8) |
| 3 | [03-domain-clock-seasons](03-domain-clock-seasons.md) | `domain.py` enums and frozen dataclasses (not yet `Projection`), `clock.py` (`Clock`, `SystemClock`, `FixedClock`), `seasons.py` (`nba_date`, `season_for`) | 02 (order only) | merged (PR #9) |
| 4 | [04-config-loader](04-config-loader.md) | `config/bot.toml` with the six tracked players and `config.py` `load_config` into `BotConfig`, with `ConfigError` rules, env defaults, and empty or whitespace-only env values treated as unset (R8) | 03 (order only) | todo |
| 5 | [05-store-migrations-and-reference-data](05-store-migrations-and-reference-data.md) | Migration runner on `PRAGMA user_version`, `Store` protocol, `SqliteStore` with teams, players, fetch_log | 03 | merged (PR #10) |
| 6 | [06-store-games-and-game-logs](06-store-games-and-game-logs.md) | Migration 2 (`games`, `player_game_logs`); `upsert_games`, `get_game`, `games_on`, `upsert_player_game_logs`, `player_logs_before`, `get_game_log` | 05 | merged (PR #11) |
| 7 | [07-store-window-b2b-team-stats](07-store-window-b2b-team-stats.md) | Migration 3 (`team_stats` with `saved_at`); half-open `games_tipping_between` in every status (R1), `team_played_on` ignoring postponed games (R2), first-snapshot-wins `save_team_stats` and `team_stats_as_of` (R3) | 06 | todo |
| 8 | [08-store-statuses-projections-results](08-store-statuses-projections-results.md) | `Projection` in `domain.py` (R7); migration 4 (`player_status_snapshots`, `projections`, `projection_results`); `StoreConflictError`, `StoredProjection`, `ProjectionResult`; `record_status`, write-once `save_projection` (R4), `get_projection`, write-once `save_result` | 07 | todo |
| 9 | [09-store-posts](09-store-posts.md) | Migration 5 (`posts` with `failed_at`); `PostRecord`; `get_post`, `claim_post` (fresh `CLAIMED` only, insert-or-nothing), `claimed_posts`, `abandon_stale_claims`, `mark_sent`/`mark_failed` (only from `claimed`), `sent_pregame_posts_on` (pregame only) (R6) | 08 | todo |
| 10 | [10-store-published-results-queries](10-store-published-results-queries.md) | `projections_missing_results` and `season_results`, filtered in the store to published projections (R5); `Store` complete | 09 | todo |
| 11 | [11-cleanup-launcher-and-ship-guards](11-cleanup-launcher-and-ship-guards.md) | Launcher strips `OTEL_LOG_USER_PROMPTS`/`OTEL_LOG_ASSISTANT_RESPONSES` and returns 126 on other `OSError` (R10); `ship.yml` same-repository and head-sha guards (R11); ruleset doc records "require branches to be up to date" (Jordan, 2026-11-28) | 02 | todo |

## Changes after the architect's revision R1 to R11 (2026-11-28)

The twelve questions this README held are answered in design section 7.5 (R1 to R8) and
sections 3 and 4. What changed in the tickets:

- The planned 07 to 09 are cut as 07 to 10. The results queries
  (`projections_missing_results`, `season_results`) moved out of 08 into a new ticket 10,
  because both filter on published projections, which needs the `posts` table from 09.
  08 keeps the status, projection, and result writes.
- `Projection` is added to `domain.py` by ticket 08 (R7), not to a partial
  `projection/base.py`. Ticket 03's out-of-scope line now says so; ticket 03's criteria are
  unchanged.
- Ticket 04 gains three criteria (11 to 13) for R8: empty or whitespace-only env values
  count as unset, and other values are stripped. The old out-of-scope line about empty
  values is replaced. The other half of R8, `send` without `--dry-run` exiting 2 when
  `discord_webhook_url` is `None`, cannot be tested in this feature because `send` does not
  exist yet; it becomes a criterion of the feature 5 ticket that adds `send`.
- The R10 and R11 hardening is cut here as ticket 11 rather than in feature 3, where design
  section 8 lists it. Both changes are small and fully specified, and cutting them now
  means the feature 3 merge to `main` already runs under the new `ship.yml` guards
  (`workflow_run` uses the copy on `main`, so the `feature/core` merge itself still uses
  the old ones). If Jordan prefers to keep them in feature 3, ticket 11 moves there
  unchanged.

## Carried to later features

- Feature 3: `main([])` (no subcommand, and `state` with no action) prints help to stderr
  and returns 2 (R9), built with the first subcommand. The warnings row stays open until
  then.
- Feature 3 and 5: R8 also applies to `BOT_CONFIG_PATH`, which the CLI reads.
- Feature 5: `send` without `--dry-run` and with `discord_webhook_url is None` exits 2
  (R8, section 4.10).

## Manual steps for Jordan

| When | What |
| --- | --- |
| Before the builder starts ticket 07 | Sign off on tickets 07 to 11 and the amendments to 03 and 04 |
| During ticket 02 review | Run `otelcol-contrib validate --config telemetry/otel-collector.yaml` from the repository root (criterion 11), or have the orchestrator run it for you |
| After ticket 02 merges | Restart the local collector so file rotation takes effect |
| Before feature 2 merges to `main` | Nothing new for Jordan; note for the orchestrator: open the `feature/core` pull request with the `ship` label already on it, or rerun CI after labeling (ticket 02's deploy-flow note). With "require branches to be up to date" on, the `feature/core` pull request must be up to date with `main` before `ship.yml` can merge it |
