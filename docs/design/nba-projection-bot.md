# Technical Design: NBA Projection Bot (v1 MVP)

**Status:** signed off by Jordan (2026-11-28). His answers to the open questions are
recorded as decisions in section 7.2. Revised the same day to answer the TPM's
questions on feature 2 (Store behaviour) and the architect rows in
docs/factory/warnings.md; those changes are listed in section 7.5 and need Jordan's
sign-off before the TPM cuts tickets 07 to 09. The two factory questions that were open
are decided (D11 worker attribution and D13, section 7.2); none are open (7.3). D14
(Jordan adds the `ship` label as his approval) was added the same day.
**Revised 2026-11-29, pending Jordan's sign-off:** D15 replaces D14 (a `/approved` comment
from Jordan merges a feature pull request; section 2.6), and R15 to R18 (section 7.5)
settle the store-error, naive-datetime, time-zone and rollback rows from the core reviews.
Both are built in feature 3 (section 8). One new open question is in 7.3.
**Revised 2026-11-29 (second pass), pending Jordan's sign-off:** R19 to R23 (section 7.5)
answer the TPM's feature 3 questions Q1 to Q5 (docs/tickets/data-providers/README.md):
schedule season type, bad provider rows, malformed responses, `EspnStatusProvider` details,
and `run_ingest` and CLI details. The rules are in sections 4.3, 4.6 and 4.10. One
confirmation for Jordan is in 7.3 item 2.
**Revised 2026-12-07 (projection method), pending Jordan's sign-off:** the projection
method now follows docs/projection-spec.md. Two models run side by side (`full` is
posted, `baseline` is the benchmark; D16). New data: player positions and three past
seasons of game logs, loaded by a backfill (sections 3.2, 4.3, 4.6). Opponent measures,
pace and net rating are computed from the stored game logs (D19). The formula is in
section 4.5, the eval additions in 4.6 and 4.7, the backtest in 4.12, and the remaining
features are renumbered in section 8 (features 1 to 3 and `test-cleanup` are built and
unchanged). New decisions D16 to D30 are in section 7.2; the questions for Jordan are in
7.3 items 3 to 9. Features 1 to 3 are write-once: every change to built code below is a
new numbered migration or an additive interface change, and each one says so.
**Source:** docs/PRD.md (v1), docs/projection-spec.md

---

## 1. Summary

A Python application, run only by GitHub Actions scheduled workflows, that:

1. Ingests the NBA season schedule, league-wide player game logs, league-wide team stats
   and player positions through data-provider interfaces (nba_api is the only MVP stats
   provider). Game logs for the three past seasons are loaded once by a backfill.
2. About 60 minutes before each tip-off involving a tracked player, re-checks the player's
   status, computes a points / rebounds / assists projection with two swappable projection
   models, and posts one Discord message per player-game through a webhook. The `full`
   model (docs/projection-spec.md: expected minutes times per-minute rates, scaled for the
   opponent and pace) is the one posted; the `baseline` model (the simple weighted-average
   model) is stored as the benchmark and never posted.
3. Each morning, computes projected-vs-actual errors for the previous day's projections of
   both models, records which key teammates played, and posts one recap message with the
   miss per stat, the season-to-date mean absolute error per player, the benchmark's error
   next to the posted model's, and the error split by whether a key teammate sat.
4. A backtest reruns the `full` model on past games with only the data available before
   each game, tunes the spec's starting values, reports the error with each piece switched
   off, and fails a model change that makes the error worse.
5. Stores everything in one SQLite file that persists between runs on a dedicated git
   branch (`bot-data`), and guarantees a post is sent at most once.

There is no long-running process and no server. Merging to `main` is the deploy, because
the scheduled workflows run from `main`.

### PRD coverage

| PRD item | Covered by |
| --- | --- |
| FR1 Schedule detection | `jobs/ingest.py` (daily season-schedule refresh), `jobs/pregame.py` (finds tracked-player games in the posting window) |
| FR2 Pre-game projection | `jobs/pregame.py`, `projection/`, `messages.py`, `discord/publisher.py`, `.github/workflows/pregame.yml` |
| FR3 Player status handling | `providers/base.py` `StatusProvider`, `jobs/pregame.py` (fresh status fetch right before posting), `messages.py` (out notice, flag) |
| FR4 Next-day eval | `jobs/evaluate.py`, `messages.py`, `.github/workflows/morning.yml` |
| FR4 benchmark error and key-teammate split | `jobs/evaluate.py` (`compute_results` for both models, `benchmark_error_summary`, `teammate_split`), `projection/teammates.py`, `key_teammates` table, `messages.py` eval footer |
| FR5 Persistence | `storage/` (SQLite schema in section 3), `ops/state_branch.py` |
| Data: positions and three past seasons | `providers/base.py` `PositionProvider`, `player_positions` table, `jobs/backfill.py`, `jobs/positions.py` (sections 3.2, 4.3, 4.6) |
| Projection method v1 (docs/projection-spec.md) | `projection/full.py`, `projection/minutes.py`, `projection/context.py`, behind `projection/base.py` `ProjectionModel` (section 4.5) |
| Simple model kept as benchmark | `projection/baseline.py`, `[model] benchmarks` in config (D16) |
| Backtesting (spec, testing.md phase 4) | `nba_bot/backtest/`, `.github/workflows/backtest.yml` (section 4.12) |
| Success metrics (MAE) | `projection_results` table, `jobs/evaluate.py` `season_error_summary` |
| Data provider swappable | `providers/base.py` `StatsProvider`, `PositionProvider` and `StatusProvider` protocols |
| Never sent twice | `posts` table with `post_key` primary key, claim-then-send flow (section 2.4) |
| Secrets in Actions only | `DISCORD_WEBHOOK_URL` read from the environment, set from a GitHub Actions secret |
| Zero cost | GitHub Actions, SQLite, Discord webhook, free data sources only |

### Decisions made in this design (where the PRD offered a choice)

- **Storage:** SQLite, persisted on a `bot-data` git branch as a single force-pushed
  commit (section 3.1). Hosted Postgres is not used for the MVP. The store sits behind a
  `Store` protocol so Postgres can be swapped in later without touching jobs.
- **Delivery:** Discord webhook (not a bot token). One channel, no extra package, and a
  webhook cannot read or act on the server.
- **Automatic feature-to-main merge** (open item in docs/factory/design.md): a `ship.yml`
  workflow that merges a `feature/*` pull request into `main` when Jordan comments
  `/approved` on it and the `ci` check has passed on its head commit (section 2.6,
  decision D15, which replaces the `ship` label of D14).

Jordan's decisions on the questions this design raised (injury source, posting window,
at-most-once, repository visibility, and others) are listed in section 7.2.

---

## 2. Architecture

### 2.1 Repository layout

```
pyproject.toml                  package metadata, dependencies, ruff/mypy/pytest/coverage config
config/bot.toml                 tracked players, posting window, model choice, model settings
config/model_versions.toml      fingerprint of each model version's settings (D21)
nba_bot/
  __init__.py
  __main__.py                   calls cli.main()
  cli.py                        argparse commands, builds dependencies, exit codes
  config.py                     loads config/bot.toml and environment variables into BotConfig
  domain.py                     frozen dataclasses and enums shared by all modules
  clock.py                      Clock protocol, SystemClock, FixedClock (for tests)
  seasons.py                    season string and NBA-date helpers (America/New_York)
  providers/
    __init__.py
    base.py                     StatsProvider, PositionProvider, StatusProvider protocols, ProviderError
    retry.py                    retry with exponential backoff, request spacing
    nba_api_provider.py         NbaApiStatsProvider: fetch (raw dicts) + pure parse functions
                                (also implements PositionProvider, D17)
    espn_status_provider.py     EspnStatusProvider (ESPN public injuries JSON, decision D1)
  storage/
    __init__.py
    base.py                     Store protocol, record dataclasses
    migrations.py               ordered schema migrations, PRAGMA user_version
    sqlite_store.py             SqliteStore implements Store
  projection/
    __init__.py
    base.py                     ProjectionModel protocol, ProjectionInputs, InsufficientDataError
    context.py                  team-game totals, position lines, LeagueContext (pure, from game logs)
    features.py                 build_inputs() reads the Store; assemble_inputs() is pure
    minutes.py                  project_minutes() for the full model (pure)
    full.py                     FullModel (docs/projection-spec.md; posted)
    baseline.py                 BaselineModel (the simple model; benchmark, never posted)
    teammates.py                pick_key_teammates(), teammates_played() (pure)
    registry.py                 get_model(name, config), get_models(config)
  backtest/
    __init__.py
    engine.py                   run_backtest(): the full model on past games, as-of data only
    tune.py                     tune(): coordinate search over the starting values
    gate.py                     compare_reports(): fails a change that makes the error worse
  jobs/
    __init__.py
    ingest.py                   run_ingest()
    backfill.py                 run_backfill(): past-season logs and positions, once
    positions.py                refresh_positions(): current-season positions, daily
    pregame.py                  plan_pregame()
    evaluate.py                 compute_results(), plan_eval(), season_error_summary(),
                                benchmark_error_summary(), teammate_split()
    send.py                     send_claimed()
  messages.py                   pure formatters for pregame, out, and eval messages
  discord/
    __init__.py
    publisher.py                Publisher protocol, DiscordWebhookPublisher, ConsolePublisher
  ops/
    __init__.py
    state_branch.py             pull_state(), push_state() for the bot-data branch
tests/
  conftest.py                   blocks all network sockets; shared fixtures
  unit/                         builder-owned
  integration/                  validator-owned
  functional/                   validator-owned
  e2e/                          validator-owned
  fixtures/                     saved sample data (section 6.2)
.github/workflows/
  ci.yml                        the four CI gates, on every pull request
  ship.yml                      merges a feature branch into main on Jordan's /approved comment
  pregame.yml                   every 30 minutes during game hours
  morning.yml                   daily ingest, positions refresh and eval
  probe.yml                     workflow_dispatch only; runs `probe` against the real sources
  backfill.yml                  workflow_dispatch only; state pull, backfill, state push
  backtest.yml                  on every pull request: the backtest gate (section 4.12)
docs/ops/github-settings.md     one-time repository settings Jordan applies by hand
docs/ops/backfill.md            running the backfill from Actions or from Jordan's machine
docs/ops/telemetry.md           starting the local collector; launching sessions with telemetry
telemetry/
  run_claude.py                 factory launcher: sets telemetry env, execs `claude` (D11)
  otel-collector.yaml           local OTLP collector config (file exporter)
  output/                       collector output, gitignored, never committed
```

Python version: **3.12** (local and in Actions).

### 2.2 Module responsibilities and call graph

```
cli.main
  -> config.load_config
  -> build_deps (store, providers, clock); jobs that project call registry.get_models
  -> ops.state_branch.pull_state / push_state     (state pull | state push)
  -> jobs.ingest.run_ingest                        (ingest)
  -> jobs.backfill.run_backfill                    (backfill)
       -> StatsProvider.get_player_game_logs (past seasons), PositionProvider.get_player_positions
  -> jobs.positions.refresh_positions              (positions)
  -> jobs.pregame.plan_pregame                     (pregame)
       -> jobs.ingest.run_ingest (freshness guard, max_age 24h)
       -> StatusProvider.get_statuses              (fresh, never cached)
       -> projection.features.build_inputs -> Store
            -> projection.context (team games, LeagueContext) -> assemble_inputs
       -> published ProjectionModel.project, then each benchmark ProjectionModel.project
       -> messages.format_pregame / format_out
       -> Store.save_projection (every model), Store.claim_post (published only)
  -> jobs.evaluate.plan_eval                       (eval)
       -> jobs.evaluate.compute_results -> Store   (both models, key teammates)
       -> jobs.evaluate.season_error_summary, benchmark_error_summary, teammate_split -> Store
       -> messages.format_eval
       -> Store.claim_post
  -> backtest.engine.run_backtest / tune.tune / gate.compare_reports   (backtest ...)
       -> Store (read only) -> projection.context, features.assemble_inputs, FullModel
  -> jobs.send.send_claimed                        (send)
       -> Publisher.send
       -> Store.mark_sent / mark_failed
```

Rules that keep the project rules enforceable:

- Only `providers/` imports `nba_api` or calls any NBA or injury data source. Jobs receive
  providers as arguments typed by the protocols in `providers/base.py`.
- Only `discord/publisher.py` talks to Discord. Jobs other than `send.py` never send.
- Only `projection/registry.py` names concrete models. Jobs receive `ProjectionModel`s.
  The backtest is the one exception: it builds `FullModel` from a `FullModelConfig`
  directly, because it varies the settings (section 4.12).
- Everything inside `projection/` except `features.build_inputs` is pure (no Store, no
  clock, no I/O), so the live path and the backtest run the same arithmetic.
- Only the `nba_bot/storage/` package contains SQL or imports `sqlite3`: `migrations.py`
  holds the schema SQL, `sqlite_store.py` holds the queries. Everything else uses the
  `Store` protocol.
- `messages.py` is pure (no I/O), so formats are tested without fakes.
- All "now" comes from a `Clock` passed in; nothing calls `datetime.now()` directly
  except `SystemClock`.

### 2.3 Scheduled runs

**Pregame run** (`pregame.yml`, cron `5,35 14-23 * * *` and `5,35 0-3 * * *` UTC, which
covers posting for tip-offs from about 12:00 PM to 10:30 PM Eastern in both standard and
daylight time):

1. `state pull` restores the SQLite file from `bot-data`.
2. `pregame --run-id <id>`:
   - abandons claims left by earlier runs (they are never sent; see 2.4);
   - runs ingest if the last successful ingest is older than 24 hours;
   - finds games whose `tipoff_utc` is between now + `window_min` and now + `window_max`
     (defaults 45 and 75 minutes) and whose status is `scheduled`;
   - for each tracked player on either team in such a game, skips the player if
     `pregame:{game_id}:{player_id}` already exists in `posts`; otherwise fetches a fresh
     status, then either formats an out notice (status `OUT`) or builds inputs, projects
     with the published model, saves that projection, formats a pregame message with a
     flag when needed, and then projects and saves each benchmark model (D16, D30);
   - inserts each message into `posts` with status `claimed` and this run's id.
3. `state push` persists the claims. If this push fails, the workflow stops before
   sending.
4. `send --run-id <id>` sends only this run's `claimed` posts and marks each `sent` (with
   the Discord message id) or `failed`.
5. `state push` (runs even if step 4 failed) persists the sent and failed marks.

**Morning run** (`morning.yml`, cron `0 14 * * *` first attempt and `0 17 * * *` final
attempt, UTC):

1. `state pull`.
2. `ingest --force` refreshes schedule, players, game logs, and team stats; then
   `positions` refreshes the current season's positions if older than 24 hours (D27). A
   failure of `positions` is logged and does not stop the eval (the step uses
   `continue-on-error: true`).
3. `eval --run-id <id> [--final]` for the previous NBA date (America/New_York):
   - computes `projection_results` for every published projection that has no result yet
     and whose game is final and has game logs stored, then for every benchmark projection
     paired with such a published projection, and records the key teammates of each
     published player-game (D24) (this also backfills earlier days);
   - if `eval:{date}` already exists in `posts`, does nothing;
   - if there were no sent pregame projections that date, does nothing;
   - if any game from that date is not final yet and this is not the final attempt, does
     nothing (the 17:00 run tries again);
   - otherwise claims one eval message.
4. `state push`, `send --run-id <id>`, `state push` (always), as in the pregame run.
5. Uploads the SQLite file as a workflow artifact (14-day retention) as a backup.

Both workflows share the concurrency group `bot-state` with `cancel-in-progress: false`,
so no two runs ever touch the state at the same time. Both also accept
`workflow_dispatch` with a `dry_run` boolean input: on a dry run the `send` step uses
`--dry-run` (prints messages instead of posting) and both `state push` steps are skipped.

**Backfill run** (`backfill.yml`, `workflow_dispatch` only, input `force` boolean; D26):
`state pull`, `ingest`, `backfill [--force]`, `state push --message "backfill"`, in the
`bot-state` concurrency group. If stats.nba.com blocks GitHub's runners, Jordan runs the
same four commands from his own clone (docs/ops/backfill.md). A local run can collide
with a scheduled run; then `state push` fails its lease and nothing is lost, and he runs
the four commands again (the backfill skips seasons already stored).

Backfill workflow details (decision R30, TPM Q7 and the TPM's choices for ticket 08):

- **`force` input:** `type: boolean`, `default: false`. It reaches the shell only through
  `env:` or an `if:` condition, never through `${{ }}` inside a `run:`; `--force` is added
  only when it is true.
- **`state push` runs when `ingest` or `backfill` fails**, provided `state pull`
  succeeded: the pull step has `id: pull` and the push step has
  `if: ${{ !cancelled() && steps.pull.outcome == 'success' }}`. `run_backfill` stores and marks every season that succeeded before it
  re-raises (4.6 rule 4), and `ingest` writes each resource that succeeded, so pushing
  keeps that work and a rerun fetches only what failed. This is safe: the store commits
  per call, so the file is never half-written, and the push still uses the lease. The job
  still ends red, because the failed step failed. If `state pull` failed, nothing after it
  runs (the default), so a database that was not pulled is never pushed (R27).
- docs/ops/backfill.md gives the same rule for a local run: after a failed `ingest` or
  `backfill`, still run `state push --message "backfill"`; after a failed `state pull`,
  stop.
- **Runs from `main` only** (R34). The job has `if: github.ref == 'refs/heads/main'`, so a
  dispatch with `--ref <other branch>` (or another branch picked in "Use workflow from")
  is skipped and never writes `bot-data` with unreviewed code. Nothing needs a backfill on
  a feature branch before merge: tests use fakes, and the probe (unguarded, read-only,
  `contents: read`) is what checks the real sources from a feature branch. The same guard
  goes on `pregame.yml` (feature 6) and `morning.yml` (feature 7); `probe.yml` and
  `backtest.yml` (which never write `bot-data`) do not get it.
- **When to start a backfill** (R34). GitHub keeps one pending run per concurrency group
  and drops the older pending one when another queues, so a backfill holding `bot-state`
  during game hours can make queued pregame or morning runs drop each other: posts are
  skipped, never sent twice (the claim-push-send order and the lease are unchanged). The
  design keeps the single `bot-state` group, because serializing every writer of
  `bot-data` is what keeps the lease from failing mid-run; a separate group would only
  trade dropped runs for failed pushes. Instead, docs/ops/backfill.md tells Jordan to
  start a backfill (from Actions or locally) only between 04:00 and 12:59 UTC, when no
  pregame or morning run is scheduled (the pregame crons run 14:05 to 03:35 UTC, the
  morning ones at 14:00 and 17:00) and the 60-minute timeout ends before 14:00. The first
  backfill happens before any scheduled workflow exists, so it can run at any time.

**Backtest gate** (`backtest.yml`, on every `pull_request`; section 4.12, D28): reads the
database from `bot-data` without pushing, runs the backtest for the pull request's code
and config and for its base branch's code and config, and fails if the pull request
makes the error worse. It never writes to `bot-data` and never posts.

### 2.4 Never sending a post twice

The guarantee is **at most once**. A post can be lost in a crash; it can never be
duplicated.

1. Every message has a deterministic `post_key`: `pregame:{game_id}:{player_id}` (both the
   projection and the out notice use this key, so a player gets one pre-game message per
   game) and `eval:{YYYY-MM-DD}`.
2. `posts.post_key` is the primary key. `Store.claim_post` uses `INSERT ... ON CONFLICT DO
   NOTHING` and returns `False` if the key exists in any status.
3. Claims are pushed to `bot-data` before anything is sent. If the push fails, nothing is
   sent.
4. `send` only sends posts whose `run_id` equals the current run's id. A claim from any
   other run is marked `abandoned` at the start of the next plan step and is never sent.
   This closes the gap where a message was delivered but the `sent` mark failed to
   persist.
5. A failed send is marked `failed` and never retried automatically. The only retry
   inside `send` is on HTTP 429 (Discord rate limit), where the message was definitely not
   accepted.
6. The `bot-state` concurrency group serializes runs, and `push_state` uses
   `--force-with-lease` against the commit it pulled, so a concurrent writer causes a
   failed push (and therefore no send) instead of a lost claim.

### 2.5 Persistence between runs (`ops/state_branch.py`)

- The SQLite file lives at `state/nba_bot.sqlite3` in the runner. `state/` is in
  `.gitignore` on `main`.
- `pull_state` fetches `refs/heads/bot-data` and writes the database file out of that one
  commit with `git cat-file blob` (the exact steps are "Pull and push rules" below). If the
  branch does not exist yet, it leaves no file and the store creates an empty database
  (first run bootstraps itself). It writes `state/meta.json` with the pulled commit sha
  and the file's sha256.
- `push_state` does nothing if the file's sha256 is unchanged. Otherwise it builds a
  parentless commit with git plumbing (`hash-object -w`, `mktree`, `commit-tree`) and runs
  `git push --force-with-lease=refs/heads/bot-data:<pulled sha> origin <commit>:refs/heads/bot-data`.
  The branch always holds exactly one commit, so the repository does not grow with every
  run. Author and committer are set through `GIT_AUTHOR_*` / `GIT_COMMITTER_*` environment
  variables (`nba-bot`, `nba-bot@users.noreply.github.com`).
- Workflows grant `permissions: contents: write` so `GITHUB_TOKEN` can push to `bot-data`.
  Pushes made with `GITHUB_TOKEN` do not trigger other workflows.

**Pull and push rules** (decisions R26 to R28, TPM Q3 to Q5, added 2026-12-07 for feature
4). The one outcome these rules exist to prevent is a push that publishes an empty or
stale database over the real one. Everything below fails closed.

- **Where things are.** `repo_dir` is the current working directory for the `state`
  commands. `meta.json` sits in `db_path`'s directory (`state/meta.json` for the default
  path) and holds exactly `{"branch": <branch>, "remote_sha": <sha or null>,
  "db_sha256": <hex or null>}`.
