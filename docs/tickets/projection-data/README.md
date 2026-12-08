# Feature 4: projection-data (positions, past seasons, state branch, backfill)

**Branch:** `feature/projection-data` (created by the orchestrator from the latest `main`,
after #38, plus the design revision of 2026-12-07, so the design rides with this feature)
**Design:** docs/design/nba-projection-bot.md, section 8 "Feature 4: `projection-data`", with
sections 2.3, 2.5, 3.1, 3.2, 3.3, 4.1 to 4.4, 4.6, 4.9, 4.10, 4.11, 6, 7.1 and 7.3 item 3,
and decisions D17, D18, D26, D27. Revised 2026-12-07 to match docs/projection-spec.md;
pre-approved by Jordan under the standing approvals in CLAUDE.md.

Tickets are built one at a time in this order. Each ticket is one pull request from its own
branch, cut from `feature/projection-data`, back into `feature/projection-data`. All changes
to built code are additive or a new migration; this feature posts nothing.

**CI gates are in force.** In tickets 03 and 05 the builder's change turns validator-owned
tests red (they pin the old `Store` member set, table set, parsed config or six probe
steps). Each ticket names those tests; the validator updates them in its step on the same
branch, so `ci` is judged after the validator's push, not the builder's. The builder does not
edit validator files, and the validator does not edit builder files.

**Who owns which file** (docs/standards/testing.md "Who writes what"): `tests/unit/` and
`tests/fixtures/` are builder-owned; `tests/functional/`, `tests/integration/` and
`tests/e2e/` are validator-owned. Each ticket lists its files under both owners.

**No test and no worker reaches stats.nba.com or ESPN.** Builders and validators run where
those hosts are blocked, and tests use saved fixtures and fakes under the conftest socket
block. State-branch tests run `git` against file-path remotes under `tmp_path` only.

**Hand-made fixtures (ticket 04).** The design says the two `player_index*.json` fixtures and
the past-season game log are "captured with the probe". Only Jordan can run the probe, so
the builder of ticket 04 writes all three by hand from the documented nba_api response shape
(nba_api 1.12.0 `PlayerIndex.expected_data`, and the captured current-season game log for the
past-season log), labels every hand-made value in each fixture's `meta.note` (starting
`HAND-MADE`), and adds a docs/factory/warnings.md row saying they still need confirming with
the probe. They are confirmed by Jordan's probe run below, before this feature merges into
`main`.

**Local test runs** here use Python 3.13 and show 6 known failures in the zoneinfo/tzdata
tests (`tests/unit/test_config.py::test_oserror_from_zoneinfo_is_config_error` and
`tests/functional/test_cleanup_store_errors_criteria.py::test_criterion_18_tzdata_directory_name_is_config_error`).
They fail the same way on `main` and pass in CI on Python 3.12. `ci` on the pull request is
the judge; no ticket covers them.

