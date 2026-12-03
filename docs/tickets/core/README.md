# Feature 2: core (domain, config, clock, storage)

**Branch:** `feature/core` (cut from `main` at d3f39d4, after feature 1 merged via PR #6)
**Design:** docs/design/nba-projection-bot.md, section 8 feature 2 (with sections 2.2, 2.4,
2.6, 3, 4.1, 4.2, 4.4, 4.10, 4.11, D11 in 7.2, and revisions R1 to R14 in 7.5)

**Merged into `main`:** via PR #19 (merge commit 872f34a) on 2026-11-29, merged by hand by
Jordan from the GitHub page after he added the `ship` label. `ship.yml` saw the label only
after CI had finished, so it did not merge; its merge path has still never run live.

Tickets are built one at a time in this order. Each ticket is one pull request from its own
branch, cut from `feature/core`, back into `feature/core`.

**CI gates are in force.** `ci.yml` runs on every pull request, so each ticket pull request
into `feature/core` gets the `ci` check (lint and format, mypy, pytest, coverage at 80% or
higher). The `main` ruleset requires `ci` only on `main`; on ticket pull requests the line
waits for `ci` to pass (step 3c) before the reviewer looks. Coverage must stay at or above
80% after every ticket.

Tickets 01, 02, 11, and 12 are cleanup tickets cut from docs/factory/warnings.md. 01 and
02 go first; 11 was cut after the architect's decisions R10 and R11 (it only needs 02);
12 was cut after R12 to R14 and Jordan's sign-off on the store `COMMIT` fix (2026-11-29),
goes last, and must merge before the `feature/core` pull request into `main`.
Tickets 03 to 10 build the product code. The store tickets 05 to 10 each append one
migration (10 adds none) and add `Store` methods in the order below, so the `Store`
protocol holds all 29 methods of design section 4.4 after ticket 10.

| Order | Ticket | Summary | Depends on | Status |
| --- | --- | --- | --- | --- |
| 1 | [01-cleanup-test-tooling](01-cleanup-test-tooling.md) | Add pinned `pyyaml` + `types-PyYAML`; rewrite the ci, ship, telemetry, and e2e scaffold tests to `yaml.safe_load`; share the launcher loader; block `connect_ex`/`sendto`/`sendmsg` in tests; exclude only `*.md` from Ruff format | None | merged (PR #7) |
| 2 | [02-cleanup-ci-and-ops](02-cleanup-ci-and-ops.md) | `ci.yml`: gate step names 1 to 4, `permissions: contents: read`, Node 24 action versions; collector file rotation; two deploy-flow notes in github-settings.md | 01 | merged (PR #8) |
| 3 | [03-domain-clock-seasons](03-domain-clock-seasons.md) | `domain.py` enums and frozen dataclasses (not yet `Projection`), `clock.py` (`Clock`, `SystemClock`, `FixedClock`), `seasons.py` (`nba_date`, `season_for`) | 02 (order only) | merged (PR #9) |
| 4 | [04-config-loader](04-config-loader.md) | `config/bot.toml` with the six tracked players and `config.py` `load_config` into `BotConfig`, with `ConfigError` rules, env defaults, and empty or whitespace-only env values treated as unset (R8) | 03 (order only) | merged (PR #12) |
| 5 | [05-store-migrations-and-reference-data](05-store-migrations-and-reference-data.md) | Migration runner on `PRAGMA user_version`, `Store` protocol, `SqliteStore` with teams, players, fetch_log | 03 | merged (PR #10) |
| 6 | [06-store-games-and-game-logs](06-store-games-and-game-logs.md) | Migration 2 (`games`, `player_game_logs`); `upsert_games`, `get_game`, `games_on`, `upsert_player_game_logs`, `player_logs_before`, `get_game_log` | 05 | merged (PR #11) |
| 7 | [07-store-window-b2b-team-stats](07-store-window-b2b-team-stats.md) | Migration 3 (`team_stats` with `saved_at`); half-open `games_tipping_between` in every status (R1), `team_played_on` ignoring postponed games (R2), first-snapshot-wins `save_team_stats` and `team_stats_as_of` (R3) | 06 | merged (PR #13) |
| 8 | [08-store-statuses-projections-results](08-store-statuses-projections-results.md) | `Projection` in `domain.py` (R7); migration 4 (`player_status_snapshots`, `projections`, `projection_results`); `StoreConflictError`, `StoredProjection`, `ProjectionResult`; `record_status`, write-once `save_projection` (R4), `get_projection`, write-once `save_result` | 07 | merged (PR #14) |
| 9 | [09-store-posts](09-store-posts.md) | Migration 5 (`posts` with `failed_at`); `PostRecord`; `get_post`, `claim_post` (fresh `CLAIMED` only, insert-or-nothing), `claimed_posts`, `abandon_stale_claims`, `mark_sent`/`mark_failed` (only from `claimed`), `sent_pregame_posts_on` (pregame only) (R6) | 08 | merged (PR #15) |
| 10 | [10-store-published-results-queries](10-store-published-results-queries.md) | `projections_missing_results` and `season_results`, filtered in the store to published projections (R5); `Store` complete | 09 | merged (PR #16) |
| 11 | [11-cleanup-launcher-and-ship-guards](11-cleanup-launcher-and-ship-guards.md) | Launcher strips `OTEL_LOG_USER_PROMPTS`/`OTEL_LOG_ASSISTANT_RESPONSES` and returns 126 on other `OSError` (R10); `ship.yml` same-repository and head-sha guards (R11); ship.yml guard comments renumbered 1 to 7; ruleset doc records "require branches to be up to date" (Jordan, 2026-11-28); deploy flow rewritten so only Jordan adds the `ship` label and the orchestrator reruns CI (D14); `.claude/worktrees/` gitignored | 02 | merged (PR #17) |
| 12 | [12-cleanup-config-and-transactions](12-cleanup-config-and-transactions.md) | `load_config` wraps file, TOML, and time-zone failures in `ConfigError` with the path and cause (R12); `discord_webhook_url` left out of the repr and no env value in any `ConfigError` (R13); missing or empty `players` raises `ConfigError` (R14); `(decision D4/D6/D9)` restored in `config/bot.toml`; `_transaction` rolls back on a failed `COMMIT`; explicit 5-second busy timeout | 04, 09 (order: after 11) | merged (PR #18) |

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

## Changes after design D14 (2026-11-28)

Ticket 11 was amended after Jordan signed off on tickets 04 and 07 to 11, and needs his
sign-off again:

- Scope item 4 now replaces the "Deploy flow" opening paragraph of
  docs/ops/github-settings.md with the architect's six D14 steps (only Jordan adds the
  `ship` label; the orchestrator reruns the latest CI run with `gh run rerun` if he
  labeled after CI finished) and rewrites the label-timing note to match. The old
  criterion 13 (pull request must be updated from `main`) is now covered by step 5
  (criterion 16).
- New criterion 13 pins the `ship.yml` guard comments as exactly `# Guard 1:` to
  `# Guard 7:`, with the label check as guard 7 (it is commented "Guard 5" today).
- New scope item 6 and criterion 18 add `.claude/worktrees/` to `.gitignore` (Jordan's
  request).
- `tests/functional/test_cleanup_ci_and_ops_criteria.py` joins the tests the builder
  updates, because it pins the old rerun wording.
- Criteria are now 1 to 20 (old 14 and 15 are 19 and 20). The ticket stays small.
- Two warnings rows are removed from docs/factory/warnings.md because ticket 11 now
  covers them: core/01 `.gitignore` and core/02 ship-label conflict (resolved by D14).

## Ticket 12 (2026-11-29)

Cut from five warnings rows after the architect's R12 to R14 and Jordan's sign-off on the
reviewer's `_transaction` fix. It needs Jordan's sign-off before the builder starts.
One question for the architect, not blocking ticket 12: a config file that is not valid
UTF-8 makes `tomllib.load` raise `UnicodeDecodeError`, which design 4.11 rule 1 does not
list, so `load_config` would still raise it unwrapped and the feature 3 CLI would exit 1
with a traceback. Should rule 1 also wrap `UnicodeDecodeError` (as `invalid TOML`)? Ticket
12 leaves it out of scope until the design says so.

## Carried to later features

- Feature 3: `main([])` (no subcommand, and `state` with no action) prints help to stderr
  and returns 2 (R9), built with the first subcommand. The warnings row stays open until
  then.
- Feature 3 and 5: R8 also applies to `BOT_CONFIG_PATH`, which the CLI reads.
- Feature 3: `main` catches `ConfigError` from `load_config`, prints `config error:
  <message>` to stderr, and returns 2 (R12, section 4.10).
- Feature 5: `send` without `--dry-run` and with `discord_webhook_url is None` exits 2
  (R8, section 4.10).

## Manual steps for Jordan

| When | What |
| --- | --- |
| Before the builder starts ticket 07 | Sign off on tickets 07 to 11 and the amendments to 03 and 04 (done) |
| Before the builder starts ticket 11 | Sign off on the D14 amendment to ticket 11 |
| During ticket 02 review | Run `otelcol-contrib validate --config telemetry/otel-collector.yaml` from the repository root (criterion 11), or have the orchestrator run it for you |
| After ticket 02 merges | Restart the local collector so file rotation takes effect |
| Before the builder starts ticket 12 | Sign off on ticket 12 |
| Before feature 2 merges to `main` (done 2026-11-29: merged by hand via PR #19) | Review the `feature/core` pull request and add the `ship` label as your approval (D14); the orchestrator never adds it. If CI had already finished, tell the orchestrator, who reruns the latest CI run with `gh run rerun`. With "require branches to be up to date" on, the `feature/core` pull request must be up to date with `main` before `ship.yml` can merge it |