- **`pull_state`, in this order** (R27):
  1. Delete `meta.json` if it exists, before any git call. So after any failure there is
     no `meta.json`, and `push_state` refuses (below).
  2. Ask whether the branch exists: `git ls-remote --exit-code --heads origin
     refs/heads/<branch>`. Exit 0: it exists. Exit 2 (git's "no matching ref"): it does
     not. Any other exit (no `origin` remote, network failure, authentication or
     permission failure, git missing): raise `StatePullError` naming the git command and
     its stderr's last line. Only exit 2 means "no branch yet"; a builder must not treat
     any other failure that way.
  3. Branch exists, in this order (R33, R34):
     1. `git fetch origin refs/heads/<branch>` (the full ref, so a tag with the same name
        is never fetched instead).
     2. `sha = git rev-parse FETCH_HEAD`, read **once**; it must be 40 lowercase hex
        characters, else `StatePullError`. `FETCH_HEAD` is never read again: every later
        command names `sha`, so another fetch in the same clone cannot pair one commit's
        database with another commit's sha.
     3. `git ls-tree <sha> -- <file name>` must print exactly one entry, of mode `100644`
        and type `blob`; anything else (missing, a tree, a symlink `120000`, an executable
        `100755`, a submodule) raises `StatePullError`. `push_state` only ever writes mode
        `100644`, so any other mode means a commit the bot did not make.
     4. `git cat-file blob <sha>:<file name>`; an empty result raises `StatePullError` (a
        SQLite database is never empty, and the bot never pushes an empty file).
     5. Write the bytes durably over `db_path` (see "Durable writes"); `remote_sha = sha`.
     Any non-zero exit raises `StatePullError`, and the temporary file is removed.
  4. Branch does not exist: if a file already exists at `db_path`, raise `StatePullError`
     ("local database exists but <branch> does not; move it away first"); the design never
     publishes a database that did not come from the branch, and never deletes a local
     file. Otherwise leave no file (the first run's store creates an empty database).
  5. Write `meta.json` (with `db_sha256` of the written file, or null), then return
     `StateMeta`.
- **`push_state`** (R26, R28):
  1. Read `meta.json`. Missing, not valid JSON, missing a key, a `branch` that differs
     from the `branch` argument, a `remote_sha` that is neither `null` nor exactly 40
     lowercase hex characters, or a `db_sha256` that is neither `null` nor exactly 64
     lowercase hex characters: raise `StatePushError` ("no state pull for <branch> in
     this checkout"); no git call (R28, R33). Git reads the lease's expected value as a
     revision, so only a full sha may reach it; a ref name such as `FETCH_HEAD` could
     otherwise pass the lease.
  2. No file at `db_path`: raise `StatePushError` ("no database to push"); no git call. A
     run that pulled and then wrote nothing has nothing to publish, and a missing file
     after a pull that wrote one means something removed it.
  3. File sha256 equal to `meta.db_sha256`: return `False`, no git call.
  4. Otherwise build the parentless commit and push with
     `--force-with-lease=refs/heads/<branch>:<remote_sha>`. When `remote_sha` is null (the
     pull found no branch), the lease is `--force-with-lease=refs/heads/<branch>:` with an
     empty expected value, which git reads as "the branch must not exist": if anyone
     created the branch after the pull, the push fails with `StatePushError` instead of
     overwriting it. A plain push is never used.
  5. After a successful push, update `meta.json` to the new commit and sha256, so a second
     `state push` in the same run is a no-op or a correct lease.
- **Filesystem errors** (R33, R34). Every `OSError` anywhere in `pull_state` becomes
  `StatePullError`, and every `OSError` anywhere in `push_state` becomes `StatePushError`,
  chained `from` it. Both functions have the same shape: one outer `OSError` handler
  around the whole body (no second, narrower wrapper inside), so checks such as
  `db_path.is_file()` (which raises for, say, a name that is too long) are covered too.
  The one special message stays: if the `meta.json` rewrite after a successful push
  fails, the error says the commit was pushed but not recorded, and the old `meta.json`
  makes the next push's lease fail rather than overwrite. The temporary file is created
  inside the cleanup `try`, so it is removed (and its descriptor closed) on any failure.
  A failed pull writes no `meta.json`.
- **Durable writes** (R34). The database and `meta.json` are each written to a temporary
  file in the same directory, flushed and `os.fsync`ed, renamed over the target with
  `os.replace`, and then the directory is `fsync`ed. `pull_state` writes `meta.json` only
  after the database write has returned. So after a crash or power loss in the local
  fallback, `meta.json` never records the real database's digest next to an empty or
  partial database file, which a resumed push would otherwise publish with a passing
  lease. Temporary files left by a hard kill (`.nba_bot.sqlite3.*`, `.meta.json.*`) are
  not cleaned up: they are never read or pushed, `state/` is ignored by git, and runners
  are discarded; docs/ops/backfill.md tells Jordan he can delete them.
- **CLI** (4.10): `StatePullError` and `StatePushError` each print one stderr line
  (`state error: <message>`, newlines replaced by spaces, no traceback) and return 1. From
  feature 6, every one-line error in the CLI goes through one helper,
  `_one_line(text) = " ".join(text.splitlines())`, so every line break `str.splitlines`
  recognizes (including VT, FF, NEL and U+2028) becomes a space (R34). In
  every workflow `state pull` is the first state step and nothing after a failed pull
  runs, so no job ever opens the store on an unpulled checkout in Actions.

### 2.6 CI gates and the deploy path

**`ci.yml`** runs on `pull_request` (any base branch) and `workflow_dispatch`. One job
named `ci`, Python 3.12, pip cache, `pip install -e ".[dev]"`, then:

1. `ruff check .` and `ruff format --check .`
2. `mypy`
3. `pytest` (all of tests/, including e2e)
4. coverage: `pytest --cov=nba_bot --cov-branch --cov-fail-under=80` (steps 3 and 4 are one
   command; the job fails if either fails)

**`ship.yml`** (merge of a finished feature into `main` on Jordan's approval, decision
D15; replaces the `ship` label and CI-rerun design of D14):

- **Trigger:** `issue_comment`, `types: [created]` only. GitHub runs `issue_comment`
  workflows from the copy of the file on the default branch (`main`), never from the pull
  request's branch, so a pull request cannot change its own approval path: edits to
  `ship.yml` on a feature branch take effect only after that branch is merged. There is no
  `workflow_run`, `pull_request`, `pull_request_target`, label, or `workflow_dispatch`
  trigger. Edited and deleted comments start nothing (`edited` and `deleted` are not
  listed). Review comments and review bodies are other events and are ignored; only a
  comment in the pull request's conversation counts.
- **No standing approval.** `/approved` acts once, at the moment it is posted, on the pull
  request's head commit at that moment. If the merge cannot happen then, the workflow
  says why in a comment and nothing is remembered; Jordan comments `/approved` again
  later. So there is no state to withdraw and no approval that can carry over to a commit
  Jordan has not seen.
- **Job `if:`** (expressions only, no shell; numbered guard comments in the file):
  1. the comment is on a pull request (`github.event.issue.pull_request` is set);
  2. the commenter is the repository owner:
     `github.event.comment.user.login == github.repository_owner`;
  3. cheap pre-filter: `contains(github.event.comment.body, '/approved')`, so ordinary
     comments do not start a runner. Guard 4 is the real body check.
  A comment failing guards 1 to 3 skips the job silently (no comment).
- **Step guards** (in `run:`, before the merge, in this order). Every event field and every
  value read from the API reaches the shell only through `env:` (`COMMENT_BODY`,
  `PR_NUMBER`, `GH_REPO`, and so on), never through `${{ }}` inside `run:`, because comment
  bodies and branch names are user-controlled text. The comment body is never echoed into
  a log line or a comment.
  4. **Exact body.** Remove every carriage return, strip leading and trailing whitespace
     (spaces, tabs, newlines), and lowercase; the result must equal `/approved` exactly.
     So `/approved`, ` /Approved \n` and `/APPROVED` match; `/approved please`,
     `please /approved`, `/ approved` and a quoted reply do not. No match: exit 0 silently.
  5. **Pull request shape**, read at run time with
     `gh pr view "$PR_NUMBER" --json state,baseRefName,headRefName,headRefOid,isCrossRepository`:
     `state` is `OPEN`, `baseRefName` is `main`, `headRefName` starts with `feature/`,
     `isCrossRepository` is `false` (same-repository guard; a fork's `feature/*` never
     qualifies). A value that does not match: refusal comment, exit 0. The `gh pr view`
     call itself failing: exit 1 (the step runs under `bash -e`; no merge is attempted).
  6. **Head sha.** `HEAD_SHA` is `headRefOid` from guard 5 and must be non-empty and 40 hex
     characters; otherwise refusal comment, exit 1 (fail closed; this also settles the
     core/11 empty-sha warning, since an empty sha can never reach the merge).
  7. **`ci` passed on that exact sha.** The comment carries no CI result, so the step reads
     `gh api "repos/$GH_REPO/commits/$HEAD_SHA/check-runs?check_name=ci&filter=latest"` and
     keeps check runs whose `app.slug` is `github-actions`. If none: refusal "CI has not
     run on <sha>". If the newest (highest `id`) is not `completed`: refusal "CI is still
     running on <sha>; comment /approved again after it passes". If it is `completed` and
     `conclusion` is not `success`: refusal "CI concluded <conclusion> on <sha>; not
     merging". All three exit 0. The newest run is used because a rerun after a failure
     adds a new check run, and it is what the ruleset's required `ci` check also reads.
- **Merge:** `gh pr merge "$PR_NUMBER" --merge --match-head-commit "$HEAD_SHA"`. If a push
  landed after guard 5, `--match-head-commit` makes GitHub refuse; if `main` moved (D13),
  the up-to-date rule refuses. On a refused merge the step posts a refusal comment with a
  link to the run and exits 1 (the run shows red). The ruleset still enforces the `ci`
  check and the up-to-date rule independently; guard 7 exists to give Jordan a clear
  reason and to fail closed, not as the only check.
- **Comments the workflow posts** (`gh pr comment "$PR_NUMBER" --body "..."`, text built
  only from fixed words, the sha, and the run URL `$GITHUB_SERVER_URL/$GH_REPO/actions/runs/$GITHUB_RUN_ID`):
  on success `Merged <sha> into main.`; on each refusal one line naming the guard that
  failed. No comment for guards 1 to 4. Comments made with `GITHUB_TOKEN` do not trigger
  workflows, and guard 2 would skip them anyway.
- **Permissions** (top-level; everything not listed is none): `contents: write` (merge),
  `pull-requests: write` (read the pull request, merge, post the comment; a pull request
  comment goes through the issues API, which accepts `pull-requests: write`),
  `checks: read` (check-runs API).
- **Concurrency:** `group: ship-${{ github.event.issue.number }}`,
  `cancel-in-progress: false`, so two quick `/approved` comments run one after the other;
  the second finds the pull request closed (guard 5) and posts a refusal.

Why `comment.user.login == github.repository_owner` and not `author_association ==
'OWNER'`: both come from GitHub, not from the comment text, so neither can be forged by a
commenter. The login check names exactly one account (Jordan's; the repository is owned by
his user account). `author_association` is a coarser class whose meaning changes if the
repository ever moves to an organization (`OWNER` would then mean every org owner, or the
field turns into `MEMBER`), while the login check fails closed in that case (an org's login
never authors a comment). A rename of Jordan's account renames `repository_owner` too, so
the check follows him.

Deploy flow per feature (decision D15). The exact replacement text for
`docs/ops/github-settings.md` is in "github-settings.md text for D15" below; the steps
are:

1. After the last ticket merges and the validator's end-to-end run passes on the feature
   branch, the orchestrator opens a pull request `feature/<name>` into `main`, waits for
   the `ci` check to finish (`gh pr checks <number> --watch`), and tells Jordan the pull
   request is ready, with the CI result. The orchestrator never posts `/approved`.
2. Jordan reviews the pull request and comments `/approved`. That comment is his approval
   and the merge: `ship.yml` merges the head commit if `ci` passed on it, and replies
   `Merged <sha> into main.`
3. If CI was still running, had failed, or the merge was refused, `ship.yml` replies with
   the reason and does nothing else. After the cause is fixed and `ci` has passed on the
   pull request's current head, Jordan comments `/approved` again.
4. If `main` moved after CI passed (D13), the orchestrator updates the feature branch from
   `main`; the push starts a new CI run, and the orchestrator tells Jordan when it has
   passed. Jordan comments `/approved` again, because the head is a new commit.
5. To withdraw before commenting, Jordan does not comment. There is nothing to withdraw
   afterwards: an `/approved` that did not merge is not remembered, and editing or deleting
   a comment does nothing.

No CI rerun is ever needed for approval, and `workflow_dispatch` runs of CI are irrelevant
to `ship.yml`. A merge by `ship.yml` uses `GITHUB_TOKEN`, so there is no `push` event on
`main` after it.

The first feature (the scaffold) is merged into `main` by hand after Jordan's approval,
because `ship.yml` only runs once it exists on `main`. **Cutover:** the D15 `ship.yml` is
built in feature 3, so feature 3's own pull request into `main` is still merged by the D14
`ship.yml` on `main` (the `ship` label, plus the orchestrator's CI rerun if needed), or by
hand by Jordan. From the first feature after feature 3, `/approved` is the only path.
Jordan deletes the `ship` label after feature 3 merges.

`docs/ops/github-settings.md` lists the one-time settings Jordan applies: add the
`DISCORD_WEBHOOK_URL` secret, set Actions workflow permissions to allow `GITHUB_TOKEN` to
create and approve pull requests, and a branch ruleset on `main` that requires a pull
request (0 approvals), requires the `ci` status check to pass, requires branches to be up
to date before merging (decision D13, applied 2026-11-28), blocks force pushes, and blocks
deletion. The ruleset is unchanged by D15. Because of the up-to-date rule, if `main` moves
after CI passed on a feature pull request, that pull request must be updated from `main`,
CI must pass on the new head, and Jordan comments `/approved` again. The repository is
public (decision D7), so rulesets are available on GitHub Free, and anyone can comment;
guard 2 makes every other commenter's comment a skipped job. The ruleset is a required
setting, not optional; Jordan applies it right after feature 1 merges (the `ci` check must
exist before it can be required). The `bot-data` branch is excluded from the ruleset so
`GITHUB_TOKEN` can force-push it.

**github-settings.md text for D15** (the ship.yml ticket in feature 3 makes exactly these
changes to `docs/ops/github-settings.md`; everything else in that file stays as it is).

Replace section 1 ("Create the `ship` label") with:

~~~markdown
## 1. Delete the `ship` label

The `ship` label is no longer used (decision D15). Delete it after feature 3
(`data-providers`) has merged into `main`; feature 3's own merge is the last one that uses
it. Nothing else replaces it in the settings: `/approved` needs no setup.
~~~

In section 3, replace the paragraph "The `ship` label is the human gate in place of an
approval. Only users with write access can apply it." with:

~~~markdown
Jordan's `/approved` comment is the human gate in place of an approval. `ship.yml` accepts
it only from the repository owner's account, so a comment from anyone else does nothing.
The ruleset is unchanged by this: 0 approvals, `ci` required, branches up to date.
~~~

Replace the whole "Deploy flow" section (its steps and the two bullets after them) with:

~~~markdown
## Deploy flow

1. After the last ticket merges and the validator's end-to-end run passes on the feature
   branch, the orchestrator opens a pull request `feature/<name>` into `main`, waits for
   the `ci` check to finish (`gh pr checks <number> --watch`), and tells Jordan the pull
   request is ready, with the CI result. The orchestrator never comments `/approved`.
2. Jordan reviews the pull request and comments `/approved` in its conversation. That
   comment is his approval and starts the merge. `ship.yml` checks that the comment is his,
   that the pull request is `feature/*` into `main` from this repository, and that `ci`
   passed on the pull request's current head commit, then merges that exact commit and
   replies `Merged <sha> into main.`
3. If CI is still running or failed, or GitHub refuses the merge, `ship.yml` replies with
   the reason and does nothing else. An `/approved` that did not merge is not remembered.
   Once `ci` has passed on the current head, Jordan comments `/approved` again.
4. If `main` has moved since CI passed, the up-to-date rule blocks the merge. The
   orchestrator updates the feature branch from `main`; the push starts a new CI run, and
   the orchestrator tells Jordan when it has passed. Jordan comments `/approved` again,
   because the head is a new commit.
5. To withhold approval, do not comment. Editing or deleting a comment does nothing, and
   only a new comment whose whole text is `/approved` (any letter case, surrounding spaces
   ignored) counts. Review comments and review summaries do not count.

Feature 1 is the exception: it was merged by hand after Jordan's approval. Feature 3
(`data-providers`) is merged by the previous `ship.yml` (the `ship` label), because the
`/approved` workflow only takes effect once it is on `main`.

- No CI rerun is ever needed for approval. Do not use "Run workflow" on CI for this;
  `ship.yml` reads the `ci` check on the pull request's head commit and nothing else.
- A merge made by `ship.yml` uses `GITHUB_TOKEN`, so it does not trigger other workflows:
  there is no `push` event on `main` after it. Scheduled workflows are unaffected because
  they read `main` when they run, but a future workflow triggered by `push` to `main` will
  not fire after a `ship.yml` merge.
~~~

---

## 3. Data model

### 3.1 Where data lives

| Data | Location | Durable? |
| --- | --- | --- |
| All tables below | `state/nba_bot.sqlite3` on the runner, persisted as the single file in the `bot-data` branch | Yes |
| Daily backup | `morning.yml` artifact `nba-bot-db-<date>`, 14-day retention | Yes, 14 days |
| Tracked players, model settings, window | `config/bot.toml` on `main` | Yes (code) |
| Fingerprint of each model version's settings | `config/model_versions.toml` on `main` | Yes (code) |
| Backtest reports | stdout and a JSON file uploaded as a workflow artifact (30-day retention); never in the database | Yes, 30 days |
| Discord webhook URL | GitHub Actions secret `DISCORD_WEBHOOK_URL` | Never in the repo or the database |

All timestamps are stored as UTC ISO 8601 strings (`2026-11-28T00:30:00+00:00`). All NBA
dates (`game_date`) are calendar dates in America/New_York, stored as `YYYY-MM-DD`.
Seasons are stored as `"2026-27"`. Schema version is tracked with `PRAGMA user_version`;
`storage/migrations.py` holds an ordered list of SQL migrations applied on open. It and
`storage/sqlite_store.py` are the only files with SQL (section 2.2).

### 3.2 Tables

**`teams`**

| Field | Type | Notes |
| --- | --- | --- |
| team_id | INTEGER PK | NBA team id |
| abbr | TEXT NOT NULL | e.g. `DEN` |
| name | TEXT NOT NULL | e.g. `Denver Nuggets` |

**`players`** (league-wide, refreshed daily)

| Field | Type | Notes |
| --- | --- | --- |
| player_id | INTEGER PK | NBA person id |
| full_name | TEXT NOT NULL | with diacritics as provided |
| team_id | INTEGER NULL | current team; NULL for free agents |
| updated_at | TEXT NOT NULL | UTC |

**`games`** (full season schedule)

| Field | Type | Notes |
| --- | --- | --- |
| game_id | TEXT PK | NBA game id, e.g. `0022600301` |
| season | TEXT NOT NULL | |
| game_date | TEXT NOT NULL | Eastern date |
| tipoff_utc | TEXT NOT NULL | |
| home_team_id | INTEGER NOT NULL | |
| away_team_id | INTEGER NOT NULL | |
| status | TEXT NOT NULL | `scheduled`, `in_progress`, `final`, `postponed` |
| updated_at | TEXT NOT NULL | |

Index: `(tipoff_utc)`, `(game_date)`.

**`player_game_logs`** (league-wide, for the current season and the three past seasons
(D26); extra columns stored for future modeling and v1.1)

| Field | Type |
| --- | --- |
| game_id | TEXT NOT NULL |
| player_id | INTEGER NOT NULL |
| team_id | INTEGER NOT NULL |
| opponent_team_id | INTEGER NOT NULL |
| season | TEXT NOT NULL |
| game_date | TEXT NOT NULL |
| is_home | INTEGER NOT NULL (0/1) |
| minutes | REAL NOT NULL |
| pts, reb, ast, oreb, dreb, fgm, fga, fg3m, fg3a, ftm, fta, stl, blk, tov, pf, plus_minus | INTEGER NOT NULL |

Primary key `(game_id, player_id)`. Index `(player_id, game_date)`. Migration 6 adds the
index `(season, game_date)` for the league-wide reads of section 4.4.

`minutes` holds whole minutes: `LeagueGameLog` returns `MIN` as an integer (seen in the
saved fixture). The method allows for this: overtime is found from a team's summed
minutes with a tolerance (section 4.5), never from an exact 240.

**`team_stats`** (one snapshot per team per ingest date, so any projection can be
reproduced and backtested later)

| Field | Type | Notes |
| --- | --- | --- |
| season | TEXT NOT NULL | |
| team_id | INTEGER NOT NULL | |
| as_of_date | TEXT NOT NULL | Eastern date of the ingest |
| games_played | INTEGER NOT NULL | |
| pace | REAL NOT NULL | possessions per 48 |
| def_rating | REAL NOT NULL | points allowed per 100 possessions |
| opp_pts_per100 | REAL NOT NULL | |
| opp_reb_per100 | REAL NOT NULL | |
| opp_ast_per100 | REAL NOT NULL | |
| saved_at | TEXT NOT NULL | UTC time the row was written (decision R3) |

Primary key `(season, team_id, as_of_date)`. A row is never updated or replaced once
written: the first snapshot of an Eastern date wins, and later ingests on the same date
leave it unchanged (decision R3). To reproduce a projection, use the latest snapshot with
`as_of_date <= ` the game's `game_date` and `saved_at <= ` the projection's `created_at`.
Only the `baseline` benchmark reads `team_stats`. The `full` model computes its pace, net
rating and opponent measures from `player_game_logs` (D19), so no columns are added here.

**`player_status_snapshots`** (every status fetched before a post)

| Field | Type | Notes |
| --- | --- | --- |
| id | INTEGER PK AUTOINCREMENT | |
| player_id | INTEGER NOT NULL | |
| game_id | TEXT NOT NULL | |
| level | TEXT NOT NULL | `available`, `probable`, `questionable`, `doubtful`, `out`, `unknown` |
| detail | TEXT NULL | e.g. "Left ankle sprain" |
| source | TEXT NOT NULL | e.g. `espn` |
| fetched_at | TEXT NOT NULL | |

**`projections`**

| Field | Type | Notes |
| --- | --- | --- |
| projection_id | INTEGER PK AUTOINCREMENT | |
| game_id | TEXT NOT NULL | |
| player_id | INTEGER NOT NULL | |
| model_name | TEXT NOT NULL | `full` (posted) or `baseline` (benchmark), D16 |
| model_version | TEXT NOT NULL | e.g. `1.0.0`; bump when a setting or the formula changes (D21) |
| pts, reb, ast | REAL NOT NULL | |
| expected_minutes | REAL NOT NULL | the projected minutes after every minutes rule (spec: "stored so the eval can tell a minutes miss from a rate miss") |
| details_json | TEXT NOT NULL | every rate, factor and adjustment the model applied (section 4.5 lists the `full` keys) |
| created_at | TEXT NOT NULL | |

Unique `(game_id, player_id, model_name)`. Keyed by model, so the `full` and `baseline`
projections of one player-game are two rows, and a future ML model can store its own
rows and be compared in evals. A benchmark row has no `posts` row; it is paired with the
published row of the same `(game_id, player_id)` (section 4.4 additions). A row is never updated or
replaced, so what was posted can always be read back (decision R4). `details_json` is
`json.dumps(details, sort_keys=True)`.

**`projection_results`**

| Field | Type | Notes |
| --- | --- | --- |
| projection_id | INTEGER PK, FK projections | |
| did_play | INTEGER NOT NULL (0/1) | 0 if the game is final, the game has log rows stored, and the player has no row with `minutes > 0` (D24) |
| actual_minutes | REAL NULL | NULL when did_play = 0 |
| actual_pts, actual_reb, actual_ast | INTEGER NULL | |
| err_pts, err_reb, err_ast | REAL NULL | signed: actual minus projected |
| evaluated_at | TEXT NOT NULL | |

At most one result per projection; a result is never updated or replaced.

**`posts`**

| Field | Type | Notes |
| --- | --- | --- |
| post_key | TEXT PK | `pregame:{game_id}:{player_id}` or `eval:{YYYY-MM-DD}` |
| kind | TEXT NOT NULL | `pregame`, `out`, `eval` |
| game_id | TEXT NULL | |
| player_id | INTEGER NULL | |
| eval_date | TEXT NULL | |
| projection_id | INTEGER NULL | set for `pregame` |
| content | TEXT NOT NULL | exact message text |
| status | TEXT NOT NULL | `claimed`, `sent`, `failed`, `abandoned` |
| run_id | TEXT NOT NULL | `${github.run_id}-${github.run_attempt}` |
| claimed_at | TEXT NOT NULL | |
| sent_at | TEXT NULL | set by `mark_sent` only |
| failed_at | TEXT NULL | set by `mark_failed` only (decision R6) |
| discord_message_id | TEXT NULL | set by `mark_sent` only |
| error | TEXT NULL | failure reason, set by `mark_failed` only; never contains the webhook URL |

Index `(run_id, status)`. Status moves only `claimed -> sent`, `claimed -> failed`, or
`claimed -> abandoned`; `sent`, `failed`, and `abandoned` are final (decision R6). A post
row is never deleted.

**`fetch_log`**

| Field | Type | Notes |
| --- | --- | --- |
| resource | TEXT PK | `schedule:{season}`, `game_logs:{season}`, `team_stats:{season}`, `players:{season}`, and from feature 4 `positions:{season}`; the backfill writes `game_logs:{season}` and `positions:{season}` for past seasons |
| fetched_at | TEXT NOT NULL | last successful fetch |

No schema change: the new resource names are values, not columns.

**`player_positions`** (new; migration 6, feature 4; D17, D18)

| Field | Type | Notes |
| --- | --- | --- |
| player_id | INTEGER PK | NBA person id |
| position_raw | TEXT NOT NULL | as the source gives it, e.g. `F-C` |
| groups | TEXT NOT NULL | normalized position groups, comma-separated in source order, each `G`, `F` or `C`, no repeats, e.g. `F,C` |
| season | TEXT NOT NULL | season of the source listing the row came from |
| updated_at | TEXT NOT NULL | UTC |

A separate table, not a column on `players`, because `players` holds only the current
season's players (`CommonAllPlayers(is_only_current_season=1)`), while the method needs the
positions of every player in the three past seasons too, and because `players` is built
(feature 2). One row per player. A write replaces a row only when the new row's `season`
is the same as or newer than the stored one, so a past-season backfill never overwrites a
current listing. Seasons compare correctly as text (`"2025-26" < "2026-27"`).

Migration 6 also creates the index `idx_player_game_logs_season_date ON player_game_logs
(season, game_date)`.

**`key_teammates`** (new; migration 7, feature 7 `next-day-eval`; D24)

| Field | Type | Notes |
| --- | --- | --- |
| game_id | TEXT NOT NULL | |
| player_id | INTEGER NOT NULL | the tracked player |
| rank | INTEGER NOT NULL | 1 = most possessions used |
| teammate_player_id | INTEGER NOT NULL | |
| played | INTEGER NOT NULL (0/1) | 1 if the teammate has a log row for this game with `minutes > 0` |
| recorded_at | TEXT NOT NULL | UTC |

Primary key `(game_id, player_id, rank)`. One set per tracked player-game, shared by every
model (who played does not depend on the model). Written once by `compute_results`
through `save_key_teammates` (all rows of one player-game in one transaction); never
updated or replaced.

Migrations 6 and 7 are appended to `MIGRATIONS` in `storage/migrations.py`; migrations 1 to
5 are not edited (they are built and live on `bot-data`).

### 3.3 Config file (`config/bot.toml`)

```toml
league_timezone = "America/New_York"   # NBA dates and season boundaries
display_timezone = "America/New_York"  # tip-off times in messages, Eastern (decision D6)
season_type = "Regular Season"         # regular season only (decision D9)

[posting]                              # 45 to 75 minutes with the 30-minute cron (decision D4)
window_min_minutes = 45
window_max_minutes = 75

[model]                                # D16
published = "full"                     # the only model whose projections are posted
benchmarks = ["baseline"]              # stored and evaluated, never posted

[backfill]                             # D26
past_seasons = 3                       # seasons before the current one (Jordan, 2026-12-02)

[baseline]                             # the simple model, kept as the benchmark (unchanged)
version = "1.0.0"
window_weights = { last5 = 0.5, last15 = 0.3, season = 0.2 }
back_to_back_minutes_factor = 0.96
defense_shrink = 0.5      # 0 ignores opponent defense, 1 applies it fully
pace_shrink = 1.0

# The full model. Every value is a starting value from docs/projection-spec.md
# ("Starting Values") unless the comment says "proposed" (the spec gives no number; D21).
# Changing any value below bumps full.version (D21).
[full]
version = "1.0.0"
pieces = { blowout_risk = true, shot_volume = true, position_defense = true, pace = true }

[full.minutes]
window_weights = { last5 = 0.50, last15 = 0.30, season = 0.20 }
regulation_minutes = 48.0              # an overtime game is scaled to 48 minutes of game time
reduced_game_weight = 0.5              # early exit or blowout game in the window: half weight
blowout_game_margin = 20               # a game counts as a blowout at a final margin of 20+
early_exit_share = 0.60                # a game counts as an early exit under 60% of usual minutes
back_to_back_factor = 0.96             # second night of a back-to-back
injury_return_min_missed = 3           # injury return applies after 3+ games missed in a row
injury_return_first_game_factor = 0.85 # first game back: baseline x 0.85
injury_return_step_games = 2           # the next two games back ...
injury_return_step_share = 0.5         # ... go halfway from last game's minutes to the baseline

[full.blowout_risk]
home_court_points = 2.0
no_change_below_margin = 10.0
trim_minutes_per_point = 0.3
max_trim_minutes = 3.0

[full.rates]
reb_ast_weights = { last5 = 0.25, last15 = 0.35, season = 0.40 }
shot_weights = { last5 = 0.35, last15 = 0.35, season = 0.30 }
last_season_phase_out_games = 20       # last season's rate mixed in, phased out over 20 games

[full.percentages]
# Two-point and three-point: this season and the three before it, weighted by attempts,
# older seasons counting less. Weights in order: this season, 1, 2 and 3 seasons back.
fg_season_weights = [1.0, 0.75, 0.5, 0.25]   # proposed: the spec gives no decay (D21)
# Free throw: all stored seasons, weighted by attempts (no decay).
ft_season_weights = [1.0, 1.0, 1.0, 1.0]

[full.opponent]
factor_share = 0.5                     # share of each factor applied
max_change = 0.15                      # largest change from one factor
position_weight = 0.5                  # position number / team number = 50% / 50%
early_season_prior_games = 10          # proposed: pull toward league average (D21)

[full.pace]
recent_games = 15                      # recent window for team pace
recent_weight = 0.5                    # proposed: blend of season and recent pace (D21)

[full.teammates]
key_count = 3                          # top 3 by usage and minutes (D24)

[[players]]
id = 1629029
name = "Luka Dončić"
status_names = ["Luka Doncic", "Luka Dončić"]   # names used to match the status source
# ... one [[players]] table per tracked player: Wembanyama 1641705, Tatum 1628369,
# Antetokounmpo 203507, Gilgeous-Alexander 1628983, Jokić 203999
```

Player ids are verified against the saved `commonallplayers` fixture in feature 3. Team
membership is never configured; it is read from the `players` table, because the PRD's
team list can go stale with trades.

**Validation of the new tables** (`load_config`, D21). Every key above is required; a
missing one raises `ConfigError("missing config key: full.minutes.back_to_back_factor")`
and so on, like the existing keys. Then, each failure a `ConfigError` naming the key:

- `model.published` is a non-empty string; `model.benchmarks` is a list of distinct
  non-empty strings that does not contain `published` (an empty list is allowed).
  Whether a name is a registered model is checked by `registry.get_models` (4.5), because
  `config.py` must not import `projection/`.
- `backfill.past_seasons` is an int from 0 to 3. The upper bound is the number of past
  seasons the percentage weights cover.
- `full.version` is a non-empty string. `full.pieces` has exactly the four keys shown,
  each a bool.
- Each `window_weights`, `reb_ast_weights` and `shot_weights` has exactly `last5`,
  `last15`, `season`, each `>= 0`, summing to 1.0 within 1e-9 (the existing baseline rule).
- Factors in (0, 1]: `back_to_back_factor`, `injury_return_first_game_factor`,
  `reduced_game_weight`. Shares in [0, 1]: `injury_return_step_share`, `factor_share`,
  `position_weight`, `recent_weight`. `early_exit_share` in (0, 1). `max_change` in [0, 1).
- Positive: `regulation_minutes`. Non-negative: `home_court_points`,
  `no_change_below_margin`, `trim_minutes_per_point`, `max_trim_minutes`.
- Ints `>= 1`: `blowout_game_margin`, `injury_return_min_missed`, `recent_games`,
  `key_count`, `last_season_phase_out_games`. Ints `>= 0`: `injury_return_step_games`,
  `early_season_prior_games`. A bool is not accepted where an int or float is required.
- `fg_season_weights` and `ft_season_weights`: exactly 4 numbers, each `>= 0`, the first
  `> 0`.

**Version bump rule** (D21). `config/model_versions.toml` records, for each model table
(`full`, `baseline`), the fingerprint of every version that was ever used:

```toml
[full]
"1.0.0" = "<sha256 hex>"
[baseline]
"1.0.0" = "<sha256 hex>"
```

The fingerprint is `sha256` of `json.dumps(table_without_version, sort_keys=True,
separators=(",", ":"))` over the raw TOML table (`[full]` with its sub-tables, or
`[baseline]`), so it does not depend on the dataclasses. A test (and the backtest gate,
4.12) calls `config.check_model_versions` and fails if the current version of either
table is missing from the file or recorded with a different fingerprint. So a changed
value without a new version fails CI, and the pull request that tunes values adds one
line with the new version. Existing lines are never edited; the reviewer checks this.

Environment variables: `DISCORD_WEBHOOK_URL` (required for `send` unless `--dry-run`),
`BOT_DB_PATH` (default `state/nba_bot.sqlite3`), `BOT_CONFIG_PATH` (default
`config/bot.toml`), `BOT_STATE_BRANCH` (default `bot-data`). For all four, a variable that
is unset, empty, or only whitespace is treated as unset (GitHub Actions passes `""` for a
missing secret); otherwise its value is used with surrounding whitespace stripped. So an
empty `DISCORD_WEBHOOK_URL` gives `discord_webhook_url = None`, and `send` without
`--dry-run` exits 2 (decision R8).

---

## 4. Interfaces

All signatures below are module boundaries. Internal helpers are the builder's choice.
Every function carries full type hints (mypy strict).

### 4.1 Domain types (`nba_bot/domain.py`)

```python
class GameStatus(StrEnum):
    SCHEDULED = "scheduled"; IN_PROGRESS = "in_progress"; FINAL = "final"; POSTPONED = "postponed"

class StatusLevel(StrEnum):
    AVAILABLE = "available"; PROBABLE = "probable"; QUESTIONABLE = "questionable"
    DOUBTFUL = "doubtful"; OUT = "out"; UNKNOWN = "unknown"

class PostKind(StrEnum):
    PREGAME = "pregame"; OUT = "out"; EVAL = "eval"

class PostStatus(StrEnum):
    CLAIMED = "claimed"; SENT = "sent"; FAILED = "failed"; ABANDONED = "abandoned"

@dataclass(frozen=True)
class Team: team_id: int; abbr: str; name: str

@dataclass(frozen=True)
class PlayerInfo: player_id: int; full_name: str; team_id: int | None

@dataclass(frozen=True)
class ScheduledGame:
    game_id: str; season: str; game_date: date; tipoff_utc: datetime
    home_team_id: int; away_team_id: int; status: GameStatus

@dataclass(frozen=True)
class PlayerGameLog:
    game_id: str; player_id: int; team_id: int; opponent_team_id: int; season: str
    game_date: date; is_home: bool; minutes: float
    pts: int; reb: int; ast: int; oreb: int; dreb: int; fgm: int; fga: int; fg3m: int
    fg3a: int; ftm: int; fta: int; stl: int; blk: int; tov: int; pf: int; plus_minus: int

@dataclass(frozen=True)
class TeamSeasonStats:
    team_id: int; season: str; games_played: int; pace: float; def_rating: float
    opp_pts_per100: float; opp_reb_per100: float; opp_ast_per100: float

@dataclass(frozen=True)
class PlayerStatus:
    player_id: int; level: StatusLevel; detail: str | None; source: str; fetched_at: datetime

@dataclass(frozen=True)
class StatLine: pts: float; reb: float; ast: float

@dataclass(frozen=True)
class Projection:            # lives here, not in projection/base.py (decision R7)
    player_id: int; game_id: str; model_name: str; model_version: str
    stats: StatLine; expected_minutes: float; details: Mapping[str, float]
```

`Projection` is in `domain.py` because both `storage/` (feature 2) and `projection/`
(feature 5) use it, and `storage/` must not import from `projection/`. It is added to
`domain.py` by the feature 2 ticket that stores projections.

**Additions** (additive: new types appended to `domain.py`; no existing type changes).
Positions in feature 4, key teammates in feature 7:

```python
class PositionGroup(StrEnum):
    GUARD = "G"; FORWARD = "F"; CENTER = "C"

@dataclass(frozen=True)
class PlayerPosition:
    player_id: int; position_raw: str; groups: tuple[PositionGroup, ...]; season: str
    # groups: non-empty, in source order, no repeats (D18)

@dataclass(frozen=True)
class KeyTeammate:
    rank: int; player_id: int; played: bool
```

`Projection.details` stays `Mapping[str, float]`; flags are stored as `0.0` or `1.0`.

### 4.2 Clock and seasons

```python
# nba_bot/clock.py
class Clock(Protocol):
    def now(self) -> datetime: ...            # timezone-aware UTC
class SystemClock: ...
class FixedClock:
    def __init__(self, now: datetime) -> None: ...
    def advance(self, delta: timedelta) -> None: ...

# nba_bot/seasons.py
def nba_date(moment: datetime, league_tz: ZoneInfo) -> date: ...
def season_for(day: date) -> str: ...          # Oct-Dec of 2026 and Jan-Sep of 2027 -> "2026-27"
def previous_seasons(season: str, count: int) -> list[str]: ...
# added in feature 4 (additive): newest first, "2026-27", 3 -> ["2025-26", "2024-25", "2023-24"];
# count 0 -> []; a malformed season string -> ValueError
```

`previous_seasons` input rules (decision R24, TPM Q1). A season string is well formed only
if it matches `^\d{4}-\d{2}$` and its second part equals `(first + 1) % 100`, written with
two digits; so `"2026-27"` and `"1999-00"` are valid, and `"2026-28"`, `"2026-2027"`,
`"26-27"`, `"2026_27"`, `" 2026-27"` and `""` raise `ValueError` naming the string. A
negative `count` raises `ValueError`; `0` returns `[]`. Both checks run before anything is
computed. A wrong-shaped season is a caller bug (every season in the bot comes from
`season_for`), and an empty list for a negative count would hide it.

### 4.3 Data providers (`nba_bot/providers/base.py`)

```python
class ProviderError(Exception): ...            # raised after retries are exhausted

class StatsProvider(Protocol):
    def get_season_schedule(self, season: str) -> list[ScheduledGame]: ...
    def get_teams(self) -> list[Team]: ...
    def get_players(self, season: str) -> list[PlayerInfo]: ...
    def get_player_game_logs(self, season: str, season_type: str) -> list[PlayerGameLog]: ...
    def get_team_stats(self, season: str, season_type: str) -> list[TeamSeasonStats]: ...

class StatusProvider(Protocol):
    def get_statuses(self, players: Sequence[TrackedPlayer], game_date: date) -> dict[int, PlayerStatus]: ...
    # Must return an entry for every requested player. A player missing from the source's
    # injury list is AVAILABLE. If the source cannot be reached, every entry is UNKNOWN
    # (it does not raise), so a status outage never blocks posting.
```

`TrackedPlayer` is defined in `config.py` (`id: int`, `name: str`, `status_names: tuple[str, ...]`).

**`NbaApiStatsProvider`** (`providers/nba_api_provider.py`) is the only module that
imports `nba_api`. Each method is split into a fetch step that returns the raw response
dict (via `get_dict()`, never pandas) and a pure `parse_*` function, so parsing is tested
against saved raw JSON:

```python
class NbaApiStatsProvider:
    def __init__(self, timeout_s: float = 30.0, min_interval_s: float = 0.7,
                 retry: RetryPolicy = RetryPolicy(), sleep: Callable[[float], None] = time.sleep) -> None: ...

def parse_schedule(raw: Mapping[str, Any], season: str) -> list[ScheduledGame]: ...
def parse_teams(raw: Sequence[Mapping[str, Any]]) -> list[Team]: ...
def parse_players(raw: Mapping[str, Any]) -> list[PlayerInfo]: ...
def parse_player_game_logs(raw: Mapping[str, Any], season: str, teams_by_abbr: Mapping[str, int]) -> list[PlayerGameLog]: ...
def parse_team_stats(advanced_raw: Mapping[str, Any], opponent_raw: Mapping[str, Any], season: str) -> list[TeamSeasonStats]: ...
```

Recommended nba_api sources (confirmed when fixtures are captured in feature 3):
`ScheduleLeagueV2` (full season, UTC tip times, game status), `nba_api.stats.static.teams`
(teams, no network), `CommonAllPlayers(is_only_current_season=1)` (current team per player),
`LeagueGameLog(player_or_team_abbreviation="P")` (all player game logs for the season in
one call; opponent from `MATCHUP`), `LeagueDashTeamStats` with `measure_type="Advanced"`
(pace, defensive rating) and `measure_type="Opponent"`, `per_mode="Per100Possessions"`
(opponent points, rebounds, assists per 100). Each ingest is five network calls.

**Which schedule games are returned** (decision R19, TPM Q1). D9 is enforced in
`parse_schedule`, so the store only ever holds games the bot may project and
`plan_pregame` needs no season-type filter:

1. `parse_schedule` returns a game only if its `gameId` starts with `"002"` (regular
   season). The prefix is a module constant `REGULAR_SEASON_GAME_ID_PREFIX = "002"`. This
   keeps NBA Cup group games and Cup quarterfinals and semifinals (they are regular-season
   games with `002` ids) and drops preseason (`001`), All-Star (`003`), playoffs (`004`),
   play-in (`005`) and the NBA Cup final (`006`).
2. It also drops a `002` entry whose home or away team id is missing or `0` (a knockout
   placeholder whose teams are not set yet). A later daily refresh adds the game once the
   teams are known.
3. Dropped entries are not logged (they are expected every day). `parse_schedule` never
   raises because of a season type.
4. The rule is fixed by D9 and does not read `config.season_type`; `season_type` is passed
   only to the game-log and team-stats calls (which use `"Regular Season"`).

Testable: a schedule fixture (or a copy of it) holding one entry each with ids
`001...`, `002...`, `004...`, `005...`, `006...`, plus one `002...` entry with away team
id `0`, parses to exactly the `002...` entries with both team ids set.

**Bad rows** (decision R20, TPM Q2). A pure `parse_*` function handles data problems in
otherwise well-formed responses like this:

1. `parse_player_game_logs`, a null (`None`) value in `MIN` or in any of the sixteen stat
   columns (`PTS` to `PLUS_MINUS`): the row is skipped, and one WARNING is logged per
   skipped row naming `GAME_ID`, `PLAYER_ID` and the first null column. The other rows are
   returned. Nulls in columns the design does not store (for example `FG_PCT`) are
   ignored.
2. `parse_player_game_logs`, an opponent abbreviation (the text after `" vs. "` or
   `" @ "` in `MATCHUP`) that is not a key of `teams_by_abbr`, or a `MATCHUP` that contains
   neither separator: raises `ProviderError` naming the abbreviation or the `MATCHUP` text
   and the `GAME_ID`. The whole resource fails, so `run_ingest` keeps the stored logs
   (4.6). An unknown team means the static team list is out of date, which needs a fix,
   not a silent gap.
3. `parse_team_stats`, a `TEAM_ID` present in one of the two responses and not the other,
   a `TEAM_ID` that appears twice in one response, or a null in any column it reads
   (`GP`, `PACE`, `DEF_RATING`, `OPP_PTS`, `OPP_REB`, `OPP_AST`): raises `ProviderError`
   naming the team id(s). League averages are the mean over all teams of one snapshot
   (4.5), so a partial snapshot is worse than none.
4. A null or missing identity value (`GAME_ID`, `PLAYER_ID`, `TEAM_ID`, `GAME_DATE`,
   `MATCHUP` in game logs; `gameId`, tip time, team ids in the schedule apart from rule 2 of
   R19; `PERSON_ID` in players) is a malformed response (R21 below), not a skipped row.
5. An empty row list (for example game logs or team stats before the regular season starts)
   is valid and parses to `[]`; it is not an error.

Testable: a copy of the game-log fixture with `PTS` set to `null` in one row parses to
every other row and logs one WARNING naming that row; a copy with one `MATCHUP` changed to
`"DEN vs. XYZ"` raises `ProviderError` from `parse_player_game_logs`; a copy of the
opponent team-stats fixture with one team's row removed raises `ProviderError` from
`parse_team_stats`.

**Malformed responses** (decision R21, TPM Q3). Every `StatsProvider` method of
`NbaApiStatsProvider` runs its fetch step inside `with_retries` and its parse step after
it, outside the retry loop:

1. `retry_on` for the fetch step is `(requests.exceptions.RequestException,
   json.JSONDecodeError)`. These are retried with backoff and become `ProviderError` after
   the last attempt (as now).
2. If the parse step raises `KeyError`, `IndexError`, `TypeError` or `ValueError` (a
   missing key, result set or header, a value of the wrong type, an unparseable date), the
   method raises `ProviderError("<method>: malformed response: <exc>")` chained `from` that
   exception. It is **not retried**: the same response parses the same way, and every
   extra call raises the block risk (7.1 risk 1).
3. `ProviderError` raised by a parse function itself (R20 rules 2 and 3) passes through
   unchanged and is not retried.
4. So the five `StatsProvider` methods raise only `ProviderError` for any bad or missing
   data, and `run_ingest`'s per-resource rule (4.6) always applies.

Testable: with `ScheduleLeagueV2` faked to return `{}`, `get_season_schedule` raises
`ProviderError` whose `__cause__` is a `KeyError`, the fake was constructed exactly once,
and no backoff sleep was recorded; the same for `CommonAllPlayers` returning a result set
without the `TEAM_ID` header, for `LeagueGameLog` returning `{"resultSets": []}`, and for
`LeagueDashTeamStats` returning a body without `resultSets`.

**Retry** (`providers/retry.py`):

```python
@dataclass(frozen=True)
class RetryPolicy: attempts: int = 4; base_delay_s: float = 2.0; max_delay_s: float = 30.0

def with_retries(fn: Callable[[], T], policy: RetryPolicy, sleep: Callable[[float], None],
                 retry_on: tuple[type[BaseException], ...]) -> T: ...
```

Exponential backoff (`base * 2**n`, capped). After the last attempt it raises
`ProviderError`.

**`EspnStatusProvider`** (`providers/espn_status_provider.py`), approved by Jordan
(decision D1) as the MVP status source: uses
`requests` to fetch the public ESPN NBA injuries JSON once per call, matches players by
`status_names` after Unicode normalization (strip accents, casefold), and maps the
source's status text to `StatusLevel` with a table kept in the module (`Out` -> OUT,
`Doubtful` -> DOUBTFUL, `Questionable` and `Day-To-Day` -> QUESTIONABLE,
`Probable` -> PROBABLE, anything else -> UNKNOWN). The mapping is confirmed against the
saved fixture.

`EspnStatusProvider` details (decision R22, TPM Q4):

```python
ESPN_INJURIES_URL: Final = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
SOURCE: Final = "espn"

class EspnStatusProvider:
    def __init__(self, clock: Clock, session: requests.Session | None = None,
                 timeout_s: float = 15.0) -> None: ...   # None -> a new requests.Session()
    def fetch_injuries(self) -> dict[str, Any]: ...      # one GET; ProviderError on failure
    def get_statuses(self, players: Sequence[TrackedPlayer], game_date: date) -> dict[int, PlayerStatus]: ...

def parse_injuries(raw: Mapping[str, Any], players: Sequence[TrackedPlayer],
                   fetched_at: datetime) -> dict[int, PlayerStatus]: ...
```

1. **Constructor and `fetched_at`.** `fetched_at = clock.now()`, read once per
   `get_statuses` call, right after `fetch_injuries` returns or raises; every entry of that
   call carries the same value. `build_deps` passes the same `SystemClock` it puts in
   `Deps.clock`. The constructor opens no socket.
2. **`game_date` is not used.** ESPN's list is the current list, not a per-date one. The
   argument stays in the protocol so a per-date source can replace ESPN without changing
   callers; a docstring says it is ignored.
3. **The ESPN shape read.** Top level: an object whose `"injuries"` is a list of team
   objects; each team object's `"injuries"` is a list of entries. In an entry, the name is
   `entry["athlete"]["displayName"]` and the status text is `entry["status"]`. The builder
   confirms these field names against the captured fixture; if they differ, the ticket goes
   back to the TPM before building.
4. **`detail`.** Built from `entry["details"]`: the non-empty string values of `side`,
   `type` and `detail`, in that order, skipping a `side` of `"Not Specified"`, joined with
   single spaces, then lowercased except the first character (so `Left`, `Ankle`,
   `Sprain` gives `"Left ankle sprain"`). If `details` is missing or gives no words,
   `detail` is `None`. `AVAILABLE` and `UNKNOWN`-from-outage entries have `detail` `None`.
   An unmapped status text still keeps its `detail`.
5. **What counts as "cannot be reached".** `fetch_injuries` raises `ProviderError`
   (chained) for any `requests.exceptions.RequestException`, a non-2xx status, or a body
   that is not JSON. `parse_injuries` raises `ProviderError` if `raw` is not an object or
   its `"injuries"` is missing or not a list. In all four cases `get_statuses` logs one
   WARNING and returns every requested player as `UNKNOWN` with `detail` `None`; it never
   raises. Below the top level, a team object or entry that is not an object, or an entry
   without a string athlete name, is ignored (it cannot be matched); a matched entry whose
   status is missing or not a string maps to `UNKNOWN`. `parse_injuries` catches its own
   `KeyError`, `TypeError`, `AttributeError` and `ValueError` so it raises nothing but
   `ProviderError`, and `get_statuses` catches only `ProviderError`.
6. **`source`** is `"espn"` (`SOURCE`) on every entry, including `AVAILABLE` and `UNKNOWN`.
7. **No retries.** One GET per `get_statuses` call, with `timeout=timeout_s`. An outage
   already gives a visible "not confirmed" flag (D3), and the call sits inside the posting
   window, where a backoff loop costs more than it saves.
8. **Several entries match one player** (for example under two `status_names`): the most
   severe level wins, in the order `OUT`, `DOUBTFUL`, `QUESTIONABLE`, `PROBABLE`,
   `UNKNOWN`, and `detail` comes from the winning entry; between entries of the same level
   the first in document order wins.
9. **The URL** is `ESPN_INJURIES_URL` above (free, no key), requested with no query
   parameters. The builder confirms it while capturing fixtures; a different URL or shape
   sends the ticket back to the TPM.

Testable: a fake session returning status 500, and one returning 200 with the body
`"not json"` (its `.json()` raises `ValueError`), each give all `UNKNOWN` from
`get_statuses` and `ProviderError` from `fetch_injuries`; `parse_injuries({"foo": []}, ...)`
raises `ProviderError`; with a `FixedClock`, every entry's `fetched_at` equals the clock
time and `source == "espn"`; a fixture copy listing one player as `Questionable` and again
as `Out` gives `OUT` with the `Out` entry's `detail`.

**Positions and past seasons** (feature 4; D17, D18, D26). All additive.

`StatsProvider` is **not changed**: `get_player_game_logs(season, season_type)` already
takes any season, so the backfill calls it for past seasons unchanged. Positions get a new
protocol of their own, so the built `StatsProvider` (and the tests that pin its exact
method set) stay as they are, and a paid source can supply positions separately:

```python
# providers/base.py (added)
class PositionProvider(Protocol):
    def get_player_positions(self, season: str) -> list[PlayerPosition]: ...
    # Every player the source lists for that season whose position parses (D18).
    # Raises only ProviderError, under the same R21 rules as StatsProvider methods.
```

`NbaApiStatsProvider` implements it with two added methods and one pure parse function:

```python
    def fetch_player_positions(self, season: str) -> dict[str, Any]: ...   # one call, spaced and retried like _fetch
    def get_player_positions(self, season: str) -> list[PlayerPosition]: ...

def parse_player_positions(raw: Mapping[str, Any], season: str) -> list[PlayerPosition]: ...
def parse_position(text: str) -> tuple[PositionGroup, ...]: ...   # () if it cannot be read
```

**Source** (D17). None of the saved payloads holds a player position:
`common_all_players.json` (headers `PERSON_ID` to `OTHERLEAGUE_EXPERIENCE_CH`),
`league_game_log_players.json`, `schedule_league_v2.json` and both team-stats files have
no position field (the team-stats files carry only a `PlayerPosition` request parameter,
`null`). So no endpoint the bot already calls gives one. The candidate is nba_api's
`PlayerIndex` endpoint (`nba_api.stats.endpoints.PlayerIndex(season=..., league_id="00")`),
one call per season for every listed player, with a `POSITION` column. It is unconfirmed:
the probe must verify it (7.3 item 3). The fallback, if `PlayerIndex` is missing, has no
`POSITION`, or does not list past seasons' players, is `CommonTeamRoster(team_id, season)`
(30 calls per season, `POSITION` column); choosing it sends the parse ticket back to the
TPM, since the call count and spacing change.

**Parse rules** (`parse_player_positions`):

1. Reads the result set named `PlayerIndex` by header name: `PERSON_ID` and `POSITION`.
   A missing result set or header, or a null or non-int `PERSON_ID`, is a malformed
   response (R21: `ProviderError` chained from the `KeyError` or `TypeError`, not retried).
   The probe confirms the result-set and header names; a different name sends the ticket
   back to the TPM.
2. `parse_position(text)`: split on `-`; each part, stripped and case-folded, maps `g` and
   `guard` to `G`, `f` and `forward` to `F`, `c` and `center` to `C`; repeats are dropped,
   source order kept. So `"F-C"` gives `(F, C)`, `"Guard-Forward"` gives `(G, F)`, `"C"`
   gives `(C,)`. An empty or null text, or any part that does not map, gives `()`.
3. A row whose position gives `()` is skipped. One WARNING per call gives the count of
   skipped rows (not one per row; many inactive players have no position). The WARNING is
   logged only when the count is above 0; a call that skips nothing logs nothing (decision
   R31, TPM Q8).
4. A `PERSON_ID` listed more than once (decision R32): rows are read in document order,
   and the **first row whose position is readable** (does not give `()`) wins. Rows for
   that id before it (unreadable) and after it (readable or not) are dropped. An id whose
   rows are all unreadable gives no `PlayerPosition`. Rules 3 and 4 combine like this: the
   skipped count in rule 3 counts **player ids** that end with no readable row, once each,
   not rows; a dropped duplicate row of an id that has a winning row is not counted. So
   for a single-row id the count is unchanged, and the output holds at most one
   `PlayerPosition` per id, in the order of each id's winning row.

**Two positions** (D18). A player listed at two positions belongs to both groups with
equal weight: his position factor is the mean of the factors of his groups, and his stat
line counts half to each group when a defense is measured by position (4.5). A player with
no stored position counts in team numbers but not in any position group, and when the
projected player has none, only the team number is used.

**Probe** (additive change to `_run_probe`). Two new steps after `get_team_stats`:
`get_player_positions` for the current season and for the oldest backfill season
(`previous_seasons(season, config.backfill_past_seasons)[-1]`), each saving its raw
response (`nba_api/player_index.json` and `nba_api/player_index_<season>.json`) and
printing, besides the row count and fields, the distinct `POSITION` texts with counts and
how many rows parse to `()`. Jordan reads that output to settle 7.3 item 3.

Probe details (decision R25, TPM Q2 and the TPM's choices for ticket 05):

- **Labels.** Each step's label is `get_player_positions(<season>)`, used both in its
  output line and in a `probe failed:` line.
- **Output line**, exactly:
  `get_player_positions(<season>): <n> rows; fields: player_id, position_raw, groups, season; positions: <text>=<count>, ...; unparsed: <k>`
  where `<n>` is `len(parse_player_positions(raw, season))`; the `positions` list holds
  every distinct raw `POSITION` value of the result set, each written with `json.dumps`
  (so `"F-C"`, `""`, `null`), ordered by count descending, then by that written text
  ascending; `<k>` counts rows whose `POSITION` parses to `()`, null included.
- **No past seasons.** With `backfill_past_seasons = 0` the oldest-season step does not
  run: no line, no `probe failed:` line, no saved file, and it does not affect the exit
  code; the probe prints the other seven lines. There is no past season to check, so a
  skip is the true result, and failing would make a valid config look broken.

### 4.4 Storage (`nba_bot/storage/base.py`)

```python
class StoreError(Exception): ...
# Any database failure that is not a named conflict (decision R15): lock timeout
# ("database is locked"), a constraint failure from bad input (NOT NULL, CHECK, a UNIQUE
# index not named below), I/O or corruption, a failed migration in __init__. Chained
# `from` the sqlite3 exception; the message starts with the Store method name.

class StoreConflictError(StoreError): ...
# Raised when a write would break a stored invariant: a duplicate projection or result, a
# result for an unknown projection, or a mark on a post that is missing or not `claimed`.
# The store raises it before changing anything. Only these named cases raise it; it is
# detected by an explicit check (a SELECT inside the transaction, or a UNIQUE failure on
# the named key only), never by catching every sqlite3.IntegrityError (decision R15).
# sqlite3 exceptions never leave the store: a Store method raises only StoreConflictError,
# StoreError, or the ValueError cases named in the method behaviour list.

@dataclass(frozen=True)
class PostRecord:
    post_key: str; kind: PostKind; content: str; status: PostStatus; run_id: str
    claimed_at: datetime; game_id: str | None = None; player_id: int | None = None
    eval_date: date | None = None; projection_id: int | None = None
    sent_at: datetime | None = None; failed_at: datetime | None = None
    discord_message_id: str | None = None; error: str | None = None

@dataclass(frozen=True)
class StoredProjection:
    projection_id: int; projection: Projection; created_at: datetime

@dataclass(frozen=True)
class ProjectionResult:
    projection_id: int; did_play: bool; actual: StatLine | None; actual_minutes: float | None
    error: StatLine | None; evaluated_at: datetime     # error = actual - projected

class Store(Protocol):
    # reference data
    def upsert_teams(self, teams: Sequence[Team]) -> None: ...
    def get_team(self, team_id: int) -> Team | None: ...
    def upsert_players(self, players: Sequence[PlayerInfo], at: datetime) -> None: ...
    def get_player(self, player_id: int) -> PlayerInfo | None: ...
    # schedule
    def upsert_games(self, games: Sequence[ScheduledGame], at: datetime) -> None: ...
    def get_game(self, game_id: str) -> ScheduledGame | None: ...
    def games_tipping_between(self, start_utc: datetime, end_utc: datetime) -> list[ScheduledGame]: ...
    def games_on(self, game_date: date) -> list[ScheduledGame]: ...  # ORDER BY tipoff_utc, game_id
    def team_played_on(self, team_id: int, game_date: date) -> bool: ...
    # game logs and team stats
    def upsert_player_game_logs(self, logs: Sequence[PlayerGameLog]) -> None: ...
    def player_logs_before(self, player_id: int, season: str, before: date) -> list[PlayerGameLog]: ...  # newest first: ORDER BY game_date DESC, game_id DESC
    def get_game_log(self, game_id: str, player_id: int) -> PlayerGameLog | None: ...
    def save_team_stats(self, stats: Sequence[TeamSeasonStats], as_of: date, at: datetime) -> None: ...
    def team_stats_as_of(self, season: str, on_or_before: date) -> dict[int, TeamSeasonStats]: ...  # latest snapshot per team
    # freshness
    def last_fetched(self, resource: str) -> datetime | None: ...
    def mark_fetched(self, resource: str, at: datetime) -> None: ...
    # status, projections, results
    def record_status(self, game_id: str, status: PlayerStatus) -> None: ...
    def save_projection(self, projection: Projection, at: datetime) -> int: ...  # returns projection_id
    def get_projection(self, projection_id: int) -> StoredProjection | None: ...
    def projections_missing_results(self, model_name: str) -> list[StoredProjection]: ...
    def save_result(self, result: ProjectionResult) -> None: ...
    def season_results(self, season: str, model_name: str, player_id: int, through: date) -> list[ProjectionResult]: ...
    # posts
    def get_post(self, post_key: str) -> PostRecord | None: ...
    def claim_post(self, post: PostRecord) -> bool: ...           # False if post_key exists
    def claimed_posts(self, run_id: str) -> list[PostRecord]: ...  # oldest first
    def abandon_stale_claims(self, current_run_id: str) -> int: ...
    def mark_sent(self, post_key: str, message_id: str, at: datetime) -> None: ...
    def mark_failed(self, post_key: str, error: str, at: datetime) -> None: ...
    def sent_pregame_posts_on(self, game_date: date) -> list[PostRecord]: ...

class SqliteStore:  # implements Store
    def __init__(self, path: Path | str) -> None: ...   # ":memory:" allowed; runs migrations
    def close(self) -> None: ...
```

**Method behaviour** (what ticket criteria check). "Published" below means: a `posts` row
exists with `kind = 'pregame'`, `status = 'sent'`, and `projection_id` equal to the
projection's id. Every list is returned in the stated order; ties break on the last key
named. Writes from one call are one transaction.

Errors, datetimes and transactions (decisions R15, R16, R18), for every `Store` method:

- **Errors.** A `Store` method raises only `StoreConflictError` (the named conflicts
  below), `StoreError` (every other `sqlite3.Error`, wrapped `from exc`, message
  `<method>: <sqlite message>`), or `ValueError` (input checks named here, raised before
  any SQL runs). `SqliteStore.__init__` raises `StoreError` for a failed connect or
  migration. Testable: under lock contention `claim_post` raises `StoreError` whose
  `__cause__` is `sqlite3.OperationalError`; `record_status` with `source=None` raises
  `StoreError`, not `sqlite3.IntegrityError`; `save_projection` with a `None` stat raises
  `StoreError`, not `StoreConflictError`. Existing tests that expect a raw `sqlite3`
  exception from a `Store` method are updated to expect `StoreError`.
- **Every datetime must be timezone-aware.** Every `datetime` a method writes or compares
  (`at`, `tipoff_utc`, `fetched_at`, `claimed_at`, `sent_at`, `failed_at`, `evaluated_at`,
  `start_utc`, `end_utc`, and any field of a record passed in) is checked by
  `_require_aware`; a naive one raises `ValueError` naming the argument or field, and
  nothing is written. `_to_text` calls `_require_aware` itself, so no write path can skip
  it. `date` values are not affected.
- **Rollback never masks the error.** `_transaction` issues `ROLLBACK` only if
  `self._conn.in_transaction` is true, so when SQLite has already ended the transaction
  the original exception is the one raised (as `SqliteStore.__init__` already does).

Schedule:

- `games_tipping_between(start_utc, end_utc)`: games with `start_utc <= tipoff_utc <
  end_utc` (start inclusive, end exclusive), **in every status**, ordered by
  `tipoff_utc`, then `game_id`. `plan_pregame` keeps only `scheduled` ones (decision R1).
  Both arguments must be timezone-aware; a naive datetime raises `ValueError` (now the
  rule for every method, R16).
- `team_played_on(team_id, game_date)`: `True` if a game on that `game_date` has the team as
  home or away and its status is anything other than `postponed` (`scheduled`,
  `in_progress`, or `final`). A postponed game was not played, so it does not make the next
  game a back-to-back (decision R2).

Team stats:

- `save_team_stats(stats, as_of, at)`: inserts one row per team with `as_of_date = as_of`
  and `saved_at = at`. If a row for `(season, team_id, as_of_date)` already exists it is
  left unchanged and that team's new row is dropped (no error). Other teams in the same
  call are still inserted (decision R3).
- `team_stats_as_of(season, on_or_before)`: for each team, the row with the greatest
  `as_of_date <= on_or_before` in that season; empty dict if none.

Status, projections, results:

- `record_status(game_id, status)`: appends a `player_status_snapshots` row; never
  conflicts.
- `save_projection(projection, at)`: inserts and returns the new `projection_id`, with
  `created_at = at`. If a row with the same `(game_id, player_id, model_name)` exists it
  raises `StoreConflictError` and the existing row is unchanged (decision R4).
- `get_projection(projection_id)`: the stored row, with `details` equal to what was saved;
  `None` if missing.
- `projections_missing_results(model_name)`: projections of that model that are
  published, whose game has status `final`, and that have no `projection_results` row,
  ordered by the game's `tipoff_utc`, then `projection_id`. The store does all three
  filters in one query (decision R5). Unpublished projections and projections for
  postponed games never get a result.
- `save_result(result)`: inserts. Raises `StoreConflictError` if a result for that
  `projection_id` exists or no such projection exists; nothing is written.
- `season_results(season, model_name, player_id, through)`: results of published
  projections of that model and player whose game has `games.season = season` and
  `games.game_date <= through` (inclusive), ordered by `game_date`, then `projection_id`.
  It **includes** `did_play = False` results; `season_error_summary` skips them when it
  averages (decision R5).

Posts:

- `get_post(post_key)`: the row or `None`.
- `claim_post(post)`: `post.status` must be `CLAIMED` and `sent_at`, `failed_at`,
  `discord_message_id`, and `error` must be `None`; otherwise `ValueError` and nothing is
  written. Inserts with `INSERT ... ON CONFLICT DO NOTHING`; returns `True` if inserted,
  `False` if the key exists in any status (the existing row is unchanged). The store does
  not check that kind-specific fields are set; the planners build the record (decision R6).
- `claimed_posts(run_id)`: posts with `status = 'claimed'` and that `run_id`, ordered by
  `claimed_at`, then `post_key`.
- `abandon_stale_claims(current_run_id)`: sets `status = 'abandoned'` on every `claimed`
  post whose `run_id` differs; returns how many. Other columns are unchanged.
- `mark_sent(post_key, message_id, at)`: on a `claimed` post sets `status = 'sent'`,
  `discord_message_id`, and `sent_at = at`.
- `mark_failed(post_key, error, at)`: on a `claimed` post sets `status = 'failed'`,
  `error`, and `failed_at = at`.
- `mark_sent` and `mark_failed` raise `StoreConflictError` if the post does not exist or
  its status is not `claimed`; the row is unchanged. A final status is never overwritten
  (decision R6).
- `sent_pregame_posts_on(game_date)`: posts with `kind = 'pregame'` (not `out`) and
  `status = 'sent'` whose `game_id` is a game with `games.game_date = game_date`, ordered by
  the game's `tipoff_utc`, then `post_key`.

`season_results` only includes published projections, so the published error averages
match what users saw.

**Store additions** (additive: new methods on the existing `Store` protocol and on
`SqliteStore`; no existing method changes its signature or behaviour). They are listed in
a separate block, not in the `Store` block above, on purpose: the validator test
`tests/functional/test_store_results_queries_criteria.py` criterion 11 parses that block
and pins it to exactly 29 methods. The first ticket that adds a method (feature 4) has the
validator replace that parsing with a literal name-to-signature table that includes the
new methods (the warnings row core/10 already proposes this), and changes the exact-count
checks of the `Store` members (warnings row core/07) to subset checks.

```python
# Added to Store in feature 4 (positions, league-wide reads)
def upsert_player_positions(self, positions: Sequence[PlayerPosition], at: datetime) -> None: ...
def player_positions(self) -> dict[int, PlayerPosition]: ...
def league_logs_before(self, season: str, before: date) -> list[PlayerGameLog]: ...
    # every player's logs of that season with game_date < before,
    # ORDER BY game_date, game_id, player_id
def team_logs_before(self, team_id: int, season: str, before: date) -> list[PlayerGameLog]: ...
    # logs with that team_id, that season, game_date < before,
    # ORDER BY game_date DESC, game_id DESC, player_id
def game_logs(self, game_id: str) -> list[PlayerGameLog]: ...
    # ORDER BY team_id, player_id; [] if none stored

# Added to Store in feature 7 (next-day eval)
def save_key_teammates(self, game_id: str, player_id: int,
                       teammates: Sequence[KeyTeammate], at: datetime) -> None: ...
def get_key_teammates(self, game_id: str, player_id: int) -> list[KeyTeammate] | None: ...
    # ORDER BY rank; None if never recorded
def benchmark_projections_missing_results(self, model_name: str,
                                          published_model: str) -> list[StoredProjection]: ...
def benchmark_season_results(self, season: str, model_name: str, published_model: str,
                             player_id: int, through: date) -> list[ProjectionResult]: ...
```

Behaviour (the general rules above, R15, R16 and R18, apply to every new method):

- `upsert_player_positions(positions, at)`: for each position, inserts, or replaces the
  stored row only if `position.season >= stored.season` (text comparison); `groups` is
  stored as the group values joined with `,`. An empty `groups` raises `ValueError` before
  any SQL. One transaction per call.
- `player_positions()`: every stored row, keyed by `player_id`, `groups` parsed back in
  stored order.
- `league_logs_before`, `team_logs_before`, `game_logs`: read only, in the stated order,
  including rows with `minutes == 0` (callers filter).
- `save_key_teammates(game_id, player_id, teammates, at)`: `teammates` must be non-empty,
  with ranks exactly `1..len(teammates)` and distinct `player_id`s, else `ValueError`.
  Raises `StoreConflictError` if any row exists for `(game_id, player_id)`; nothing is
  written. All rows in one transaction.
- `benchmark_projections_missing_results(model_name, published_model)`: projections of
  `model_name` for which a **published** projection of `published_model` exists with the
  same `(game_id, player_id)`, whose game is `final`, that have no `projection_results`
  row; ordered by the game's `tipoff_utc`, then `projection_id`. `model_name ==
  published_model` raises `ValueError`.
- `benchmark_season_results(season, model_name, published_model, player_id, through)`: the
  same as `season_results`, but for `model_name` rows paired with a published
  `published_model` row (the pairing rule above); includes `did_play = False` results.
  `model_name == published_model` raises `ValueError`.

So a benchmark is evaluated on exactly the player-games that were posted, and never on a
game where the player was announced out (no published row exists then).

### 4.5 Projection (`nba_bot/projection/`)

The method is docs/projection-spec.md. Two models implement `ProjectionModel` (D16):

| `model_name` | Class | Settings | Posted | Role |
| --- | --- | --- | --- | --- |
| `full` | `FullModel` (`full.py`, `minutes.py`) | `[full]` | yes | the spec's method |
| `baseline` | `BaselineModel` (`baseline.py`) | `[baseline]` | never | benchmark: the simple model, formula unchanged |

Nothing of `projection/` is built yet (it was feature 4 and is now feature 5), so every
signature below is new.

```python
# base.py
@dataclass(frozen=True)
class LeagueAverages:            # baseline benchmark only: mean of one team_stats snapshot
    pace: float; opp_pts_per100: float; opp_reb_per100: float; opp_ast_per100: float

@dataclass(frozen=True)
class ProjectionInputs:          # one set per player-game, read by every model
    player_id: int; game: ScheduledGame; team_id: int; opponent_team_id: int; is_home: bool
    prior_logs: tuple[PlayerGameLog, ...]
        # this season, game_date < game.game_date, minutes > 0, newest first
        # (game_date DESC, game_id DESC)
    past_season_logs: tuple[tuple[str, tuple[PlayerGameLog, ...]], ...]
        # one (season, logs) per season of previous_seasons(game.season, past_seasons),
        # newest season first; logs with minutes > 0, newest first; () if none stored
    played_games: Mapping[str, TeamGame]
        # game_id -> the TeamGame of (game_id, log.team_id) for each log in prior_logs
        # that has one
    team_schedule: tuple[TeamGame, ...]
        # team_id's games this season before game.game_date, newest first
    position: PlayerPosition | None
    league: LeagueContext | None     # None when no complete team game is stored this season
    is_back_to_back: bool
    # read only by the baseline benchmark (unchanged from the first design)
    team_stats: TeamSeasonStats | None
    opponent_stats: TeamSeasonStats | None
    league_averages: LeagueAverages | None

# Projection is defined in nba_bot/domain.py (section 4.1, decision R7) and imported here.

class InsufficientDataError(Exception): ...

class ProjectionModel(Protocol):
    name: str
    version: str
    def project(self, inputs: ProjectionInputs) -> Projection: ...   # pure, no I/O

# context.py (pure; feature 5)
class OpponentPiece(StrEnum):
    FG3A = "fg3a"; FG2_PCT = "fg2_pct"; FTA = "fta"; REB = "reb"; AST = "ast"; PTS = "pts"
    # PTS is used only when the shot_volume piece is switched off (backtest, 4.12)

@dataclass(frozen=True)
class BoxTotals:                 # one team's summed box score in one game
    minutes: float; pts: int; fgm: int; fga: int; fg3m: int; fg3a: int; ftm: int; fta: int
    oreb: int; dreb: int; reb: int; ast: int; tov: int; pf: int

@dataclass(frozen=True)
class TeamGame:
    game_id: str; season: str; game_date: date; team_id: int; opponent_team_id: int
    is_home: bool; own: BoxTotals; opp: BoxTotals
    overtime_periods: int; game_minutes: float; possessions: float
    margin: int                  # own.pts - opp.pts

@dataclass(frozen=True)
class PositionLine:              # what one defense allowed one position group in one game
    game_id: str; game_date: date; defense_team_id: int; group: PositionGroup
    fg2m: float; fg2a: float; fg3a: float; fta: float; reb: float; ast: float; pts: float

@dataclass(frozen=True)
class TeamProfile:
    team_id: int; games: int
    pace_season: float; pace_recent: float; net_rating: float
    allowed: Mapping[OpponentPiece, float]
    allowed_by_group: Mapping[PositionGroup, Mapping[OpponentPiece, float]]

@dataclass(frozen=True)
class LeagueContext:
    teams: Mapping[int, TeamProfile]
    pace: float
    allowed: Mapping[OpponentPiece, float]
    allowed_by_group: Mapping[PositionGroup, Mapping[OpponentPiece, float]]

def team_games_from_logs(logs: Iterable[PlayerGameLog]) -> list[TeamGame]: ...
def position_lines_from_logs(logs: Iterable[PlayerGameLog],
                             positions: Mapping[int, PlayerPosition]) -> list[PositionLine]: ...
def build_league_context(team_games: Sequence[TeamGame], position_lines: Sequence[PositionLine],
                         recent_games: int) -> LeagueContext | None: ...

# features.py
def build_inputs(store: Store, config: BotConfig, player_id: int, team_id: int,
                 game: ScheduledGame) -> ProjectionInputs: ...           # reads the Store
def assemble_inputs(player_id: int, team_id: int, game: ScheduledGame, *,
                    season_logs: Sequence[PlayerGameLog],
                    past_season_logs: Sequence[tuple[str, Sequence[PlayerGameLog]]],
                    team_games: Sequence[TeamGame],
                    league: LeagueContext | None,
                    position: PlayerPosition | None,
                    is_back_to_back: bool,
                    team_stats: TeamSeasonStats | None,
                    opponent_stats: TeamSeasonStats | None,
                    league_averages: LeagueAverages | None) -> ProjectionInputs: ...   # pure

# minutes.py
@dataclass(frozen=True)
class MinutesProjection: minutes: float; details: Mapping[str, float]
def project_minutes(inputs: ProjectionInputs, cfg: FullModelConfig) -> MinutesProjection: ...

# full.py
class FullModel:                 # name = "full", version = cfg.version
    def __init__(self, cfg: FullModelConfig) -> None: ...
    def project(self, inputs: ProjectionInputs) -> Projection: ...

# baseline.py
class BaselineModel:             # name = "baseline", version = cfg.version
    def __init__(self, cfg: BaselineConfig) -> None: ...
    def project(self, inputs: ProjectionInputs) -> Projection: ...

# registry.py
MODEL_NAMES: Final = ("full", "baseline")
def get_model(name: str, config: BotConfig) -> ProjectionModel: ...
    # unknown name -> ConfigError (the CLI maps it to exit 2, like a bad config file)
def get_models(config: BotConfig) -> tuple[ProjectionModel, tuple[ProjectionModel, ...]]: ...
    # (published model, benchmark models in config order)
```

A future ML model implements `ProjectionModel`, registers a new name in `registry.py`, and
stores its rows under its own `model_name`; it becomes posted or a benchmark by editing
`[model]` in config. Nothing in `jobs/` changes.

**Which model is posted** (D16). `[model] published` names the one posted model and
`[model] benchmarks` the ones only stored and evaluated. The pregame command calls
`registry.get_models(config)` once and passes both to `plan_pregame` (4.6). Switching the
posted model is a one-line config change, and the previous one can stay as a benchmark.

**`build_inputs`** (live path) reads, for `season = game.season` and
`before = game.game_date`:

1. `store.player_logs_before(player_id, season, before)` and, for each season of
   `previous_seasons(season, config.backfill_past_seasons)`,
   `store.player_logs_before(player_id, s, before)`.
2. `store.league_logs_before(season, before)`, `store.player_positions()`; from them
   `team_games_from_logs`, `position_lines_from_logs`, and
   `build_league_context(team_games, lines, config.full.pace_recent_games)`.
3. `is_back_to_back = store.team_played_on(team_id, before - 1 day)` (R2, unchanged).
4. For the benchmark: `store.team_stats_as_of(season, before)`; `team_stats` and
   `opponent_stats` are the two teams' rows (`None` if absent), and `league_averages` the
   mean of every row of that snapshot (`None` if the snapshot is empty).
5. Then `assemble_inputs(...)` with these values.

Reading the season's league logs costs one query of up to about 26,000 rows per player
projected; a run projects at most six players, so no cache is designed. The backtest
(4.12) does not call `build_inputs`; it builds the same arguments from logs in memory and
calls `assemble_inputs`, so both paths share every rule below.

**`assemble_inputs`** (pure): `team_id` must be `game.home_team_id` or
`game.away_team_id`, else `ValueError`; `opponent_team_id` is the other one and `is_home`
is `team_id == game.home_team_id`. It filters `minutes > 0` and sorts as the field
comments above say, keeps only logs with `game_date < game.game_date` (so a caller passing
later rows cannot leak them), and fills `played_games` and `team_schedule` from
`team_games` (also filtered to `game_date < game.game_date`).

**Team games** (`team_games_from_logs`, D19). Logs are summed per `(game_id, team_id)`
into `BoxTotals` (`minutes` summed as float). A `game_id` with exactly two teams gives two
`TeamGame`s, each with the other's totals as `opp`; a `game_id` with one team (a partly
stored game) is dropped, and one WARNING per call gives the count. Then:

- `overtime_periods = max(0, round((own.minutes - 240) / 25))`: five players times 48
  minutes is 240, and each overtime adds 25. `round` absorbs the whole-minute rounding of
  `MIN`. `game_minutes = 48 + 5 * overtime_periods`. These four NBA constants are module
  constants, not settings.
- `possessions`: each side's estimate is `fga - oreb + tov + 0.44 * fta`; the game's
  `possessions` is the mean of the two sides, the same value on both `TeamGame`s.
- `margin = own.pts - opp.pts`.
- Ordered by `game_date`, `game_id`, `team_id`.

**Position lines** (`position_lines_from_logs`, D18). For each log with `minutes > 0`
whose player has a stored position: for each of his `groups`, with weight
`w = 1 / len(groups)`, add `w * (fgm - fg3m, fga - fg3a, fg3a, fta, reb, ast, pts)` to
the line `(game_id, defense_team_id = log.opponent_team_id, group)`. Logs of players with
no position are left out of position lines (they still count in team games). Ordered by
`game_date`, `game_id`, `defense_team_id`, then group in the order G, F, C.

**League context** (`build_league_context`). The caller passes only items of one season
before the projected game. Empty `team_games` gives `None`. For each team `T` with
`games = n >= 1` team games, with `P_T` its summed `possessions` and `M_T` its summed
`game_minutes`:

- `pace_season = 48 * P_T / M_T`; `pace_recent` is the same over `T`'s last
  `recent_games` team games (by `game_date`, `game_id`), or all of them if fewer.
- `net_rating = 100 * sum(margin) / P_T`.
- `allowed[P]` for `FG3A`, `FTA`, `REB`, `AST`, `PTS` is `100 * sum(opp.x) / P_T` (per 100
  possessions); `allowed[FG2_PCT] = sum(opp.fgm - opp.fg3m) / sum(opp.fga - opp.fg3a)`.
- `allowed_by_group[g][P]`: the same formulas over the position lines with
  `defense_team_id == T` and that group, with the same `P_T` as denominator; `FG2_PCT` is
  `sum(fg2m) / sum(fg2a)`.
- League values pool every team game: `pace = 48 * sum(P) / sum(M)`, `allowed[P] =
  100 * sum(opp.x) / sum(P)`, `allowed[FG2_PCT]` the pooled ratio, and `allowed_by_group`
  pooled the same way with `sum(P)` over all team games as denominator.
- A value whose denominator is 0 is left out of its mapping (the model treats it as
  missing). The league net rating is 0 by construction and not stored.

Opponent measures per piece (D20):

| Piece (spec) | Measure (`OpponentPiece`) | Scales |
| --- | --- | --- |
| Three-point attempts | `FG3A`: opponents' 3PA per 100 possessions | his 3PA per minute |
| Two-point percentage | `FG2_PCT`: opponents' two-point percentage | his 2P% |
| Free throw attempts ("how often the opponent fouls") | `FTA`: opponents' FTA per 100 possessions | his FTA per minute |
| Rebounds ("misses available, and how well the opponent rebounds") | `REB`: opponents' rebounds per 100 possessions | his rebounds per minute |
| Assists | `AST`: opponents' assists per 100 possessions | his assists per minute |

Two-point attempts, three-point percentage and free throw percentage get no opponent
factor (the spec's table names none).

**Full model formula** (`FullModel.project`, settings `cfg = config.full`, names as in
section 4.11). Let `L = inputs.prior_logs`. If `L` is empty, raise
`InsufficientDataError` (D8 still holds: no post without a game this season). All
arithmetic is plain Python floats.

*Step 1, minutes* (`project_minutes`, D22). For each log `i` in `L`, `tg_i =
played_games.get(game_id)`:

1. `scaled_i = minutes_i * cfg.regulation_minutes / tg_i.game_minutes` (or `minutes_i`
   when `tg_i` is missing).
2. `usual = mean(scaled_i over all of L)`.
3. `w_i = cfg.reduced_game_weight` if `tg_i` exists and `abs(tg_i.margin) >=
   cfg.blowout_game_margin`, or if `scaled_i < cfg.early_exit_share * usual`; otherwise
   `1.0` (half weight, never a quarter, when both apply).
4. For windows `W5` (first 5 of `L`), `W15` (first 15), `WS` (all; a short window uses
   what exists): `M(W) = sum(w_i * scaled_i) / sum(w_i)`.
   `baseline = w.last5 * M(W5) + w.last15 * M(W15) + w.season * M(WS)` with
   `w = cfg.minutes_weights`.
5. **Injury return.** If `L[0].team_id != inputs.team_id` (his last game was for another
   team), stage 0. Otherwise walk `team_schedule` from the newest game: `p` = the number
   of leading games he played (a game is played if its `game_id` is in `L`), then `k` =
   the number of consecutive games he missed right after (older than) those. With
   `k >= cfg.injury_return_min_missed`:
   - `p == 0` (this is his first game back): stage 1,
     `m = baseline * cfg.injury_return_first_game_factor`;
   - `1 <= p <= cfg.injury_return_step_games`: stage `p + 1`,
     `m = s0 + cfg.injury_return_step_share * (baseline - s0)` with `s0 = scaled` of
     `L[0]` (last game's minutes);
   - otherwise stage 0, `m = baseline`.
   With `k` below the threshold, stage 0, `m = baseline`. Because `team_schedule` holds
   this season only, a streak never spans seasons.
6. **Back-to-back.** If `is_back_to_back`, `m *= cfg.back_to_back_factor`.
7. **Blowout risk** (piece `blowout_risk`). If `league` is not `None` and both teams are
   in `league.teams`: shrink each net rating toward the league's 0,
   `nr_x = n_x * net_rating_x / (n_x + k)` with `n_x` the team's `games` and
   `k = cfg.early_season_prior_games`; `margin = nr_team - nr_opp +
   (cfg.home_court_points if is_home else -cfg.home_court_points)`; `excess =
   abs(margin) - cfg.no_change_below_margin`; `trim = min(cfg.max_trim_minutes,
   cfg.trim_minutes_per_point * excess)` if `excess > 0`, else `0`; `m -= trim`. The net
   rating difference per 100 possessions stands in for the point margin (D22). Both
   directions trim, as the spec says.
8. `m = max(m, 0.0)`. This is `expected_minutes`.

The spec lists back-to-back before injury return. The design applies the injury rule to
the baseline first and the back-to-back factor after it, because the spec defines both
injury values from the baseline; for the first game back the two orders give the same
number.

*Step 2, per-minute rates.* For each stat `s` in `reb`, `ast`, `fg2a = fga - fg3a`,
`fg3a`, `fta` (and `pts`, used only with `shot_volume` off), `r_W(s) = sum(s) /
sum(minutes)` over `W5`, `W15`, `WS` (raw minutes; a per-minute rate needs no overtime
scaling), blended with `cfg.reb_ast_weights` for `reb`, `ast` and `cfg.shot_weights` for
`fg2a`, `fg3a`, `fta`, `pts`. **Last season** (D23): if the newest entry of
`past_season_logs` is `previous_seasons(season, 1)[0]` and has logs, `prev(s) = sum(s) /
sum(minutes)` over all of them, `share = max(0, (N - len(L)) / N)` with
`N = cfg.last_season_phase_out_games`, and `rate(s) = share * prev(s) + (1 - share) *
blend(s)`; otherwise `share = 0`. This applies to every rate above.

*Step 3, shooting percentages.* Seasons `i = 0..3` are this season (`L`) and the seasons
of `past_season_logs` in order (a missing one contributes nothing). With `a_i` =
`cfg.fg_season_weights[i]`: `pct_fg2 = sum(a_i * fg2m_i) / sum(a_i * fg2a_i)` and
`pct_fg3` the same with threes, where `fg2m_i`, `fg2a_i` are that season's summed makes
and attempts; summing makes and attempts weights each season by its attempts.
`pct_ft = sum(b_i * ftm_i) / sum(b_i * fta_i)` with `b = cfg.ft_season_weights`. A zero
denominator gives `0.0`. Recent games get no extra weight.

*Step 4, opponent factors* (D19, D20). For each piece `P` of the table above (and `PTS`
with `shot_volume` off), with `O = league.teams[opponent_team_id]`, `n = O.games`,
`k = cfg.early_season_prior_games`:

1. `shrink(v, lg) = (n * v + k * lg) / (n + k)` (pulls early-season numbers toward the
   league average).
2. `raw_team = shrink(O.allowed[P], league.allowed[P]) / league.allowed[P]`.
3. If the `position_defense` piece is on and `inputs.position` is not `None`: for each
   group `g` of his position with both values present, `raw_g =
   shrink(O.allowed_by_group[g][P], league.allowed_by_group[g][P]) /
   league.allowed_by_group[g][P]`; `raw_pos` is the mean of the `raw_g` (D18); `raw =
   cfg.position_weight * raw_pos + (1 - cfg.position_weight) * raw_team`. If no group has
   values, or the piece is off, or he has no position, `raw = raw_team`.
4. `factor = clamp(1 + cfg.factor_share * (raw - 1), 1 - cfg.max_change,
   1 + cfg.max_change)`.
5. If `league` is `None`, `O` is missing, or a needed value is missing or 0, the factor is
   `1.0` and `opp_missing_<piece>` is `1.0`.

*Step 5, pace* (piece `pace`; the spec's formula, which replaces the first design's
average). With `T`, `O` the two teams' profiles and `rw = cfg.pace_recent_weight`:
`blend_x = (1 - rw) * x.pace_season + rw * x.pace_recent`, then
`pace_x = shrink(blend_x, league.pace)` with that team's `games`.
`game_pace = pace_T + pace_O - league.pace`; `pace_factor = game_pace / pace_T`. If the
piece is off, `league` is `None`, or a team is missing, `pace_factor = 1.0`. The factor
scales shot attempts, rebounds and assists, never percentages.

*Step 6, multiply through*:

```
v2  = m * rate(fg2a) * pace_factor
v3  = m * rate(fg3a) * factor(FG3A) * pace_factor
vft = m * rate(fta)  * factor(FTA)  * pace_factor
pct_fg2_adj = min(1.0, pct_fg2 * factor(FG2_PCT))
pts = 2 * v2 * pct_fg2_adj + 3 * v3 * pct_fg3 + vft * pct_ft     # shot_volume on
pts = m * rate(pts) * factor(PTS) * pace_factor                   # shot_volume off
reb = m * rate(reb) * factor(REB) * pace_factor
ast = m * rate(ast) * factor(AST) * pace_factor
```

Stored unrounded; messages round to one decimal.

*Step 7, record* (`Projection.details`, all floats, every key present in every row; a
value that was not computed is `1.0` for a factor or raw ratio and `0.0` otherwise, with
its `*_missing` flag `1.0`):

- minutes: `min_usual`, `min_window_last5`, `min_window_last15`, `min_window_season`,
  `min_baseline`, `min_games_reduced` (count with half weight), `injury_missed_games`
  (`k`), `injury_return_stage` (0 to 3), `min_after_injury`, `back_to_back` (0/1),
  `min_after_back_to_back`, `net_rating_team`, `net_rating_opponent` (both shrunk),
  `expected_margin`, `blowout_trim`, `expected_minutes`;
- rates: `rate_reb`, `rate_ast`, `rate_fg2a`, `rate_fg3a`, `rate_fta`, `rate_pts`,
  `last_season_share`, `games_this_season`, `games_last_season`;
- percentages: `pct_fg2`, `pct_fg3`, `pct_ft`, `pct_fg2_adjusted`;
- opponent, for `p` in `fg3a`, `fg2_pct`, `fta`, `reb`, `ast`, `pts`: `opp_raw_team_<p>`,
  `opp_raw_position_<p>`, `opp_factor_<p>`, `opp_missing_<p>`; plus `opponent_games`,
  `position_missing` (0/1), `position_groups` (count);
- pace: `pace_team`, `pace_opponent`, `pace_league`, `pace_game`, `pace_factor`;
- volumes: `proj_fg2a`, `proj_fg3a`, `proj_fta` (`v2`, `v3`, `vft`);
- `piece_blowout_risk`, `piece_shot_volume`, `piece_position_defense`, `piece_pace` (1/0),
  and `context_missing` (1 when `league` is `None`).

Which key teammates played is not a projection detail: it is only known after the game,
so the eval records it per player-game in `key_teammates` (D24).

**Benchmark formula** (`baseline.py`, `BaselineModel(cfg: BaselineConfig)`; D16). Unchanged
from the first design, including its averaged pace, so it stays the simple model the spec
names as the benchmark. It reads only `prior_logs`, `is_back_to_back`, `team_stats`,
`opponent_stats` and `league_averages`.

Let `L` = `inputs.prior_logs`. If `L` is empty, raise `InsufficientDataError`.

1. Windows: `W5` = first 5 of `L`, `W15` = first 15, `WS` = all of `L` (a window with
   fewer games than its size uses what exists).
2. Per-minute rate per stat `s` and window `W`: `rate_W(s) = sum(s in W) / sum(minutes in W)`.
   Weighted rate: `rate(s) = 0.5*rate_W5(s) + 0.3*rate_W15(s) + 0.2*rate_WS(s)`.
3. Expected minutes: `m = 0.5*mean_min(W5) + 0.3*mean_min(W15) + 0.2*mean_min(WS)`; if
   `is_back_to_back`, `m *= 0.96`.
4. Pace factor: `game_pace = (team.pace + opp.pace) / 2`; `pace_raw = game_pace / team.pace`
   (the player's rates already reflect his own team's pace). This average is kept only in
   the benchmark; the full model uses the spec's formula (Step 5 above).
5. Defense factor per stat: `def_raw(s) = opp.opp_s_per100 / league.opp_s_per100`.
6. Shrink: `f = 1 + k*(raw - 1)` with `k = pace_shrink` or `defense_shrink`.
7. `projected(s) = rate(s) * m * pace_f * def_f(s)`, rounded to one decimal for display only
   (stored unrounded).
8. If `team_stats`, `opponent_stats`, or `league_averages` is missing, the affected
   factors are 1.0 and `details` records `"context_missing": 1.0`.

`details` holds `rate_*`, `expected_minutes`, `pace_factor`, `def_factor_pts/reb/ast`,
and `games_used`. League averages are the mean of the 30 teams' values from the same
snapshot. All numbers above come from `config/bot.toml` `[baseline]`; changing them bumps
`baseline.version` (enforced by `config/model_versions.toml`, D21).

### 4.6 Jobs

```python
# jobs/ingest.py
@dataclass(frozen=True)
class IngestSummary: skipped: bool; games: int; players: int; logs: int; team_stats: int

def run_ingest(store: Store, provider: StatsProvider, clock: Clock, config: BotConfig,
               max_age: timedelta | None) -> IngestSummary: ...
# max_age None forces a refresh. Otherwise skips if every resource in fetch_log is newer
# than max_age. On ProviderError for one resource, keeps the stored data, does not update
# its fetch_log entry, and re-raises after the other resources are attempted.
# Team stats are saved with save_team_stats(stats, as_of=nba_date(clock.now(), league_tz),
# at=clock.now()).

DEFAULT_MAX_AGE: Final = timedelta(hours=24)   # `ingest` without --force, and the pregame guard

# jobs/pregame.py
def plan_pregame(store: Store, stats_provider: StatsProvider, status_provider: StatusProvider,
                 published: ProjectionModel, benchmarks: Sequence[ProjectionModel],
                 clock: Clock, config: BotConfig, run_id: str) -> list[str]: ...
# Models (D16, D30): `published` and `benchmarks` come from registry.get_models(config).
# For each player to post: build_inputs once; published.project; save_projection; format
# and claim the post (the post's projection_id is the published row). Then, for each
# benchmark in order: project and save_projection with the same inputs. A benchmark never
# changes or blocks the post: any exception from a benchmark's project or save is logged
# at WARNING (with the model name and the exception type) and the next benchmark is tried.
# This is the one place the design catches `Exception`, because a benchmark is never posted
# and must never cost a post. A StoreError that is not a StoreConflictError is re-raised,
# because the store itself has failed (R15); a StoreConflictError (the benchmark row exists
# from an earlier run) is logged and skipped like any other benchmark failure. If the
# published model raises InsufficientDataError, no post and no benchmark row (D8).
# returns the post_keys claimed by this run. Flag rule: PROBABLE, QUESTIONABLE, DOUBTFUL,
# and UNKNOWN post the projection with the status shown as a flag (decisions D2, D3); OUT
# posts the out notice and saves no projection. InsufficientDataError: no post, logged
# warning (decision D8). If ingest fails but stored data exists, planning continues with
# stored data. A status change after the post sends nothing further (decision D10).
# Games come from store.games_tipping_between(now + window_min, now + window_max), then
# only status `scheduled` is kept (decision R1). If save_projection raises
# StoreConflictError (a projection was saved by an earlier run that never claimed its
# post), the player gets no post this run and a warning is logged (decision R4).

# jobs/evaluate.py
@dataclass(frozen=True)
class ErrorSummary: games: int; mae: StatLine     # mean absolute error, games with did_play only
                                                  # games == 0 -> mae is StatLine(0, 0, 0) and is shown as n/a

@dataclass(frozen=True)
class BenchmarkComparison:
    model_name: str; games: int; posted: StatLine; benchmark: StatLine   # MAE on the same player-games

@dataclass(frozen=True)
class TeammateSplit: sat: ErrorSummary; all_played: ErrorSummary

def compute_results(store: Store, clock: Clock, config: BotConfig) -> int: ...  # results written, all models
def season_error_summary(store: Store, season: str, model_name: str, player_id: int, through: date) -> ErrorSummary: ...
def benchmark_error_summary(store: Store, season: str, published_model: str, benchmark_model: str,
                            player_ids: Sequence[int], through: date) -> BenchmarkComparison: ...
def teammate_split(store: Store, season: str, published_model: str,
                   player_ids: Sequence[int], through: date) -> TeammateSplit: ...
def plan_eval(store: Store, clock: Clock, config: BotConfig, run_id: str, final_attempt: bool) -> str | None: ...
# returns the claimed post_key or None (already posted, nothing to evaluate, or waiting for games)

# jobs/backfill.py (feature 4, D26)
@dataclass(frozen=True)
class BackfillSummary:
    seasons: tuple[str, ...]            # every past season the run covered, oldest first, whether
                                        # fetched or skipped: always previous_seasons(...) reversed (R29)
    skipped: tuple[str, ...]            # resource names skipped because fetch_log has them,
                                        # e.g. "game_logs:2023-24", in the order they were met
    logs: int; positions: int           # items returned by the provider (R23 rule 5 style)
    players_without_position: int       # distinct players in the backfilled seasons' logs with no stored position

def run_backfill(store: Store, stats_provider: StatsProvider, position_provider: PositionProvider,
                 clock: Clock, config: BotConfig, force: bool) -> BackfillSummary: ...

# jobs/positions.py (feature 4, D27)
def refresh_positions(store: Store, provider: PositionProvider, clock: Clock, config: BotConfig,
                      max_age: timedelta | None) -> int: ...   # items returned; 0 if skipped

# jobs/send.py
@dataclass(frozen=True)
class SendSummary: sent: int; failed: int

def send_claimed(store: Store, publisher: Publisher, clock: Clock, run_id: str) -> SendSummary: ...
# Store errors (decision R15). StoreConflictError from mark_sent or mark_failed means that
# one row is no longer `claimed`: log an error naming the post_key, count it as failed in
# the summary, and go on to the next post (nothing is resent; the row is unchanged).
# StoreError from any Store call means the database itself failed: stop the loop at once
# (no further post is sent) and re-raise. Posts of this run left `claimed` are abandoned by
# the next run's plan step and never sent (2.4), so at-most-once holds either way.
```

`StoreError` that escapes a job reaches the CLI, which maps it to exit 1 (4.10, R15).

**`run_ingest` rules** (decision R23, TPM Q5):

1. **Season.** `now = clock.now()` once per call; `season = season_for(nba_date(now,
   config.league_tz))`. No off-season or early-October special case: in July to September
   it re-reads the season just finished (unchanged data, free), and in October before
   opening night the schedule has only `002` games still `scheduled` and the logs and team
   stats are empty lists, which are valid (R20 rule 5) and are written as nothing.
2. **Skip check.** With `max_age` not `None`, skipped (no provider call, no store write,
   `IngestSummary(True, 0, 0, 0, 0)`) only if all four `fetch_log` resources for `season`
   have a `last_fetched` and `now - last_fetched < max_age` for each.
3. **Refresh all, not only the stale ones.** When not skipped, every resource is fetched,
   in this fixed order: teams, schedule, players, game logs, team stats. One coherent
   snapshot per ingest is simpler to reason about, and the cost is the same five calls.
4. **Per-resource failure.** Each resource is one step: provider call, store write, then
   `mark_fetched(resource, now)` (teams have no `fetch_log` entry). On `ProviderError` from
   a step, that resource's stored data and `fetch_log` entry are unchanged, the error is
   logged at ERROR naming the resource, and the next resource is attempted. After the last
   one, if any step failed, the **first** `ProviderError` caught (the same object) is
   re-raised. `StoreError` is not caught; it stops the ingest at once.
5. **Summary counts** are the number of items the provider returned for that resource (after
   the parse rules R19 and R20), not rows written: `games = len(schedule)`, `players =
   len(players)`, `logs = len(logs)`, `team_stats = len(stats)`. So a same-date team-stats
   snapshot that `save_team_stats` drops (R3) still counts. A failed resource counts 0.
   `IngestSummary` is only returned when no step failed (otherwise the error is raised).
6. **`max_age`.** The `ingest` command passes `DEFAULT_MAX_AGE` (24 hours) without
   `--force` and `None` with it. `plan_pregame` (feature 6) uses the same constant.

Testable: with `get_players` and `get_team_stats` both raising distinct `ProviderError`s,
`run_ingest` raises the `get_players` one (`is` the same object), schedule and game logs
are still written and marked, and two ERROR records were logged; a second forced ingest
on the same Eastern date (so `save_team_stats` drops every row, R3) still returns
`team_stats == len(stats)`; at
`2027-08-15T15:00:00+00:00` the provider is asked for `"2026-27"`; at
`2027-10-05T15:00:00+00:00` it is asked for `"2027-28"` and empty logs and team stats give
a summary with `logs == 0` and `team_stats == 0` and no error.

`run_ingest` is built and is not changed by the projection method: it still ingests the
current season's four resources. Past seasons and positions have their own jobs below, so
R23's skip check, call order and summary stay as built.

**`run_backfill` rules** (feature 4, D26):

1. `season = season_for(nba_date(clock.now(), config.league_tz))`; past seasons are
   `previous_seasons(season, config.backfill_past_seasons)`, processed oldest first.
2. For each past season `s`: resource `game_logs:{s}`. Skipped (named in `skipped`) if
   `force` is false and `store.last_fetched` has it; otherwise
   `stats_provider.get_player_game_logs(s, config.season_type)`,
   `store.upsert_player_game_logs`, `store.mark_fetched("game_logs:{s}", now)`. A finished
   season does not change, so one successful fetch is enough.
3. Then positions, for every past season oldest first and then the current season:
   resource `positions:{s}`, the same skip rule, `position_provider.get_player_positions(s)`,
   `store.upsert_player_positions(items, at=now)`, `mark_fetched`. Oldest first, together
   with the store's season rule (3.2), leaves each player with his newest listing.
4. Per-resource failure as in R23 rule 4: a `ProviderError` is logged at ERROR naming the
   resource, that resource is not marked, the next one is attempted, and the first error
   is re-raised at the end. `StoreError` stops at once.
5. `players_without_position`: the number of distinct `player_id`s with `minutes > 0` in
   `store.league_logs_before(s, date.max)` over the past seasons that have no row in
   `store.player_positions()`; logged at WARNING when above 0. It is how Jordan sees
   whether the position source covers past seasons (7.3 item 3).
6. It does not touch the current season's game logs (that is `run_ingest`). The `backfill`
   command runs `ingest` first only in the workflow (2.3), not inside the job.
7. **`seasons`** (decision R29, TPM Q6) lists every past season the run covered, oldest
   first, including a season whose resources were all skipped; it equals
   `tuple(reversed(previous_seasons(season, config.backfill_past_seasons)))` on every run
   that returns. `skipped` tells which resources were not fetched. So a rerun's summary
   still says which seasons the database is meant to hold, and `seasons` never depends on
   `fetch_log`. With `past_seasons = 0`, `seasons == ()`.

**Command output** (the TPM's choice, confirmed). The `backfill` and `positions` commands
each log exactly one INFO record with the result on success: `backfill` the summary's
`seasons`, `skipped`, `logs`, `positions` and `players_without_position`; `positions` the
season and the item count (0 when skipped). Failures follow 4.10 (one stderr line, exit 1).

Testable: with a fake provider and `past_seasons = 3` at `2026-12-07T15:00:00+00:00`, logs
are requested for `"2023-24"`, `"2024-25"`, `"2025-26"` in that order and positions for
those three and `"2026-27"`; a second run without `force` makes no provider call and returns
`seasons == ("2023-24", "2024-25", "2025-26")` with all seven resources in `skipped`; with
`get_player_game_logs("2024-25", ...)` raising, the other two seasons are stored and
marked and that error is re-raised.

**`refresh_positions` rules** (feature 4, D27). Current season only, resource
`positions:{season}`: with `max_age` not `None`, skipped (returns 0, no call) if the
resource is newer than `max_age`; otherwise fetch, upsert, mark. A `ProviderError` is
raised after nothing is marked. The `positions` command passes `DEFAULT_MAX_AGE` without
`--force` and `None` with it.

**`compute_results` rules** (feature 7, D24). `now = clock.now()` once.

1. **Published model.** For each `store.projections_missing_results(config.published_model)`
   in order: `logs = store.game_logs(game_id)`. If `logs` is empty, skip it this run (the
   game's logs are not stored yet; a later run computes it). Otherwise his row is the one
   with his `player_id` and `minutes > 0`; `did_play` is whether it exists; save the result
   (`error = actual - projected`, `None`s when he did not play).
2. **Key teammates**, for each published projection handled in step 1 with `did_play` and
   no `store.get_key_teammates(game_id, player_id)` yet: `team_id` is his log's `team_id`;
   `ids = pick_key_teammates(store.team_logs_before(team_id, season, game_date),
   player_id, config.full.key_teammates)`; if `ids` is empty nothing is recorded (his
   team's first game of the season); otherwise
   `store.save_key_teammates(game_id, player_id, teammates_played(logs, ids), now)`.
3. **Benchmarks.** For each name in `config.benchmark_models`, for each
   `store.benchmark_projections_missing_results(name, config.published_model)`: the same
   as step 1 (including the skip when the game has no logs).
4. Returns the number of results written across all models. `StoreConflictError` from a
   save (a concurrent writer; runs are serialized, so not expected) is logged and that
   item is skipped; other `StoreError` propagates.

**Key teammates** (`projection/teammates.py`, D24):

- `pick_key_teammates(team_logs, player_id, count)`: over `team_logs` (his team's logs
  this season before the game), for every other player with at least one log with
  `minutes > 0`, `used = sum(fga + 0.44 * fta + tov)` (possessions used, which is usage
  rate times minutes, so it ranks by both); order by `used` descending, then summed
  `minutes` descending, then `player_id` ascending; return the first `count` ids.
- `teammates_played(game_logs, ids)`: `KeyTeammate(rank=i+1, player_id=id, played=...)`
  in the order of `ids`, `played` true if `game_logs` has a row for that id with
  `minutes > 0`. A teammate with no row (did not dress, did not play) is `played = False`.

**Eval summaries** (feature 7):

- `season_error_summary` is unchanged (published model, one player).
- `benchmark_error_summary(store, season, published_model, benchmark_model, player_ids,
  through)`: pools all tracked players. Pairs each published result with `did_play` from
  `season_results` with the benchmark result of the same `(game_id, player_id)` from
  `benchmark_season_results` (found through `get_projection`); `games` is the number of
  pairs, and both MAEs are over exactly those pairs, so the two numbers compare like for
  like.
- `teammate_split(store, season, published_model, player_ids, through)`: pools the
  published results with `did_play` of all tracked players; a result goes to `sat` if
  `get_key_teammates` has any `played = False`, to `all_played` if all are `True`, and to
  neither if no key teammates are recorded.
- `plan_eval` builds the footer of 4.7 from these, for the season of the eval date and
  `through` = the eval date, with `player_ids` = the tracked players.

### 4.7 Messages (`nba_bot/messages.py`)

```python
@dataclass(frozen=True)
class Matchup:
    player: PlayerInfo; team: Team; opponent: Team; is_home: bool; tipoff_utc: datetime

@dataclass(frozen=True)
class EvalRow:
    player_name: str; matchup_text: str; projected: StatLine
    actual: StatLine | None; did_play: bool; postponed: bool; season: ErrorSummary

@dataclass(frozen=True)
class EvalFooter:                # season to date, all tracked players pooled (D25)
    posted_model: str
    benchmarks: tuple[BenchmarkComparison, ...]   # one per configured benchmark, config order
    teammates: TeammateSplit

def format_pregame(m: Matchup, projection: Projection, status: PlayerStatus, tz: ZoneInfo) -> str: ...
def format_out(m: Matchup, status: PlayerStatus, tz: ZoneInfo) -> str: ...
def format_eval(eval_date: date, rows: Sequence[EvalRow], footer: EvalFooter) -> str: ...
```

The pregame message shows only the posted model's numbers; expected minutes and the
benchmark are never posted before a game.

`ErrorSummary`, `BenchmarkComparison` and `TeammateSplit` (shown in 4.6) are defined in
`domain.py` (additive, feature 7) and imported by both `jobs/evaluate.py` and
`messages.py`, so `messages.py` never imports from `jobs/` (which imports it).

Formats (plain text with Discord markdown; no emoji; matchup is `TEAM vs OPP` at home and
`TEAM @ OPP` away; numbers to one decimal):

```
**Nikola Jokić** (DEN vs LAL), tip-off 7:30 PM ET
Projection: 27.4 PTS / 12.1 REB / 9.8 AST
Status: QUESTIONABLE (Left ankle soreness)
```
The status line appears only for flagged levels. UNKNOWN shows `Status: not confirmed`.

```
**Jayson Tatum** (BOS @ NYK), tip-off 7:30 PM ET
Status: OUT (Right Achilles). No projection.
```

```
**Projection recap for Thu, Nov 27, 2026**
**Nikola Jokić** (DEN vs LAL)
PTS 27.4 proj, 31 actual, miss +3.6 | REB 12.1 proj, 10 actual, miss -2.1 | AST 9.8 proj, 11 actual, miss +1.2
Season avg error (14 games): PTS 4.8 | REB 2.1 | AST 1.9

Season to date, all players vs baseline (38 games): posted PTS 4.9 | REB 2.0 | AST 1.9; baseline PTS 5.4 | REB 2.2 | AST 2.0
Key teammate sat (11 games): PTS 5.8 | REB 2.3 | AST 2.4; all played (27 games): PTS 4.5 | REB 1.9 | AST 1.7
```
A player who did not play shows `Did not play` instead of the stat line; a postponed game
shows `Game postponed`; on the final attempt a game with no result yet shows
`No result yet`. The footer (D25) follows the player blocks after one blank line: one
`vs <benchmark>` line per configured benchmark (none if the list is empty), then the
teammate line. A summary with 0 games prints `n/a` in place of its three numbers, for
example `Key teammate sat (0 games): n/a; all played (3 games): PTS ...`. Every message
must be at most 2000 characters (Discord's limit); the formatters raise `ValueError` if
exceeded, and a test checks the worst case of six players with the footer and one
benchmark.

### 4.8 Discord (`nba_bot/discord/publisher.py`)

```python
@dataclass(frozen=True)
class SendResult: message_id: str

class PublishError(Exception): ...   # message never includes the webhook URL

class Publisher(Protocol):
    def send(self, content: str) -> SendResult: ...

class DiscordWebhookPublisher:
    def __init__(self, webhook_url: str, session: requests.Session | None = None,
                 sleep: Callable[[float], None] = time.sleep, max_rate_limit_retries: int = 3,
                 timeout_s: float = 15.0) -> None: ...

class ConsolePublisher:   # --dry-run; prints to stdout, returns "dry-run-<n>"
    def send(self, content: str) -> SendResult: ...
```

`DiscordWebhookPublisher.send` POSTs `{"content": content, "allowed_mentions": {"parse": []}}`
to `<webhook_url>?wait=true` and reads `id` from the JSON response. On HTTP 429 it sleeps
for the response's `retry_after` and retries up to `max_rate_limit_retries`. Any other
non-2xx response, timeout, or connection error raises `PublishError` immediately.

### 4.9 State branch (`nba_bot/ops/state_branch.py`)

```python
@dataclass(frozen=True)
class StateMeta: remote_sha: str | None; db_sha256: str | None

class StatePullError(Exception): ...     # added 2026-12-07 (R27)
class StatePushError(Exception): ...

def pull_state(repo_dir: Path, branch: str, db_path: Path) -> StateMeta: ...   # also writes meta.json
# raises StatePullError for any git failure other than "branch does not exist" (2.5 rules)
def push_state(repo_dir: Path, branch: str, db_path: Path, message: str) -> bool: ...
# returns False if unchanged; raises StatePushError if meta.json or the database is
# missing, or the push or lease fails (2.5 rules)
```

Neither function changes `repo_dir`'s checked-out branch, `HEAD`, index or working tree,
or creates a local branch.

### 4.10 CLI (`nba_bot/cli.py`)

```
python -m nba_bot state pull
python -m nba_bot state push --message TEXT
python -m nba_bot ingest [--force]
python -m nba_bot pregame --run-id ID
python -m nba_bot eval --run-id ID [--final]
python -m nba_bot send --run-id ID [--dry-run]
python -m nba_bot probe [--save-dir DIR]
python -m nba_bot backfill [--force]                       # feature 4 (D26)
python -m nba_bot positions [--force]                      # feature 4 (D27)
python -m nba_bot backtest run [--through DATE] [--json PATH]   # feature 8 (4.12)
python -m nba_bot backtest tune [--through DATE] [--out PATH]   # feature 8
python -m nba_bot backtest compare --base PATH --head PATH      # feature 8
```

```python
@dataclass
class Deps:
    config: BotConfig; store: Store; stats_provider: StatsProvider
    status_provider: StatusProvider; clock: Clock
    position_provider: PositionProvider | None = None   # added in feature 4
    publisher_factory: Callable[[bool], Publisher] | None = None   # added in feature 6; arg: dry_run

def build_deps(config: BotConfig) -> Deps: ...
def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int: ...
```

`Deps` as built (feature 3) has the first five fields. The two new fields are appended
with a default of `None` (additive: existing `Deps(...)` calls in tests keep working);
`build_deps` always sets both (`position_provider` is the same `NbaApiStatsProvider`
instance as `stats_provider`). A command that needs one finding `None` prints one stderr
line (`config error: no position provider`) and returns 2. The pregame and backtest
commands call `registry.get_models(config)` or build `FullModel` themselves; models are not
in `Deps`. `ConfigError` from `get_models` is mapped to exit 2 like a `load_config` error.
The `backfill`, `positions` and `backtest` commands follow the existing job error rules
(`StoreError` and `ProviderError` print one stderr line and return 1).

Exit codes: 0 success (including "nothing to do"), 1 a job or send failure, 2 usage or
config error (for example `send` without `DISCORD_WEBHOOK_URL` and without `--dry-run`).
`main([])` (no subcommand, and `state` with no action) prints the help text to stderr and
returns 2, like any other usage error; it does not build `Deps` or open the store.
`state pull` and `state push` (feature 4) run with the current working directory as
`repo_dir`, `branch = config.state_branch` and `db_path = config.db_path` (from
`deps.config` when `deps` is given); they never open the store or call `build_deps`,
because a store opened before a pull creates an empty database file. `--message` is
required for `push`. `StatePullError` and `StatePushError` print one stderr line
`state error: <message>` and return 1 (2.5, R27).
`--help` and `--version` still print to stdout and return 0. This replaces the scaffold's
`return 0` for no arguments and is built with the first subcommand in feature 3
(decision R9).
Config errors: `main` calls `load_config` before building `Deps` and, around that call,
catches only
`ConfigError`, which it prints as one stderr line (`config error: <message>`) and returns
2. `load_config` is the only place that turns file, TOML and time-zone failures into
`ConfigError` (decision R12), so the CLI never catches `OSError`, `TOMLDecodeError` or
`ZoneInfoNotFoundError` itself. Built with the first subcommand in feature 3.
Store errors: `main` also catches `StoreError` (which includes `StoreConflictError`) that
escapes a job, prints `store error: <message>` as one stderr line, and returns 1
(decision R15). It catches no `sqlite3` exception, because none leaves the store.
Provider errors (decision R23): `main` catches `ProviderError` that escapes a job, prints
one stderr line `provider error: <message>` (with any newline in the message replaced by
a space, so it stays one line), and returns 1. No traceback is printed. Provider messages
never contain a secret (no provider holds one). This rule is for jobs; `probe` reports
each failed provider call on its own stderr line and is not changed by it.
`probe` calls every provider method against the real sources, prints row counts and field
names, and with `--save-dir` writes the raw responses; it is run by hand or with
`workflow_dispatch`, never in tests or on a schedule. Logging uses the stdlib `logging`
module at INFO to stdout; the webhook URL is never logged.

### 4.11 Config (`nba_bot/config.py`)

```python
@dataclass(frozen=True)
class TrackedPlayer: id: int; name: str; status_names: tuple[str, ...]

@dataclass(frozen=True)
class BaselineConfig:
    version: str; weight_last5: float; weight_last15: float; weight_season: float
    back_to_back_minutes_factor: float; defense_shrink: float; pace_shrink: float

@dataclass(frozen=True)
class WindowWeights: last5: float; last15: float; season: float          # added, feature 5

@dataclass(frozen=True)
class FullModelConfig:                                                    # added, feature 5
    version: str
    blowout_risk_on: bool; shot_volume_on: bool; position_defense_on: bool; pace_on: bool
    # [full.minutes]
    minutes_weights: WindowWeights; regulation_minutes: float; reduced_game_weight: float
    blowout_game_margin: int; early_exit_share: float; back_to_back_factor: float
    injury_return_min_missed: int; injury_return_first_game_factor: float
    injury_return_step_games: int; injury_return_step_share: float
    # [full.blowout_risk]
    home_court_points: float; no_change_below_margin: float
    trim_minutes_per_point: float; max_trim_minutes: float
    # [full.rates]
    reb_ast_weights: WindowWeights; shot_weights: WindowWeights; last_season_phase_out_games: int
    # [full.percentages]
    fg_season_weights: tuple[float, float, float, float]
    ft_season_weights: tuple[float, float, float, float]
    # [full.opponent]
    factor_share: float; max_change: float; position_weight: float; early_season_prior_games: int
    # [full.pace]
    pace_recent_games: int; pace_recent_weight: float
    # [full.teammates]
    key_teammates: int
# Field names equal the TOML keys of 3.3 except: pieces.<name> -> <name>_on,
# minutes.window_weights -> minutes_weights, opponent.* keep their names,
# pace.recent_games -> pace_recent_games, pace.recent_weight -> pace_recent_weight,
# teammates.key_count -> key_teammates. Lists become tuples.

@dataclass(frozen=True)
class BotConfig:
    players: tuple[TrackedPlayer, ...]; league_tz: ZoneInfo; display_tz: ZoneInfo
    season_type: str; window_min: timedelta; window_max: timedelta
    published_model: str; baseline: BaselineConfig
    db_path: Path; state_branch: str
    discord_webhook_url: str | None = field(repr=False)   # secret, decision R13
    # appended in feature 4 and 5 (additive; load_config always sets them):
    benchmark_models: tuple[str, ...] = ()                # [model] benchmarks, feature 5
    backfill_past_seasons: int = 3                        # [backfill] past_seasons, feature 4
    full: FullModelConfig | None = None                   # [full], feature 5; never None from load_config

def load_config(path: Path, env: Mapping[str, str]) -> BotConfig: ...
def check_model_versions(config_path: Path, versions_path: Path) -> list[str]: ...
# added, feature 5 (D21): one message per problem ("full 1.0.1 is not in model_versions.toml",
# "full 1.0.0 fingerprint differs: values changed without a version bump"); [] when clean
# raises ConfigError on missing keys, weights not summing to 1.0, window_min >= window_max
# env values that are empty or whitespace-only count as unset (section 3.3, decision R8):
# DISCORD_WEBHOOK_URL="" -> discord_webhook_url is None; BOT_DB_PATH="" -> the default.
```

`ConfigError` is the only exception `load_config` raises for a bad config. Rules:

1. **File, TOML and time-zone failures** (decision R12). Any `OSError` from opening or
   reading `path` (missing file, a directory, no permission), `tomllib.TOMLDecodeError`,
   and `zoneinfo.ZoneInfoNotFoundError`, `ValueError`, or any `OSError` (for example
   `IsADirectoryError` for a tzdata directory name such as `"America"` or `"US"`, decision
   R17) from `ZoneInfo(...)` for `league_timezone` or `display_timezone` are re-raised as
   `ConfigError` chained with `from exc`, with the same `unknown time zone in <key>`
   message. The message names the file path and the cause, for example
   `config/bot.toml: cannot read file: [Errno 2] No such file or directory`,
   `config/bot.toml: invalid TOML: ...`, `config/bot.toml: unknown time zone in
   league_timezone: 'America/Nowhere'`. Testable: for each of the three cases,
   `load_config` raises `ConfigError`, `str(err)` contains the path, and `err.__cause__`
   is the original exception; and `league_timezone = "America"` raises `ConfigError`
   whose `__cause__` is an `OSError` (R17). Value types are not checked beyond this (a wrong-typed value
   may raise another exception); `config/bot.toml` is changed only through reviewed pull
   requests.
2. **The webhook URL never appears in a repr** (decision R13). `discord_webhook_url` is
   declared with `field(repr=False)`, so `repr(config)` and `str(config)` leave it out.
   No `ConfigError` message includes an environment variable's value. Testable: with
   `DISCORD_WEBHOOK_URL` set to a sentinel URL, neither `repr(config)` nor `str(config)`
   contains the sentinel or the text `discord_webhook_url`, and `config.discord_webhook_url`
   still equals the sentinel.
3. **At least one tracked player** (decision R14). A missing `[[players]]` block and an
   empty `players = []` both raise `ConfigError` (`missing config key: players` and
   `config has no tracked players`). Testable: both cases raise `ConfigError`.
4. **New tables** (D16, D21, D26). `[backfill]` (feature 4) and `[model] benchmarks` and
   `[full]` (feature 5) are read and validated as section 3.3 lists. The new `BotConfig` fields are appended
   with defaults only so that the dataclass stays additive; `load_config` always sets
   them, and a config file without `[full]` raises `ConfigError("missing config key:
   full")`. `FullModel` takes the `FullModelConfig`, never `BotConfig`, so the backtest can
   build variants with `dataclasses.replace`. The feature 5 ticket that reads `[full]` and
   switches `published` to `"full"` also updates the three existing tests that pin
   `published_model == "baseline"`
   (tests/unit/test_config.py, tests/functional/test_config_loader_criteria.py,
   tests/e2e/test_core_feature.py), because the value they pin changes by this revision.

### 4.12 Backtest (`nba_bot/backtest/`, feature 8; D28)

The backtest reruns the `full` model on past games using only data available before each
game. It reads the store and never writes it, never posts, and is not scheduled. It is run
by hand (`backtest run`, `backtest tune`) and by the `backtest.yml` gate.

```python
# engine.py
@dataclass(frozen=True)
class BacktestCase:              # one projected player-game
    season: str; game_id: str; player_id: int
    projected: StatLine; actual: StatLine; expected_minutes: float; actual_minutes: float

@dataclass(frozen=True)
class ErrorStats:
    games: int; mae: StatLine; minutes_mae: float
    objective: float             # mae.pts / 5 + mae.reb / 2 + mae.ast / 2 (D28)

@dataclass(frozen=True)
class BacktestReport:
    model_version: str; fingerprint: str
    seasons: tuple[str, ...]; through: date
    overall: ErrorStats
    by_season: Mapping[str, ErrorStats]
    pieces_off: Mapping[str, ErrorStats]   # "blowout_risk", "shot_volume", "position_defense", "pace"

@dataclass(frozen=True)
class BacktestData:              # everything read from the store, loaded once
    seasons: tuple[str, ...]     # oldest first: the past seasons, then the current one
    through: date
    player_ids: tuple[int, ...]  # the tracked players
    logs: Mapping[str, tuple[PlayerGameLog, ...]]          # season -> every log, ordered by game_date
    positions: Mapping[int, PlayerPosition]
    team_games: Mapping[str, tuple[TeamGame, ...]]         # season -> team_games_from_logs
    position_lines: Mapping[str, tuple[PositionLine, ...]] # season -> position_lines_from_logs

def load_backtest_data(store: Store, config: BotConfig, through: date) -> BacktestData: ...
def run_cases(data: BacktestData, cfg: FullModelConfig) -> list[BacktestCase]: ...
def summarize(cases: Sequence[BacktestCase]) -> ErrorStats: ...
def run_backtest(data: BacktestData, cfg: FullModelConfig, with_pieces_off: bool = True) -> BacktestReport: ...

# tune.py
@dataclass(frozen=True)
class TuneResult:
    start: FullModelConfig; tuned: FullModelConfig
    train: tuple[ErrorStats, ErrorStats]      # (start, tuned) on the past seasons
    holdout: tuple[ErrorStats, ErrorStats]    # (start, tuned) on the current season
    accepted: bool                            # tuned holdout objective <= start holdout objective

def tune(data: BacktestData, start: FullModelConfig, passes: int = 2) -> TuneResult: ...
def to_toml(cfg: FullModelConfig) -> str: ...   # the [full] tables, ready to paste into bot.toml

# gate.py
@dataclass(frozen=True)
class GateResult: passed: bool; base: float; head: float; message: str

def compare_reports(base: BacktestReport, head: BacktestReport) -> GateResult: ...
def report_to_json(report: BacktestReport) -> str: ...
def report_from_json(text: str) -> BacktestReport: ...
```

**What is projected.** Every game of every tracked player (`config.players`) in the past
seasons (`previous_seasons(current, config.backfill_past_seasons)`) and the current season
up to `through` (yesterday by default, Eastern), in which he played (`minutes > 0`) and
had at least one earlier game that season (D8). Games he missed are not projected, because
live he would have been announced out and a missed game has no error anyway; this means
the backtest never sees a surprise absence (risk in 7.1).

**Only data available before each game.** For a case on date `d` in season `s`, the
engine passes `assemble_inputs` only logs with `game_date < d` of season `s` and of the
earlier seasons, team games and position lines of season `s` before `d`, and
`is_back_to_back` from his team's `TeamGame`s on `d - 1 day`. `league` comes from
`build_league_context` over items before `d`, cached per `(s, d)`; `team_games` and
`position_lines` are built once per season and filtered by date, so a run over four
seasons is seconds, not minutes. `team_stats` and `league_averages` are `None` (the
benchmark is not backtested). The team is the `team_id` of his log for that game (known
before tip-off). Two known exceptions, listed in 7.1: positions are today's listing, not
the listing at the time, and the stored logs of a past game are the final, corrected
ones.

**Error.** `mae` per stat is the mean of `abs(actual - projected)` over the cases;
`minutes_mae` the same for minutes, so a minutes miss can be told from a rate miss;
`objective = mae.pts / 5 + mae.reb / 2 + mae.ast / 2`, each stat divided by its PRD target
(points 4 to 6, so 5; rebounds and assists about 2), so one number weighs the three stats
fairly (D28). Lower is better.

**Per-piece check.** With `with_pieces_off`, the report also holds one `ErrorStats` per
piece, from the same cases with only that piece switched off
(`dataclasses.replace(cfg, blowout_risk_on=False)` and so on). A piece whose "off" objective
is not worse than the full one is not helping; the report prints it as
`piece <name> does not lower the error`, so Jordan can remove it. The backtest does not
remove pieces itself.

**Tuning** (`tune`). Coordinate search, plain Python: for `passes` rounds, for each tuned
setting in a fixed order, evaluate every candidate value with the others held, on the
**past seasons only** (train), and keep the best objective (ties keep the current value).
Candidates per setting, built from the starting value `v`:

- a factor below 1 (`back_to_back_factor`, `injury_return_first_game_factor`): `1 - (1 - v)
  * c` for `c` in `0, 0.5, 1, 1.5, 2`, clamped to the 3.3 range;
- every other float: `v * c` for `c` in `0.5, 0.75, 1, 1.25, 1.5`, clamped to its range;
- ints: `v - 2, v - 1, v, v + 1, v + 2`, clamped to their minimum (`recent_games` uses
  steps of 5);
- each set of window weights: the starting triple and the five triples that move 0.10
  from one window to another (dropping any with a negative weight);
- `fg_season_weights`: the starting list and `[1, 0.5, 0.25, 0.125]`, `[1, 1, 1, 1]`.

Not tuned: `regulation_minutes`, `key_teammates`, the `pieces` switches, and
`ft_season_weights` (the spec fixes them). The result is then scored on the current
season (holdout); `accepted` is true only if the tuned holdout objective is not worse than
the starting one. `backtest tune --out PATH` writes `to_toml(tuned)` with
`version` bumped in the minor part (`1.0.0` to `1.1.0`) and prints both reports. The
tuned values reach the bot only through a pull request that pastes them into
`config/bot.toml`, adds the version line to `config/model_versions.toml`, and passes the
gate. `tune` never edits files in the repository.

**The gate** (`compare_reports`, `backtest.yml`). A model change is rejected if it makes
the error worse: `passed` is false when `head.overall.objective > base.overall.objective
+ 1e-9`. Equal passes (a change that does not move the numbers is fine). The two reports
must cover the same seasons and `through`, else `passed` is false with that message.
`backtest compare --base B --head H` prints `message` and returns 0 or 1.

`backtest.yml` (on `pull_request`, job `backtest`, `permissions: contents: read`):

1. Check out the pull request head (`fetch-depth: 0`), set up Python 3.12, install.
2. If no file under `nba_bot/projection/`, `nba_bot/backtest/`, `config/bot.toml` or
   `config/model_versions.toml` differs from the base branch (`git diff --name-only
   origin/<base>...HEAD`), print `no model change` and exit 0. The job always runs, so it
   can be a required check.
3. If the base branch has no `nba_bot/backtest/` package (true until feature 8 reaches
   `main`), print `no base backtest yet` and exit 0.
4. `python -m nba_bot state pull` (read-only fetch of `bot-data`; no push step exists in
   this workflow). If the database has no past-season logs (`game_logs:<oldest past
   season>` missing from `fetch_log`), fail: the gate cannot judge without the backfill.
5. Run `check_model_versions`; fail on any problem.
6. `THROUGH` = the step's start date (Eastern) minus one day. In a second worktree of the
   base commit, with its own install and `BOT_DB_PATH` set to the pulled file, run
   `python -m nba_bot backtest run --through $THROUGH --json base.json`; in the head
   checkout, `backtest run --through $THROUGH --json head.json`. Each side uses its own
   code and its own `config/bot.toml`, so a formula change and a settings change are
   judged the same way.
7. `backtest compare --base base.json --head head.json`; upload both JSON files as an
   artifact (30 days).

Jordan adds `backtest` to the `main` ruleset's required checks after feature 8 merges
(7.3 item 8). Pull requests into feature branches run it too, so a ticket that makes the
model worse is caught at the ticket, not only at the feature merge.

---

## 5. Packages

### Used from the approved list

| Package | Use |
| --- | --- |
| nba_api | Stats provider only (`providers/nba_api_provider.py`) |
| pytest | All tests |
| Ruff | Lint and format (CI gate 1) |
| mypy | Type check in strict mode (CI gate 2) |

### Additions approved by Jordan (2026-11-28; now on the approved list in docs/standards/python.md)

| Package | Kind | Reason |
| --- | --- | --- |
| requests | runtime | HTTP for the Discord webhook and the status provider. It is already installed as a dependency of nba_api, so it adds no new install; listing it makes the direct use explicit. |
| pytest-cov | dev | Required to measure coverage and fail CI below 80% (CI gate 4). |
| types-requests | dev | Type stubs so mypy strict can check code that uses requests. |
| setuptools | build | Build backend named in pyproject.toml so `pip install -e .` works. Standard Python packaging. |
| pyyaml | dev | Tests only: parses the GitHub workflow files (`.github/workflows/*.yml`) so workflow tests assert on real structure. Replaces the hand-written YAML parser in `tests/functional/test_ci_workflow_criteria.py` and the regex text checks in `tests/functional/test_ship_workflow_criteria.py` (reviewer warnings in docs/factory/warnings.md). Never imported by `nba_bot/`. Approved separately by Jordan on 2026-11-28, after sign-off. |
| types-PyYAML | dev | Type stubs so mypy strict can check tests that use pyyaml. |

### Considered and not used

- **pandas**: nba_api depends on it, but our code reads `get_dict()` responses only, so it
  is never imported directly.
- **discord.py**: a webhook needs only one HTTP POST.
- **SQLAlchemy, psycopg**: stdlib `sqlite3` behind the `Store` protocol is enough for the MVP.
- **freezegun, responses, requests-mock**: replaced by the injected `Clock`, an injected
  `requests.Session` fake, and pure parse functions.
- **numpy, pandas (direct use), scipy, scikit-learn** for the projection method, the
  backtest and the tuning (2026-12-07 revision): not needed. The arithmetic is sums,
  ratios and weighted means over at most about 105,000 log rows, and the tuning is a
  coordinate search over a few candidates per setting; plain Python floats do this in
  seconds and keep every step readable and hand-checkable in tests. No package is added
  by this revision.

Standard library used: `sqlite3`, `zoneinfo`, `tomllib`, `dataclasses`, `enum`,
`argparse`, `logging`, `subprocess`, `hashlib`, `json`, `unicodedata`, and for the
projection method and backtest `math`, `statistics`, `collections`, `itertools`.

Tool configuration (in `pyproject.toml`): ruff line length 100, rule sets `E, F, W, I, B,
UP, ANN` (ANN enforces type hints on every function); mypy `strict = true`, `files =
["nba_bot", "tests"]`, with `ignore_missing_imports` for `nba_api.*` only; pytest
`testpaths = ["tests"]`; coverage `source = ["nba_bot"]`, `branch = true`,
`fail_under = 80`. Dependencies are pinned to exact versions in `pyproject.toml`.

---

## 6. Testing approach

### 6.1 Layers

The network rule is enforced in code: `tests/conftest.py` has an autouse fixture that
patches `socket.socket.connect` to raise, so any test that tries to reach the NBA API,
ESPN, or Discord fails. (Local `git` subprocesses in state-branch tests use a file-path
remote and are unaffected.)

| Layer | Owner | Covers |
| --- | --- | --- |
| Unit | Builder | Pure functions and single classes: `parse_*` (including `parse_player_positions`, `parse_position`), `seasons` (including `previous_seasons`), `retry`, `context` (`team_games_from_logs` with an overtime game and a one-team game, `position_lines_from_logs` with a two-position player, `build_league_context`), `project_minutes` (each rule alone: overtime scaling, blowout and early-exit half weight, each injury stage, a traded player, back-to-back, blowout trim below, at and above the cap, both directions), `FullModel.project` (each step, each piece off, missing context, missing position, zero attempts), `BaselineModel.project`, `pick_key_teammates`, `teammates_played`, `messages` formatters, `load_config` (every new validation rule), `check_model_versions`, status-text mapping, `SqliteStore` methods on `:memory:`, `DiscordWebhookPublisher` with a fake session (200, 429 then 200, 500, timeout), backtest `summarize`, `compare_reports`, tuning candidate lists |
| Integration | Validator | Modules together on a temp SQLite file: `run_ingest` with a fixture-backed `StatsProvider` fills every table; `run_backfill` with fixture-backed providers fills past-season logs and positions and skips on a rerun; `build_inputs` + both models from stored data (the full model's `details` equal the hand-computed scenario values); `compute_results` writes results for both models and key teammates; `send_claimed` with a fake publisher updates `posts`; `pull_state`/`push_state` against a temporary local bare git repository (creates the branch, no-op when unchanged, lease failure); `run_backtest` on a stored scenario |
| Functional | Validator | One job at a time against a scenario with a `FixedClock`: game inside, before, and after the window; out, questionable, unknown, available; second run in the same window claims nothing; stale claim abandoned and not sent; a failing benchmark still posts the published projection; eval waits on a non-final game unless `--final`; DNP and postponed rows; season averages; benchmark comparison and teammate split; backtest leak check (adding a log dated on or after a case's date leaves that case's projection unchanged); gate rejects a worse head and passes an equal one |
| End-to-end | Validator | `cli.main` with injected `Deps` (fixture providers, temp DB, recording publisher, `FixedClock`) through a two-day scenario: ingest, backfill, pregame at T-60, send, rerun at T-50 (no duplicate), morning eval (first attempt waits, final posts with the footer), rerun eval (no duplicate). Asserts the exact messages, the final `posts` table, and that each posted player-game has one `full` and one `baseline` projection. This is the suite the validator runs on the whole feature branch before the merge to `main`. |

**Every test must be able to fail** (docs/standards/testing.md). For the formula tests
this means: expected values are computed by hand in the test (or in the scenario's notes)
from the scenario's raw numbers, never by calling the code under test or a copy of it;
each rule has a case where it changes the result (for example a back-to-back case whose
expected minutes differ from the non-back-to-back case), so removing the rule turns the
test red; floats are compared with `pytest.approx(rel=1e-9)` against the exact hand value,
not with a loose tolerance. The validator reports, for each criterion, the break it used
to see the test go red.

Coverage is measured over `nba_bot/`; CI fails below 80%.

### 6.2 Saved sample data (`tests/fixtures/`)

| Path | Contents |
| --- | --- |
| `nba_api/schedule_league_v2.json` | Raw schedule response trimmed to about 2 weeks, including a postponed game and a back-to-back for a tracked player's team |
| `nba_api/common_all_players.json` | Raw response trimmed to the 6 tracked players plus about 20 others |
| `nba_api/league_game_log_players.json` | Raw response trimmed to about 2 weeks, all 6 tracked players plus their opponents' players, including one tracked player with fewer than 5 games |
| `nba_api/league_dash_team_stats_advanced.json` | All 30 teams |
| `nba_api/league_dash_team_stats_opponent_per100.json` | All 30 teams |
| `espn/injuries_mixed.json` | Tracked players listed as Out, Questionable, Day-To-Day, Doubtful, and absent |
| `espn/injuries_empty.json` | No tracked players listed |
| `discord/webhook_ok.json` | A webhook `wait=true` response with a made-up message id |
| `discord/webhook_429.json` | A rate-limit body with `retry_after` |
| `scenarios/two_day/` | Curated, small JSON inputs for functional and e2e tests (schedule, logs, team stats, statuses per run time) and the expected message texts |
| `nba_api/player_index.json` | Feature 4. Raw `PlayerIndex` response for the current season captured with `probe --save-dir`, trimmed to the 6 tracked players, every player in `league_game_log_players.json`, and at least one two-position and one empty-position row if the live data has them |
| `nba_api/player_index_<oldest past season>.json` | Feature 4. The same for the oldest backfill season, trimmed to the players of the past-season log fixture |
| `nba_api/league_game_log_players_<past season>.json` | Feature 4. Raw `LeagueGameLog` for one past season, trimmed to two or three games of a tracked player |
| `scenarios/projection/` | Feature 5. Hand-built logs for a small league (four teams, about ten games each, two seasons) with an overtime game, a blowout, an early exit, a three-game absence and return, a back-to-back, a traded player, and a two-position player, plus the hand-computed expected values of every `details` key for named cases. Hand-made data: its `meta.note` says so and why (no live game shows every case at once), as testing.md requires; it tests arithmetic, not the source's shape, so it needs no live confirmation |
| `scenarios/backtest/` | Feature 8. A stored database scenario (built from `scenarios/projection/` logs) with the expected `ErrorStats` for one small config, also labeled hand-made |

Fixtures are captured once with `python -m nba_bot probe --save-dir` (by the builder of
the provider ticket, from a local machine) and then trimmed by hand. Fixtures must not
contain any webhook URL, token, or personal data; the reviewer checks this. If the real
API cannot be reached when the ticket is built, the builder writes fixtures by hand from
the documented response shape and says so in the pull request. Under testing.md, any
hand-written or hand-edited value is labeled in the fixture's `meta.note`, listed in
docs/factory/warnings.md, and confirmed with the probe before the feature that depends on
it ships. For feature 4 this applies to `player_index*.json` in particular: if `PlayerIndex`
cannot be captured, the position fixtures are hand-written and feature 4 cannot ship until
the probe confirms the endpoint (7.3 item 3).

---

## 7. Risks and open questions

### 7.1 Risks

| Risk | Impact | Mitigation in this design |
| --- | --- | --- |
| stats.nba.com blocks or times out requests from GitHub Actions (cloud) IPs. This is a known, common problem with nba_api. | No fresh logs or team stats; projections stale or missing | Ingest at most once a day plus a 24h freshness guard; retries with backoff and spacing; planning continues on stored data if ingest fails; `probe` workflow run early in feature 3 to find out before building on it; everything behind `StatsProvider` so a fallback (for example the cdn.nba.com live box scores) can be added without touching jobs |
| GitHub Actions cron runs late (often 5 to 30 minutes at busy times). With runs every 30 minutes and a 30-minute window, a run delayed more than about 20 minutes misses a game entirely. | Missed pre-game post (never a duplicate) | Cron at :05 and :35 (off the busy top of the hour); window configurable. Jordan accepted occasional misses for now (decision D4); a wider window or a 15-minute cron is a config or cron change if misses are frequent |
| At-most-once means a crash between the claim push and the send loses that post. | Rare missed post | Logged; `abandoned` rows are visible in the DB; accepted by Jordan as the trade-off for "never sent twice" (decision D5) |
| Status source is unofficial and may change shape or be unreachable. | Wrong or missing flag | Status outage yields UNKNOWN with a visible "not confirmed" flag rather than blocking; status fetched fresh right before each post; snapshots stored; contract tests later (testing phase 3) |
| The repository is public (decision D7), so the code, workflow logs, and the `bot-data` database are publicly readable. | Anything sensitive committed or logged would be exposed | The webhook URL lives only in Actions secrets and is never logged or stored (section 4.10, `posts.error`); the database holds only public NBA stats and the bot's own messages; the reviewer checks fixtures for secrets. Actions minutes on standard runners are free for public repos, so the former minutes-cap risk no longer applies |
| SQLite file corrupted or overwritten on `bot-data`. | Loss of history | Single writer (concurrency group), `--force-with-lease`, daily 14-day artifact backup |
| A tracked player is traded or the PRD's team list is wrong. | Projection for the wrong game | Team comes from the daily `players` refresh, never from config |
| Message limits (2000 characters). | Eval rejected by Discord | Formatter length check and a worst-case test |
| Factory telemetry (D11) only exports when Jordan starts the session through `telemetry/run_claude.py`. The output holds his email and account ids. | Gaps in usage data if a session is started with plain `claude`; personal data exposed if the output is committed or pasted | Launch command documented in docs/ops/telemetry.md; output path gitignored (checked by test); raw records never pasted into PRs, tickets, or factory docs, and notes give only counts and names |
| The factory's workers run with Jordan's own `gh` login, so a comment a worker posts is authored by the repository owner and passes `ship.yml` guard 2 (D15). The same was true of the `ship` label under D14. | A worker that comments `/approved` would merge a feature into `main` without Jordan | Factory rule: no worker and not the orchestrator ever posts `/approved` (deploy flow step 1, section 2.6); `ship.yml` still requires `ci` on the exact head and the ruleset still applies. A separate identity for the factory would close it fully; that is open question 7.3 item 1 |
| The position source is unconfirmed: no saved payload holds a position, and `PlayerIndex` (D17) may not have a `POSITION` column or may not list past seasons' players. | No position defense, or position defense measured on a fraction of players | Probe steps for positions (4.3) run before feature 4 ships; `players_without_position` in the backfill summary shows coverage; the model falls back to the team number when a position is missing, so posting never depends on it; fallback source `CommonTeamRoster` named (7.3 item 3) |
| The backfill is blocked from GitHub's runners (risk 1 applies, with three bigger calls). | No past seasons: no shooting history, no last-season phase-in, no backtest | The backfill runs once and can run from Jordan's machine (docs/ops/backfill.md, D26); until it runs, the full model still projects (past seasons are optional inputs), and the backtest gate fails closed (4.12 step 4) |
| A past season's `MATCHUP` uses an abbreviation the static team list no longer has. | R20 rule 2 fails the whole season's logs | No abbreviation changed between 2023-24 and today as far as the design knows, but this is unverified; the backfill reports the season that failed, and the fix is a mapping in the provider, cut as its own ticket if it happens |
| Database size: four seasons of league-wide logs are about 105,000 rows, roughly 15 to 25 MB. | Every pregame run pulls the file and pushes it when it changes | Well under GitHub's 100 MB file limit; `bot-data` keeps one commit, so old copies are garbage, not history. If pulls become slow, a later change can drop older seasons' non-tracked-player rows; not designed now |
| Backtest is not perfectly "as of": positions are today's listing and past logs are the final corrected box scores; and only games the player played are projected, so surprise absences are never tested. | Backtest error a little better than live error | Stated in the report header; the live eval (with the benchmark) remains the measure that counts; the backtest is for comparing versions, where both sides share these limits |
| Net rating difference stands in for the expected point margin (D22). | Blowout trim a little off when pace is far from 100 | The trim is capped at 3 minutes and its piece is checked by the backtest; a pace scaling can be added later as a versioned change |
| Integer `MIN` in `LeagueGameLog`. | Per-minute rates and overtime detection carry rounding | Rates sum many games; overtime uses `round((minutes - 240) / 25)`, which tolerates rounding of up to 12 team minutes |
| The starting values the spec does not give (D21: season decay for percentages, early-season prior, pace blend) are the architect's guesses. | Early projections a little off until tuned | Marked "proposed" in config; listed for Jordan in 7.3 item 4; tuned by the backtest like every other value |
| A validator test reads this design's `Store` block (test_store_results_queries_criteria.py criterion 11). | Editing that block would turn `main` red | The block is not edited by this revision; the additions are in a separate block, and the first feature 4 store ticket replaces the test's parsing (4.4) |

### 7.2 Decisions (Jordan's answers, 2026-11-28)

Decision Dn answers the former open question Qn.

- **D1. Injury status source.** Use ESPN's public injuries JSON (free, unofficial, fetched
  with requests) behind `StatusProvider`, as `EspnStatusProvider` (section 4.3). nba_api
  stays the only stats source.
- **D2. Statuses the PRD does not name.** Probable, questionable, and doubtful all post the
  projection with the level shown as a flag (`Status: DOUBTFUL (...)` and so on). Only OUT
  replaces the projection with an out notice. Available posts with no status line.
- **D3. Status fetch fails.** Post the projection with `Status: not confirmed` (level
  UNKNOWN). Do not skip the post.
- **D4. Posting window vs. cron drift.** Keep option (a) for now: a 45 to 75 minute window
  with the cron every 30 minutes (`5,35`). Occasional misses from late cron runs are
  accepted. Changing to a wider window or a 15-minute cron later is a config or cron
  change only.
- **D5. At most once.** Confirmed. A post is never sent twice; a rare lost post after a
  crash is acceptable.
- **D6. Display time zone.** Eastern (`America/New_York`), shown as `ET`.
- **D7. Repository visibility.** The repository is public (confirmed). The `main` branch ruleset in
  docs/ops/github-settings.md is a required setting (section 2.6), not conditional.
  Actions minutes on standard runners are free.
- **D8. Not enough data.** A tracked player with no prior games this season gets no post
  and a logged warning. No "not enough games" message and no use of last season's games.
  (2026-12-07: still the rule for whether a player is projected at all. Once he has a game
  this season, the spec's method does use older seasons, for the shooting percentages and
  the phased-out last-season rate, as Jordan decided on 2026-12-02; see D23.)
- **D9. Which games count.** Regular season only (NBA Cup group games included, since they
  are regular season). Preseason, play-in, and playoffs are not projected.
- **D10. Status changes after posting.** No follow-up post. One pre-game post per
  player-game.
- **D11. Telemetry (factory, not product).** Destination: a local OpenTelemetry
  collector on Jordan's machine that writes to a file (no hosted backend, no token, no
  cost). The ticket is unblocked and stays last in feature 1. The collector's output file
  lives in a gitignored path (`telemetry/output/`) so telemetry is never committed to the
  public repo.
  - **Where the telemetry settings live (revised 2026-11-28 after ticket scaffold/04 failed
    criterion 8).** Not in `.claude/settings.json`. Tested on Jordan's machine: with the
    variables only in the project settings `env` block, `claude -p` exported nothing; with
    the same variables in the process environment, the collector received `claude_code.*`
    metrics and logs. Claude Code reads its telemetry settings from the process
    environment, not reliably from project settings. The settings therefore live in a
    committed Python launcher, `telemetry/run_claude.py`, which sets them in the
    environment and then replaces itself with `claude`. Jordan starts every factory
    session (the orchestrator) with `python telemetry/run_claude.py [claude args...]`.
    Workers run as subagents inside that process, or as child processes it starts, so they
    inherit the environment. One launch covers the whole line.
  - **Launcher contract** (standard library only; must pass `ruff check`,
    `ruff format --check`, and `mypy` strict, so `telemetry/run_claude.py` is added to
    `[tool.mypy] files`):
    ```python
    TELEMETRY_ENV: Final[Mapping[str, str]]  # exactly these five keys:
    #   CLAUDE_CODE_ENABLE_TELEMETRY="1", OTEL_METRICS_EXPORTER="otlp",
    #   OTEL_LOGS_EXPORTER="otlp", OTEL_EXPORTER_OTLP_PROTOCOL="grpc",
    #   OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4317"
    STRIPPED_ENV: Final[tuple[str, ...]]     # exactly these two keys:
    #   "OTEL_LOG_USER_PROMPTS", "OTEL_LOG_ASSISTANT_RESPONSES"
    def build_env(base: Mapping[str, str]) -> dict[str, str]
        # returns a copy of base without any STRIPPED_ENV key (whatever its value), with
        # TELEMETRY_ENV applied on top (the launcher's values win); base is not modified
    def main(argv: Sequence[str] | None = None) -> int
        # os.execvpe("claude", ["claude", *argv], build_env(os.environ));
        # if `claude` is not on PATH (FileNotFoundError): one line to stderr, return 127;
        # any other OSError (PermissionError, not executable, and so on): one line to
        # stderr naming the error class and its message, no traceback, return 126
    ```
    No other telemetry variables: no headers, tokens, or keys, and no
    `OTEL_LOG_USER_PROMPTS` or tool-input logging. The launcher removes the two
    content-logging variables in `STRIPPED_ENV` even if Jordan's shell sets them, so prompt
    and response text never reaches the collector output (decision R10).
    docs/ops/telemetry.md names both as variables the launcher always removes.
  - **Options rejected.** User settings (`~/.claude/settings.json`): outside the repo, so
    no one can review it, and it would export telemetry from all of Jordan's projects into
    this file. A shell profile: the same problem of reaching every project. direnv: an
    extra tool to install, and it only works in shells that have its hook. Project
    settings: proven not to work for `-p`. Interactive sessions might behave differently,
    but that is unproven, and the line must not depend on which mode the orchestrator
    runs in. `.claude/settings.json` is removed, so there is one source of truth.
  - **Personal data.** Records carry `user.email`, account and organization ids, and
    session ids. The output stays local and gitignored. The launcher holds only a localhost
    endpoint and flags, which are safe to publish. Raw records are never pasted into pull
    requests, tickets, `docs/factory/*`, or chat logs. Manual-check notes report only
    counts and metric or event names.
  - **Which worker produced a record (decided 2026-11-28).** By time window. Each line of
    `docs/factory/runs.jsonl` carries `started_at` and `ended_at` (UTC, ISO 8601), as
    CLAUDE.md now requires. A telemetry record is attributed to the worker whose
    `[started_at, ended_at]` window contains the record's timestamp. This works because
    workers normally run one at a time. The launcher does not tag workers (the environment
    is per process), and no telemetry attribute is relied on to name the worker.
    Limitation: when two workers run in parallel (the orchestrator sometimes runs a builder
    and a TPM at once), their windows overlap, and records inside the overlap cannot be
    attributed by time alone; they are counted as unattributed, not guessed.
- **D12. Testing roadmap phase 2.** Feature 7, after the MVP (features 1 to 6). It needs a
  second secret, `DISCORD_WEBHOOK_URL_STAGING`, which Jordan adds before that feature
  starts. (Renumbered by the 2026-12-07 revision: it is now feature 9, after the MVP
  features 1 to 8; nothing else about it changes.)
- **D13. "Require branches to be up to date" on the `main` ruleset: on** (applied
  2026-11-28; was 7.3 item 2, raised by a reviewer warning on ship.yml). `main` only
  receives a merge result CI has tested. Consequence: if `main` moves first, a feature pull
  request must be updated from `main` and CI rerun on the new head before `ship.yml` can
  merge it (section 2.6).
- **D14. The `ship` label is Jordan's approval** (decided 2026-11-28). The orchestrator
  opens the feature pull request into `main` but never adds the `ship` label; Jordan adds
  it after he reviews the pull request. `ci.yml` does not run on label events, so if CI had
  already finished when he labeled it, the orchestrator reruns the latest `CI` run on the
  pull request's head commit with `gh run rerun` once Jordan says he has labeled it.
  `ship.yml` reads labels at run time, so the rerun's `workflow_run` event merges it.
  Never `workflow_dispatch`, which fails the `pull_request` guard. **Superseded by D15**
  from the first feature after feature 3; feature 3's own merge still uses D14.
- **D15. Jordan's `/approved` comment is his approval and the merge** (requested by Jordan
  2026-11-29; design pending his sign-off; replaces D14). `ship.yml` runs on
  `issue_comment` `created` (main's copy only), checks the commenter is the repository
  owner by login, the whole trimmed, lowercased body is `/approved`, the pull request is an
  open same-repository `feature/*` into `main`, and the newest `ci` check run on its current
  head sha concluded `success`; then merges with `--match-head-commit` on that sha and
  replies. Otherwise it replies with the reason. The `workflow_run` trigger is removed:
  an approval is never stored, so it cannot carry over to a commit Jordan did not see and
  there is nothing to withdraw (no `/unapproved`). The `ship` label is removed with no
  fallback; if `ship.yml` is ever broken, Jordan merges by hand in the GitHub UI, which
  the ruleset allows once `ci` passes. Permissions: `contents: write`,
  `pull-requests: write`, `checks: read`. Details in section 2.6.
- **Packages.** requests, pytest-cov, types-requests, and setuptools are approved and added
  to the approved list in docs/standards/python.md (section 5). pyyaml and types-PyYAML
  (dev, tests only, to parse workflow files) were approved later the same day and added the
  same way; the TPM cuts a cleanup ticket to add them to `pyproject.toml` and rewrite the
  two workflow test files to use them.
- **PRD ambiguities.** The resolutions in section 7.4 are accepted as written. Teams are
  read from the data, not the PRD.

Added 2026-12-07 for the projection method (docs/projection-spec.md). These are the
architect's decisions, **pending Jordan's sign-off**; the ones that need his explicit call
are also listed in 7.3.

- **D16. Two models side by side.** The spec's method is the model `full` (posted). The
  first design's simple model keeps its existing name `baseline`, its `[baseline]` config
  table and its formula unchanged, including the averaged pace, and is the benchmark:
  stored and evaluated, never posted. `[model] published = "full"` and `[model] benchmarks
  = ["baseline"]` pick them; `registry.get_models` builds them, and `plan_pregame` posts
  only the published one (4.5, 4.6). Keeping the name `baseline` avoids renaming built
  config and tests; "baseline" in this document now means the benchmark model only.
- **D17. Where positions come from** (spec open question 1). No endpoint the bot already
  calls returns a position (checked in every saved payload, 4.3). The source is nba_api's
  `PlayerIndex`, one call per season, behind a new `PositionProvider` protocol, stored in a
  new `player_positions` table (migration 6). It is unconfirmed; the probe must verify the
  endpoint, the `POSITION` column and past-season coverage before feature 4 ships (7.3
  item 3). Fallback: `CommonTeamRoster` per team. A new protocol, not a new
  `StatsProvider` method, so the built protocol and its pinned tests stay unchanged.
- **D18. A player listed at two positions** belongs to both groups equally: his position
  factor is the mean of his groups' factors, and as an opponent his stat line counts half
  to each group. A player with no position counts only in team numbers; when the projected
  player has none, only the team number is used and `position_missing` is recorded. The
  spec's 50/50 blend with the team number then covers "fuzzy" players such as Jokić.
- **D19. Opponent measures, pace and net rating are computed from the stored game logs**
  (spec open question 2), not stored as new `team_stats` columns. Reasons: defense by
  position must come from the logs anyway; the backtest needs these numbers as of any past
  date, and `team_stats` has no snapshots before the bot started (one call per past date
  would be thousands of calls); computing from logs filtered by date makes "only data
  available before the game" automatic, and the live path and the backtest share one
  pure function (`projection/context.py`). `team_stats` stays for the benchmark.
- **D20. Opponent measure per piece.** Three-point attempts allowed, two-point percentage
  allowed, and assists allowed as the spec says, per 100 possessions where a volume. "How
  often the opponent fouls" is measured as opponents' free throw attempts per 100
  possessions, because that is the part of fouling that becomes free throws (personal
  fouls include non-shooting fouls). "Misses available, and how well the opponent
  rebounds" is one measure, opponents' rebounds per 100 possessions, which already
  reflects both. Possessions are `fga - oreb + tov + 0.44 * fta`, averaged over the two
  sides of a game.
- **D21. Starting values in config, with enforced version bumps.** Every value of the
  spec's "Starting Values" table is a key under `[full]` in `config/bot.toml` with the
  spec's value (3.3), validated by `load_config`. Three numbers the spec needs but does not
  give are proposed and marked so: percentage season weights `1.0, 0.75, 0.5, 0.25` (older
  seasons counting less), an early-season pull of 10 games' weight toward the league
  average (applied to opponent measures, pace and net rating alike), and a 50/50 blend of
  season and recent pace. A change to any value requires a new version: the fingerprint
  file `config/model_versions.toml` and `check_model_versions` make CI fail otherwise.
- **D22. Minutes rules** where the spec leaves room (4.5 step 1): overtime is found from a
  team's summed minutes; "usual minutes" is his mean overtime-scaled minutes this season;
  a game that is both a blowout and an early exit gets half weight once; "missed several
  games in a row" counts his team's games this season since his last game, and is not
  applied after a trade; the injury rule applies to the baseline before the back-to-back
  factor; the expected margin for blowout risk is the difference of shrunk net ratings
  (per 100 possessions, standing in for points) plus or minus home court.
- **D23. Last season's rate is phased in for every per-minute rate** (rebounds, assists and
  the three shot volumes), as the spec's "Starting Values" row is under "Rates" generally.
  D8 still holds: a player with no game this season gets no post, so the phase-in only
  applies from his second game on.
- **D24. Key teammates and "played".** The top `key_count` (3) teammates by possessions
  used (`fga + 0.44 * fta + tov`, summed over this season's games for his team before the
  game, which ranks by usage and minutes together), ties by minutes then id. A teammate
  played if he has a log row for the game with `minutes > 0`. Recorded once per
  player-game at eval time in `key_teammates` (migration 7), because who played is only
  known after the game. A result is computed only once the game's logs are stored, so a
  late log ingest cannot be read as "did not play".
- **D25. Eval footer.** The benchmark comparison and the teammate split are pooled over all
  tracked players, season to date, as two footer lines, to stay inside Discord's 2000
  characters with six players. The benchmark is compared on the same player-games as the
  posted model; the split is of the posted model's error.
- **D26. Backfill.** A `backfill` command and job, separate from `run_ingest`, loads
  `past_seasons = 3` seasons of league-wide logs and the positions of those seasons once,
  skipping seasons already in `fetch_log`. It runs from a `backfill.yml` dispatch workflow,
  or from Jordan's machine with `state pull`, `ingest`, `backfill`, `state push`. So the
  state-branch module and `state` commands move from the pregame feature into feature 4.
- **D27. Positions refresh** daily in the morning workflow through a separate `positions`
  command (24-hour freshness), so new and called-up players get a position. `run_ingest`
  (built, R23) is not changed.
- **D28. Backtest.** Tracked players only, every game they played in the three past seasons
  and the current one, as-of data only (4.12). One objective, `pts/5 + reb/2 + ast/2` of
  the MAEs (each divided by its PRD target). Tuning is a coordinate search on the past
  seasons with the current season held out, and tuned values reach the bot only through a
  reviewed pull request. The gate, `backtest.yml` on every pull request, fails a change
  whose objective is worse than its base branch's; Jordan makes it a required check.
- **D29. Feature order.** The data work is feature 4 (`projection-data`), before the
  projection feature (5); then pregame posts (6), next-day eval (7), backtest (8), and the
  former feature 7 `ops-phase-2` becomes feature 9 (section 8). The eval comes before the
  backtest because Jordan's launch-order decision relies
  on the benchmark in the eval to show early if the starting values are off; the two are
  independent and can be swapped (7.3 item 9).
- **D30. A benchmark never blocks or changes a post.** In `plan_pregame` the published
  projection is saved and its post claimed first; benchmark failures (any exception except
  a store failure) are logged and skipped (4.6).

### 7.3 Open questions for Jordan

The questions raised before 2026-11-29 are answered in section 7.2 (including D11
telemetry by worker and D13, the up-to-date rule). One is open and one is a confirmation;
neither blocks feature 3:

1. **A separate GitHub identity for the factory** (raised by D15, risk in 7.1). Workers
   push, open pull requests and comment with Jordan's `gh` login, so `ship.yml` cannot tell
   Jordan's `/approved` from a worker's. Today a factory rule covers it. Closing it in
   GitHub would mean the workers use a different account or a fine-grained token that is
   not Jordan's (a machine user, or a GitHub App), and Jordan's login is used only by him.
   That changes how every worker authenticates, so it is Jordan's call; the design works
   unchanged either way, because guard 2 already names only the owner's login.
2. **Confirm: the NBA Cup final is not projected** (R19; does not block feature 3). D9
   names Cup group games as included and does not mention the final. Its stats do not
   count toward the regular season, it has a `006` game id, and the `"Regular Season"`
   game log would not contain it, so a projection for it could never be evaluated (it would
   read as "did not play"). The design therefore drops it. If Jordan wants it projected,
   that needs a second season type in ingest and eval, a scope change to D9.

Added 2026-12-07 for the projection method. Items 3 to 9 need Jordan's call at sign-off;
none blocks the TPM from cutting feature 4 except item 3's probe run, which must happen
before feature 4 ships (not before it starts).

3. **Position source (D17), to be verified by the probe.** The design picks `PlayerIndex`
   without having seen its response. Before feature 4 merges into `main`, Jordan runs the
   probe (from Actions or his machine) and confirms from its output: (a) the endpoint
   answers; (b) the result set is named `PlayerIndex` with `PERSON_ID` and `POSITION`; (c)
   the `POSITION` texts are the `G`/`F`/`C` forms with `-` (or the word forms); (d) the
   oldest backfill season's call lists that season's players (the backfill's
   `players_without_position` should be near 0). If (a) to (c) fail, the provider ticket
   goes back to the TPM to use `CommonTeamRoster`; if only (d) fails, Jordan decides
   between accepting the gap (those players count only in team numbers) and the 90 extra
   roster calls.
4. **The three proposed values (D21)** the spec needs but does not give: percentage
   season weights `1.0, 0.75, 0.5, 0.25`; an early-season pull of 10 games toward the
   league average, applied to opponent measures and also to pace and net rating; a 50/50
   blend of season and last-15-games pace. Jordan approves them or gives others; either
   way the backtest tunes them.
5. **"How often the opponent fouls" as free throw attempts allowed (D20).** If Jordan
   means personal fouls committed, the measure changes to opponents' `pf` per 100
   possessions; it is one line in `context.py` and a version bump.
6. **The benchmark keeps the old averaged pace (D16).** The spec says the pace formula
   changes and also says the benchmark is "the simple model from the current design". The
   design reads the first as applying to the full model only. If Jordan wants the
   benchmark on the new pace formula too, it is a small change to `baseline.py` and a
   `baseline.version` bump.
7. **The eval footer pools all six players (D25)** for the benchmark line and the
   teammate split, instead of per player, to fit Discord's 2000 characters. Per-player
   numbers stay available in the database.
8. **Make `backtest` a required check** on the `main` ruleset after feature 8 merges (a
   one-time setting Jordan applies, like `ci`), and agree to the gate's rule (D28): a
   change fails if the combined objective `pts/5 + reb/2 + ast/2` gets worse at all, even
   if one stat improves.
9. **Order of features 7 and 8 (D29).** docs/standards/testing.md puts backtesting "right
   after the first pregame posts"; the spec's launch decision relies on the eval's
   benchmark as the early warning. The design builds the eval (7) first and the backtest
   (8) right after. They do not depend on each other; Jordan can swap them.

### 7.4 PRD ambiguities and contradictions found (resolutions accepted by Jordan)

1. **Team list.** The PRD lists Giannis Antetokounmpo with MIA and Luka Dončić with LAL.
   The design does not rely on these; teams are read from the daily `players` refresh,
   never from the PRD or config. The six tracked players are those in section 3.3.
2. **"About 60 minutes" vs. a 30-minute cron and a 45 to 75 minute window.** Compatible
   only when the cron is on time; occasional misses accepted (D4).
3. **"Never sent twice" vs. reliable delivery.** Both cannot be guaranteed; the design
   uses at most once (D5).
4. **Data source is nba_api, but FR3 needs injury status** that nba_api does not provide,
   and paid sources are a non-goal. Resolved by the ESPN status source (D1).
5. **Success metric says "rolling window" but the eval message says "season-to-date".** The
   window size is not given. The design posts season-to-date (per the message format) and
   stores every result, so a rolling-window MAE can be computed later without schema
   changes. No rolling-window number is posted in the MVP.
6. **"Each morning"** has no time zone or time. The design uses 14:00 UTC with a 17:00 UTC
   final attempt (9 or 10 AM and 12 or 1 PM Eastern).
7. **Eval for players who were out or did not play** is not specified. The design omits
   players who got an out notice, shows "Did not play" for DNPs, and excludes both from
   error averages.
8. **"Ingest league-wide game logs"** is satisfied by storing all players' logs. Since the
   2026-12-07 revision the full model reads them league-wide (team totals, opponent and
   position measures, D19); only the `baseline` benchmark still reads tracked players'
   logs plus league-wide team stats.
9. **Storage ("SQLite, or Postgres if awkward") and delivery ("webhook, or a bot token")**
   were left open; decided in section 1.

### 7.5 Design revisions after the TPM's feature 2 questions (2026-11-28, pending Jordan's sign-off)

The TPM's questions are in docs/tickets/core/README.md. Rn is an architect decision; the
details are in sections 3 and 4 where noted.

- **R1. Posting-window query** (TPM Q1). `games_tipping_between` is half-open
  (`start <= tipoff < end`), so the windows of two runs 30 minutes apart never overlap,
  and it returns every status; `plan_pregame` filters to `scheduled`. The store stays a
  plain query and the "scheduled only" rule stays in the job that section 2.3 gives it to.
- **R2. Back-to-back** (Q2). Any game on the date except a `postponed` one counts as
  played. `scheduled` counts too, because if ingest failed, yesterday's game may still be
  stored as `scheduled` though it was played; a postponed game was not played.
- **R3. Team-stats snapshot per day** (Q3). First snapshot of an Eastern date wins; a
  later same-date ingest (the 17:00 UTC `--force`) leaves it unchanged. Replacing would
  break the reproduce-a-projection goal in 3.2. A new `saved_at` column (and an `at`
  argument on `save_team_stats`) records when each snapshot was written, so a projection
  is reproduced from the latest snapshot that existed at its `created_at`, even when the
  day's snapshot arrived after it. Cost: a late game's effect on team stats waits for the
  next day's snapshot, a small effect on season-long averages.
- **R4. Duplicate projection** (Q4). `save_projection` raises `StoreConflictError` and
  keeps the existing row. Replacing could change the numbers behind a post users already
  saw; returning the existing id could pair a new message with old numbers. A duplicate
  only happens when an earlier run saved a projection but never claimed its post; that
  player-game then gets no post, which D5 already accepts.
- **R5. Results queries** (Q5, Q6). The store filters: `projections_missing_results`
  returns only published projections whose game is `final`, and `season_results` only
  published ones, matched on `games.season` and `games.game_date <= through` (inclusive).
  `season_results` includes did-not-play results; `season_error_summary` skips them, as
  `ErrorSummary` and 7.4 item 7 already say.
- **R6. Post status changes** (Q7, Q8, Q9, Q10). New `failed_at` column for
  `mark_failed`. Status only leaves `claimed`; marking a missing or non-`claimed` post
  raises `StoreConflictError` and changes nothing, so a `sent` post can never be
  re-marked, which supports D5. `claim_post` accepts only a fresh `CLAIMED` record
  (`ValueError` otherwise). `sent_pregame_posts_on` returns kind `pregame` only, because
  out notices are not part of the eval (7.4 item 7), and matches on the game's
  `game_date`.
- **R7. Where `Projection` lives** (Q12). Moved to `domain.py` instead of the TPM's plan of
  a partial `projection/base.py`, so `storage/` never imports `projection/` (which itself
  reads the `Store`). Section 4.5 imports it from `domain.py`.
- **R8. Empty environment variables** (Q11). Empty or whitespace-only counts as unset
  for all four variables. So an unset GitHub secret gives `discord_webhook_url = None`,
  and `send` without `--dry-run` exits 2 instead of posting to `""`.
- **R9. `main([])`** (warnings row, scaffold/01). Prints help to stderr and returns 2 (a
  usage error per 4.10). Built in feature 3 with the first subcommand.
- **R10. Launcher hardening** (warnings rows, scaffold/04). `build_env` removes
  `OTEL_LOG_USER_PROMPTS` and `OTEL_LOG_ASSISTANT_RESPONSES`, so prompt and response
  text cannot reach the output file from Jordan's shell. Any `OSError` other than
  `FileNotFoundError` from `os.execvpe` prints one stderr line and returns 126 (the shell's
  "found but cannot run" code). Both are added to the D11 contract.
- **R11. ship.yml guards** (warnings row, scaffold/03). Added a same-repository guard and a
  check that `pull_requests[0].head.sha` equals the tested `head_sha` (section 2.6, guards 4
  and 5).
- **R12. Config failures are `ConfigError`** (warnings row, core/04). `load_config`
  wraps `OSError`, `tomllib.TOMLDecodeError`, and `ZoneInfoNotFoundError`/`ValueError`
  from `ZoneInfo` into `ConfigError` with the file path and cause, chained `from exc`
  (4.11 rule 1). The loader knows the path and which key held the bad zone; the CLI
  would only see a bare exception. So the CLI catches one type and maps it to exit 2
  (4.10), and other callers (tests, `probe`) get the same contract. Placement: the
  `load_config` change is a core cleanup ticket; the CLI catch is built in feature 3
  with the first subcommand.
- **R13. Webhook URL hidden from repr** (warnings row, core/04). `field(repr=False)` on
  `BotConfig.discord_webhook_url`, chosen over a masked custom repr because it is one
  line, keeps the generated repr for every other field, and cannot drift when fields are
  added. The repo and its Actions logs are public, and feature 3 adds the CLI and logging
  that could print a config. Placement: core cleanup ticket, which must merge before
  feature 3 starts (4.11 rule 2).
- **R14. No tracked players is a config error** (warnings row, core/04). A missing
  `[[players]]` block or an empty list raises `ConfigError`, because a bot with no
  players runs green and silently posts nothing, which looks like a healthy quiet day.
  Placement: same core cleanup ticket (4.11 rule 3).
- **SQL boundary** (non-blocking note). Section 2.2 now names the `nba_bot/storage/`
  package as the SQL boundary (`migrations.py` for schema, `sqlite_store.py` for
  queries), matching 3.1 and tickets 05 and 06.

Added 2026-11-29 from the core review rows in docs/factory/warnings.md, before feature 3
(pending Jordan's sign-off). All four go into **one feature 3 cleanup ticket** ("store and
config hardening"), which merges before the ticket that builds the CLI subcommands (R15's
and R17's CLI behaviour depend on it). Remove the four warnings rows named below when that
ticket is cut.

- **R15. Store errors** (rows core/05 "sqlite3 exceptions" and core/08 `save_projection`
  catch-all). New `StoreError` in `storage/base.py`; `StoreConflictError` becomes its
  subclass. Every `sqlite3.Error` that is not a named conflict leaves a `Store` method as
  `StoreError` chained `from exc`, including bad-input constraint failures, lock timeouts,
  and failed migrations in `__init__`. Named conflicts are detected only on their own key,
  so a NOT NULL failure in `save_projection` or `save_result` is a `StoreError`, never a
  "projection already exists" conflict. Callers: `plan_pregame` still catches only
  `StoreConflictError` (R4); `send_claimed` logs and skips on `StoreConflictError` from a
  mark and stops and re-raises on `StoreError` (4.6); the CLI maps `StoreError` to exit 1
  (4.10). One wrapper type, not one per cause, because no caller acts differently on a lock
  timeout than on a bad row: both mean "this run's store work failed", and the at-most-once
  rule is kept by the claim-push-send order, not by the error type.
- **R16. Naive datetimes rejected everywhere** (row core/05 `_to_text`). `_to_text` calls
  `_require_aware`, so every datetime written or compared by the store must be
  timezone-aware, or `ValueError` and nothing written (4.4). A naive value is always a
  caller bug, and reading it as the runner's local time silently moves tip-offs and
  freshness times; feature 3's providers are the first code that produces these values
  from outside data, so the check lands before them.
- **R17. `OSError` from `ZoneInfo` is a config error** (row core/12 `config.py`). R12's
  wrap now includes any `OSError` raised by `ZoneInfo(...)` (a tzdata directory name such
  as `"America"` raises `IsADirectoryError`), with the same "unknown time zone" message
  (4.11 rule 1). It must merge before the CLI's `ConfigError` to exit 2 catch.
- **R18. Rollback only inside a transaction** (row core/12 `_transaction`). `_transaction`
  runs `ROLLBACK` only when `self._conn.in_transaction` is true, so the original error is
  never replaced by "no transaction is active" (4.4). Same ticket as R15, since both change
  `_transaction`.

Not part of this revision: the core/08 row on `PRAGMA foreign_keys` stays in
docs/factory/warnings.md for a later decision.

Added 2026-11-29 to answer the TPM's feature 3 questions Q1 to Q5
(docs/tickets/data-providers/README.md), pending Jordan's sign-off. They unblock tickets 03,
04, 05 and 07. All follow the TPM's proposals; additions beyond them are marked "added".

- **R19. Schedule season type** (Q1; 4.3). `parse_schedule` keeps only game ids starting
  `002`, which matches D9: Cup group and knockout games stay, preseason, play-in, playoffs
  and the Cup final go. Filtering at parse time keeps every non-projectable game out of the
  store, so `plan_pregame` needs no extra rule. Added: a `002` entry whose home or away team
  id is `0` or missing (a knockout placeholder) is dropped until its teams are set. The Cup
  final is confirmed with Jordan in 7.3 item 2.
- **R20. Bad rows** (Q2; 4.3). A null in `MIN` or a stored stat skips that game-log row
  with a WARNING; an unknown opponent abbreviation or a `MATCHUP` without a separator
  raises `ProviderError` for the whole game-log resource; a team in only one team-stats
  response raises `ProviderError`. Added: a duplicate `TEAM_ID` or a null in a read
  team-stats column also raises (league averages need a complete snapshot), null identity
  columns count as malformed (R21), and empty row lists are valid.
- **R21. Malformed responses** (Q3; 4.3). Provider methods wrap `KeyError`, `IndexError`,
  `TypeError` and `ValueError` from the parse step as `ProviderError` chained `from` the
  original, and do not retry them; only the fetch step is retried. So `run_ingest`'s
  per-resource rule always applies.
- **R22. `EspnStatusProvider`** (Q4; 4.3). Constructor `(clock, session=None,
  timeout_s=15.0)`; `fetched_at = clock.now()` once per call; `game_date` unused; `source`
  `"espn"`; no retries; a request error, non-2xx, non-JSON body, or wrong top-level shape
  gives every player `UNKNOWN`; the most severe matching entry wins; the URL as proposed,
  confirmed at fixture capture. Added (the TPM left it open): `detail` is built from the
  entry's `details` `side`, `type` and `detail` (for example "Left ankle sprain"), and
  entry-level oddities below the top level are ignored instead of failing the whole call.
- **R23. Ingest and CLI** (Q5; 4.6, 4.10). Refresh all resources when not skipped, in a
  fixed order; summary counts are items returned; no off-season special case;
  `DEFAULT_MAX_AGE` 24 hours for `ingest` without `--force`; the first `ProviderError` is
  re-raised after each failure is logged; the CLI prints `provider error: <message>` on one
  stderr line and exits 1. Added: a `StoreError` stops ingest at once (it is not a
  per-resource failure).

Added 2026-12-07 to answer the TPM's feature 4 questions Q1 to Q8
(docs/tickets/projection-data/README.md). The rules are in the sections named. The TPM's
other choices for feature 4 are confirmed as written: the probe line form and the
`get_player_positions(<season>)` labels (4.3), `meta.json` in `db_path`'s directory and the
current working directory as `repo_dir` (2.5, 4.10), one INFO summary record for `backfill`
and `positions` (4.6), and the `force` input defaulting to false and reaching the shell
only through `env:` or `if:` (2.3).

- **R24. `previous_seasons` input** (Q1; 4.2). Well formed means `YYYY-YY` with the second
  part the next year mod 100; `"2026-28"` is malformed. A negative `count` raises
  `ValueError`. Both are caller bugs, so they fail loudly.
- **R25. Probe with no past seasons** (Q2; 4.3). The oldest-season step is skipped: no line,
  no file, no effect on the exit code. Nothing exists to check, and a valid config must not
  make the probe fail.
- **R26. Lease when no branch was found** (Q3; 2.5). `--force-with-lease=refs/heads/<branch>:`
  (empty expected value: the branch must not exist), never a plain push, so a branch created
  by another writer after the pull makes the push fail instead of being overwritten.
- **R27. Pull failures fail closed** (Q5; 2.5, 4.9, 4.10). The branch's existence is read
  with `git ls-remote --exit-code`, and only exit 2 means "no branch yet"; every other git
  failure raises the new `StatePullError` (CLI exit 1, `state error:` line). `pull_state`
  deletes `meta.json` before any git call and writes it only on success, and refuses when
  the branch is absent but a local database exists. With R28, a pull that failed for any
  reason can never be followed by a push, so an empty or stale database is never published
  over the real one.
- **R28. Push without a pull** (Q4; 2.5). A missing or unreadable `meta.json`, one for
  another branch, or a missing database file raises `StatePushError` before any git call.
  `meta.json` gains a `branch` key and is updated after a successful push. Amended by R33:
  `meta.json` is also refused when `remote_sha` is not `null` or 40 lowercase hex
  characters, or `db_sha256` is not `null` or 64 lowercase hex characters.
- **R29. `BackfillSummary.seasons`** (Q6; 4.6). Every past season covered, fetched or
  skipped; `skipped` says which resources were not fetched.
- **R30. Push after a failed ingest or backfill** (Q7; 2.3). `backfill.yml` runs
  `state push` whenever `state pull` succeeded and the run was not cancelled, so the
  seasons that succeeded are kept; the job still ends red. Safe because the store commits
  per call and the push keeps its lease.
- **R31. Skipped-rows WARNING** (Q8; 4.3). Logged only when at least one row was skipped.
- **R32. Duplicate ids with unreadable positions** (raised by the ticket 04 validator; 4.3
  parse rule 4). The first readable row for a `PERSON_ID` wins, not the first row. A player
  left without a position loses the position half of every opponent factor (D18 falls back
  to the team number), so a readable listing must never be thrown away because an
  unreadable one came first; and when every row is readable, this still picks the first
  row, so the earlier rule is unchanged for the normal case. The skipped count in rule 3
  counts ids left with no readable row, once each; dropped duplicate rows are not counted,
  because the count exists to show how many players lack a position (7.3 item 3), not how
  many rows the source repeated. This replaces the "first row wins" reading that ticket 04
  was built to.
- **R33. State branch hardening** (the ticket projection-data/06 reviewer's warnings in
  docs/factory/warnings.md; 2.5, amends R28). All four points are accepted; each closes a
  way for a pull or push to act on the wrong data or to escape the one-line error contract,
  and none changes a signature, the CLI, `meta.json`'s keys, or anything `run_backfill`,
  `refresh_positions`, `Deps.position_provider` or the `backfill` and `positions` commands
  use.
  1. **Sha formats.** `push_state` refuses a `meta.json` whose `remote_sha` is not `null`
     or 40 lowercase hex characters, or whose `db_sha256` is not `null` or 64 lowercase hex
     characters, with `StatePushError` before any git call; `pull_state` checks the
     `rev-parse` result the same way. Git reads the lease's expected value as a revision,
     so a ref name such as `FETCH_HEAD` could otherwise satisfy it. (The repository uses
     SHA-1 object ids, as GitHub does; a SHA-256 repository would need this changed.)
  2. **Full ref on fetch.** `git fetch origin refs/heads/<branch>`, so a same-named tag is
     never restored. The push already names `refs/heads/<branch>` in both the lease and the
     destination; that stays.
  3. **`git cat-file blob`** replaces `git show` for reading the database out of the
     fetched commit, so a path that is a directory (or anything but a blob) fails the pull
     instead of writing a tree listing as the database.
  4. **Filesystem errors** in `pull_state` and `push_state` become `StatePullError` and
     `StatePushError` (chained), with the temporary file created inside the cleanup `try`,
     so `state` always prints one line and the descriptor never leaks.
  Placement: one hardening ticket in feature `projection-data` (about 40 changed lines of
  code). It has no ordering constraint against ticket 08, which only adds the workflow and
  the doc and runs nothing; it must merge into `feature/projection-data` before the feature
  merges into `main`, and so before the first real backfill run that creates `bot-data`.
- **R34. State branch and backfill hardening, round 2** (the reviewer rows for tickets
  projection-data/08 and /09 in docs/factory/warnings.md; 2.3, 2.5, section 8 features 6
  and 7). Eight points, in three groups.

  **(a) Built in feature `projection-data` before it merges into `main`**, as one hardening
  ticket (about 60 changed lines of code plus the workflow and doc edits). It must merge
  before the feature's pull request into `main`, so before `bot-data` first exists:
  1. **Read `FETCH_HEAD` once.** `pull_state` runs `rev-parse FETCH_HEAD` first, checks
     its format, and names that sha in every later command (2.5 pull step 3). This is a
     reproduced overwrite: a second fetch between the two reads pairs the old database
     with the newer sha, the next push's lease passes, and the other writer's database is
     replaced by an older one. An older database lacks recent `posts` rows, so it can let a
     post be claimed and sent again, which breaks the never-twice rule. It is most likely in
     the local fallback (an editor's auto-fetch), which may be the very first backfill.
     So it cannot wait.
  2. **Mode and size check.** `git ls-tree <sha> -- <name>` must show one `100644 blob`;
     an empty blob is refused (2.5 pull step 3). It fails closed today in practice, but it
     is two lines in the same function as point 1, and it makes "restores only the file the
     bot pushed" exact.
  3. **One `OSError` wrapper per function** around the whole `pull_state` and
     `push_state` bodies, keeping the "pushed but not recorded" message (2.5 "Filesystem
     errors"). Closes the `is_file()` traceback and removes the double layer.
  4. **Durable writes:** `fsync` the temporary file before `os.replace` and the directory
     after, and write `meta.json` only after the database (2.5 "Durable writes"). The
     reviewer's own note shows why this is in (a) and not a nicety: in the local fallback,
     a crash after a pull could leave an empty database beside a `meta.json` with the real
     digest, and a resumed push would publish the empty file with a passing lease.
     Cleaning up temporaries left by a hard kill is rejected (see (c)).
  5. **The 2.5 opening bullet** now says `refs/heads/bot-data` and `git cat-file blob`.
     A design text fix only; no ticket.
  7. **`backfill.yml` runs from `main` only**, with a job-level `if: github.ref ==
     'refs/heads/main'` (2.3). No reason exists to run the backfill on a feature branch
     before merge. The probe stays unguarded and read-only, so Jordan can still run it on
     `feature/projection-data`.
  8. **docs/ops/backfill.md: when to start a backfill.** Start only between 04:00 and
     12:59 UTC once the scheduled workflows exist; the single `bot-state` group stays (2.3).
     The same ticket also makes the two small doc fixes from the ticket-08 review: look for
     the line containing `players_without_position=`; and if the first local `state push`
     fails for a reason other than the lease while `bot-data` does not exist yet, move
     `state/nba_bot.sqlite3` aside and run the four commands again. It also adds one
     sentence saying leftover `state/.nba_bot.sqlite3.*` and `state/.meta.json.*` files
     from an interrupted run can be deleted.

  **(b) Later features**, written into section 8 so the TPM picks them up there:
  - point 7 continued: the same `main`-only guard on `pregame.yml` (feature 6
    `pregame-posts`) and `morning.yml` (feature 7 `next-day-eval`);
  - point 6: the CLI's `_one_line` helper, `" ".join(text.splitlines())`, used for every
    one-line error (feature 6 `pregame-posts`, which adds the next CLI commands). It is
    not in (a) because a two-line stderr message is cosmetic, not a safety problem, and
    `cli.py` is where ticket 07 is being built now.

  **(c) Rejected:** cleaning up temporary files left by a hard kill. They are never read or
  pushed, `state/` is ignored by git, runners are discarded, and a cleanup that deletes
  files by pattern next to the database is more risk than the clutter it removes. The
  ops doc says they can be deleted by hand.

  Point 8 is decided as guidance, not a separate concurrency group: a separate group
  would let a backfill and a pregame run write `bot-data` at once, so one of them would
  fail its lease. That also skips posts and never doubles them, so it gains nothing over
  the guidance.

---

## 8. Feature breakdown

Features in build order. Each one merges to `main` on its own and leaves `main` working.
Nothing is posted until feature 6, so features 2 to 5 deploy no behavior (feature 4 adds
a dispatch-only backfill workflow). Suggested ticket splits are guidance for the TPM, who
owns the final cut.

**Status (2026-12-07).** Features 1 to 3 and the standalone `test-cleanup` feature are built
and on `main`; their text below is history and is not changed by this revision. The
remaining features were renumbered by the projection-method revision (D29): the old
feature 4 `projection` is now 5, `pregame-posts` 6, `next-day-eval` 7, and `ops-phase-2`
9; feature 4 `projection-data` and feature 8 `backtest` are new.

### Feature 1: `scaffold` (project scaffold plus CI gates)

Goal: the guardrails exist before any bot code.

- `pyproject.toml` with pinned dependencies (section 5), the `dev` extra, and all tool
  config (ruff, mypy strict, pytest, coverage `fail_under = 80`).
- `nba_bot/` package with `__init__.py`, `__main__.py`, and a `cli.py` whose `main()`
  supports `--help` and `--version` only, returning exit code 0.
- `tests/conftest.py` with the autouse socket block; `tests/unit/`, `tests/integration/`,
  `tests/functional/`, `tests/e2e/`, `tests/fixtures/` (with `.gitkeep`); one unit test of
  `main(["--version"])` and one test proving the socket block raises.
- `.gitignore` (including `state/`), README section with the local commands
  (`pip install -e ".[dev]"`, `ruff check .`, `ruff format --check .`, `mypy`, `pytest`).
- `docs/standards/python.md` already lists the approved packages (done at sign-off); no
  ticket needed.
- `.github/workflows/ci.yml` (section 2.6).
- `.github/workflows/ship.yml` (section 2.6) and `docs/ops/github-settings.md`, with the
  `main` ruleset as a required step (D7).
- Telemetry ticket, last in the feature, unblocked (D11): the launcher
  `telemetry/run_claude.py`, which puts the OpenTelemetry settings in the process
  environment and points them at a local collector (no `.claude/settings.json`). Also the
  local collector config, which writes to the gitignored `telemetry/output/`, and a short
  doc on how Jordan starts the collector and launches sessions through the launcher.

Suggested tickets: (1) package, tooling config, conftest, README; (2) ci.yml; (3) ship.yml
and github-settings doc; (4) telemetry to a local file collector.

### Feature 2: `core` (domain, config, clock, storage)

- `domain.py`, `clock.py`, `seasons.py`.
- `config.py` and `config/bot.toml` with the six tracked players.
- `storage/base.py`, `storage/migrations.py`, `storage/sqlite_store.py` with every table in
  section 3 and every `Store` method in section 4.4, following the method behaviour list
  there (decisions R1 to R6).
- `Projection` added to `domain.py` (decision R7) by the ticket that stores projections.
- The empty-environment-variable rule in `config.py` (decision R8).
- Config hardening from the core/04 review, as one cleanup ticket in this feature (the
  TPM places it; it must merge before feature 3 starts): `load_config` wraps file, TOML and
  time-zone failures in `ConfigError` (R12), `discord_webhook_url` is left out of the repr
  (R13), and a missing or empty `players` raises `ConfigError` (R14). The same ticket may
  restore the `(decision D4/D6/D9)` references in the `config/bot.toml` comments.

Suggested tickets: (1) domain, clock, seasons; (2) config loader and bot.toml;
(3) migrations and store for reference data, schedule, logs, team stats, fetch_log;
(4) store for statuses, projections, results, posts (including `claim_post` uniqueness
and `abandon_stale_claims`).

### Feature 3: `data-providers` (provider interfaces, nba_api, status, ingest)

- `providers/base.py`, `providers/retry.py`.
- `providers/nba_api_provider.py` with fetch and parse functions, plus the saved nba_api
  fixtures.
- `probe` CLI command and a `workflow_dispatch`-only `probe.yml` workflow, run once by
  Jordan from Actions to confirm stats.nba.com is reachable from GitHub's IPs (risk 1).
- `providers/espn_status_provider.py` and its fixtures (ESPN source approved, D1).
- `jobs/ingest.py` and the `ingest` CLI command, with the no-subcommand rule for
  `main([])` (decision R9) and the `ConfigError` to exit 2 mapping in `main` (4.10,
  decision R12).
- Factory hardening carried from the feature 1 warnings, as cleanup tickets (the TPM
  places them): the launcher changes in decision R10 and the ship.yml guards in R11 (both
  already merged in core/11; R11's guards carry into D15's guards 5 and 6).
- Store and config hardening (R15 to R18), one cleanup ticket placed first or before the
  first CLI subcommand ticket: `StoreError`, aware datetimes everywhere, `OSError` from
  `ZoneInfo`, guarded `ROLLBACK`, plus the existing tests that expect raw `sqlite3`
  exceptions updated. The CLI's `StoreError` to exit 1 catch is built with the first
  subcommand.
- `/approved` deploy path (D15), one ticket: rewrite `ship.yml` (section 2.6), apply the
  github-settings.md text in 2.6, and replace the label-based workflow tests (the ship
  tests in tests/functional/ and tests/e2e/test_scaffold_feature.py that assert the label,
  `workflow_run`, or the rerun steps) with tests of the new guards, including running the
  step script under `bash -e` with stubbed `gh` for each refusal case. It merges into the
  feature branch like any ticket, but takes effect only when feature 3 reaches `main`;
  feature 3 itself ships through the D14 label path (2.6, cutover).

Suggested tickets: (1) store and config hardening (R15 to R18); (2) provider protocols and
retry; (3) nba_api schedule, teams, players parsing; (4) nba_api game logs and team stats
parsing; (5) probe command and workflow; (6) status provider; (7) ingest job and CLI
command; (8) `/approved` ship.yml and deploy doc (D15).

### Feature 4: `projection-data` (positions, past seasons, backfill; new)

Carries all the new data work, so the projection feature finds everything it reads
already stored. All changes to built code are additive or new migrations.

- Migration 6 (`player_positions` table, `(season, game_date)` log index); domain types
  `PositionGroup`, `PlayerPosition`; `seasons.previous_seasons`; `Store` additions
  `upsert_player_positions`, `player_positions`, `league_logs_before`, `team_logs_before`,
  `game_logs` (4.4). The same ticket has the validator replace the design-block parsing in
  test_store_results_queries_criteria.py criterion 11 with a literal table, and changes
  exact `Store` member counts to subset checks (4.4).
- `PositionProvider` protocol; `NbaApiStatsProvider.fetch_player_positions`,
  `get_player_positions`, `parse_player_positions`, `parse_position` (4.3); the two probe
  steps; fixtures `player_index*.json` and one past-season game log, captured with the
  probe (6.2).
- `ops/state_branch.py` and the `state pull` / `state push` commands (moved here from the
  pregame feature, D26; the design of 2.5 and 4.9 is unchanged).
- `[backfill] past_seasons` in config and `BotConfig.backfill_past_seasons`;
  `jobs/backfill.py` with the `backfill` command; `jobs/positions.py` with the `positions`
  command; `Deps.position_provider` (4.6, 4.10).
- `.github/workflows/backfill.yml` (`workflow_dispatch` only, 2.3) and
  `docs/ops/backfill.md`: how Jordan runs it from Actions, and the four commands to run
  from his own clone if stats.nba.com blocks the runners.

Before this feature merges into `main`, Jordan runs the probe and settles 7.3 item 3.
After it merges, Jordan runs the backfill once (Actions first, his machine if blocked);
this also creates `bot-data`.

Suggested tickets: (1) migration 6, domain types, `previous_seasons`, store additions and
the test rewrite; (2) position provider, parse, probe steps and fixtures; (3) state branch
pull and push with the `state` commands; (4) `run_backfill`, `refresh_positions`, config
key and the two commands; (5) backfill workflow and ops doc.

### Feature 5: `projection` (both models, the spec's method)

- `config.py`: `WindowWeights`, `FullModelConfig`, the `[model] benchmarks` and `[full]`
  tables with every validation rule of 3.3, `check_model_versions`, and
  `config/model_versions.toml` with `1.0.0` for `full` and `baseline`; `config/bot.toml`
  switches `published` to `"full"` (and updates the three tests that pin `"baseline"`,
  4.11 rule 4).
- `projection/context.py` (team games, position lines, league context).
- `projection/base.py`, `projection/features.py` (`build_inputs`, `assemble_inputs`),
  `projection/registry.py`, `projection/baseline.py` (the benchmark, formula unchanged).
- `projection/minutes.py` and `projection/full.py`.
- Fixture scenario `scenarios/projection/` with hand-computed expected values, labeled.

Suggested tickets: (1) config tables, validation, version fingerprints, published switch;
(2) `context.py` with hand-computed cases (overtime, one-team game, two-position player,
early season); (3) inputs, protocol, registry, and the `baseline` benchmark with
hand-computed cases (every factor, back-to-back, missing context, fewer than 5 games, no
games); (4) `project_minutes` (every minutes rule, 4.5 step 1); (5) `FullModel` rates,
percentages, opponent factors, pace, multiply-through and `details` (steps 2 to 7, each
piece off).

### Feature 6: `pregame-posts` (first deploy of bot behavior)

- `messages.py` pregame and out formatters.
- `discord/publisher.py`.
- `jobs/pregame.py` (published model posted, benchmarks stored, D16, D30) and
  `jobs/send.py`, with the `pregame` and `send` CLI commands; `Deps.publisher_factory`.
- `.github/workflows/pregame.yml` (cron, concurrency group, dry-run input, the five steps
  in section 2.3), with the job-level `if: github.ref == 'refs/heads/main'` guard (R34).
- The CLI's `_one_line` helper (2.5 "CLI", R34), used by the probe, job-error and
  state-error lines and by the new commands; closes the warnings row on the repeated
  newline-replace chain.

Suggested tickets: (1) pregame and out formatters; (2) webhook and console publishers;
(3) plan_pregame with both models; (4) send_claimed and the CLI commands; (5) pregame
workflow. Before merging to `main`, Jordan adds the `DISCORD_WEBHOOK_URL` secret, confirms
the backfill has run, and runs the workflow once with `dry_run`.

### Feature 7: `next-day-eval`

- Migration 7 (`key_teammates`), `KeyTeammate`, `ErrorSummary`, `BenchmarkComparison`,
  `TeammateSplit` in `domain.py`; `Store` additions `save_key_teammates`,
  `get_key_teammates`, `benchmark_projections_missing_results`,
  `benchmark_season_results` (4.4).
- `projection/teammates.py`.
- `jobs/evaluate.py` (`compute_results` for both models and key teammates,
  `season_error_summary`, `benchmark_error_summary`, `teammate_split`, `plan_eval`).
- `messages.py` eval formatter with the footer (4.7).
- `eval` CLI command.
- `.github/workflows/morning.yml` (two crons, `--final` on the second, the `positions`
  step, artifact backup), with the job-level `if: github.ref == 'refs/heads/main'` guard
  (R34).

Suggested tickets: (1) migration 7, domain types, store additions; (2) key teammates and
compute_results; (3) season, benchmark and teammate summaries; (4) eval formatter with
footer; (5) plan_eval, CLI command and morning workflow.

### Feature 8: `backtest` (testing roadmap phase 4; right after launch)

- `nba_bot/backtest/engine.py` (`load_backtest_data`, `run_cases`, `summarize`,
  `run_backtest` with the per-piece check), `tune.py`, `gate.py` (4.12).
- `backtest run`, `backtest tune`, `backtest compare` commands.
- `.github/workflows/backtest.yml`; Jordan then adds `backtest` as a required check
  (7.3 item 8).
- Fixture scenario `scenarios/backtest/`, labeled.

Suggested tickets: (1) data loading and as-of case building with the leak check;
(2) error summaries and the per-piece report; (3) tuning and `to_toml`; (4) gate, JSON
reports and the `compare` command; (5) backtest workflow. The first tuned values go in as
their own pull request after this feature, with a version bump and the gate passing.

### Feature 9: `ops-phase-2` (testing roadmap phase 2; after the MVP, D12)

Before this feature starts, Jordan adds the `DISCORD_WEBHOOK_URL_STAGING` secret.

- Staging: `DISCORD_WEBHOOK_URL_STAGING` secret and a `target` input on both workflows so a
  manual run posts to the test channel.
- Smoke test: a `workflow_dispatch` and post-deploy job that runs `probe` and a staging
  post.
- Monitoring: a final workflow step that, on failure of a scheduled run, posts a short
  alert to the staging webhook (GitHub's own failure email also applies).