| Order | Ticket | Summary | Builder files | Validator files | Depends on | Status |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | [01-cleanup-store-row-helpers](01-cleanup-store-row-helpers.md) | Cleanup: typed per-column conversions in the five store row helpers (no `int(str(...))`, no `type: ignore`), keyword `TeamSeasonStats`; no behaviour change | `nba_bot/storage/sqlite_store.py`; `tests/unit/test_sqlite_store_row_helpers.py` | `tests/functional/test_cleanup_store_row_helpers_criteria.py` | None | merged |
| 2 | [02-cleanup-request-spacing-and-probe-errors](02-cleanup-request-spacing-and-probe-errors.md) | Cleanup: request spacing measured from the end of the previous call; `parse_teams` rejects null names; probe failure lines show the exception type for non-`ProviderError`s and stay one line | `nba_api_provider.py`, `cli.py`; added tests in `test_nba_api_provider_schedule_players.py`, `test_cli_probe.py` | `tests/functional/test_cleanup_spacing_probe_errors_criteria.py` | 01 (order) | merged |
| 3 | [03-store-positions-and-league-reads](03-store-positions-and-league-reads.md) | Migration 6 (`player_positions`, `(season, game_date)` index); `PositionGroup`, `PlayerPosition`; `previous_seasons`; `Store` additions `upsert_player_positions`, `player_positions`, `league_logs_before`, `team_logs_before`, `game_logs`; criterion 11 rewritten as a literal 34-method table (no design parsing, no `eval`), exact member, table and version pins become subset checks | `migrations.py`, `storage/base.py`, `sqlite_store.py`, `domain.py`, `seasons.py`; `test_sqlite_store_positions.py` (new), `test_seasons.py`, `test_domain.py`, `test_sqlite_store_results_queries.py` | `test_store_positions_criteria.py` (new), `test_store_results_queries_criteria.py`, `test_store_games_logs_criteria.py`, `tests/e2e/test_core_feature.py`, `test_cleanup_store_errors_criteria.py` (criterion 12 `calls` table; added after PR #41) | 01 | merged |
| 4 | [04-position-provider-and-fixtures](04-position-provider-and-fixtures.md) | `PositionProvider`; `NbaApiStatsProvider.fetch_player_positions` / `get_player_positions` (`PlayerIndex`, spaced, retried, R21); `parse_position`, `parse_player_positions` (first readable row per id wins, skipped count per player, R32; amended after PR #42); three **hand-made, labeled** fixtures and their warnings row | `providers/base.py`, `nba_api_provider.py`; `player_index.json`, `player_index_2023-24.json`, `league_game_log_players_2023-24.json` (new); `test_nba_api_provider_positions.py` (new); one warnings.md row | `tests/functional/test_position_provider_criteria.py` | 02, 03 | merged |
| 5 | [05-backfill-config-and-probe-position-steps](05-backfill-config-and-probe-position-steps.md) | `[backfill] past_seasons` (0 to 3) and `BotConfig.backfill_past_seasons`; probe steps `get_player_positions(<current>)` and `(<oldest past>)`, saving `player_index*.json` and printing position texts with counts and the unparsed count | `config/bot.toml`, `config.py`, `cli.py`, `README.md`; `test_config.py`, `test_cli_probe.py` | `test_backfill_config_probe_positions_criteria.py` (new), `test_cleanup_config_and_transactions_criteria.py`, `test_cli_probe_criteria.py`, `test_cleanup_spacing_probe_errors_criteria.py`, `test_ingest_criteria.py`, `tests/e2e/test_data_providers_feature.py` (every probe-running test fakes `fetch_player_positions`, the e2e subprocess runner blocks sockets; added after PR #43) | 02, 03, 04 | merged |
| 6 | [06-state-branch-and-state-commands](06-state-branch-and-state-commands.md) | `ops/state_branch.py` (`pull_state`, `push_state`, one parentless commit, lease including the empty-value lease, no-op when unchanged, identity from env; `StatePullError` from `ls-remote` failures, `meta.json` with `branch`, push refused without a pull or a database, so a failed pull never leads to a push, R26 to R28); `state pull`, `state push --message TEXT` with `state error:` lines, `state` alone is exit 2 (R9) | `nba_bot/ops/` (new), `cli.py`; `test_state_branch.py`, `test_cli_state.py` (new) | `tests/integration/test_state_branch_integration.py`, `tests/functional/test_state_commands_criteria.py` (new) | 05 (order) | merged |
| 7 | [07-backfill-and-positions-jobs](07-backfill-and-positions-jobs.md) | `run_backfill` (past-season logs, then positions oldest first, skip by `fetch_log`, per-resource failure, `players_without_position`); `refresh_positions` (24 h); `Deps.position_provider`; `backfill [--force]`, `positions [--force]` | `jobs/backfill.py`, `jobs/positions.py` (new), `cli.py`; `test_backfill.py`, `test_positions_job.py`, `test_cli_backfill_positions.py` (new) | `tests/integration/test_backfill_integration.py`, `tests/functional/test_backfill_positions_criteria.py` (new) | 03, 04, 05, 06 (order) | merged |
| 8 | [08-backfill-workflow-and-ops-doc](08-backfill-workflow-and-ops-doc.md) | `backfill.yml` (`workflow_dispatch`, `force` input, `bot-state` group, `contents: write`, the four commands); docs/ops/backfill.md (Actions run, the four local commands, reading `players_without_position`). github-settings.md untouched | `.github/workflows/backfill.yml`, `docs/ops/backfill.md`; `test_backfill_workflow.py` (new) | `tests/functional/test_backfill_workflow_criteria.py` (new) | 06, 07 | merged |
| 9 | [09-state-branch-hardening](09-state-branch-hardening.md) | State branch hardening (design R33, from the ticket 06 review): `push_state` refuses a `meta.json` whose `remote_sha` is not null or 40 lowercase hex, or `db_sha256` not null or 64 lowercase hex; `pull_state` checks the `rev-parse` sha the same way; fetch by `refs/heads/<branch>`; `git cat-file blob` instead of `git show`; every `OSError` becomes `StatePullError`/`StatePushError` (temporary file created inside the cleanup, "pushed but not recorded" message). Two existing unit tests change (named in the ticket). **Runs after 08; must merge before the feature goes to `main`** | `nba_bot/ops/state_branch.py`; `tests/unit/test_state_branch.py` | `tests/integration/test_state_hardening_integration.py`, `tests/functional/test_state_hardening_criteria.py` (new); helpers in `tests/state_git_harness.py` if needed | 06; 08 (order) | merged |

Effort: 01 small, 02 small, 03 medium, 04 medium, 05 medium, 06 medium (about 220 lines after
R26 to R28, so not split), 07 medium, 08 small, 09 small (about 50 lines). None is large.

**Ticket 09** was added on 2026-12-07 from design revision R33 (the ticket 06 reviewer's
warnings). It runs after 08 and must merge into `feature/projection-data` before the feature
merges into `main`, and so before Jordan's first real backfill run creates `bot-data`.

## Differences from the design's suggested split (section 8)

The design suggests five tickets. This cut has eight:

- **Two cleanup tickets first (01, 02)**, from warnings rows on files this feature changes
  (see "Warnings rows" below).
- **The design's ticket 2 is split** into 04 (provider, parse, fixtures) and 05 (probe
  steps). The probe change turns six steps, six saved files and three validator test files
  into eight, so it is its own pull request.
- **The `[backfill] past_seasons` config key moves from the design's ticket 4 to 05**,
  because the probe is the first code that reads it
  (`previous_seasons(season, config.backfill_past_seasons)[-1]`).
- **Order:** state branch (06) after the probe steps, because Jordan's probe run (below) is
  the earliest check of the position source and should happen as soon as possible; 06 and
  07 only share `cli.py` with 05.

TPM choices made so that criteria can be checked (the architect confirmed all six and wrote them into the design):
the probe position line form in 05 Scope item 3; probe step labels
`get_player_positions(<season>)`; `meta.json` in `db_path`'s directory (2.5 says
`state/meta.json` for the default path); `repo_dir` for the `state` commands is the current
working directory; one INFO summary record for `backfill` and `positions`; the backfill
workflow's `force` input defaults to `false` and reaches the shell only through `env:` or
`if:`.

## Steps that need Jordan

The orchestrator tells Jordan about each of these; no worker can do them.

| When | What |
| --- | --- |
| **As soon as ticket 05 merges into `feature/projection-data`, and before this feature merges into `main`** | **Run the probe with the position steps** and settle design 7.3 item 3. Either from a checkout of `feature/projection-data` on your machine: `python -m nba_bot probe --save-dir <dir>`, or from Actions: "Run workflow" on Probe with the branch set to `feature/projection-data`, or `gh workflow run probe.yml --ref feature/projection-data` (probe.yml exists on `main`, which GitHub requires before it lists a dispatch workflow; the run uses the branch's code; it does not save files). From the two `get_player_positions(...)` lines confirm: (a) the endpoint answers; (b) the result set is `PlayerIndex` with `PERSON_ID` and `POSITION` (a different name fails parsing and shows as a `probe failed:` line); (c) the position texts are the `G`/`F`/`C` forms with `-` or the word forms (the `positions:` list and a low `unparsed:` count); (d) the oldest-season line lists that season's players (a row count in the hundreds). If (a) to (c) fail, ticket 04 goes back to the TPM for `CommonTeamRoster`; if only (d) fails, you choose between accepting the gap and 90 extra roster calls. If the shape matches ticket 04's hand-made fixtures, the warnings row for them is closed; if you ran it locally with `--save-dir`, the saved files can replace the hand-made ones in a follow-up ticket. |
| Before this feature merges into `main` | **The orchestrator does not merge feature 4 into `main` until you have confirmed the probe result above**, even after the end-to-end run and `ci` pass (design section 8: "Before this feature merges into `main`, Jordan runs the probe and settles 7.3 item 3"). The standing approval for feature merges covers the merge itself, not this check. |
| Right after this feature merges into `main` | **Run the backfill once.** Actions tab, "Backfill", "Run workflow" on `main` (or `gh workflow run backfill.yml --ref main`), as docs/ops/backfill.md says. This also creates the `bot-data` branch. If it fails with timeouts (stats.nba.com blocking GitHub's runners), run the four commands from docs/ops/backfill.md from your own clone (if `ingest` or `backfill` fails, still run `state push`; if `state pull` fails, stop). Then read `players_without_position` in the backfill log (near 0 settles 7.3 item 3 (d)). Feature 6 cannot ship until this has run (design section 8, feature 6). |
| Any time before the backfill | Confirm the `main` ruleset targets `main` only, so `bot-data` can be force-pushed by `GITHUB_TOKEN` (design 2.6). |

## Architect questions (answered)

The TPM's questions Q1 to Q8 are answered by design revisions R24 to R31 (section 7.5, with
the rules written into 2.3, 2.5, 4.2, 4.3, 4.6, 4.9 and 4.10; commit c9462bc on this branch).
The architect also confirmed the six TPM choices above unchanged and wrote them into the
design. The amended tickets build them exactly:

- **Q1 to R24 (ticket 03).** `previous_seasons` accepts only `^\d{4}-\d{2}$` with the second
  part `(first + 1) % 100`; `"2026-28"` and every other shape raise `ValueError` naming the
  string; a negative `count` raises `ValueError`. Criteria 03/5 to 7.
- **Q2 to R25 (ticket 05).** With `past_seasons = 0` the probe skips the oldest-season step:
  seven lines, one `fetch_player_positions` call, no `player_index_<season>.json`, exit 0.
  Criterion 05/12.
- **Q3 to R26 (ticket 06).** A pull that found no branch pushes with the empty-value lease
  `--force-with-lease=refs/heads/<branch>:`; never a plain push. Criterion 06/10.
- **Q4 to R28 (ticket 06).** `meta.json` holds `branch`, `remote_sha` and `db_sha256`; a
  missing or unreadable `meta.json`, one for another branch, or a missing database file
  raises `StatePushError` before any git call; `meta.json` is rewritten after a successful
  push, so a second push in the same run is a no-op. Criteria 06/1, 2, 5, 16 to 18.
- **Q5 to R27 (ticket 06).** `pull_state` deletes `meta.json` first; `git ls-remote
  --exit-code` decides whether the branch exists, and only exit 2 means "no branch yet";
  every other git failure raises the new `StatePullError` (CLI: one `state error:` line,
  exit 1); a pull that finds no branch while a local database exists refuses. So a failed
  pull can never be followed by a push of an empty or stale database: criterion 06/15
  checks exactly that, and 06/11 to 14 and 22 the parts of it.
- **Q6 to R29 (ticket 07).** `BackfillSummary.seasons` is always every covered past season,
  fetched or skipped; the command's INFO record includes `skipped`. Criteria 07/2, 4, 14, 15.
- **Q7 to R30 (ticket 08).** The pull step has `id: pull`; `state push` runs with
  `if: ${{ !cancelled() && steps.pull.outcome == 'success' }}`, so it runs after a failed
  `ingest` or `backfill` but never after a failed pull; docs/ops/backfill.md gives the same
  rule for a local run. Criteria 08/3, 5, 10.
- **Q8 to R31 (ticket 04).** The skipped-rows WARNING is logged only when at least one row
  was skipped. Criteria 04/8 and 9.

No question is open. Tickets 01 and 02 are unchanged by these answers.

## Warnings rows

Cut into tickets and removed from docs/factory/warnings.md: core/06 untyped store row helpers
(seen 4 times) and core/07 positional `TeamSeasonStats(*r)` (01); data-providers/03 request
spacing from the start of the previous call (with its data-providers/04 repeat),
data-providers/03 `parse_teams` null to `"None"`, data-providers/06 probe `step` printing only
`str(exc)` (02); core/10 criterion 11 `eval` of the design's `Store` block and core/07 exact
`Store` member counts (03, as design 4.4 "Store additions" assigns).

Added by this feature: ticket 04's builder adds one row for the three hand-made fixtures; it
closes when Jordan's probe run confirms them.

Left open on purpose (not in this feature's files, or the architect's call): core/08
`PRAGMA foreign_keys`; data-providers/01 `BEGIN IMMEDIATE` and non-sqlite input errors;
data-providers/07 `Store.close()` (the new commands keep closing the store the way `ingest`
does) and the ingest summary through `logging.basicConfig`; data-providers/02 retry rows and
the `ProviderError` docstring (the design comment it copies needs the architect too);
data-providers/05 ESPN rows; data-providers/08 ship rows; core/06 tie-break order (now in
design 4.4; closable when Jordan agrees); and the test-quality rows no ticket here touches.
